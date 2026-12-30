//! Device-owned browser connection with a fresh slot fence for each remote epoch.
mod clock;
mod epoch;
mod local;
#[cfg(test)]
mod resume_tests;
pub(crate) use local::CdpUrl;
mod tunnel;

use std::{
    io,
    sync::{
        Arc, Mutex, MutexGuard,
        atomic::{AtomicBool, Ordering},
    },
    time::Duration,
};

use clock::{Clock, Hold, Sample};
use epoch::Epoch;
use futures_util::StreamExt;
use sha2::{Digest, Sha256};
use tokio::{
    sync::{oneshot, watch},
    task::{AbortHandle, JoinHandle},
    time::{Instant, timeout},
};
use tokio_tungstenite::tungstenite::{Message, http::HeaderValue};

use crate::{
    config::BrowserConfig,
    daemon::protocol_error,
    eip::{
        BrowserMode as Mode, BrowserPhase as Phase, BrowserPolicy as Policy,
        BrowserReason as Reason, BrowserState, BrowserStopAction as Action, EIPError, ErrorType,
    },
};

pub(crate) use local::channel_name;
pub(crate) use tunnel::Target;

const CLAIM_TIMEOUT: Duration = Duration::from_secs(30);
const STOP_SOCKET_GRACE: Duration = Duration::from_millis(250);

pub(crate) struct Supervisor {
    activity: crate::keep_awake::Activity,
    config: BrowserConfig,
    inner: Mutex<Inner>,
    clock: Box<Clock>,
}

struct Inner {
    state: BrowserState,
    active: Option<Active>,
    stopping: Option<Stopping>,
    managed: Option<local::Managed>,
    shutdown: bool,
}

struct Active {
    local_id: String,
    carrier: Option<u64>,
    claim: Option<oneshot::Sender<Claim>>,
    claim_until: Option<Instant>,
    binding: Option<Binding>,
    hold: Option<Hold>,
    lost: Option<watch::Sender<bool>>,
    stop: watch::Sender<bool>,
    task: JoinHandle<()>,
}

struct Claim {
    target: Arc<Target>,
    token: HeaderValue,
    lost: watch::Receiver<bool>,
    started: Option<Sample>,
}

// A Supervisor belongs to one immutable Device generation. Only digests and
// the configured endpoint survive between claims, never the original headers.
struct Binding {
    endpoint: String,
    credential: [u8; 32],
    key: [u8; 32],
}

impl Binding {
    fn matches(&self, target: &Target) -> bool {
        self.endpoint == target.endpoint
            && self.credential == <[u8; 32]>::from(Sha256::digest(target.authorization.as_bytes()))
    }
}

struct Stopping {
    carrier: u64,
    cancel_slot: Option<AbortHandle>,
    task: JoinHandle<()>,
}

// The EIP carrier supplies context from its successful upgrade, not from RPC parameters.
pub(crate) struct Owner<'a> {
    pub(crate) carrier: u64,
    pub(crate) closed: &'a AtomicBool,
    pub(crate) target: &'a Arc<Target>,
}

#[allow(
    clippy::result_large_err,
    reason = "generated EIP errors are the device-handler contract"
)]
impl Supervisor {
    pub(crate) fn new(
        config: BrowserConfig,
        activity: crate::keep_awake::Activity,
        device_id: String,
        generation: u64,
    ) -> io::Result<Self> {
        Ok(Self {
            inner: Mutex::new(Inner {
                state: BrowserState {
                    device_id,
                    generation,
                    slot: fresh_slot()?,
                    policy: config.mode,
                    mode: None,
                    phase: Phase::Idle,
                    reason: None,
                    channel: config.channel,
                    browser_name: None,
                    retained_slot: None,
                },
                active: None,
                stopping: None,
                managed: None,
                shutdown: false,
            }),
            config,
            activity,
            clock: Box::new(clock::now),
        })
    }

    fn lock(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().expect("browser state lock")
    }

    pub(crate) fn describe(&self) -> BrowserState {
        self.lock().state.clone()
    }

