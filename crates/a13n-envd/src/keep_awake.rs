//! One idle-sleep request per daemon, independent of carrier and Session lifetimes.
use std::{io, sync::Arc, time::Duration};
use tokio::{
    sync::{oneshot, watch},
    task::JoinHandle,
    time::{Instant, sleep_until, timeout},
};

use crate::{config::KeepAwakeMode, daemon::Daemon};

#[cfg(target_os = "linux")]
#[path = "keep_awake/linux.rs"]
mod native;
#[cfg(target_os = "macos")]
#[path = "keep_awake/macos.rs"]
mod native;
#[cfg(windows)]
#[path = "keep_awake/windows.rs"]
mod native;
#[cfg(not(any(target_os = "linux", target_os = "macos", windows)))]
mod native {
    pub(super) fn acquire() -> std::io::Result<()> {
        Err(std::io::ErrorKind::Unsupported.into())
    }
}

const TAIL: Duration = Duration::from_secs(300);
const RECHECK: Duration = Duration::from_secs(15);
const RETRY: Duration = Duration::from_secs(60);
const OS_TIMEOUT: Duration = Duration::from_secs(3);

#[derive(Default, Clone, Copy)]
struct State {
    leases: usize,
    until: Option<Instant>,
}

#[derive(Clone, Default)]
pub(crate) struct Activity(Option<watch::Sender<State>>);

pub(crate) struct Lease<'a>(&'a watch::Sender<State>);

impl Drop for Lease<'_> {
    fn drop(&mut self) {
        // Completion never restarts the tail, even for a multi-hour RPC.
        self.0.send_if_modified(|state| {
            state.leases -= 1;
            state.leases == 0 && state.until.is_none_or(|until| until <= Instant::now())
        });
    }
}

impl Activity {
    pub(crate) fn new(mode: KeepAwakeMode) -> Self {
        Self((mode == KeepAwakeMode::Active).then(|| watch::channel(State::default()).0))
    }

    pub(crate) fn request(&self, method: &str) -> Option<Lease<'_>> {
        match method {
            "initialize"
            | "device.describe"
            | "device.metrics"
            | "browser.describe"
            | "session.keepalive"
            | "session.attach"
            | "session.detach"
            | "session.close"
            | "environment.readiness"
            | "environment.describe"
            | "process.inspect"
            | "process.resolve_start"
            | "receipt.get"
            | "computer.describe" => None,
            _ => self.begin(true),
        }
    }

    // A worker mutation may still deliver a receipt after its deadline. Only
    // expire the direct lease; native work then follows the bounded fleet probe.
    #[cfg(any(target_os = "linux", target_os = "macos", windows))]
    pub(crate) async fn relay<F: Future>(
        &self,
        method: &str,
        deadline: Instant,
        reply: F,
    ) -> F::Output {
        let Some(lease) = self.request(method) else {
            return reply.await;
        };
        tokio::pin!(reply);
        tokio::select! {
            result = &mut reply => return result,
            _ = sleep_until(deadline) => drop(lease),
        }
        reply.await
    }

    pub(crate) fn lease(&self) -> Option<Lease<'_>> {
        self.begin(false)
    }

    fn begin(&self, host_request: bool) -> Option<Lease<'_>> {
        let sender = self.0.as_ref()?;
        sender.send_modify(|state| {
            state.leases += 1;
            if host_request {
                state.until = Some(Instant::now() + TAIL);
            }
        });
        Some(Lease(sender))
    }

    pub(crate) fn enabled(&self) -> bool {
        self.0.is_some()
    }

    pub(crate) fn pulse(&self) {
        if let Some(sender) = &self.0 {
            sender.send_modify(|state| state.until = Some(Instant::now() + TAIL));
        }
    }

    // A pending handle can outlive the tail. Recheck actual work on ATTACHED,
    // without giving the data plane a new five-minute window.
    pub(crate) fn attached(&self) {
        if let Some(sender) = &self.0 {
            sender.send_if_modified(|state| {
                state.leases == 0 && state.until.is_none_or(|until| until <= Instant::now())
            });
        }
    }

    #[cfg(test)]
    pub(crate) fn snapshot(&self) -> (usize, Option<Instant>) {
        let state = self.0.as_ref().unwrap().borrow();
        (state.leases, state.until)
    }

    pub(crate) fn start(&self, daemon: Arc<Daemon>) -> Option<Controller> {
        let activity = self.0.as_ref()?.subscribe();
        let (stop, stopped) = oneshot::channel();
        let task = tokio::spawn(async move {
            run(stopped, activity, || daemon.work_active(), Held::acquire).await;
        });
        Some(Controller { stop, task })
    }
}

