//! Device-owned browser slot. Only the carrier that started a slot can open it.
mod local;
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

use futures_util::{SinkExt, StreamExt};
use tokio::{
    sync::{oneshot, watch},
    task::{AbortHandle, JoinHandle},
    time::{Instant, timeout, timeout_at},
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
    config: BrowserConfig,
    inner: Mutex<Inner>,
}

struct Inner {
    state: BrowserState,
    active: Option<Active>,
    stopping: Option<Stopping>,
    managed: Option<local::Managed>,
    shutdown: bool,
}

struct Active {
    carrier: u64,
    claim: Option<oneshot::Sender<HeaderValue>>,
    claim_until: Option<Instant>,
    stop: watch::Sender<bool>,
    task: JoinHandle<()>,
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
                },
                active: None,
                stopping: None,
                managed: None,
                shutdown: false,
            }),
            config,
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
        let target = owner.target.clone();
        let fallback = self.config.mode == Policy::Auto && requested.is_none();
        inner.active = Some(Active {
            carrier: owner.carrier,
            claim: Some(claim),
            claim_until: None,
            stop,
            task: tokio::spawn(async move {
                let outcome = supervisor
                    .run_slot(&slot, mode, fallback, &target, claimed, stopped)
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
    ) -> Result<BrowserState, EIPError> {
        let mut inner = self.lock();
        inner.admit(&owner, expected_slot)?;
        if inner.state.phase != Phase::Prepared {
            return Err(conflict("browser slot is not prepared"));
        }
        let token = tunnel::token(token).ok_or_else(|| {
            protocol_error(ErrorType::InvalidParams, "invalid browser tunnel token")
        })?;
        let claim = inner
            .active
            .as_mut()
            .filter(|active| {
                active
                    .claim_until
                    .is_some_and(|deadline| Instant::now() < deadline)
            })
            .and_then(|active| active.claim.take())
            .ok_or_else(|| conflict("browser slot has already been claimed"))?;
        claim
            .send(token)
            .map_err(|_| conflict("browser slot is no longer claimable"))?;
        inner.state.phase = Phase::Opening;
        Ok(inner.state.clone())
    }

    pub(crate) fn stop(
        self: &Arc<Self>,
        owner: Owner<'_>,
        expected_slot: &str,
        action: Action,
    ) -> Result<BrowserState, EIPError> {
        let mut inner = self.lock();
        inner.admit(&owner, expected_slot)?;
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
        let cancel_slot = active.as_ref().map(|active| active.task.abort_handle());
        let supervisor = self.clone();
        inner.stopping = Some(Stopping {
            carrier: owner.carrier,
            cancel_slot,
            task: tokio::spawn(async move {
                if let Some(mut active) = active {
                    active.stop.send_replace(true);
                    if timeout(STOP_SOCKET_GRACE, &mut active.task).await.is_err() {
                        active.task.abort();
                        let _ = active.task.await;
                    }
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
        if inner
            .active
            .as_ref()
            .is_some_and(|active| active.carrier == carrier)
        {
            let active = inner.active.take().expect("matching active carrier");
            active.task.abort();
            inner.state.phase = Phase::Disconnected;
            inner.state.reason = Some(Reason::CarrierLost);
            return Some(active.task);
        }
        None
    }

    pub(crate) async fn shutdown(&self) {
        let (active, stopping, managed) = {
            let mut inner = self.lock();
            inner.shutdown = true;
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

    fn transition(&self, slot: &str, update: impl FnOnce(&mut Inner)) -> bool {
        let mut inner = self.lock();
        if inner.state.slot != slot || inner.active.is_none() {
            return false;
        }
        update(&mut inner);
        true
    }

    fn finish(&self, slot: &str, (phase, reason): (Phase, Reason)) {
        self.transition(slot, |inner| {
            inner.state.phase = phase;
            inner.state.reason = Some(reason);
            inner.active.take();
        });
    }

    async fn run_slot(
        &self,
        slot: &str,
        mode: Mode,
        fallback: bool,
        target: &Target,
        mut claimed: oneshot::Receiver<HeaderValue>,
        mut stopped: watch::Receiver<bool>,
    ) -> (Phase, Reason) {
        let prepared = tokio::select! {
            result = self.prepare_local(slot, mode, fallback) => result,
            _ = wait_for_stop(&mut stopped) => return (Phase::Disconnected, Reason::LocalClosed),
        };
        let mut local = match prepared {
            Ok(socket) => socket,
            Err(reason) => return (Phase::Failed, reason),
        };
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
        let token = loop {
            tokio::select! {
                biased;
                _ = wait_for_stop(&mut stopped) => {
                    let _ = timeout(STOP_SOCKET_GRACE, local.close(None)).await;
                    return (Phase::Disconnected, Reason::LocalClosed);
                }
                token = &mut claimed => match token {
                    Ok(token) => break token,
                    Err(_) => return (Phase::Disconnected, Reason::LocalClosed),
                },
                _ = tokio::time::sleep_until(deadline) => {
                    let _ = timeout(STOP_SOCKET_GRACE, local.close(None)).await;
                    return (Phase::Disconnected, Reason::Unclaimed);
                }
                received = local.next() => match received {
                    Some(Ok(Message::Ping(_))) => {
                        if !matches!(timeout_at(deadline, local.flush()).await, Ok(Ok(()))) {
                            return (Phase::Disconnected, Reason::LocalClosed);
                        }
                    }
                    Some(Ok(Message::Text(_) | Message::Pong(_))) => {},
                    _ => return (Phase::Disconnected, Reason::LocalClosed),
                },
            }
        };
        let host = tokio::select! {
            result = tunnel::open(target, token) => match result {
                Ok(host) => host,
                Err(reason) => return (Phase::Failed, reason),
            },
            _ = wait_for_stop(&mut stopped) => return (Phase::Disconnected, Reason::LocalClosed),
        };
        if !self.transition(slot, |inner| inner.state.phase = Phase::Connected) {
            return (Phase::Disconnected, Reason::LocalClosed);
        }
        let reason = tunnel::relay(host, local, stopped).await;
        (Phase::Disconnected, reason)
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
            .is_some_and(|active| active.carrier != owner.carrier)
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
        let browser = Arc::new(Supervisor::new(config, "device-test".to_owned(), 1).unwrap());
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
                .open_cdp(owner(), &prepared.slot, "mock-token")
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