    pub(crate) fn prepare(
        self: &Arc<Self>,
        owner: Owner<'_>,
        expected_slot: &str,
        requested: Option<Mode>,
    ) -> Result<BrowserState, EIPError> {
        let mut inner = self.lock();
        inner.admit(&owner, expected_slot)?;
        let mode = match (self.config.mode, requested) {
            (Policy::Auto, None | Some(Mode::Attach))
            | (Policy::Attach, None | Some(Mode::Attach)) => Mode::Attach,
            (Policy::Auto, Some(Mode::Managed)) | (Policy::Managed, None | Some(Mode::Managed)) => {
                Mode::Managed
            }
            _ => {
                return Err(protocol_error(
                    ErrorType::Unsupported,
                    "requested browser mode is disabled by daemon policy",
                ));
            }
        };
        if inner.active.is_some() {
            return if inner.state.mode == Some(mode)
                || (self.config.mode == Policy::Auto && requested.is_none())
            {
                Ok(inner.state.clone())
            } else {
                Err(conflict("another browser mode already owns this slot"))
            };
        }
        let slot = fresh_slot().map_err(|_| {
            protocol_error(ErrorType::InternalError, "cannot allocate browser slot")
        })?;
        inner.state.slot.clone_from(&slot);
        inner.state.mode = Some(mode);
        inner.state.phase = Phase::Preparing;
        inner.state.reason = None;
        let result = inner.state.clone();
        let (claim, claimed) = oneshot::channel();
        let (stop, stopped) = watch::channel(false);
        let supervisor = self.clone();
        let fallback = self.config.mode == Policy::Auto && requested.is_none();
        inner.active = Some(Active {
            local_id: slot.clone(),
            carrier: Some(owner.carrier),
            binding: None,
            hold: None,
            lost: None,
            claim: Some(claim),
            claim_until: None,
            stop,
            task: tokio::spawn(async move {
                let outcome = supervisor
                    .run_slot(&slot, mode, fallback, claimed, stopped)
                    .await;
                supervisor.finish(&slot, outcome);
            }),
        });
        Ok(result)
    }

    pub(crate) fn open_cdp(
        &self,
        owner: Owner<'_>,
        expected_slot: &str,
        token: &str,
        continuity_key: Option<&str>,
    ) -> Result<BrowserState, EIPError> {
        let mut inner = self.lock();
        inner.admit(&owner, expected_slot)?;
        let token = tunnel::token(token).ok_or_else(|| {
            protocol_error(ErrorType::InvalidParams, "invalid browser tunnel token")
        })?;
        let key = continuity_key
            .map(|key| {
                tunnel::token(key).ok_or_else(|| {
                    protocol_error(ErrorType::InvalidParams, "invalid browser continuity key")
                })?;
                Ok::<[u8; 32], EIPError>(Sha256::digest(key.as_bytes()).into())
            })
            .transpose()?;
        let started = key
            .map(|_| (self.clock)())
            .transpose()
            .map_err(|_| conflict("browser clock unavailable"))?;
        let phase = inner.state.phase;
        let active = inner
            .active
            .as_mut()
            .ok_or_else(|| conflict("browser slot is not prepared"))?;
        match phase {
            Phase::Prepared if active.claim_until.is_some_and(|end| Instant::now() < end) => {
                active.binding = key.map(|key| Binding {
                    endpoint: owner.target.endpoint.clone(),
                    credential: Sha256::digest(owner.target.authorization.as_bytes()).into(),
                    key,
                });
            }
            Phase::Disconnected
                if active.binding.as_ref().is_some_and(|binding| {
                    binding.matches(owner.target) && Some(binding.key) == key
                }) && active
                    .hold
                    .zip(started)
                    .is_some_and(|(hold, now)| !hold.expired(now)) => {}
            _ => return Err(conflict("browser slot is not claimable")),
        }
        let (lost, receiver) = watch::channel(false);
        let claim = active
            .claim
            .take()
            .ok_or_else(|| conflict("browser slot has already been claimed"))?;
        claim
            .send(Claim {
                target: owner.target.clone(),
                token,
                lost: receiver,
                started,
            })
            .map_err(|_| conflict("browser slot is no longer claimable"))?;
        active.lost = Some(lost);
        active.carrier = Some(owner.carrier);
        inner.state.phase = Phase::Opening;
        if phase == Phase::Disconnected {
            inner.state.reason = None;
        }
        Ok(inner.state.clone())
    }