pub(crate) struct Controller {
    stop: oneshot::Sender<()>,
    task: JoinHandle<()>,
}

impl Controller {
    pub(crate) async fn shutdown(self) {
        let _ = self.stop.send(());
        let _ = self.task.await;
    }
}

fn acquisition_warning(error: &io::Error) -> serde_json::Value {
    serde_json::json!({
        "level": "warning",
        "event": "a13n-envd.keep_awake.unavailable",
        "error": error.to_string(),
    })
}

async fn run<W: Future<Output = Option<bool>>, A: Future<Output = io::Result<Held>>>(
    stopped: oneshot::Receiver<()>,
    mut activity: watch::Receiver<State>,
    work_active: impl Fn() -> W,
    acquire: impl Fn() -> A,
) {
    let mut held: Option<Held> = None;
    let manage = async {
        let mut retry = Instant::now();
        let mut warned = false;
        let mut unknown = false;
        while activity.changed().await.is_ok() {
            loop {
                let state = *activity.borrow_and_update();
                let now = Instant::now();
                let mut next = state.until.filter(|until| *until > now);
                if next.is_some() || state.leases != 0 {
                    unknown = false;
                } else {
                    // Native work can outlive the response waiter. Only sample the
                    // fleet once the tail and all direct leases have elapsed.
                    let work = work_active().await;
                    if activity.has_changed().unwrap_or(false) {
                        continue;
                    }
                    if work == Some(false) || (work.is_none() && unknown) {
                        if let Some(request) = held.take() {
                            request.release().await;
                        }
                        break;
                    }
                    unknown = work.is_none();
                    next = Some(now + RECHECK);
                }
                #[cfg(windows)]
                if held.as_ref().is_some_and(Held::suspended) {
                    held.take().unwrap().release().await;
                }
                if held.is_none() && now >= retry {
                    match acquire().await {
                        Ok(request) => held = Some(request),
                        Err(error) => {
                            if !warned {
                                eprintln!("{}", acquisition_warning(&error));
                                warned = true;
                            }
                            retry = Instant::now() + RETRY;
                        }
                    }
                }
                if held.is_none() {
                    next = Some(next.map_or(retry, |at| at.min(retry)));
                } else if cfg!(windows) {
                    // User-initiated sleep cancels Windows power requests.
                    next = Some(next.map_or(now + RECHECK, |at| at.min(now + RECHECK)));
                }
                if let Some(at) = next {
                    tokio::select! {
                        changed = activity.changed() => if changed.is_err() { return; },
                        _ = sleep_until(at) => {}
                    }
                } else if activity.changed().await.is_err() {
                    return;
                }
            }
        }
    };
    tokio::select! {
        biased;
        _ = stopped => {}
        _ = manage => {}
    }
    if let Some(request) = held {
        request.release().await;
    }
}

// Keep native objects (notably the private sd-bus connection) on one thread.
// Dropping the sender also releases a late acquisition after cancellation/timeout.
struct Held {
    release: oneshot::Sender<()>,
    done: oneshot::Receiver<()>,
    #[cfg(windows)]
    acquired: Option<crate::clock::Sample>,
}

impl Held {
    async fn acquire() -> io::Result<Self> {
        let (ready, result) = oneshot::channel();
        let (release, released) = oneshot::channel();
        let (finished, done) = oneshot::channel();
        std::thread::Builder::new()
            .name("envd-power".into())
            .spawn(move || {
                match native::acquire() {
                    Ok(_request) => {
                        if ready.send(Ok(())).is_ok() {
                            let _ = released.blocking_recv();
                        }
                    }
                    Err(error) => {
                        let _ = ready.send(Err(error));
                    }
                }
                let _ = finished.send(());
            })?;
        timeout(OS_TIMEOUT, result)
            .await
            .map_err(|_| io::ErrorKind::TimedOut)?
            .map_err(io::Error::other)??;
        Ok(Self {
            release,
            done,
            #[cfg(windows)]
            acquired: crate::clock::Sample::windows(),
        })
    }