    pub(crate) fn check_target(&self, target: Option<&Target>) {
        let mut inner = self.lock();
        if let Some(binding) = inner.active.as_ref().and_then(|a| a.binding.as_ref())
            && target.is_none_or(|target| !binding.matches(target))
        {
            inner.abort(Reason::Unauthorized);
        }
    }

    pub(crate) fn stop(
        self: &Arc<Self>,
        owner: Owner<'_>,
        expected_slot: &str,
        action: Action,
    ) -> Result<BrowserState, EIPError> {
        let mut inner = self.lock();
        inner.admit(&owner, expected_slot)?;
        inner.state.retained_slot = None;
        let active = inner.active.take();
        let managed = if action == Action::Stop {
            inner.managed.take()
        } else {
            None
        };
        inner.state.reason = None;
        let phase = if action == Action::Stop {
            Phase::Stopped
        } else {
            Phase::Disconnected
        };
        if active.is_none() && managed.is_none() {
            inner.state.phase = phase;
            return Ok(inner.state.clone());
        }
        inner.state.phase = Phase::Stopping;
        let cancel_slot = active.as_ref().map(|active| {
            active.stop.send_replace(true);
            if let Some(lost) = &active.lost {
                lost.send_replace(true);
            }
            active.task.abort_handle()
        });
        let supervisor = self.clone();
        inner.stopping = Some(Stopping {
            carrier: owner.carrier,
            cancel_slot,
            task: tokio::spawn(async move {
                if let Some(mut active) = active
                    && timeout(STOP_SOCKET_GRACE, &mut active.task).await.is_err()
                {
                    active.task.abort();
                    let _ = active.task.await;
                }
                let ok = match managed {
                    Some(managed) => managed.stop().await,
                    None => true,
                };
                let mut inner = supervisor.lock();
                inner.stopping.take();
                inner.state.phase = if ok { phase } else { Phase::Failed };
                inner.state.reason = (!ok).then_some(Reason::StopFailed);
            }),
        });
        Ok(inner.state.clone())
    }

    pub(crate) fn carrier_lost(&self, carrier: u64) -> Option<JoinHandle<()>> {
        let mut inner = self.lock();
        if let Some(stopping) = &inner.stopping
            && stopping.carrier == carrier
            && let Some(active) = &stopping.cancel_slot
        {
            active.abort();
        }
        let active = inner
            .active
            .as_ref()
            .filter(|a| a.carrier == Some(carrier))?;
        if active.binding.is_none() || inner.fence(Reason::CarrierLost).is_err() {
            return Some(inner.abort(Reason::CarrierLost));
        }
        None
    }

    pub(crate) async fn shutdown(&self) {
        let (active, stopping, managed) = {
            let mut inner = self.lock();
            inner.shutdown = true;
            inner.state.retained_slot = None;
            (
                inner.active.take(),
                inner.stopping.take(),
                inner.managed.take(),
            )
        };
        if let Some(active) = active {
            active.task.abort();
            let _ = active.task.await;
        }
        if let Some(stopping) = stopping {
            if let Some(active) = stopping.cancel_slot {
                active.abort();
            }
            let _ = stopping.task.await;
        }
        if let Some(managed) = managed {
            let _ = managed.stop().await;
        }
    }

    fn transition(&self, local_id: &str, update: impl FnOnce(&mut Inner)) -> bool {
        let mut inner = self.lock();
        if inner.active.as_ref().is_none_or(|a| a.local_id != local_id) {
            return false;
        }
        update(&mut inner);
        true
    }

    fn finish(&self, slot: &str, (phase, reason): (Phase, Reason)) {
        self.transition(slot, |inner| {
            inner.state.phase = phase;
            inner.state.reason = Some(reason);
            inner.state.retained_slot = None;
            inner.active.take();
        });
    }

    async fn run_slot(
        &self,
        slot: &str,
        mode: Mode,
        fallback: bool,
        claimed: oneshot::Receiver<Claim>,
        mut stopped: watch::Receiver<bool>,
    ) -> (Phase, Reason) {
        let preparing = self.activity.lease();
        let prepared = tokio::select! {
            result = self.prepare_local(slot, mode, fallback) => result,
            _ = wait_for_stop(&mut stopped) => return (Phase::Disconnected, Reason::LocalClosed),
        };
        let mut local = match prepared {
            Ok(socket) => socket,
            Err(reason) => return (Phase::Failed, reason),
        };
        drop(preparing);
        let deadline = Instant::now() + CLAIM_TIMEOUT;
        if !self.transition(slot, |inner| {
            inner.state.phase = Phase::Prepared;
            inner
                .active
                .as_mut()
                .expect("active browser slot")
                .claim_until = Some(deadline);
        }) {
            return (Phase::Disconnected, Reason::LocalClosed);
        }
        let result = tokio::select! {
            biased;
            _ = wait_for_stop(&mut stopped) => Err(Reason::LocalClosed),
            result = self.serve_local(slot, &mut local, claimed, deadline) => result,
        };
        let _ = timeout(STOP_SOCKET_GRACE, local.close(None)).await;
        result.unwrap_or_else(|reason| (Phase::Disconnected, reason))
    }

    async fn serve_local(
        &self,
        local_id: &str,
        local: &mut local::Socket,
        mut claimed: oneshot::Receiver<Claim>,
        deadline: Instant,
    ) -> Result<(Phase, Reason), Reason> {
        let (device_id, generation) = {
            let inner = self.lock();
            (inner.state.device_id.clone(), inner.state.generation)
        };
        let mut base = 0;
        let mut hold = None;
        loop {
            let Claim {
                token,
                target,
                mut lost,
                started,
            } = self.wait_claim(local, claimed, deadline, hold).await?;
            let opening = self.activity.lease();
            let diagnostic = crate::websocket::TransportDiagnostic::new(
                &device_id,
                generation,
                tunnel::SUBPROTOCOL,
            );
            diagnostic.record(
                "browser_tunnel_opening",
                serde_json::json!({"resume": hold.is_some()}),
            );
            let mut epoch = if started.is_some() {
                let attached = Epoch::attach(local, base, &self.clock).await?;
                if attached.is_none() {
                    if hold.is_some() {
                        return Err(Reason::ProtocolError);
                    }
                    // An older browser rejected the session command. Use the same
                    // approved socket once as an ordinary tunnel; never redial it.
                    self.transition(local_id, |inner| {
                        inner.active.as_mut().unwrap().binding = None
                    });
                }
                attached
            } else {
                None
            };
            let mut last_remote = started.unwrap_or_default();
            let host = tokio::select! {
                biased;
                _ = wait_for_stop(&mut lost) => Err(Reason::CarrierLost),
                result = tunnel::open(&target, token) => result,
            };
            drop(target);
            let reason = match host {
                Ok(host) => {
                    if epoch.is_some() {
                        let now = (self.clock)()?;
                        if now.suspended_since(last_remote)
                            || hold.is_some_and(|bounds: Hold| bounds.expired(now))
                        {
                            return Err(Reason::Timeout);
                        }
                        last_remote = now;
                    }
                    if !self.transition(local_id, |inner| {
                        if inner.state.phase == Phase::Opening {
                            inner.state.phase = Phase::Connected;
                            inner.state.retained_slot = epoch.as_ref().map(|_| local_id.to_owned());
                        }
                    }) {
                        return Err(Reason::LocalClosed);
                    }
                    diagnostic.record(
                        "browser_tunnel_connected",
                        serde_json::json!({"resume": hold.is_some()}),
                    );
                    hold = None;
                    drop(opening);
                    tunnel::Relay {
                        activity: &self.activity,
                        epoch: epoch.as_mut(),
                        clock: &self.clock,
                        last_remote: &mut last_remote,
                        lost,
                    }
                    .run(host, local, &diagnostic)
                    .await
                }
                // The Host has no committed continuity key until the first tunnel opens.
                Err(reason) => {
                    diagnostic.record("browser_tunnel_upgrade_failed", serde_json::json!({
                        "reason": reason, "timeout_kind": (reason == Reason::Timeout).then_some("upgrade"),
                    }));
                    if epoch.is_none() || hold.is_none() || !transient(reason) {
                        return Ok((Phase::Failed, reason));
                    }
                    drop(opening);
                    reason
                }
            };
            let Some(epoch) = epoch else {
                return Err(reason);
            };
            if !transient(reason) {
                return Err(reason);
            }
            {
                let mut inner = self.lock();
                if inner.active.as_ref().is_none_or(|a| a.local_id != local_id) {
                    return Err(Reason::LocalClosed);
                }
                inner.fence(reason)?;
            }
            let detached = epoch.detach(local, &self.clock).await;
            diagnostic.record(
                "browser_tunnel_detach",
                serde_json::json!({
                    "outcome": if detached.is_ok() { "detached" } else { "failed" },
                    "reason": detached.as_ref().err(),
                    "timeout_kind": matches!(detached, Err(Reason::Timeout)).then_some("detach"),
                }),
            );
            detached?;
            base = epoch.high;
            let now = (self.clock)()?;
            // Failed upgrades do not extend either deadline.
            let bounds = *hold.get_or_insert(Hold {
                detached: now.awake,
                last_remote: last_remote.elapsed,
            });
            if bounds.expired(now) {
                return Err(Reason::Timeout);
            }
            let (claim, receiver) = oneshot::channel();
            if !self.transition(local_id, |inner| {
                let active = inner.active.as_mut().unwrap();
                active.claim = Some(claim);
                active.hold = Some(bounds);
                inner.state.phase = Phase::Disconnected;
                inner.state.retained_slot = Some(local_id.to_owned());
            }) {
                return Err(Reason::LocalClosed);
            }
            claimed = receiver;
        }
    }