    #[cfg(windows)]
    fn suspended(&self) -> bool {
        self.acquired
            .zip(crate::clock::Sample::windows())
            // Even a short sleep can cancel the request. Allow for the
            // non-atomic pair of clock reads without using browser grace.
            .is_some_and(|(before, now)| now.suspended_for(before) >= Duration::from_secs(1))
    }

    async fn release(self) {
        drop(self.release);
        let _ = timeout(OS_TIMEOUT, self.done).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use futures_util::poll;
    use std::{
        cell::{Cell, RefCell},
        future::ready,
        pin::pin,
    };
    use tokio::time::advance;

    #[derive(Default)]
    struct Fake {
        work: Cell<Option<bool>>,
        probes: Cell<usize>,
        attempts: Cell<usize>,
        release: RefCell<Option<oneshot::Receiver<()>>>,
    }

    impl Fake {
        fn controller(
            &self,
            activity: &Activity,
            stopped: oneshot::Receiver<()>,
            fail_first: bool,
        ) -> impl Future<Output = ()> {
            run(
                stopped,
                activity.0.as_ref().unwrap().subscribe(),
                || {
                    self.probes.set(self.probes.get() + 1);
                    ready(self.work.get())
                },
                move || {
                    self.attempts.set(self.attempts.get() + 1);
                    if fail_first && self.attempts.get() == 1 {
                        return ready(Err(io::ErrorKind::PermissionDenied.into()));
                    }
                    let (release, released) = oneshot::channel();
                    self.release.replace(Some(released));
                    let (ack, done) = oneshot::channel();
                    ack.send(()).unwrap();
                    ready(Ok(Held {
                        release,
                        done,
                        #[cfg(windows)]
                        acquired: None,
                    }))
                },
            )
        }

        fn held(&self) -> bool {
            self.release.borrow_mut().as_mut().is_some_and(|receiver| {
                receiver.try_recv() == Err(oneshot::error::TryRecvError::Empty)
            })
        }
    }

    #[tokio::test(start_paused = true)]
    async fn idle_is_event_driven_and_only_host_work_slides_the_tail() {
        let activity = Activity::new(KeepAwakeMode::Active);
        let fake = Fake::default();
        fake.work.set(Some(false));
        let (stop, stopped) = oneshot::channel();
        let mut task = pin!(fake.controller(&activity, stopped, false));
        for method in [
            "initialize",
            "device.describe",
            "device.metrics",
            "browser.describe",
            "session.keepalive",
            "session.attach",
            "session.detach",
            "session.close",
            "environment.readiness",
            "environment.describe",
            "process.inspect",
            "process.resolve_start",
            "receipt.get",
            "computer.describe",
        ] {
            assert!(activity.request(method).is_none(), "{method}");
        }
        advance(TAIL * 10).await;
        assert!(poll!(&mut task).is_pending());
        assert_eq!((fake.attempts.get(), fake.probes.get()), (0, 0));
        for method in [
            "session.open",
            "file.read_text",
            "directory.list",
            "shell.exec",
            "process.start",
            "computer.observe",
        ] {
            assert!(activity.request(method).is_some(), "{method}");
        }
        assert!(poll!(&mut task).is_pending());
        assert!(fake.held());
        advance(TAIL - Duration::from_secs(1)).await;
        activity.pulse();
        advance(Duration::from_secs(1)).await;
        assert!(poll!(&mut task).is_pending());
        assert_eq!((fake.attempts.get(), fake.probes.get()), (1, 0));
        advance(TAIL - Duration::from_secs(1)).await;
        assert!(poll!(&mut task).is_pending());
        assert!(!fake.held());
        advance(TAIL).await;
        assert!(poll!(&mut task).is_pending());
        assert_eq!(fake.probes.get(), 1);
        // A transfer may attach after the original open's tail has expired.
        fake.work.set(Some(true));
        activity.attached();
        assert!(poll!(&mut task).is_pending());
        assert!(fake.held());
        stop.send(()).unwrap();
        task.await;
        assert!(!fake.held());
    }

    #[tokio::test(start_paused = true)]
    async fn long_leases_and_surviving_worker_jobs_do_not_restart_the_tail() {
        let activity = Activity::new(KeepAwakeMode::Active);
        let fake = Fake::default();
        fake.work.set(Some(true));
        let (_stop, stopped) = oneshot::channel();
        let mut task = pin!(fake.controller(&activity, stopped, false));
        let request = activity.request("shell.exec");
        let preparing = activity.lease();
        assert!(poll!(&mut task).is_pending());
        advance(TAIL * 2).await;
        drop(request);
        assert!(poll!(&mut task).is_pending());
        assert_eq!(fake.probes.get(), 0);
        drop(preparing);
        assert!(poll!(&mut task).is_pending());
        assert_eq!(fake.probes.get(), 1);
        assert!(fake.held());
        fake.work.set(Some(false));
        advance(RECHECK).await;
        assert!(poll!(&mut task).is_pending());
        assert!(!fake.held());
    }

    #[test]
    fn acquisition_warning_is_one_structured_log_line() {
        let error = io::Error::other("denied\nby policy");
        let line = acquisition_warning(&error).to_string();
        assert_eq!(line.lines().count(), 1);
        let event: serde_json::Value = serde_json::from_str(&line).unwrap();
        assert_eq!(event["level"], "warning");
        assert_eq!(event["event"], "a13n-envd.keep_awake.unavailable");
        assert_eq!(event["error"], error.to_string());
    }

    #[cfg(any(target_os = "linux", target_os = "macos", windows))]
    #[tokio::test(start_paused = true)]
    async fn wedged_relay_expires_only_the_lease_and_preserves_the_late_reply() {
        let activity = Activity::new(KeepAwakeMode::Active);
        let fake = Fake::default();
        let (_stop, stopped) = oneshot::channel();
        let mut controller = pin!(fake.controller(&activity, stopped, false));
        let (send, reply) = oneshot::channel();
        let deadline = Instant::now() + TAIL + RECHECK;
        let mut relay = pin!(activity.relay("shell.exec", deadline, reply));
        assert!(poll!(&mut relay).is_pending());
        assert!(poll!(&mut controller).is_pending());
        advance(TAIL).await;
        assert!(poll!(&mut controller).is_pending());
        assert_eq!(activity.snapshot().0, 1);
        assert_eq!(fake.probes.get(), 0);
        advance(RECHECK).await;
        assert!(poll!(&mut relay).is_pending());
        assert_eq!(activity.snapshot().0, 0);
        assert!(poll!(&mut controller).is_pending());
        assert_eq!(fake.probes.get(), 1);
        assert!(fake.held());
        advance(RECHECK).await;
        assert!(poll!(&mut controller).is_pending());
        assert!(!fake.held());
        send.send("receipt").unwrap();
        assert_eq!(relay.await.unwrap(), "receipt");
    }

    #[tokio::test(start_paused = true)]
    async fn acquisition_backoff_and_missing_worker_grace_are_bounded() {
        let activity = Activity::new(KeepAwakeMode::Active);
        let fake = Fake::default();
        let (_stop, stopped) = oneshot::channel();
        let mut task = pin!(fake.controller(&activity, stopped, true));
        for _ in 0..3 {
            activity.pulse();
            assert!(poll!(&mut task).is_pending());
        }
        assert_eq!(fake.attempts.get(), 1);
        advance(RETRY).await;
        assert!(poll!(&mut task).is_pending());
        assert!(fake.held());
        advance(TAIL).await;
        assert!(poll!(&mut task).is_pending());
        assert!(fake.held());
        advance(RECHECK).await;
        assert!(poll!(&mut task).is_pending());
        assert!(!fake.held());
    }

    #[test]
    fn off_needs_no_runtime_or_power_probe() {
        let config = crate::config::Config::for_test("off");
        let daemon = Arc::new(Daemon::new(&config).unwrap());
        assert!(daemon.activity.start(daemon.clone()).is_none());
        assert!(daemon.activity.request("shell.exec").is_none());
        daemon.activity.pulse();
    }
}