    async fn wait_claim(
        &self,
        local: &mut local::Socket,
        mut claimed: oneshot::Receiver<Claim>,
        deadline: Instant,
        hold: Option<Hold>,
    ) -> Result<Claim, Reason> {
        loop {
            // Re-sample the suspend-inclusive clock after wake even on platforms
            // whose timer queue pauses during sleep.
            let wake = if let Some(bounds) = hold {
                if bounds.expired((self.clock)()?) {
                    return Err(Reason::Timeout);
                }
                Instant::now() + Duration::from_secs(1)
            } else {
                deadline
            };
            tokio::select! {
                biased;
                result = &mut claimed => return result.map_err(|_| Reason::LocalClosed),
                _ = tokio::time::sleep_until(wake) => {
                    if hold.is_none() { return Err(Reason::Unclaimed); }
                }
                received = local.next() => match received {
                    Some(Ok(Message::Text(_) | Message::Ping(_) | Message::Pong(_))) => (),
                    _ => return Err(Reason::LocalClosed),
                },
            }
        }
    }

    async fn prepare_local(
        &self,
        slot: &str,
        mode: Mode,
        fallback: bool,
    ) -> Result<local::Socket, Reason> {
        if mode == Mode::Attach {
            let attached = if let Some(url) = &self.config.cdp_url {
                CdpUrl::parse(url)
                    .ok_or(Reason::EndpointInvalid)?
                    .attach_tcp()
                    .await
            } else {
                let directories = local::user_data_roots(self.config.channel);
                if directories.is_empty() {
                    return Err(Reason::EndpointUnreadable);
                }
                local::attach_tcp(&directories).await
            };
            match attached {
                Ok((endpoint, stream)) => {
                    if !self.transition(slot, |inner| inner.state.phase = Phase::AwaitingApproval) {
                        return Err(Reason::CarrierLost);
                    }
                    return endpoint
                        .upgrade(stream, local::APPROVAL_TIMEOUT, true)
                        .await;
                }
                Err(reason)
                    if fallback
                        && (reason == Reason::NoListener
                            || (reason == Reason::NoEndpoint && self.config.cdp_url.is_none())) =>
                {
                    if !self.transition(slot, |inner| {
                        inner.state.mode = Some(Mode::Managed);
                        inner.state.reason = Some(reason);
                    }) {
                        return Err(Reason::CarrierLost);
                    }
                }
                Err(reason) => return Err(reason),
            }
        }
        if !self.transition(slot, |inner| inner.state.phase = Phase::Launching) {
            return Err(Reason::CarrierLost);
        }
        timeout(local::LAUNCH_TIMEOUT, self.prepare_managed(slot))
            .await
            .unwrap_or(Err(Reason::LaunchTimeout))
    }

    async fn prepare_managed(&self, slot: &str) -> Result<local::Socket, Reason> {
        let current = {
            let mut inner = self.lock();
            if let Some(managed) = inner.managed.as_mut() {
                if managed.running() {
                    Some((
                        managed.path.clone(),
                        managed.stale.clone(),
                        managed.endpoint.clone(),
                    ))
                } else {
                    inner.managed.take();
                    None
                }
            } else {
                None
            }
        };
        let (path, stale, previous) = match current {
            Some(running) => running,
            None => {
                let profile = self
                    .config
                    .profile_dir
                    .clone()
                    .ok_or(Reason::ProfileUnavailable)?;
                let executable = self.config.executable.clone();
                let channel = self.config.channel;
                let launch = tokio::task::spawn_blocking(move || {
                    local::Launch::prepare(channel, executable.as_deref(), &profile)
                })
                .await
                .map_err(|_| Reason::LaunchFailed)??;
                let path = launch.path().to_path_buf();
                let stale = local::Endpoint::read(&path).await.ok();
                let managed = launch.spawn(stale.clone()).await?;
                let mut inner = self.lock();
                if inner.state.slot != slot || inner.active.is_none() {
                    return Err(Reason::CarrierLost);
                }
                inner.managed = Some(managed);
                (path, stale, None)
            }
        };
        loop {
            let running = self
                .lock()
                .managed
                .as_mut()
                .is_some_and(local::Managed::running);
            if !running {
                return Err(Reason::LaunchFailed);
            }
            let result = match &previous {
                Some(endpoint) => Ok(endpoint.clone()),
                None => local::Endpoint::read(&path).await,
            };
            match result {
                Ok(endpoint) if Some(&endpoint) != stale.as_ref() => {
                    match endpoint.tcp(false).await {
                        Ok(stream) => {
                            let socket = endpoint
                                .upgrade(stream, local::LAUNCH_TIMEOUT, false)
                                .await?;
                            let mut inner = self.lock();
                            if inner.state.slot != slot || inner.active.is_none() {
                                return Err(Reason::CarrierLost);
                            }
                            let managed = inner.managed.as_mut().ok_or(Reason::LaunchFailed)?;
                            if !managed.running() {
                                return Err(Reason::LaunchFailed);
                            }
                            managed.stale = None;
                            managed.endpoint = Some(endpoint);
                            return Ok(socket);
                        }
                        Err(Reason::NoListener) => {}
                        Err(reason) => return Err(reason),
                    }
                }
                Ok(_) | Err(Reason::NoEndpoint | Reason::EndpointInvalid) => {}
                Err(reason) => return Err(reason),
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
    }
}

#[allow(clippy::result_large_err, reason = "generated protocol error contract")]
impl Inner {
    // Tunnel loss and EIP loss can race. Publish the new fence once, before
    // another carrier can observe or mutate the disconnected epoch.
    fn fence(&mut self, reason: Reason) -> Result<(), Reason> {
        let active = self.active.as_mut().expect("active browser connection");
        if active.carrier.is_some() {
            self.state.slot = fresh_slot().map_err(|_| Reason::LocalClosed)?;
            self.state.phase = Phase::Stopping;
            self.state.reason = Some(reason);
            self.state.retained_slot = None;
            active.carrier = None;
            if let Some(lost) = active.lost.take() {
                lost.send_replace(true);
            }
        }
        Ok(())
    }

    fn abort(&mut self, reason: Reason) -> JoinHandle<()> {
        let active = self.active.take().expect("active browser connection");
        active.task.abort();
        self.state.phase = Phase::Disconnected;
        self.state.reason = Some(reason);
        self.state.retained_slot = None;
        active.task
    }

    fn admit(&self, owner: &Owner<'_>, expected_slot: &str) -> Result<(), EIPError> {
        if self.shutdown || owner.closed.load(Ordering::Acquire) {
            return Err(protocol_error(ErrorType::NotReady, "carrier is closed"));
        }
        if self.state.slot != expected_slot {
            return Err(conflict("browser slot does not match"));
        }
        if self.stopping.is_some() {
            return Err(conflict("browser slot is stopping"));
        }
        if self
            .active
            .as_ref()
            .is_some_and(|active| active.carrier.is_some_and(|id| id != owner.carrier))
        {
            return Err(conflict("browser slot belongs to a different carrier"));
        }
        Ok(())
    }
}

async fn wait_for_stop(stopped: &mut watch::Receiver<bool>) {
    let _ = stopped.wait_for(|stop| *stop).await;
}

fn conflict(message: &'static str) -> EIPError {
    protocol_error(ErrorType::Conflict, message)
}

fn transient(reason: Reason) -> bool {
    matches!(
        reason,
        Reason::TunnelClosed | Reason::TunnelFailed | Reason::CarrierLost | Reason::Timeout
    )
}

fn fresh_slot() -> io::Result<String> {
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes).map_err(io::Error::other)?;
    Ok(format!("bs-{:032x}", u128::from_be_bytes(bytes)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio_tungstenite::Connector;

    #[tokio::test]
    async fn claim_rotates_slot_and_carrier_loss_fences_late_requests() {
        let config = BrowserConfig {
            mode: Policy::Managed,
            ..BrowserConfig::default()
        };
        let browser = Arc::new(
            Supervisor::new(config, Default::default(), "device-test".to_owned(), 1).unwrap(),
        );
        let target = Arc::new(Target {
            endpoint: "ws://127.0.0.1:10/connect".to_owned(),
            connector: Connector::Plain,
            authorization: HeaderValue::from_static("Bearer mock"),
        });
        let closed = AtomicBool::new(false);
        let owner = || Owner {
            carrier: 7,
            closed: &closed,
            target: &target,
        };
        let previous = browser.describe();
        let prepared = browser.prepare(owner(), &previous.slot, None).unwrap();
        assert_ne!(previous.slot, prepared.slot);
        assert_eq!(prepared.phase, Phase::Preparing);
        let error = browser.prepare(owner(), &previous.slot, None).unwrap_err();
        assert_eq!(error.data.error_type, ErrorType::Conflict);
        let reused = browser
            .prepare(owner(), &prepared.slot, Some(Mode::Managed))
            .unwrap();
        assert_eq!(reused.slot, prepared.slot);
        assert_eq!(
            browser
                .open_cdp(owner(), &prepared.slot, "mock-token", None)
                .unwrap_err()
                .data
                .error_type,
            ErrorType::Conflict
        );
        closed.store(true, Ordering::Release);
        let joining = browser.carrier_lost(7).unwrap();
        assert!(joining.await.unwrap_err().is_cancelled());
        assert_eq!(browser.describe().reason, Some(Reason::CarrierLost));
        assert_eq!(
            browser
                .prepare(owner(), &prepared.slot, None)
                .unwrap_err()
                .data
                .error_type,
            ErrorType::NotReady
        );
    }
}
