use std::{
    cell::RefCell,
    collections::BTreeMap,
    error::Error,
    fmt, io,
    net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr},
    sync::{
        Arc, Mutex, MutexGuard, PoisonError, Weak,
        atomic::{AtomicBool, AtomicU64, Ordering},
    },
    time::{Duration, Instant},
};

use futures_util::{StreamExt, stream::FuturesUnordered};
use serde::{Serialize, de::DeserializeOwned};
use tokio::sync::{
    Notify, OwnedRwLockReadGuard, OwnedSemaphorePermit, RwLock, Semaphore, mpsc, watch,
};

use crate::{
    capacity::DeviceCapacity,
    config::Config,
    device_path,
    eip::{
        self, DeviceDescriptor, DispatchError, DispatchStage, EIPError, EIPErrorData,
        EIPServerInfo, EipDeviceHandler, EipSessionHandler, EnvironmentDescribeParams,
        EnvironmentDescribeResult, EnvironmentReadinessParams, EnvironmentReadinessResult,
        ErrorType, ExecutionFeatures, InitializeParams, InitializeResult, JsonRpcErrorResponse,
        JsonRpcId, JsonRpcRequest, JsonRpcSuccessResponse, ReceiptOutcome, ReceiptStage, RetryHint,
        SessionCloseParams, SessionCloseResult, SessionDescriptor,
    },
    filesystem::DeviceFilesystem,
    operation::{
        BeginOutcome, LedgerError, OperationDelivery, OperationInterruption, OperationLease,
        OperationLedger, OwnedOperationResult, PendingAdmissionWait, PendingOperationGuard,
        ShortIdAllocator, canonical_request_digest, scope_carrier_attempt, take_delivery_handoff,
    },
    process::{ExecutionManager, ProcessError, StartFailure},
    resource::{ResourceError, ResourceRegistry},
    retention::{RetentionError, RetentionQuota, RetentionStore},
    transfer::{TransferError, TransferRegistry},
};

tokio::task_local! {
    static RESPONSE_BUDGET: u64;
    pub(crate) static RELAY_DEADLINE: Instant;
    static REQUEST_DEADLINE: Instant;
    static TRANSFER_ROUTE_GENERATION: u64;
    static PROCESS_WAIT_PIN: RefCell<Option<crate::process::ProcessWaitPin>>;
    static DEFERRED_HISTORY: RefCell<Option<OwnedRwLockReadGuard<()>>>;
}

const MAX_STRING_REQUEST_ID_BYTES: usize = 128;
const SESSION_CLEANUP_BUDGET: Duration = Duration::from_secs(10);
mod accessibility;
mod computer;
mod configuration;
#[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
pub(crate) mod execution;
#[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
mod isolated;
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum SessionState {
    Initialized,
    Ready,
    NotReady,
    Closed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum CloseCause {
    Closed,
    Expired,
}

impl CloseCause {
    fn stop_reason(self) -> crate::supervisor::StopReason {
        match self {
            Self::Closed => crate::supervisor::StopReason::SessionClosed,
            Self::Expired => crate::supervisor::StopReason::SessionExpired,
        }
    }
}

struct SessionAdmission {
    state: Mutex<SessionAdmissionState>,
    idle: Notify,
}

struct SessionAdmissionState {
    owner: Option<u64>,
    owner_epoch: u64,
    last_activity: Instant,
    created_at: Instant,
    idle_timeout: Duration,
    max_lifetime: Option<Duration>,
    lifecycle: SessionState,
    close_cause: Option<CloseCause>,
    active_session_work: usize,
}

struct SessionWorkGuard<'a> {
    admission: &'a SessionAdmission,
}

pub(crate) struct CarrierResponse {
    payload: Vec<u8>,
    handoff: Option<ResponseHandoff>,
}

pub(crate) enum ResponseHandoff {
    Local {
        operation: Option<OperationDelivery>,
        _history: Option<OwnedRwLockReadGuard<()>>,
        _process: Option<crate::process::ProcessWaitPin>,
    },
    #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
    Remote(crate::execution::worker::client::Handoff),
}

impl ResponseHandoff {
    pub(crate) fn complete(self) {
        match self {
            Self::Local { operation, .. } => {
                if let Some(operation) = operation {
                    operation.complete();
                }
            }
            #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
            Self::Remote(handoff) => handoff.complete(),
        }
    }
}

impl CarrierResponse {
    fn plain(payload: Vec<u8>) -> Self {
        Self {
            payload,
            handoff: None,
        }
    }

    pub(crate) fn into_parts(self) -> (Vec<u8>, Option<ResponseHandoff>) {
        (self.payload, self.handoff)
    }
}

type SessionRegistry = Mutex<BTreeMap<String, Arc<Session>>>;

/// An unpublished Session or its cleanup owner holds this until it settles.
pub(crate) struct OpeningSession {
    permit: Option<OwnedSemaphorePermit>,
    finished: Arc<Notify>,
}

impl Drop for OpeningSession {
    fn drop(&mut self) {
        self.permit.take();
        self.finished.notify_waiters();
    }
}

/// The Device owns aggregate capacity and a registry, never a current Session.
pub(crate) struct Daemon {
    config: Config,
    descriptor: DeviceDescriptor,
    pub(crate) activity: crate::keep_awake::Activity,
    browser: Option<Arc<crate::browser::Supervisor>>,
    monitoring: Option<Arc<crate::monitoring::State>>,
    filesystem: Arc<DeviceFilesystem>,
    retention_quota: RetentionQuota,
    capacity: DeviceCapacity,
    request_capacity: Arc<Semaphore>,
    sessions: Arc<SessionRegistry>,
    opening_sessions: Arc<Semaphore>,
    opening_finished: Arc<Notify>,
    drain_started: Notify,
    ids: ShortIdAllocator,
    next_carrier: AtomicU64,
    connections: Arc<AtomicU64>,
    next_attempt: AtomicU64,
    draining: AtomicBool,
    last_diagnostics: Mutex<Option<Instant>>,
}

/// Accepted public carrier lifetime, independent of Session ownership and worker IPC.
pub(crate) struct ConnectionGuard(Arc<AtomicU64>);

impl Drop for ConnectionGuard {
    fn drop(&mut self) {
        self.0.fetch_sub(1, Ordering::Relaxed);
    }
}

#[derive(Default, Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct SessionResources {
    processes: u64,
    transfers: u64,
    retained_output_bytes: u64,
    metrics_incomplete: bool,
    work_active: bool,
    work_unknown: bool,
}

impl SessionResources {
    fn add(&mut self, other: Self) {
        self.metrics_incomplete |= other.metrics_incomplete;
        self.work_active |= other.work_active;
        self.work_unknown |= other.work_unknown;
        self.processes += other.processes;
        self.transfers += other.transfers;
        self.retained_output_bytes += other.retained_output_bytes;
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum CarrierAuthority {
    Public,
    #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
    Delegated,
}

pub(crate) struct Carrier {
    id: u64,
    authority: CarrierAuthority,
    stateless: bool,
    initialized: AtomicBool,
    closed: AtomicBool,
    outbound: mpsc::Sender<eip::DataFrame>,
    browser_target: Option<Arc<crate::browser::Target>>,
}

impl Carrier {
    pub(crate) fn initialized(&self) -> bool {
        self.initialized.load(Ordering::Acquire)
    }
    pub(crate) fn close(&self) {
        self.closed.store(true, Ordering::Release);
    }
}

struct SessionFactory {
    sessions: Weak<SessionRegistry>,
    generation: u64,
    capacity: DeviceCapacity,
    ids: ShortIdAllocator,
    retention_quota: RetentionQuota,
    filesystem: Arc<DeviceFilesystem>,
}

type ProcessHistoryEligibility<'a> = dyn Fn([(&str, &str); 3]) -> bool + Sync + 'a;

#[derive(Clone, Copy)]
enum HistoryResource {
    ProcessRecord,
    TransferRecord,
    Spool,
}

struct SelectedSession {
    session: Arc<Session>,
    authority: Option<tokio::sync::OwnedRwLockWriteGuard<()>>,
    transfer_route_generation: Option<u64>,
    deadline: Instant,
}

struct DeviceRequest<'a> {
    daemon: &'a Daemon,
    carrier: &'a Carrier,
}

fn session_methods(config: &Config) -> Vec<String> {
    eip::METHODS
        .iter()
        .filter(|method| !method.device_scoped && method.name != "egress.update")
        .filter(|method| {
            !crate::accessibility::is_method(method.name)
                || crate::accessibility::supports(method.name)
        })
        .filter(|method| {
            let execution = method.name.starts_with("process.")
                || method.name.starts_with("output.")
                || method.name == "shell.exec";
            (!execution || config.command.is_some())
                && (method.name != "process.signal" || cfg!(unix))
                && (!method.name.starts_with("computer.")
                    || (cfg!(feature = "desktop")
                        && config.computer_use
                        && cfg!(any(
                            target_os = "macos",
                            target_os = "linux",
                            target_os = "windows"
                        ))
                        && (method.name != "computer.type_text"
                            || cfg!(any(target_os = "macos", target_os = "windows")))))
        })
        .map(|method| method.name.to_owned())
        .collect()
}

impl Daemon {
    pub(crate) fn transport_identity(&self) -> (&str, u64) {
        (&self.descriptor.device_id, self.descriptor.generation)
    }

    pub(crate) fn start_monitoring(
        self: &Arc<Self>,
    ) -> Result<Option<crate::monitoring::Runtime>, crate::config::ConfigError> {
        self.monitoring
            .as_ref()
            .map(|state| {
                state.start(
                    &self.descriptor.device_id,
                    self.descriptor.generation,
                    Arc::downgrade(self),
                )
            })
            .transpose()
    }

    pub(crate) fn metrics_report(&self) -> Option<eip::DeviceMetricsResult> {
        self.monitoring
            .as_ref()
            .map(|state| state.report(&self.descriptor.device_id, self.descriptor.generation))
    }

    pub(crate) fn new(config: &Config) -> Result<Self, DaemonInitError> {
        Self::with_generation(config, fresh_generation()?)
    }

    fn with_generation(config: &Config, generation: u64) -> Result<Self, DaemonInitError> {
        if generation == 0 {
            return Err(DaemonInitError::new("generation must be nonzero"));
        }
        let filesystem = DeviceFilesystem::new(config)
            .map_err(|error| DaemonInitError::new(error.to_string()))?;
        let retention_quota = RetentionQuota::new(config)
            .map_err(|_| DaemonInitError::new("invalid retention limits"))?;
        let activity = crate::keep_awake::Activity::new(config.keep_awake);
        let browser = if config.browser.mode != eip::BrowserPolicy::Off
            && matches!(
                config.transport,
                crate::config::TransportConfig::ReverseWebSocket(_)
            ) {
            Some(Arc::new(
                crate::browser::Supervisor::new(
                    config.browser.clone(),
                    activity.clone(),
                    config.device_id.clone(),
                    generation,
                )
                .map_err(|_| DaemonInitError::new("cannot allocate browser slot"))?,
            ))
        } else {
            None
        };
        let mut available_methods = session_methods(config);
        available_methods.extend(
            eip::METHODS
                .iter()
                .filter(|method| method.device_scoped)
                .filter(|method| !method.name.starts_with("browser.") || browser.is_some())
                .filter(|method| method.name != "directory.list" || config.directory_discovery)
                .filter(|method| method.name != "device.metrics" || config.monitoring.is_some())
                .map(|method| method.name.to_owned()),
        );
        if config.egress.controlled() && cfg!(target_os = "linux") {
            available_methods.push("egress.update".to_owned());
        }
        available_methods.sort();
        Ok(Self {
            config: config.clone(),
            monitoring: config
                .monitoring
                .as_ref()
                .map(crate::monitoring::State::new),
            filesystem,
            retention_quota,
            activity,
            browser,
            capacity: DeviceCapacity::new(&config.limits),
            request_capacity: Arc::new(Semaphore::new(
                config.limits.max_device_concurrent_operations as usize,
            )),
            descriptor: DeviceDescriptor {
                system_info: Some(crate::monitoring::system_info(config)),
                boundary: crate::execution::boundary::descriptor(config)
                    .map_err(|_| DaemonInitError::new("invalid execution boundary"))?,
                device_id: config.device_id.clone(),
                generation,
                display_name: config.display_name.clone(),
                description: config.description.clone(),
                path_style: device_path::path_style(),
                default_working_directory: config.default_working_directory.clone(),
                directory_discovery: config.directory_discovery,
                available_methods,
                limits: config.limits.descriptor(),
                lifecycle: eip::SessionLifecyclePolicy {
                    idle_timeout_ms: config.session_idle_timeout.as_millis() as u64,
                    max_lifetime_ms: config
                        .session_max_lifetime
                        .map(|value| value.as_millis() as u64),
                },
            },
            sessions: Arc::new(Mutex::new(BTreeMap::new())),
            opening_sessions: Arc::new(Semaphore::new(config.limits.max_sessions)),
            opening_finished: Arc::new(Notify::new()),
            drain_started: Notify::new(),
            ids: ShortIdAllocator::for_generation(generation),
            next_carrier: AtomicU64::new(1),
            connections: Arc::new(AtomicU64::new(0)),
            next_attempt: AtomicU64::new(1),
            draining: AtomicBool::new(false),
            last_diagnostics: Mutex::new(None),
        })
    }

    pub(crate) fn connection_guard(&self) -> ConnectionGuard {
        self.connections.fetch_add(1, Ordering::Relaxed);
        ConnectionGuard(self.connections.clone())
    }

    /// Worker-local snapshot; the worker has no nested remote Sessions.
    pub(crate) fn local_resources(&self) -> Option<SessionResources> {
        let sessions: Vec<_> = self.sessions.try_lock().ok()?.values().cloned().collect();
        let mut total = SessionResources::default();
        for session in sessions {
            total.add(session.local_resources());
        }
        Some(total)
    }

    pub(crate) async fn resource_metrics(&self) -> Option<eip::DaemonMetrics> {
        let sessions: Vec<_> = self.sessions.try_lock().ok()?.values().cloned().collect();
        let mut active = 0;
        for session in &sessions {
            let state = session.session.state.try_lock().ok()?;
            active += u64::from(state.lifecycle != SessionState::Closed);
        }
        let mut metrics = eip::DaemonMetrics {
            sessions: active,
            connections: self.connections.load(Ordering::Relaxed),
            processes: None,
            transfers: None,
            retained_output_bytes: None,
        };
        let (total, complete) = Self::collect_resources(sessions).await;
        if complete && !total.metrics_incomplete {
            metrics.processes = Some(total.processes);
            metrics.transfers = Some(total.transfers);
            metrics.retained_output_bytes = Some(total.retained_output_bytes);
        }
        Some(metrics)
    }

    pub(crate) async fn work_active(&self) -> Option<bool> {
        let sessions = self.sessions.try_lock().ok()?.values().cloned().collect();
        let (total, complete) = Self::collect_resources(sessions).await;
        (total.work_active || (complete && !total.work_unknown)).then_some(total.work_active)
    }

    async fn collect_resources(sessions: Vec<Arc<Session>>) -> (SessionResources, bool) {
        let mut total = SessionResources::default();
        let mut complete = true;
        let mut pending = tokio::task::JoinSet::new();
        for session in sessions {
            if session.remote.is_some() {
                pending.spawn(async move {
                    session
                        .remote
                        .as_ref()
                        .expect("remote Session")
                        .client
                        .resources()
                        .await
                });
            } else {
                total.add(session.local_resources());
            }
        }
        // One deadline for the entire fleet. A missing reply cannot hide other live jobs.
        let observed = tokio::time::timeout(Duration::from_millis(500), async {
            while let Some(result) = pending.join_next().await {
                match result {
                    Ok(Ok(Some(resources))) => total.add(resources),
                    _ => complete = false,
                }
            }
        })
        .await;
        // Dropping JoinSet cancels outstanding observation calls and removes their tickets.
        (total, complete && observed.is_ok())
    }

    pub(crate) fn carrier(&self, outbound: mpsc::Sender<eip::DataFrame>) -> Arc<Carrier> {
        self.reverse_carrier(outbound, None)
    }

    pub(crate) fn reverse_carrier(
        &self,
        outbound: mpsc::Sender<eip::DataFrame>,
        browser_target: Option<Arc<crate::browser::Target>>,
    ) -> Arc<Carrier> {
        if let (Some(browser), Some(target)) = (&self.browser, &browser_target) {
            browser.check_target(Some(target));
        }
        Arc::new(Carrier {
            browser_target,
            id: self.next_carrier.fetch_add(1, Ordering::Relaxed),
            authority: CarrierAuthority::Public,
            stateless: false,
            initialized: AtomicBool::new(false),
            closed: AtomicBool::new(false),
            outbound,
        })
    }

    pub(crate) async fn close_reverse_carrier(&self, carrier: &Carrier) {
        carrier.close();
        if let Some(browser) = &self.browser
            && let Some(slot) = browser.carrier_lost(carrier.id)
        {
            let _ = slot.await;
        }
    }

    pub(crate) fn revoke_browser(&self) {
        if let Some(browser) = &self.browser {
            browser.check_target(None);
        }
    }

    pub(crate) async fn shutdown_browser(&self) {
        if let Some(browser) = &self.browser {
            browser.shutdown().await;
        }
    }

    pub(crate) fn http_carrier(&self, outbound: mpsc::Sender<eip::DataFrame>) -> Arc<Carrier> {
        Arc::new(Carrier {
            browser_target: None,
            id: self.next_carrier.fetch_add(1, Ordering::Relaxed),
            authority: CarrierAuthority::Public,
            stateless: true,
            initialized: AtomicBool::new(true),
            closed: AtomicBool::new(false),
            outbound,
        })
    }

    pub(crate) fn busy_response(&self, payload: &str) -> Vec<u8> {
        let request = eip::decode::<JsonRpcRequest>(payload).ok();
        let error = protocol_error(ErrorType::Busy, "request capacity is exhausted");
        let Some(request) = request else {
            return self.error_response(recover_request_id(payload), None, error);
        };
        let budget = self.response_budget(&request);
        let bytes =
            self.error_response(Some(request.id.clone()), request.eip_session, error.clone());
        if bytes.len() as u64 <= budget {
            bytes
        } else {
            self.error_response(None, None, error)
        }
    }

    /// Reserve before spawning a carrier task. Lifecycle traffic has bounded Session-local
    /// lanes that ordinary calls cannot consume, even when the Device is saturated.
    pub(crate) fn admit_payload(&self, payload: &str) -> Option<Vec<OwnedSemaphorePermit>> {
        let request = eip::decode::<JsonRpcRequest>(payload).ok();
        let session = request
            .as_ref()
            .and_then(|request| request.eip_session.as_deref())
            .and_then(|id| self.lookup(id).ok());
        let admission = request
            .as_ref()
            .and_then(|request| {
                eip::METHODS
                    .iter()
                    .find(|method| method.name == request.method)
            })
            .map(|method| method.admission)
            .unwrap_or(eip::AdmissionClass::Ordinary);
        use eip::AdmissionClass::{Control, Keepalive, Ordinary, Reconcile};
        if let Some(session) = &session {
            let dedicated = match admission {
                Keepalive => Some(&session.keepalive_capacity),
                Control => Some(&session.control_capacity),
                Ordinary | Reconcile => None,
            };
            if let Some(lane) = dedicated {
                return Some(vec![lane.clone().try_acquire_owned().ok()?]);
            }
        }
        let ordinary = (|| {
            let mut permits = vec![self.request_capacity.clone().try_acquire_owned().ok()?];
            if let Some(session) = &session {
                permits.push(session.request_capacity.clone().try_acquire_owned().ok()?);
            }
            Some(permits)
        })();
        if admission == Reconcile {
            ordinary.or_else(|| {
                Some(vec![
                    session?
                        .reconcile_capacity
                        .clone()
                        .try_acquire_owned()
                        .ok()?,
                ])
            })
        } else {
            ordinary
        }
    }

    fn sessions(&self) -> MutexGuard<'_, BTreeMap<String, Arc<Session>>> {
        self.sessions.lock().unwrap_or_else(PoisonError::into_inner)
    }

    #[allow(
        clippy::result_large_err,
        reason = "the generated protocol error is the daemon's public error contract"
    )]
    fn lookup(&self, id: &str) -> Result<Arc<Session>, EIPError> {
        self.sessions()
            .get(id)
            .cloned()
            .ok_or_else(|| protocol_error(ErrorType::SessionNotFound, "session was not found"))
    }

    pub(crate) fn track_pending_payload(&self, payload: &str) -> Option<PendingOperationGuard> {
        let value: serde_json::Value = serde_json::from_str(payload).ok()?;
        let session = self.lookup(value.get("eip_session")?.as_str()?).ok()?;
        let operation_id = value
            .get("params")?
            .get("context")?
            .get("operation_id")?
            .as_str()?;
        Some(session.operations.track_pending(operation_id.to_owned()))
    }

    #[allow(
        clippy::result_large_err,
        reason = "the generated protocol error is the daemon's public error contract"
    )]
    async fn select_session(
        &self,
        carrier: &Carrier,
        request: &JsonRpcRequest,
        admitted_at: Instant,
    ) -> Result<SelectedSession, EIPError> {
        let session = self.lookup(request.eip_session.as_deref().ok_or_else(|| {
            protocol_error(ErrorType::InvalidRequest, "session selector is required")
        })?)?;
        let timeout_ms = request
            .params
            .get("context")
            .and_then(|context| context.get("timeout_ms"))
            .and_then(serde_json::Value::as_u64);
        let mut deadline = session
            .operations
            .deadline_for(timeout_ms, admitted_at)
            .map_err(map_ledger_error)?;
        // A worker also receives the budget left at the broker. The public
        // context is unchanged so replay uses the original operation identity.
        if let Ok(inherited) = RELAY_DEADLINE.try_with(|deadline| *deadline) {
            deadline = deadline.min(inherited);
        }
        Session::check_deadline(deadline)?;
        if request.method == "session.attach" {
            eip::decode::<eip::SessionAttachParams>(
                &serde_json::to_string(&request.params).expect("JSON params are serializable"),
            )
            .map_err(|_| protocol_error(ErrorType::InvalidParams, "invalid attach parameters"))?;
        }
        // Ownership transitions serialize with admission, not native completion.
        let transition = matches!(request.method.as_str(), "session.attach" | "session.detach");
        let authority = if transition {
            // A data frame may hold a reader across backpressure. Do not queue
            // a writer that would also block keepalive and cancellation.
            Some(session.authority.clone().try_write_owned().map_err(|_| {
                protocol_error(
                    ErrorType::Busy,
                    "Session attachment or data transfer is in flight",
                )
            })?)
        } else {
            None
        };
        let _admission = if transition {
            None
        } else {
            let guard =
                tokio::time::timeout_at(deadline.into(), session.authority.clone().read_owned())
                    .await
                    .map_err(|_| map_ledger_error(LedgerError::DeadlineExpired))?;
            Session::check_deadline(deadline)?;
            Some(guard)
        };
        let epoch = request
            .eip_owner_epoch
            .filter(|epoch| *epoch > 0)
            .ok_or_else(|| {
                protocol_error(ErrorType::InvalidRequest, "Session owner epoch is required")
            })?;
        let expired = {
            let mut state = session.session.state();
            state.lifecycle != SessionState::Closed
                && state.expired()
                && state.begin_drain(CloseCause::Expired) == CloseCause::Expired
        };
        if expired {
            if session
                .close_with_cause(Duration::from_secs(5), CloseCause::Expired)
                .await
            {
                self.sessions().remove(&session.descriptor.session_id);
                return Err(protocol_error(
                    ErrorType::SessionExpired,
                    "session has expired",
                ));
            }
            return Err(protocol_error(
                ErrorType::NotReady,
                "session cleanup is pending",
            ));
        }
        {
            let mut state = session.session.state();
            if state.lifecycle == SessionState::Closed {
                return Err(protocol_error(
                    ErrorType::NotReady,
                    "session cleanup is pending",
                ));
            }
            let attaching = request.method == "session.attach";
            // The broker's public epoch also fences queued transfer opens inside
            // an isolated worker, where the private carrier itself never changes.
            let route_bound = carrier.authority == CarrierAuthority::Public
                || attaching
                || creates_transfer(&request.method);
            if route_bound
                && ((attaching && epoch <= state.owner_epoch)
                    || (!attaching && epoch != state.owner_epoch))
            {
                return Err(protocol_error(
                    ErrorType::Conflict,
                    "Session owner epoch is stale",
                ));
            }
            if route_bound && !attaching && state.owner != Some(carrier.id) {
                return Err(protocol_error(
                    ErrorType::NotReady,
                    "session is not attached to this carrier",
                ));
            }
            state.last_activity = Instant::now();
        }
        if request.method == "session.attach" {
            let _cleanup = session.cleanup.lock().await;
            session.detach_route().await?;
            session
                .transfers
                .attach(carrier.outbound.clone())
                .map_err(map_transfer_error)?;
            let mut state = session.session.state();
            if state.lifecycle == SessionState::Closed {
                return Err(protocol_error(
                    ErrorType::NotReady,
                    "session cleanup is pending",
                ));
            }
            if state.expired() {
                state.begin_drain(CloseCause::Expired);
                return Err(protocol_error(
                    ErrorType::NotReady,
                    "session cleanup is pending",
                ));
            }
            state.owner_epoch = epoch;
            state.owner = Some(carrier.id);
        }
        session.preflight(&request.method)?;
        // A broker Session has no local transfer route. Its worker checks the
        // forwarded owner epoch and snapshots the route it actually owns.
        #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
        let local = session.remote.is_none();
        #[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "windows")))]
        let local = true;
        let transfer_route_generation = (local && creates_transfer(&request.method))
            .then(|| {
                session
                    .transfers
                    .route_generation()
                    .map_err(map_transfer_error)
            })
            .transpose()?;
        Ok(SelectedSession {
            session,
            authority,
            transfer_route_generation,
            deadline,
        })
    }

    pub(crate) fn validate_data_session(
        &self,
        carrier: &Carrier,
        id: &str,
    ) -> Result<(), TransferError> {
        let session = self.lookup(id).map_err(|_| TransferError::Protocol)?;
        let state = session.session.state();
        if carrier.closed.load(Ordering::Acquire)
            || state.owner != Some(carrier.id)
            || state.lifecycle != SessionState::Ready
            || state.expired()
        {
            Err(TransferError::Protocol)
        } else {
            Ok(())
        }
    }

    pub(crate) fn subscribe_transfer_route(
        &self,
        carrier: &Carrier,
        id: &str,
    ) -> Result<watch::Receiver<()>, TransferError> {
        let session = self.lookup(id).map_err(|_| TransferError::Protocol)?;
        let changed = session.transfer_route_changed.subscribe();
        self.validate_data_session(carrier, id)?;
        Ok(changed)
    }

    pub(crate) fn fail_data_session(&self, carrier: &Carrier, id: &str) {
        if let Ok(session) = self.lookup(id) {
            let mut state = session.session.state();
            if state.owner == Some(carrier.id) {
                state.begin_drain(CloseCause::Closed);
                session.closed.send_replace(true);
                session.transfer_route_changed.send_replace(());
                session.operations.begin_drain();
                session.transfers.begin_session_close();
            }
        }
    }

    pub(crate) async fn handle_data_frame(
        &self,
        carrier: &Carrier,
        frame: eip::DataFrame,
    ) -> Result<(), TransferError> {
        self.route_data_frame(carrier, frame, false).await
    }

    pub(crate) async fn delete_transfer(
        &self,
        carrier: &Carrier,
        session_id: String,
        handle: String,
    ) -> Result<(), TransferError> {
        self.route_data_frame(
            carrier,
            eip::DataFrame::cancel_transfer(session_id, handle),
            true,
        )
        .await
    }

    async fn route_data_frame(
        &self,
        carrier: &Carrier,
        frame: eip::DataFrame,
        confirm_reset: bool,
    ) -> Result<(), TransferError> {
        let session = self
            .lookup(&frame.session_id)
            .map_err(|_| TransferError::Protocol)?;
        let _authority = session.authority.read().await;
        self.validate_data_session(carrier, &frame.session_id)?;
        let _work = session
            .session
            .admit_work()
            .ok_or(TransferError::Protocol)?;
        #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
        if let Some(remote) = &session.remote {
            if confirm_reset {
                return match remote.client.reset_transfer(frame.handle).await {
                    Ok(true) => Ok(()),
                    _ => Err(TransferError::Protocol),
                };
            }
            return remote
                .client
                .data(frame)
                .await
                .map_err(|_| TransferError::Protocol);
        }
        let attaching = frame.kind == eip::DataFrameKind::Attach;
        session.transfers.handle_frame(frame).await?;
        if attaching {
            self.activity.attached();
        }
        Ok(())
    }

    pub(crate) async fn detach(&self, carrier: &Carrier) {
        carrier.closed.store(true, Ordering::Release);
        let sessions: Vec<_> = self.sessions().values().cloned().collect();
        let mut detaching = tokio::task::JoinSet::new();
        for session in sessions {
            {
                let state = session.session.state();
                if state.owner != Some(carrier.id) {
                    continue;
                }
                // Carrier loss never extends the existing idle deadline.
            }
            let carrier_id = carrier.id;
            detaching.spawn(async move {
                // Carrier loss only retires its transfer route. It does not wait
                // for native operations; the closed carrier cannot admit more work.
                // Attachment holds this same lock through installing the new owner.
                let _cleanup = session.cleanup.lock().await;
                if session.session.state().owner != Some(carrier_id) {
                    return;
                }
                let clean = matches!(
                    tokio::time::timeout(Duration::from_secs(5), session.detach_route()).await,
                    Ok(Ok(()))
                );
                if !clean {
                    session.session.begin_drain(CloseCause::Closed);
                }
                // Publish detach only after the old route is removed. An attach
                // cannot install a new sender while old cleanup can still erase it.
                session.session.state().owner = None;
            });
        }
        while detaching.join_next().await.is_some() {}
    }

    pub(crate) async fn maintenance(&self) {
        let sessions: Vec<_> = self.sessions().values().cloned().collect();
        let mut closing = tokio::task::JoinSet::new();
        for session in sessions {
            let cause = session.expiry_or_pending_close();
            if let Some(cause) = cause {
                closing.spawn(async move {
                    let clean = session
                        .close_with_cause(SESSION_CLEANUP_BUDGET, cause)
                        .await;
                    (session.descriptor.session_id.clone(), clean)
                });
            } else {
                session.transfers.expire().await;
                session
                    .collect_expired_history_until(Instant::now() + SESSION_CLEANUP_BUDGET)
                    .await;
                let filesystem = session.filesystem.clone();
                let _ = tokio::task::spawn_blocking(move || filesystem.retry_cleanup()).await;
            }
        }
        while let Some(result) = closing.join_next().await {
            if let Ok((id, true)) = result {
                self.sessions().remove(&id);
            }
        }
        self.report_resources();
    }

    fn report_resources(&self) {
        {
            let mut last = self
                .last_diagnostics
                .lock()
                .unwrap_or_else(PoisonError::into_inner);
            if last.is_some_and(|at| at.elapsed() < Duration::from_secs(30)) {
                return;
            }
            *last = Some(Instant::now());
        }
        let sessions: Vec<_> = self.sessions().values().cloned().collect();
        let closing = sessions
            .iter()
            .filter(|session| session.session.state().lifecycle == SessionState::Closed)
            .count();
        let (spool_bytes, spool_objects) = self.retention_quota.usage();
        let (output_cleanup_failures, outputs_reclaimed) = self.retention_quota.diagnostics();
        let (staged_bytes, staged_objects) = self.filesystem.staging_usage();
        let (processes, process_records) = self.capacity.processes.available();
        let (transfers, transfer_records) = self.capacity.transfers.available();
        let limits = &self.config.limits;
        let record = serde_json::json!({
            "level": "info", "event": "a13n-envd.resource_totals",
            "sessions": sessions.len(), "closing_sessions": closing,
            "operation_records": limits.max_device_operation_records - self.capacity.operations.available_permits() as u64,
            "processes": limits.max_device_processes - processes as u64,
            "process_records": limits.max_device_process_records - process_records as u64,
            "transfers": limits.max_device_file_transfers - transfers as u64,
            "transfer_records": limits.max_device_file_transfer_records - transfer_records as u64,
            "spool_bytes": spool_bytes, "spool_objects": spool_objects,
            "staged_bytes": staged_bytes, "staged_objects": staged_objects,
            "outputs_reclaimed": outputs_reclaimed,
            "output_cleanup_failures": output_cleanup_failures,
            "staging_cleanup_failures": self.filesystem.cleanup_failures(),
        });
        eprintln!("{record}");
    }

    pub(crate) fn stop_admission(&self) {
        self.draining.store(true, Ordering::Release);
        self.drain_started.notify_waiters();
    }

    async fn admission_stopped(&self) {
        let started = self.drain_started.notified();
        if !self.draining.load(Ordering::Acquire) {
            started.await;
        }
    }

    pub(crate) async fn drain(&self, budget: Duration) -> bool {
        self.drain_until(tokio::time::Instant::now() + budget).await
    }

    pub(crate) async fn drain_until(&self, deadline: tokio::time::Instant) -> bool {
        self.stop_admission();
        let sessions: Vec<_> = self.sessions().values().cloned().collect();
        let mut closing = tokio::task::JoinSet::new();
        for session in sessions {
            closing.spawn(async move {
                let clean = session.close_until(deadline, CloseCause::Closed).await;
                (session.descriptor.session_id.clone(), clean)
            });
        }
        let mut complete = true;
        while let Some(result) = closing.join_next().await {
            match result {
                Ok((id, true)) => {
                    self.sessions().remove(&id);
                }
                _ => complete = false,
            }
        }
        // A dropped startup receiver is not proof the VM SDK has released the
        // guest, staging, or recovery journal. Observe the actual owner slot.
        loop {
            let settled = self.opening_finished.notified();
            if self.opening_sessions.available_permits() == self.config.limits.max_sessions {
                return complete;
            }
            if tokio::time::timeout_at(deadline, settled).await.is_err() {
                return false;
            }
        }
    }

    pub(crate) async fn handle_payload_for_carrier(
        &self,
        carrier: &Carrier,
        payload: &str,
    ) -> CarrierResponse {
        let attempt = self.next_attempt.fetch_add(1, Ordering::Relaxed);
        scope_carrier_attempt(
            attempt,
            Box::pin(self.handle_payload_core(carrier, payload)),
        )
        .await
    }

    async fn handle_payload_core(&self, carrier: &Carrier, payload: &str) -> CarrierResponse {
        let request = match eip::decode::<JsonRpcRequest>(payload) {
            Ok(request) => request,
            Err(error) => {
                let error_type = match error {
                    eip::DecodeError::Json(error) if error.is_syntax() || error.is_eof() => {
                        ErrorType::ParseError
                    }
                    _ => ErrorType::InvalidRequest,
                };
                return CarrierResponse::plain(self.error_response(
                    recover_request_id(payload),
                    None,
                    protocol_error(error_type, error_type_message(error_type)),
                ));
            }
        };
        let budget = self.response_budget(&request);
        if let JsonRpcId::String(id) = &request.id
            && id.len() as u64 > budget / 6 - 256
        {
            return CarrierResponse::plain(self.error_response(
                None,
                None,
                protocol_error(
                    ErrorType::InvalidRequest,
                    "request ID cannot fit the response budget",
                ),
            ));
        }
        let response = RESPONSE_BUDGET
            .scope(budget, self.dispatch_request(carrier, &request))
            .await;
        self.fit_response(&request, response).await
    }

    fn response_budget(&self, request: &JsonRpcRequest) -> u64 {
        let maximum = self.config.limits.max_response_bytes;
        maximum.min(request.eip_max_response_bytes.unwrap_or(maximum))
    }

    async fn dispatch_request(
        &self,
        carrier: &Carrier,
        request: &JsonRpcRequest,
    ) -> CarrierResponse {
        let admitted_at = Instant::now();
        let selector = request.eip_session.clone();
        let error_response = |error| {
            CarrierResponse::plain(self.error_response(
                Some(request.id.clone()),
                selector.clone(),
                error,
            ))
        };
        if !valid_request_id(&request.id) {
            return error_response(protocol_error(
                ErrorType::InvalidRequest,
                "invalid request ID",
            ));
        }
        if carrier.closed.load(Ordering::Acquire) || self.draining.load(Ordering::Acquire) {
            return error_response(protocol_error(ErrorType::NotReady, "carrier is closed"));
        }
        if request.method != "initialize" && !carrier.initialized() {
            return error_response(protocol_error(
                ErrorType::NotInitialized,
                "initialize must precede Device access",
            ));
        }
        let Some(method) = eip::METHODS
            .iter()
            .find(|method| method.name == request.method)
        else {
            return error_response(protocol_error(
                ErrorType::MethodNotFound,
                "method not found",
            ));
        };
        let mut _authority = None;
        let mut transfer_route_generation = None;
        let mut deadline = None;
        let session = if method.device_scoped {
            if selector.is_some() || request.eip_owner_epoch.is_some() {
                return error_response(protocol_error(
                    ErrorType::InvalidRequest,
                    "Device methods cannot select a session",
                ));
            }
            None
        } else {
            match self.select_session(carrier, request, admitted_at).await {
                Ok(selected) => {
                    _authority = selected.authority;
                    transfer_route_generation = selected.transfer_route_generation;
                    deadline = Some(selected.deadline);
                    Some(selected.session)
                }
                Err(mut error) => {
                    if matches!(request.method.as_str(), "session.attach" | "session.close")
                        && matches!(
                            error.data.error_type,
                            ErrorType::SessionNotFound | ErrorType::SessionExpired
                        )
                    {
                        // This is evidence from this daemon's own registry, not an
                        // identity echoed from the selector or a private worker reply.
                        error.data.device_id = Some(self.descriptor.device_id.clone());
                        error.data.generation = Some(self.descriptor.generation);
                    }
                    return error_response(error);
                }
            }
        };
        #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
        if let Some(session) = &session
            && session.remote.is_some()
            && !matches!(
                request.method.as_str(),
                "egress.update" | "session.close" | "session.detach"
            )
        {
            let deadline = deadline.expect("Session request deadline");
            let relay = session.relay(carrier, &self.activity, request, deadline);
            return match self
                .activity
                .relay(method.name, deadline.into(), relay)
                .await
            {
                Ok(response) => response,
                Err(error) => error_response(error),
            };
        }
        let _activity = self.activity.request(method.name);
        // The resource-creating handlers check typed parameters and reclaim before
        // taking the history read guard. Other methods can protect history immediately.
        let deferred = matches!(request.method.as_str(), "process.start" | "shell.exec")
            || creates_transfer(&request.method);
        let independent_wait = matches!(request.method.as_str(), "process.wait" | "port.wait");
        let mut history = None;
        let mut process_pin = None;
        let params = serde_json::to_string(&request.params).expect("JSON params are serializable");
        let result = match &session {
            Some(session) => {
                let deadline = deadline.expect("Session request deadline");
                if !deferred && !independent_wait {
                    match session.read_history_until(deadline).await {
                        Ok(guard) => history = Some(guard),
                        Err(error) => return error_response(error),
                    }
                }
                let dispatch = eip::dispatch_session(session.as_ref(), &request.method, &params);
                let dispatch = async {
                    match transfer_route_generation {
                        Some(generation) => {
                            TRANSFER_ROUTE_GENERATION.scope(generation, dispatch).await
                        }
                        None => dispatch.await,
                    }
                };
                let dispatch = REQUEST_DEADLINE.scope(deadline, dispatch);
                if deferred {
                    let (result, guard) = DEFERRED_HISTORY
                        .scope(RefCell::new(None), async {
                            let result = dispatch.await;
                            let guard =
                                DEFERRED_HISTORY.with(|history| history.borrow_mut().take());
                            (result, guard)
                        })
                        .await;
                    history = guard;
                    result
                } else if request.method == "process.wait" {
                    let (result, pin) = PROCESS_WAIT_PIN
                        .scope(RefCell::new(None), async {
                            let result = dispatch.await;
                            (result, PROCESS_WAIT_PIN.with(|pin| pin.borrow_mut().take()))
                        })
                        .await;
                    process_pin = pin;
                    result
                } else {
                    dispatch.await
                }
            }
            None => {
                eip::dispatch_device(
                    &DeviceRequest {
                        daemon: self,
                        carrier,
                    },
                    &request.method,
                    &params,
                )
                .await
            }
        };
        if let Some(session) = &session
            && let Err(DispatchError::Method {
                error,
                method,
                params,
            }) = &result
        {
            session
                .operations
                .finish_dispatched_failure(method, params, error.clone());
        }
        let handoff = take_delivery_handoff();
        let payload = match result {
            Ok(success) => {
                if request.method == "session.close"
                    && let Some(id) = &selector
                {
                    self.sessions().remove(id);
                }
                let serde_json::Value::Object(fields) = success.result else {
                    return error_response(protocol_error(
                        ErrorType::InternalError,
                        "non-object method result",
                    ));
                };
                let response = JsonRpcSuccessResponse {
                    jsonrpc: "2.0".to_owned(),
                    id: request.id.clone(),
                    eip_session: selector.clone(),
                    result: fields.into_iter().collect(),
                    extensions: BTreeMap::new(),
                };
                eip::encode(&response).expect("method response is serializable")
            }
            Err(error) => self.error_response(
                Some(request.id.clone()),
                selector,
                map_dispatch_error(error, &request.method),
            ),
        };
        CarrierResponse {
            payload,
            handoff: (history.is_some() || process_pin.is_some() || handoff.is_some()).then_some(
                ResponseHandoff::Local {
                    operation: handoff,
                    _history: history,
                    _process: process_pin,
                },
            ),
        }
    }

    async fn fit_response(
        &self,
        request: &JsonRpcRequest,
        mut response: CarrierResponse,
    ) -> CarrierResponse {
        let budget = self.response_budget(request);
        if response.payload.len() as u64 <= budget {
            return response;
        }
        let mut value: serde_json::Value = serde_json::from_slice(&response.payload)
            .expect("daemon and worker emit JSON responses");
        let mut original = value
            .get("error")
            .cloned()
            .and_then(|error| serde_json::from_value::<EIPError>(error).ok());
        let result = value.get_mut("result");
        if let Some(result) = result {
            if request.method == "shell.exec"
                && let Some(output) = result.get_mut("output")
            {
                for stream in ["stdout", "stderr"] {
                    if let Some(info) = output
                        .get_mut(stream)
                        .and_then(serde_json::Value::as_object_mut)
                    {
                        info.remove("preview");
                    }
                }
                let candidate = serde_json::to_vec(&value).expect("JSON response is serializable");
                if candidate.len() as u64 <= budget {
                    response.payload = candidate;
                    return response;
                }
            }
            if request.method == "session.open"
                && let Some(id) = value
                    .pointer("/result/descriptor/session_id")
                    .and_then(serde_json::Value::as_str)
                && let Ok(session) = self.lookup(id)
                && session.close(Duration::from_secs(10)).await
            {
                self.sessions().remove(id);
            } else if creates_transfer(&request.method)
                && let Some(handle) = value
                    .pointer(if request.method == "file.open_writer" {
                        "/result/writer"
                    } else {
                        "/result/reader"
                    })
                    .and_then(serde_json::Value::as_str)
                && let Some(id) = request.eip_session.as_deref()
                && let Ok(session) = self.lookup(id)
            {
                // Isolated workers run the same response budget check before
                // relaying to the broker, where the transfer is not registered.
                session.transfers.discard_unpublished(handle);
            }
        }
        let mut error = if let Some(error) = original.take() {
            error
        } else if response_read_only(&request.method) {
            let mut error = protocol_error(
                ErrorType::ResponseTooLarge,
                "response exceeds requested byte budget",
            );
            error.data.dispatch_stage = DispatchStage::Completed;
            error
        } else {
            let mut error = protocol_error(
                ErrorType::UnknownOutcome,
                "mutation response exceeds requested byte budget",
            );
            error.data.dispatch_stage = DispatchStage::Unknown;
            error.data.retry_hint = RetryHint::ReconcileFirst;
            error.data.operation_id = request
                .params
                .get("context")
                .and_then(|context| context.get("operation_id"))
                .and_then(serde_json::Value::as_str)
                .map(str::to_owned);
            if let Some(result) = value.get("result") {
                error.data.receipt = result
                    .get("receipt")
                    .cloned()
                    .and_then(|item| serde_json::from_value(item).ok());
                error.data.process = result
                    .get("process")
                    .cloned()
                    .and_then(|item| serde_json::from_value(item).ok());
                error.data.output = result
                    .get("output")
                    .cloned()
                    .and_then(|item| serde_json::from_value(item).ok());
                error.data.process_status = result
                    .get("status")
                    .cloned()
                    .and_then(|item| serde_json::from_value(item).ok());
                error.data.accepted_stdin_bytes = result
                    .get("accepted_bytes")
                    .and_then(serde_json::Value::as_u64);
            }
            error
        };
        error.message = "method response exceeds requested byte budget".to_owned();
        error.data.safe_detail = None;
        if let Some(process) = &mut error.data.process {
            process.output.stdout.preview = None;
            process.output.stderr.preview = None;
            if error.data.output.as_ref().is_some_and(|output| {
                output.stdout.reference == process.output.stdout.reference
                    && output.stderr.reference == process.output.stderr.reference
            }) {
                error.data.output = None;
            }
        }
        if let Some(output) = &mut error.data.output {
            output.stdout.preview = None;
            output.stderr.preview = None;
        }
        let encode = |error: &EIPError| {
            self.error_response(
                Some(request.id.clone()),
                request.eip_session.clone(),
                error.clone(),
            )
        };
        let mut bytes = encode(&error);
        if bytes.len() as u64 > budget {
            if let Some(process) = error.data.process.take() {
                error.data.process_status.get_or_insert(process.status);
                error.data.output.get_or_insert(process.output);
            }
            bytes = encode(&error);
        }
        if bytes.len() as u64 > budget {
            error.data.output = None;
            bytes = encode(&error);
        }
        if bytes.len() as u64 > budget {
            error.data.receipt = None;
            error.data.field = None;
            error.data.handle_kind = None;
            bytes = encode(&error);
        }
        // Valid Session selectors and request IDs are bounded independently of the budget.
        // A rejected request may include an arbitrary unrecognized selector; don't echo it unbounded.
        if bytes.len() as u64 > budget {
            bytes = self.error_response(Some(request.id.clone()), None, error);
        }
        response.payload = bytes;
        response
    }

    fn error_response(
        &self,
        id: Option<JsonRpcId>,
        eip_session: Option<String>,
        error: EIPError,
    ) -> Vec<u8> {
        let response = JsonRpcErrorResponse {
            jsonrpc: "2.0".to_owned(),
            id,
            eip_session,
            error,
            extensions: BTreeMap::new(),
        };
        eip::encode(&response).expect("bounded protocol errors serialize")
    }
}

impl DeviceRequest<'_> {
    #[allow(clippy::result_large_err, reason = "generated protocol error contract")]
    fn browser(
        &self,
        id: &str,
        generation: u64,
    ) -> Result<(&Arc<crate::browser::Supervisor>, crate::browser::Owner<'_>), EIPError> {
        let Some((browser, target)) = self
            .daemon
            .browser
            .as_ref()
            .zip(self.carrier.browser_target.as_ref())
        else {
            return Err(protocol_error(
                ErrorType::Unsupported,
                "browser control is disabled on this carrier",
            ));
        };
        self.daemon.check_device(id, generation)?;
        Ok((
            browser,
            crate::browser::Owner {
                carrier: self.carrier.id,
                closed: &self.carrier.closed,
                target,
            },
        ))
    }
}

impl EipDeviceHandler for DeviceRequest<'_> {
    async fn initialize(&self, params: InitializeParams) -> Result<InitializeResult, EIPError> {
        if let Some(expected) = &params.expected_device_id
            && expected != &self.daemon.descriptor.device_id
        {
            const DETAIL: &str = "device_id_mismatch";
            const MESSAGE: &str =
                "Check the environment and use its registered Device ID with --device-id.";
            if matches!(
                self.daemon.config.transport,
                crate::config::TransportConfig::ReverseWebSocket(_)
            ) {
                eprintln!(
                    "{DETAIL}: {MESSAGE} Configured: {:?}. Expected: {expected:?}.",
                    self.daemon.descriptor.device_id
                );
            }
            let mut error = protocol_error(ErrorType::ProtocolIncompatible, MESSAGE);
            error.data.safe_detail = Some(DETAIL.to_owned());
            return Err(error);
        }
        if !self.carrier.stateless && self.carrier.initialized.swap(true, Ordering::AcqRel) {
            return Err(protocol_error(
                ErrorType::AlreadyInitialized,
                "carrier is already initialized",
            ));
        }
        Ok(InitializeResult {
            server: EIPServerInfo {
                name: "a13n-envd".to_owned(),
                version: env!("CARGO_PKG_VERSION").to_owned(),
            },
            descriptor: self.daemon.descriptor.clone(),
        })
    }

    async fn device_describe(
        &self,
        _params: eip::DeviceDescribeParams,
    ) -> Result<eip::DeviceDescribeResult, EIPError> {
        Ok(eip::DeviceDescribeResult {
            descriptor: self.daemon.descriptor.clone(),
        })
    }

    async fn device_metrics(
        &self,
        params: eip::DeviceMetricsParams,
    ) -> Result<eip::DeviceMetricsResult, EIPError> {
        self.daemon
            .check_device(&params.expected_device_id, params.expected_generation)?;
        self.daemon
            .metrics_report()
            .ok_or_else(|| protocol_error(ErrorType::Unsupported, "monitoring is disabled"))
    }

    async fn browser_describe(
        &self,
        params: eip::BrowserDescribeParams,
    ) -> Result<eip::BrowserState, EIPError> {
        let (browser, _) = self.browser(&params.expected_device_id, params.expected_generation)?;
        Ok(browser.describe())
    }

    async fn browser_prepare(
        &self,
        params: eip::BrowserPrepareParams,
    ) -> Result<eip::BrowserState, EIPError> {
        let (browser, owner) =
            self.browser(&params.expected_device_id, params.expected_generation)?;
        browser.prepare(owner, &params.expected_slot, params.mode)
    }

    async fn browser_open_cdp(
        &self,
        params: eip::BrowserOpenCdpParams,
    ) -> Result<eip::BrowserState, EIPError> {
        let (browser, owner) =
            self.browser(&params.expected_device_id, params.expected_generation)?;
        browser.open_cdp(owner, &params.expected_slot, &params.tunnel_token, None)
    }

    async fn browser_open_resumable_cdp(
        &self,
        params: eip::BrowserOpenResumableCdpParams,
    ) -> Result<eip::BrowserState, EIPError> {
        let (browser, owner) =
            self.browser(&params.expected_device_id, params.expected_generation)?;
        browser.open_cdp(
            owner,
            &params.expected_slot,
            &params.tunnel_token,
            Some(&params.continuity_key),
        )
    }

    async fn browser_stop(
        &self,
        params: eip::BrowserStopParams,
    ) -> Result<eip::BrowserState, EIPError> {
        let (browser, owner) =
            self.browser(&params.expected_device_id, params.expected_generation)?;
        browser.stop(owner, &params.expected_slot, params.action)
    }

    async fn directory_list(
        &self,
        params: eip::DirectoryListParams,
    ) -> Result<eip::DirectoryListResult, EIPError> {
        self.daemon
            .check_device(&params.expected_device_id, params.expected_generation)?;
        if !self.daemon.config.directory_discovery {
            return Err(protocol_error(
                ErrorType::Unsupported,
                "directory discovery is disabled",
            ));
        }
        #[cfg(any(target_os = "macos", target_os = "windows"))]
        if self.daemon.config.sandbox.restricted() {
            return crate::execution::discovery::list(&self.daemon.config, params)
                .await
                .map_err(|_| protocol_error(ErrorType::Unsupported, "directory worker failed"))?;
        }
        #[cfg(target_os = "linux")]
        if self.daemon.config.managed
            || self.daemon.config.sandbox.confined()
            || self
                .daemon
                .config
                .execution
                .is_some_and(crate::execution::needs_worker)
        {
            return crate::execution::discovery::list(&self.daemon.config, params)
                .await
                .map_err(|_| {
                    protocol_error(ErrorType::InternalError, "directory discovery failed")
                })?;
        }
        let bytes = self.daemon.config.limits.max_response_bytes;
        tokio::task::spawn_blocking(move || {
            device_path::list_directory(&params.path, params.offset, params.limit, bytes)
        })
        .await
        .map_err(|_| protocol_error(ErrorType::InternalError, "directory discovery failed"))?
        .map_err(|error| map_resource_error(crate::resource::map_path_error(error)))
    }

    async fn session_open(
        &self,
        params: eip::SessionOpenParams,
    ) -> Result<eip::SessionOpenResult, EIPError> {
        tokio::select! {
            biased;
            () = self.daemon.admission_stopped() => Err(protocol_error(ErrorType::NotReady, "device is draining")),
            result = self.open_session(params) => result,
        }
    }
}

impl DeviceRequest<'_> {
    #[allow(clippy::result_large_err)]
    async fn open_session(
        &self,
        params: eip::SessionOpenParams,
    ) -> Result<eip::SessionOpenResult, EIPError> {
        self.daemon
            .check_device(&params.expected_device_id, params.expected_generation)?;
        let launch = self.daemon.config.clone();
        let request = params.configuration;
        let policy = request.egress.clone();
        let vm = match &request.isolation {
            Some(eip::SessionIsolation::Vm(vm)) => Some(vm.clone()),
            _ => None,
        };
        let config = tokio::task::spawn_blocking(move || launch.for_session(&request))
            .await
            .map_err(|_| protocol_error(ErrorType::InternalError, "Session configuration failed"))?
            .map_err(|error| {
                protocol_error(
                    if error.kind() == std::io::ErrorKind::Unsupported {
                        ErrorType::Unsupported
                    } else {
                        ErrorType::InvalidParams
                    },
                    error.to_string(),
                )
            })?;
        let lifecycle = eip::SessionLifecyclePolicy {
            idle_timeout_ms: config.session_idle_timeout.as_millis() as u64,
            max_lifetime_ms: config
                .session_max_lifetime
                .map(|duration| duration.as_millis() as u64),
        };
        let path = config.default_working_directory.clone();
        #[cfg(target_os = "linux")]
        let worker = vm.is_some()
            || config.managed
            || config.sandbox.confined()
            || config.execution.is_some_and(|identity| {
                crate::execution::needs_worker(identity) || !config.allow_sudo
            });
        #[cfg(any(target_os = "macos", target_os = "windows"))]
        let worker = config.sandbox.restricted();
        #[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "windows")))]
        let worker = false;
        let cwd = tokio::task::spawn_blocking(move || {
            if worker {
                device_path::to_native(&path)?;
                Ok(path)
            } else {
                device_path::from_native(&device_path::resolve_directory(&path)?)
            }
        })
        .await
        .map_err(|_| protocol_error(ErrorType::InternalError, "cwd resolution failed"))?
        .map_err(|_| {
            protocol_error(
                ErrorType::NotFoundOrDenied,
                "working directory is unavailable",
            )
        })?;
        let slot = self.daemon.reserve_session_slot(self.carrier).await?;
        #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
        if worker {
            return self
                .daemon
                .open_worker(
                    self.carrier,
                    &config,
                    cwd,
                    policy,
                    lifecycle,
                    &params.required_methods,
                    vm,
                    slot,
                )
                .await;
        }
        if params
            .required_methods
            .iter()
            .any(|method| !session_methods(&config).contains(method))
        {
            return Err(protocol_error(
                ErrorType::Unsupported,
                "required session method is unavailable",
            ));
        }
        let (session, slot) = self
            .daemon
            .build_session(config, self.carrier.id, cwd, lifecycle, slot)
            .await?;
        let id = session.descriptor.session_id.clone();
        let session = Arc::new(session);
        session
            .transfers
            .attach(self.carrier.outbound.clone())
            .map_err(map_transfer_error)?;
        let descriptor = session.descriptor.clone();
        let mut sessions = self.daemon.sessions();
        self.daemon.check_open_carrier(self.carrier)?;
        drop(slot);
        sessions.insert(id, session);
        Ok(eip::SessionOpenResult { descriptor })
    }
}

impl Daemon {
    #[allow(clippy::result_large_err, reason = "generated EIP error contract")]
    fn check_open_carrier(&self, carrier: &Carrier) -> Result<(), EIPError> {
        if carrier.closed.load(Ordering::Acquire) || self.draining.load(Ordering::Acquire) {
            Err(protocol_error(
                ErrorType::NotReady,
                "carrier closed during session opening",
            ))
        } else {
            Ok(())
        }
    }

    fn session_slots_full(&self, live: usize) -> bool {
        let max = self.config.limits.max_sessions;
        live >= self.opening_sessions.available_permits().min(max)
    }

    #[allow(clippy::result_large_err, reason = "generated EIP error contract")]
    async fn reserve_session_slot(&self, carrier: &Carrier) -> Result<OpeningSession, EIPError> {
        if self.session_slots_full(self.sessions().len()) {
            self.maintenance().await;
        }
        let sessions = self.sessions();
        self.check_open_carrier(carrier)?;
        if self.session_slots_full(sessions.len()) {
            return Err(protocol_error(
                ErrorType::Busy,
                "session capacity is exhausted",
            ));
        }
        let permit = self
            .opening_sessions
            .clone()
            .try_acquire_owned()
            .map_err(|_| protocol_error(ErrorType::Busy, "session capacity is exhausted"))?;
        Ok(OpeningSession {
            permit: Some(permit),
            finished: self.opening_finished.clone(),
        })
    }

    fn session_factory(&self) -> SessionFactory {
        SessionFactory {
            sessions: Arc::downgrade(&self.sessions),
            generation: self.descriptor.generation,
            capacity: self.capacity.clone(),
            ids: self.ids.clone(),
            retention_quota: self.retention_quota.clone(),
            filesystem: self.filesystem.clone(),
        }
    }

    #[allow(clippy::result_large_err, reason = "generated EIP error contract")]
    async fn build_session(
        &self,
        config: Config,
        owner: u64,
        cwd: String,
        lifecycle: eip::SessionLifecyclePolicy,
        slot: OpeningSession,
    ) -> Result<(Session, OpeningSession), EIPError> {
        let id = self.ids.next("session").map_err(map_ledger_error)?;
        let factory = self.session_factory();
        spawn_session_construction(slot, move || {
            Session::new(&factory, &config, owner, id, cwd, lifecycle)
        })
        .await
        .ok()
        .and_then(Result::ok)
        .ok_or_else(|| protocol_error(ErrorType::InternalError, "session initialization failed"))
    }

    #[allow(
        clippy::result_large_err,
        reason = "the generated protocol error is the daemon's public error contract"
    )]
    fn check_device(&self, id: &str, generation: u64) -> Result<(), EIPError> {
        if id != self.descriptor.device_id || generation != self.descriptor.generation {
            Err(protocol_error(
                ErrorType::ProtocolIncompatible,
                "Device identity or generation does not match",
            ))
        } else {
            Ok(())
        }
    }
}

pub(crate) struct Session {
    authority: Arc<RwLock<()>>,
    computer: Arc<crate::computer::Computer>,
    #[cfg(all(
        test,
        feature = "desktop",
        any(target_os = "linux", target_os = "macos", target_os = "windows")
    ))]
    test_screen_capture: AtomicBool,
    accessibility: Arc<crate::accessibility::Supervisor>,
    #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
    remote: Option<crate::execution::runtime::Runtime>,
    descriptor: SessionDescriptor,
    filesystem: Arc<DeviceFilesystem>,
    cleanup: tokio::sync::Mutex<()>,
    history: Arc<RwLock<()>>,
    device_capacity: DeviceCapacity,
    sessions: Weak<SessionRegistry>,
    request_capacity: Arc<Semaphore>,
    keepalive_capacity: Arc<Semaphore>,
    control_capacity: Arc<Semaphore>,
    reconcile_capacity: Arc<Semaphore>,
    closed: watch::Sender<bool>,
    transfer_route_changed: watch::Sender<()>,
    session: Arc<SessionAdmission>,
    history_ttl: Duration,
    operations: OperationLedger,
    resources: ResourceRegistry,
    retention: RetentionStore,
    execution: Option<ExecutionManager>,
    transfers: TransferRegistry,
}

impl Session {
    // The caller holds cleanup until ownership and the route are consistent.
    #[allow(clippy::result_large_err, reason = "generated EIP error contract")]
    async fn detach_route(&self) -> Result<(), EIPError> {
        self.transfer_route_changed.send_replace(());
        #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
        if let Some(remote) = &self.remote {
            remote.client.detach().await.map_err(|_| {
                protocol_error(ErrorType::NotReady, "Session worker is unavailable")
            })?;
        }
        self.transfers.detach().await;
        Ok(())
    }

    fn local_resources(&self) -> SessionResources {
        let execution = self
            .execution
            .as_ref()
            .map_or(Some((0, false)), ExecutionManager::resources);
        let transfers = self.transfers.active_count();
        let retained = self.retention.retained_bytes();
        let owned = self.operations.work_active();
        // Busy metric samplers must not hide known work, locally or in a worker reply.
        SessionResources {
            processes: execution.map_or(0, |(count, _)| count),
            transfers: transfers.unwrap_or_default(),
            retained_output_bytes: retained.unwrap_or_default(),
            metrics_incomplete: execution.is_none() || transfers.is_none() || retained.is_none(),
            work_active: self.transfers.work_active()
                || execution.is_some_and(|(_, running)| running)
                || owned == Some(true),
            work_unknown: execution.is_none() || owned.is_none(),
        }
    }
}

// Blocking construction outlives an aborted waiter. The result or the blocking
// task keeps the reservation alive until construction has actually settled.
fn spawn_session_construction<T: Send + 'static, E: Send + 'static>(
    slot: OpeningSession,
    build: impl FnOnce() -> Result<T, E> + Send + 'static,
) -> tokio::task::JoinHandle<Result<(T, OpeningSession), E>> {
    tokio::task::spawn_blocking(move || build().map(|session| (session, slot)))
}

impl SessionAdmissionState {
    fn begin_drain(&mut self, cause: CloseCause) -> CloseCause {
        self.lifecycle = SessionState::Closed;
        *self.close_cause.get_or_insert(cause)
    }

    fn expired(&self) -> bool {
        self.last_activity.elapsed() >= self.idle_timeout
            || self
                .max_lifetime
                .is_some_and(|limit| self.created_at.elapsed() >= limit)
    }
}

impl SessionAdmission {
    fn state(&self) -> MutexGuard<'_, SessionAdmissionState> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn admit_work(&self) -> Option<SessionWorkGuard<'_>> {
        let mut state = self.state();
        if state.lifecycle != SessionState::Ready {
            return None;
        }
        state.active_session_work = state
            .active_session_work
            .checked_add(1)
            .expect("session work accounting overflow");
        Some(SessionWorkGuard { admission: self })
    }

    fn begin_drain(&self, cause: CloseCause) -> CloseCause {
        self.state().begin_drain(cause)
    }

    async fn wait_until_idle(&self) {
        loop {
            let notified = self.idle.notified();
            if self.state().active_session_work == 0 {
                return;
            }
            notified.await;
        }
    }
}

impl Drop for SessionWorkGuard<'_> {
    fn drop(&mut self) {
        let mut state = self.admission.state();
        state.active_session_work = state
            .active_session_work
            .checked_sub(1)
            .expect("session work guard released exactly once");
        let idle = state.active_session_work == 0;
        drop(state);
        if idle {
            self.admission.idle.notify_waiters();
        }
    }
}

impl Session {
    fn page_resources(&self) -> ResourceRegistry {
        self.resources
            .with_page_response_budget(RESPONSE_BUDGET.try_with(|limit| *limit).ok())
    }

    fn new(
        factory: &SessionFactory,
        config: &Config,
        owner: u64,
        session_id: String,
        working_directory: String,
        lifecycle: eip::SessionLifecyclePolicy,
    ) -> Result<Self, DaemonInitError> {
        let operations = OperationLedger::new(
            config.device_id.clone(),
            factory.generation,
            session_id.clone(),
            config.limits.max_operation_records as usize,
            Duration::from_millis(config.limits.operation_record_ttl_ms),
            Duration::from_millis(config.limits.max_operation_duration_ms),
            factory.capacity.operations.clone(),
        );
        let retention =
            RetentionStore::new(config, factory.ids.clone(), factory.retention_quota.clone())
                .map_err(|_| DaemonInitError::new("retention initialization failed"))?;
        let execution = ExecutionManager::new(
            config,
            factory.generation,
            session_id.clone(),
            working_directory.clone(),
            factory.ids.clone(),
            retention.clone(),
            factory.capacity.processes.clone(),
        )
        .map_err(|_| DaemonInitError::new("execution initialization failed"))?;
        let transfers = TransferRegistry::new(
            config,
            session_id.clone(),
            factory.ids.clone(),
            factory.capacity.transfers.clone(),
        )
        .map_err(|_| DaemonInitError::new("transfer initialization failed"))?;
        let descriptor = SessionDescriptor {
            path_style: device_path::path_style(),
            system_info: crate::monitoring::system_info(config),
            boundary: crate::execution::boundary::descriptor(config)
                .map_err(|_| DaemonInitError::new("Session boundary initialization failed"))?,
            owner_epoch: 1,
            egress: None,
            device_id: config.device_id.clone(),
            generation: factory.generation,
            session_id,
            working_directory,
            available_methods: session_methods(config),
            limits: config.limits.descriptor(),
            shell_profiles: execution
                .as_ref()
                .map(ExecutionManager::shell_profiles)
                .unwrap_or_default(),
            execution_features: ExecutionFeatures {
                process_count_limit: false,
                memory_bytes_limit: false,
                cpu_time_limit: false,
                signal_interrupt: execution.is_some() && cfg!(unix),
                signal_terminate: execution.is_some() && cfg!(unix),
            },
            lifecycle: lifecycle.clone(),
        };
        let (closed, _) = watch::channel(false);
        Ok(Self {
            authority: Arc::new(RwLock::new(())),
            computer: Arc::new(crate::computer::Computer::new(factory.ids.clone())),
            #[cfg(all(
                test,
                feature = "desktop",
                any(target_os = "linux", target_os = "macos", target_os = "windows")
            ))]
            test_screen_capture: AtomicBool::new(false),
            accessibility: Arc::new(crate::accessibility::Supervisor::new(factory.ids.clone())),
            #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
            remote: None,
            closed,
            transfer_route_changed: watch::channel(()).0,
            descriptor,
            filesystem: factory.filesystem.for_session(),
            cleanup: tokio::sync::Mutex::new(()),
            history: Arc::new(RwLock::new(())),
            device_capacity: factory.capacity.clone(),
            sessions: factory.sessions.clone(),
            request_capacity: Arc::new(Semaphore::new(
                config.limits.max_concurrent_operations as usize,
            )),
            keepalive_capacity: Arc::new(Semaphore::new(1)),
            control_capacity: Arc::new(Semaphore::new(4)),
            reconcile_capacity: Arc::new(Semaphore::new(1)),
            session: Arc::new(SessionAdmission {
                state: Mutex::new(SessionAdmissionState {
                    owner: Some(owner),
                    owner_epoch: 1,
                    last_activity: Instant::now(),
                    created_at: Instant::now(),
                    idle_timeout: Duration::from_millis(lifecycle.idle_timeout_ms),
                    max_lifetime: lifecycle.max_lifetime_ms.map(Duration::from_millis),
                    lifecycle: SessionState::Initialized,
                    close_cause: None,
                    active_session_work: 0,
                }),
                idle: Notify::new(),
            }),
            history_ttl: Duration::from_millis(config.limits.operation_record_ttl_ms),
            resources: ResourceRegistry::new(config, operations.clone()),
            operations,
            retention,
            execution,
            transfers,
        })
    }

    #[allow(clippy::result_large_err, reason = "generated EIP error contract")]
    fn current_descriptor(&self) -> Result<SessionDescriptor, EIPError> {
        let mut descriptor = self.descriptor.clone();
        descriptor.owner_epoch = self.session.state().owner_epoch;
        #[cfg(target_os = "linux")]
        let descriptor = {
            let mut descriptor = descriptor;
            if descriptor.egress.is_some()
                && let Some(remote) = &self.remote
            {
                descriptor.egress =
                    Some(remote.status().map_err(|_| {
                        protocol_error(ErrorType::NotReady, "egress broker is closed")
                    })?);
            }
            descriptor
        };
        Ok(descriptor)
    }

    async fn collect_expired_history_until(&self, deadline: Instant) {
        self.collect_history_until(deadline, |session| async move {
            session.collect_expired_history().await;
        })
        .await;
    }

    async fn collect_expired_history(&self) {
        let Ok(_exclusive) = self.history.try_write() else {
            return;
        };
        if self.session.state().lifecycle == SessionState::Closed {
            return;
        }
        self.collect_process_history(self.history_ttl, &|| false, &|_| true)
            .await;
        self.collect_output_history(self.history_ttl, &|| false)
            .await;
        self.transfers.collect();
        self.operations.collect();
    }

    fn sibling_sessions(&self) -> Vec<Arc<Session>> {
        let Some(sessions) = self.sessions.upgrade() else {
            return Vec::new();
        };
        sessions
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .values()
            .filter(|session| !std::ptr::eq(self, session.as_ref()))
            .cloned()
            .collect()
    }

    fn expiry_or_pending_close(&self) -> Option<CloseCause> {
        let mut state = self.session.state();
        if state.expired() {
            state.begin_drain(CloseCause::Expired);
        }
        state.close_cause
    }

    async fn reclaim_expired_device_history(
        &self,
        deadline: Instant,
        needed: &(dyn Fn() -> bool + Sync),
    ) {
        if !needed() {
            return;
        }
        let cleanup_deadline = (Instant::now() + SESSION_CLEANUP_BUDGET).min(deadline);
        let mut closing = FuturesUnordered::new();
        let mut healthy = Vec::new();
        for sibling in self.sibling_sessions() {
            if let Some(cause) = sibling.expiry_or_pending_close() {
                closing.push(tokio::spawn(async move {
                    if sibling
                        .close_with_cause(SESSION_CLEANUP_BUDGET, cause)
                        .await
                        && let Some(registry) = sibling.sessions.upgrade()
                    {
                        registry
                            .lock()
                            .unwrap_or_else(PoisonError::into_inner)
                            .remove(&sibling.descriptor.session_id);
                    }
                }));
            } else {
                healthy.push(sibling);
            }
        }
        // Cleanup stays owned after its waiter exits. Stop waiting once enough
        // capacity is released; a slow sibling must not delay unrelated admission.
        let _ = tokio::time::timeout_at(cleanup_deadline.into(), async {
            while needed() && closing.next().await.is_some() {}
        })
        .await;
        if needed() {
            self.collect_expired_history_until(cleanup_deadline).await;
            for sibling in healthy {
                if !needed() || Instant::now() >= cleanup_deadline {
                    break;
                }
                sibling
                    .collect_expired_history_until(cleanup_deadline)
                    .await;
            }
        }
    }

    async fn collect_history_until<F, Fut>(&self, deadline: Instant, collect: F)
    where
        F: FnOnce(Arc<Self>) -> Fut + Send + 'static,
        Fut: std::future::Future<Output = ()> + Send + 'static,
    {
        let Some(registry) = self.sessions.upgrade() else {
            return;
        };
        let session = registry
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .get(&self.descriptor.session_id)
            .cloned();
        let Some(session) = session else {
            return;
        };
        // Only bound the request's wait. A collector keeps the exclusive history
        // guard until every started unlink has settled its quota and ledger pins.
        let task = tokio::spawn(async move {
            if Instant::now() < deadline {
                collect(session).await;
            }
        });
        let _ = tokio::time::timeout_at(deadline.into(), task).await;
    }

    #[allow(clippy::result_large_err)]
    fn request_deadline(&self, context: &eip::EIPCallContext) -> Result<Instant, EIPError> {
        REQUEST_DEADLINE
            .try_with(|deadline| *deadline)
            .or_else(|_| {
                self.operations
                    .deadline_for(context.timeout_ms, Instant::now())
                    .map_err(map_ledger_error)
            })
    }

    #[allow(clippy::result_large_err, reason = "generated EIP error contract")]
    async fn read_history_until(
        &self,
        deadline: Instant,
    ) -> Result<OwnedRwLockReadGuard<()>, EIPError> {
        Self::check_deadline(deadline)?;
        let guard = tokio::time::timeout_at(deadline.into(), self.history.clone().read_owned())
            .await
            .map_err(|_| map_ledger_error(LedgerError::DeadlineExpired))?;
        Self::check_deadline(deadline)?;
        Ok(guard)
    }

    #[allow(clippy::result_large_err)]
    fn check_deadline(deadline: Instant) -> Result<(), EIPError> {
        if Instant::now() >= deadline {
            Err(map_ledger_error(LedgerError::DeadlineExpired))
        } else {
            Ok(())
        }
    }

    #[allow(clippy::result_large_err, reason = "generated EIP error contract")]
    async fn prepare_start_history(
        &self,
        method: &str,
        context: &eip::EIPCallContext,
    ) -> Result<(), EIPError> {
        let deadline = self.request_deadline(context)?;
        // Replays and conflicts do not allocate any physical resource.
        if !self.operations.contains(&context.operation_id) {
            use HistoryResource::{ProcessRecord, Spool, TransferRecord};
            match method {
                "process.start" | "shell.exec" => {
                    let execution = self.execution_manager()?;
                    self.reclaim_expired_device_history(deadline, &|| {
                        !self.device_capacity.processes.has_active_slot()
                    })
                    .await;
                    Self::check_deadline(deadline)?;
                    if !execution.has_active_slot() {
                        return Err(map_process_error(ProcessError::Busy));
                    }
                    if !self.operations.can_admit_ordinary() {
                        // The completed command may itself pin the only ledger slot.
                        // Only collect a local group that can actually free that pin set.
                        self.reclaim_expired_device_history(deadline, &|| {
                            !self.device_capacity.processes.has_record_slot()
                                || self.retention.pair_deficit().1
                                || self.device_capacity.operations.available_permits() == 0
                        })
                        .await;
                        Self::check_deadline(deadline)?;
                        if !self.operations.can_admit_ordinary() {
                            self.collect_history_until(deadline, move |session| async move {
                                if let Ok(_exclusive) = session.history.try_write() {
                                    session
                                        .collect_process_history(
                                            Duration::MAX,
                                            &|| {
                                                Instant::now() < deadline
                                                    && !session.operations.can_admit_ordinary()
                                            },
                                            &|group| session.operations.ordinary_unpinned_by(group),
                                        )
                                        .await;
                                }
                            })
                            .await;
                        }
                        Self::check_deadline(deadline)?;
                        self.check_ordinary_capacity()?;
                    }
                    self.reclaim_deficit(ProcessRecord, deadline).await;
                    Self::check_deadline(deadline)?;
                    if execution.needs_local_record()
                        || !self.device_capacity.processes.has_record_slot()
                    {
                        return Err(map_process_error(ProcessError::Busy));
                    }
                    self.reclaim_deficit(Spool, deadline).await;
                    Self::check_deadline(deadline)?;
                    let (local, device) = self.retention.pair_deficit();
                    if local || device {
                        return Err(map_process_error(ProcessError::Busy));
                    }
                }
                method if creates_transfer(method) => {
                    self.check_ordinary_capacity()?;
                    self.transfers.expire().await;
                    self.reclaim_expired_device_history(deadline, &|| {
                        !self.device_capacity.transfers.has_active_slot()
                    })
                    .await;
                    Self::check_deadline(deadline)?;
                    let screen_stream = method == "computer.open_screen_stream";
                    if !self.transfers.has_active_slot(screen_stream) {
                        return Err(map_transfer_error(TransferError::Busy));
                    }
                    self.reclaim_deficit(TransferRecord, deadline).await;
                    Self::check_deadline(deadline)?;
                    if self.transfers.needs_local_record()
                        || !self.device_capacity.transfers.has_record_slot()
                    {
                        return Err(map_transfer_error(TransferError::Busy));
                    }
                }
                _ => unreachable!("no physical history admission for {method}"),
            }
        }
        let guard = self.read_history_until(deadline).await?;
        DEFERRED_HISTORY.with(|history| *history.borrow_mut() = Some(guard));
        Ok(())
    }

    #[allow(clippy::result_large_err)]
    fn check_ordinary_capacity(&self) -> Result<(), EIPError> {
        if self.operations.can_admit_ordinary() {
            Ok(())
        } else {
            Err(map_ledger_error(LedgerError::Capacity))
        }
    }

    fn history_deficit(&self, resource: HistoryResource) -> (bool, bool) {
        match resource {
            HistoryResource::ProcessRecord => (
                self.execution
                    .as_ref()
                    .is_some_and(ExecutionManager::needs_local_record),
                !self.device_capacity.processes.has_record_slot(),
            ),
            HistoryResource::TransferRecord => (
                self.transfers.needs_local_record(),
                !self.device_capacity.transfers.has_record_slot(),
            ),
            HistoryResource::Spool => self.retention.pair_deficit(),
        }
    }

    async fn reclaim_deficit(&self, resource: HistoryResource, deadline: Instant) {
        self.reclaim_expired_device_history(deadline, &|| self.history_deficit(resource).1)
            .await;
        let (local, device) = self.history_deficit(resource);
        if !(local || device) || Instant::now() >= deadline {
            return;
        }
        self.collect_history_until(deadline, move |session| async move {
            session
                .reclaim_history(resource, &|| {
                    let (local, device) = session.history_deficit(resource);
                    Instant::now() < deadline && (local || device)
                })
                .await;
        })
        .await;
        // A sibling can contribute to Device capacity, never to this Session's quota.
        let (local, device) = self.history_deficit(resource);
        if local || !device {
            return;
        }
        for sibling in self.sibling_sessions() {
            if !self.history_deficit(resource).1 || Instant::now() >= deadline {
                break;
            }
            sibling
                .collect_history_until(deadline, move |session| async move {
                    session
                        .reclaim_history(resource, &|| {
                            Instant::now() < deadline && session.history_deficit(resource).1
                        })
                        .await;
                })
                .await;
        }
    }

    async fn reclaim_history(&self, resource: HistoryResource, needed: &(dyn Fn() -> bool + Sync)) {
        if !needed() || self.session.state().lifecycle == SessionState::Closed {
            return;
        }
        let Ok(_exclusive) = self.history.try_write() else {
            return;
        };
        match resource {
            HistoryResource::ProcessRecord => {
                self.collect_process_history(Duration::MAX, needed, &|_| true)
                    .await
            }
            HistoryResource::Spool => {
                self.collect_output_history(Duration::MAX, needed).await;
                if needed() {
                    self.collect_process_history(Duration::MAX, needed, &|_| true)
                        .await;
                }
            }
            HistoryResource::TransferRecord => {
                self.transfers.reclaim_record();
            }
        }
    }

    async fn collect_process_history(
        &self,
        ttl: Duration,
        needed: &(dyn Fn() -> bool + Sync),
        eligible: &ProcessHistoryEligibility<'_>,
    ) {
        if let Some(execution) = &self.execution {
            execution
                .collect(ttl, needed, eligible, |selectors| {
                    for (kind, selector) in selectors {
                        self.operations.release_selector(kind, selector);
                    }
                })
                .await;
        }
    }

    async fn collect_output_history(&self, ttl: Duration, needed: &(dyn Fn() -> bool + Sync)) {
        self.retention
            .collect(ttl, needed, |selector| {
                self.operations.release_selector("output", selector);
            })
            .await;
    }

    fn subscribe_closed(&self) -> watch::Receiver<bool> {
        self.closed.subscribe()
    }

    async fn close(&self, budget: Duration) -> bool {
        self.close_with_cause(budget, CloseCause::Closed).await
    }

    async fn close_with_cause(&self, budget: Duration, cause: CloseCause) -> bool {
        self.close_until(tokio::time::Instant::now() + budget, cause)
            .await
    }

    async fn close_until(&self, deadline: tokio::time::Instant, cause: CloseCause) -> bool {
        let cause = self.session.begin_drain(cause);
        self.operations.begin_drain();
        let Ok(_cleanup) = tokio::time::timeout_at(deadline, self.cleanup.lock()).await else {
            return false;
        };
        self.closed.send_replace(true);
        self.transfer_route_changed.send_replace(());
        self.transfers.begin_session_close();
        #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
        if let Some(remote) = &self.remote {
            return tokio::time::timeout_at(deadline, remote.close(cause))
                .await
                .unwrap_or(false);
        }
        // Fence and cancel first. Waiting for an active process before cancelling would deadlock close.
        tokio::time::timeout_at(deadline, async {
            let execution_closed = match &self.execution {
                Some(execution) => {
                    let remaining = deadline.saturating_duration_since(tokio::time::Instant::now());
                    execution.drain(remaining / 2, cause.stop_reason()).await
                }
                None => true,
            };
            let transfers_closed = self.transfers.close_session().await;
            let accessibility_closed = self.accessibility.close().await;
            self.operations.wait_until_owned_idle().await;
            let computer = self.computer.clone();
            let computer_closed = tokio::task::spawn_blocking(move || computer.close())
                .await
                .is_ok();
            self.session.wait_until_idle().await;
            self.transfers.reconcile_committing().await;
            let outputs_closed = execution_closed && self.retention.close().await;
            let filesystem = self.filesystem.clone();
            let candidates_closed = tokio::task::spawn_blocking(move || filesystem.retry_cleanup())
                .await
                .unwrap_or(false);
            computer_closed
                && accessibility_closed
                && transfers_closed
                && outputs_closed
                && candidates_closed
        })
        .await
        .unwrap_or(false)
    }

    #[allow(
        clippy::result_large_err,
        reason = "the generated protocol error is the daemon's public error contract"
    )]
    async fn await_owned_operation<T>(
        &self,
        operation_id: &str,
        result: OwnedOperationResult<T>,
    ) -> Result<T, EIPError> {
        match result.await {
            Ok(Some(result)) => result,
            Ok(None) | Err(_) => Err(self
                .operations
                .failure_by_operation(operation_id)
                .unwrap_or_else(|| {
                    protocol_error(
                        ErrorType::InternalError,
                        "owned operation task ended without terminal evidence",
                    )
                })),
        }
    }

    #[allow(clippy::result_large_err, reason = "generated EIP error contract")]
    async fn run_owned_control<T, F, Fut>(
        &self,
        method: &str,
        operation_id: &str,
        operation: OperationLease,
        execute: F,
    ) -> Result<T, EIPError>
    where
        T: Send + 'static,
        F: FnOnce(ExecutionManager, Instant, OperationLease) -> Fut,
        Fut: std::future::Future<Output = Result<T, EIPError>> + Send + 'static,
    {
        let execution = self.execution_manager()?.clone();
        let deadline = if method == "process.kill" {
            operation.deadline()
        } else {
            operation
                .deadline()
                .min(Instant::now() + crate::process::PROCESS_CONTROL_TIMEOUT)
        };
        if method == "process.kill" {
            // Unlike stdin ACKs, kill's send and cleanup wait are both bounded.
            // Let the owner distinguish a pre-dispatch timeout from unconfirmed cleanup.
            let result = self.operations.spawn_owned(
                operation_id.to_owned(),
                execute(execution, deadline, operation),
            );
            return self.await_owned_operation(operation_id, result).await;
        }
        let receipt = operation
            .receipt(method, ReceiptStage::Unknown, Some(ReceiptOutcome::Unknown))
            .map_err(map_ledger_error)?;
        let result = self.operations.spawn_owned(
            operation_id.to_owned(),
            execute(execution, deadline, operation),
        );
        // The response deadline only releases the carrier. A late supervisor ACK
        // still belongs to the original owned operation and may strengthen its receipt.
        match tokio::time::timeout_at(
            deadline.into(),
            self.await_owned_operation(operation_id, result),
        )
        .await
        {
            Ok(result) => result,
            Err(_) => Err(unknown_mutation_error(
                &receipt,
                "process control is still awaiting confirmation",
            )),
        }
    }

    #[allow(clippy::result_large_err)]
    fn preflight(&self, method: &str) -> Result<(), EIPError> {
        let state = self.session.state();
        if state.lifecycle == SessionState::Closed {
            return Err(protocol_error(ErrorType::NotReady, "session is closed"));
        }
        if !self
            .descriptor
            .available_methods
            .iter()
            .any(|available| available == method)
        {
            return Err(protocol_error(
                ErrorType::Unsupported,
                "method is not available",
            ));
        }
        if state.lifecycle != SessionState::Ready
            && !matches!(
                method,
                "environment.readiness"
                    | "session.attach"
                    | "session.keepalive"
                    | "session.close"
                    | "session.detach"
            )
        {
            return Err(protocol_error(
                ErrorType::NotReady,
                "session readiness is not established",
            ));
        }
        Ok(())
    }

    #[allow(clippy::result_large_err)]
    fn execution_manager(&self) -> Result<&ExecutionManager, EIPError> {
        self.execution.as_ref().ok_or_else(|| {
            protocol_error(
                ErrorType::Unsupported,
                "command and process execution is not configured",
            )
        })
    }

    #[allow(clippy::result_large_err)]
    fn ensure_ready(&self) -> Result<(), EIPError> {
        if self.session.state().lifecycle == SessionState::Ready {
            Ok(())
        } else {
            Err(protocol_error(
                ErrorType::NotReady,
                "session readiness is not established",
            ))
        }
    }

    #[allow(clippy::result_large_err)]
    async fn admit_owned_record<'a, P: Serialize>(
        &'a self,
        method: &str,
        context: &eip::EIPCallContext,
        params: &P,
    ) -> Result<(SessionWorkGuard<'a>, BeginOutcome), EIPError> {
        let deadline = self.request_deadline(context)?;
        let digest = canonical_request_digest(method, params);
        self.admit_owned_record_digest(method, context, deadline, digest)
            .await
    }

    #[allow(clippy::result_large_err)]
    async fn admit_owned_record_digest<'a>(
        &'a self,
        method: &str,
        context: &eip::EIPCallContext,
        deadline: Instant,
        request_digest: Result<String, LedgerError>,
    ) -> Result<(SessionWorkGuard<'a>, BeginOutcome), EIPError> {
        // Pressure admission can await another Session's close. Only take a
        // work guard once admitted, so sibling cleanup never waits on this retry.
        let operation = self
            .begin_record_digest(method, context, deadline, request_digest)
            .await?;
        let work = self
            .session
            .admit_work()
            .ok_or_else(|| protocol_error(ErrorType::NotReady, "session is not initialized"))?;
        Ok((work, operation))
    }

    #[allow(clippy::result_large_err)]
    async fn begin_record<P: Serialize>(
        &self,
        method: &str,
        context: &eip::EIPCallContext,
        params: &P,
    ) -> Result<BeginOutcome, EIPError> {
        let deadline = self.request_deadline(context)?;
        let digest = canonical_request_digest(method, params);
        self.begin_record_digest(method, context, deadline, digest)
            .await
    }

    #[allow(clippy::result_large_err)]
    async fn begin_record_digest(
        &self,
        method: &str,
        context: &eip::EIPCallContext,
        deadline: Instant,
        request_digest: Result<String, LedgerError>,
    ) -> Result<BeginOutcome, EIPError> {
        // Hash the request once outside the session lock and reuse it on retries.
        let attempt = |allow_device_eviction| {
            let session = self.session.state();
            if session.lifecycle != SessionState::Ready {
                return Err(protocol_error(
                    ErrorType::NotReady,
                    "session readiness is not established",
                ));
            }
            let digest = request_digest
                .as_deref()
                .map_err(|&error| map_ledger_error(error))?;
            Ok(self.operations.begin_session_operation(
                method,
                context,
                digest,
                deadline,
                allow_device_eviction,
            ))
        };
        let outcome = attempt(false)?;
        if !matches!(outcome, Err(LedgerError::DeviceCapacity)) {
            return outcome.map_err(map_ledger_error);
        }
        let needed = || self.device_capacity.operations.available_permits() == 0;
        self.reclaim_expired_device_history(deadline, &needed).await;
        if Instant::now() >= deadline {
            return Err(map_ledger_error(LedgerError::DeadlineExpired));
        }
        let outcome = attempt(true)?;
        if !matches!(outcome, Err(LedgerError::DeviceCapacity)) {
            return outcome.map_err(map_ledger_error);
        }
        // Prefer releasing our own history over taking history from another Session.
        for sibling in self.sibling_sessions() {
            if !needed() {
                break;
            }
            sibling.operations.reclaim_ordinary();
        }
        attempt(true)?.map_err(map_ledger_error)
    }

    #[allow(clippy::result_large_err)]
    fn decode_replay<R: DeserializeOwned>(&self, value: serde_json::Value) -> Result<R, EIPError> {
        serde_json::from_value(value).map_err(|_| {
            protocol_error(
                ErrorType::InternalError,
                "retained operation result failed validation",
            )
        })
    }
}

impl EipSessionHandler for Session {
    async fn computer_a11y_describe(
        &self,
        params: eip::ComputerA11yDescribeParams,
    ) -> Result<eip::AccessibilityDescription, EIPError> {
        self.read_accessibility("computer.a11y_describe", &params.context, &params, 5000)
            .await
    }
    async fn computer_a11y_roots(
        &self,
        params: eip::ComputerA11yRootsParams,
    ) -> Result<eip::AccessibilityTree, EIPError> {
        self.read_accessibility(
            "computer.a11y_roots",
            &params.context,
            &params,
            params.limits.timeout_ms,
        )
        .await
    }
    async fn computer_a11y_inspect(
        &self,
        params: eip::ComputerA11yInspectParams,
    ) -> Result<eip::AccessibilityTree, EIPError> {
        self.read_accessibility(
            "computer.a11y_inspect",
            &params.context,
            &params,
            params.limits.timeout_ms,
        )
        .await
    }
    async fn computer_a11y_find(
        &self,
        params: eip::ComputerA11yFindParams,
    ) -> Result<eip::AccessibilityTree, EIPError> {
        self.read_accessibility(
            "computer.a11y_find",
            &params.context,
            &params,
            params.limits.timeout_ms,
        )
        .await
    }
    async fn computer_a11y_read(
        &self,
        params: eip::ComputerA11yReadParams,
    ) -> Result<eip::AccessibilityContent, EIPError> {
        self.read_accessibility(
            "computer.a11y_read",
            &params.context,
            &params,
            params.limits.timeout_ms,
        )
        .await
    }
    async fn computer_a11y_range(
        &self,
        params: eip::ComputerA11yRangeParams,
    ) -> Result<eip::AccessibilityRangeResult, EIPError> {
        self.read_accessibility(
            "computer.a11y_range",
            &params.context,
            &params,
            params.limits.timeout_ms,
        )
        .await
    }
    async fn computer_a11y_range_read(
        &self,
        params: eip::ComputerA11yRangeReadParams,
    ) -> Result<eip::AccessibilityRangeResult, EIPError> {
        self.read_accessibility(
            "computer.a11y_range_read",
            &params.context,
            &params,
            params.limits.timeout_ms,
        )
        .await
    }
    async fn computer_ax_disclosing_set(
        &self,
        params: eip::ComputerAXDisclosingSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_disclosing_set", &params.context, &params)
            .await
    }
    async fn computer_ax_expanded_set(
        &self,
        params: eip::ComputerAXExpandedSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_expanded_set", &params.context, &params)
            .await
    }
    async fn computer_ax_focus(
        &self,
        params: eip::ComputerAXFocusParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_focus", &params.context, &params)
            .await
    }
    async fn computer_ax_focused_window_set(
        &self,
        params: eip::ComputerAXFocusedWindowSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_focused_window_set", &params.context, &params)
            .await
    }
    async fn computer_ax_main_set(
        &self,
        params: eip::ComputerAXMainSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_main_set", &params.context, &params)
            .await
    }
    async fn computer_ax_minimized_set(
        &self,
        params: eip::ComputerAXMinimizedSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_minimized_set", &params.context, &params)
            .await
    }
    async fn computer_ax_perform_action(
        &self,
        params: eip::ComputerAXPerformActionParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_perform_action", &params.context, &params)
            .await
    }
    async fn computer_ax_position_set(
        &self,
        params: eip::ComputerAXPositionSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_position_set", &params.context, &params)
            .await
    }
    async fn computer_ax_selected_children_set(
        &self,
        params: eip::ComputerAXSelectedChildrenSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.ax_selected_children_set",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_ax_selected_columns_set(
        &self,
        params: eip::ComputerAXSelectedColumnsSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_selected_columns_set", &params.context, &params)
            .await
    }
    async fn computer_ax_selected_rows_set(
        &self,
        params: eip::ComputerAXSelectedRowsSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_selected_rows_set", &params.context, &params)
            .await
    }
    async fn computer_ax_selected_set(
        &self,
        params: eip::ComputerAXSelectedSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_selected_set", &params.context, &params)
            .await
    }
    async fn computer_ax_selected_text_set(
        &self,
        params: eip::ComputerAXSelectedTextSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_selected_text_set", &params.context, &params)
            .await
    }
    async fn computer_ax_size_set(
        &self,
        params: eip::ComputerAXSizeSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_size_set", &params.context, &params)
            .await
    }
    async fn computer_ax_text_range_select(
        &self,
        params: eip::ComputerAXTextRangeSelectParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_text_range_select", &params.context, &params)
            .await
    }
    async fn computer_ax_text_ranges_select(
        &self,
        params: eip::ComputerAXTextRangesSelectParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_text_ranges_select", &params.context, &params)
            .await
    }
    async fn computer_ax_value_number_set(
        &self,
        params: eip::ComputerAXValueNumberSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_value_number_set", &params.context, &params)
            .await
    }
    async fn computer_ax_value_string_set(
        &self,
        params: eip::ComputerAXValueStringSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.ax_value_string_set", &params.context, &params)
            .await
    }
    async fn computer_ax_visible_text_range_set(
        &self,
        params: eip::ComputerAXVisibleTextRangeSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.ax_visible_text_range_set",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_uia_collapse(
        &self,
        params: eip::ComputerUIACollapseParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_collapse", &params.context, &params)
            .await
    }
    async fn computer_uia_dock_set(
        &self,
        params: eip::ComputerUIADockSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_dock_set", &params.context, &params)
            .await
    }
    async fn computer_uia_expand(
        &self,
        params: eip::ComputerUIAExpandParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_expand", &params.context, &params)
            .await
    }
    async fn computer_uia_focus(
        &self,
        params: eip::ComputerUIAFocusParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_focus", &params.context, &params)
            .await
    }
    async fn computer_uia_invoke(
        &self,
        params: eip::ComputerUIAInvokeParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_invoke", &params.context, &params)
            .await
    }
    async fn computer_uia_legacy_default_action(
        &self,
        params: eip::ComputerUIALegacyDefaultActionParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.uia_legacy_default_action",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_uia_legacy_select(
        &self,
        params: eip::ComputerUIALegacySelectParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_legacy_select", &params.context, &params)
            .await
    }
    async fn computer_uia_legacy_value_set(
        &self,
        params: eip::ComputerUIALegacyValueSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_legacy_value_set", &params.context, &params)
            .await
    }
    async fn computer_uia_range_add_selection(
        &self,
        params: eip::ComputerUIARangeAddSelectionParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_range_add_selection", &params.context, &params)
            .await
    }
    async fn computer_uia_range_remove_selection(
        &self,
        params: eip::ComputerUIARangeRemoveSelectionParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.uia_range_remove_selection",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_uia_range_scroll_into_view(
        &self,
        params: eip::ComputerUIARangeScrollIntoViewParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.uia_range_scroll_into_view",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_uia_range_select(
        &self,
        params: eip::ComputerUIARangeSelectParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_range_select", &params.context, &params)
            .await
    }
    async fn computer_uia_range_show_context_menu(
        &self,
        params: eip::ComputerUIARangeShowContextMenuParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.uia_range_show_context_menu",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_uia_range_value_set(
        &self,
        params: eip::ComputerUIARangeValueSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_range_value_set", &params.context, &params)
            .await
    }
    async fn computer_uia_realize(
        &self,
        params: eip::ComputerUIARealizeParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_realize", &params.context, &params)
            .await
    }
    async fn computer_uia_scroll_amount(
        &self,
        params: eip::ComputerUIAScrollAmountParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_scroll_amount", &params.context, &params)
            .await
    }
    async fn computer_uia_scroll_into_view(
        &self,
        params: eip::ComputerUIAScrollIntoViewParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_scroll_into_view", &params.context, &params)
            .await
    }
    async fn computer_uia_scroll_percent(
        &self,
        params: eip::ComputerUIAScrollPercentParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_scroll_percent", &params.context, &params)
            .await
    }
    async fn computer_uia_selection_add(
        &self,
        params: eip::ComputerUIASelectionAddParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_selection_add", &params.context, &params)
            .await
    }
    async fn computer_uia_selection_remove(
        &self,
        params: eip::ComputerUIASelectionRemoveParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_selection_remove", &params.context, &params)
            .await
    }
    async fn computer_uia_selection_select(
        &self,
        params: eip::ComputerUIASelectionSelectParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_selection_select", &params.context, &params)
            .await
    }
    async fn computer_uia_show_context_menu(
        &self,
        params: eip::ComputerUIAShowContextMenuParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_show_context_menu", &params.context, &params)
            .await
    }
    async fn computer_uia_toggle(
        &self,
        params: eip::ComputerUIAToggleParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_toggle", &params.context, &params)
            .await
    }
    async fn computer_uia_transform_move(
        &self,
        params: eip::ComputerUIATransformMoveParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_transform_move", &params.context, &params)
            .await
    }
    async fn computer_uia_transform_resize(
        &self,
        params: eip::ComputerUIATransformResizeParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_transform_resize", &params.context, &params)
            .await
    }
    async fn computer_uia_transform_rotate(
        &self,
        params: eip::ComputerUIATransformRotateParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_transform_rotate", &params.context, &params)
            .await
    }
    async fn computer_uia_transform_zoom(
        &self,
        params: eip::ComputerUIATransformZoomParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_transform_zoom", &params.context, &params)
            .await
    }
    async fn computer_uia_transform_zoom_unit(
        &self,
        params: eip::ComputerUIATransformZoomUnitParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_transform_zoom_unit", &params.context, &params)
            .await
    }
    async fn computer_uia_value_set(
        &self,
        params: eip::ComputerUIAValueSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_value_set", &params.context, &params)
            .await
    }
    async fn computer_uia_view_set(
        &self,
        params: eip::ComputerUIAViewSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_view_set", &params.context, &params)
            .await
    }
    async fn computer_uia_window_close(
        &self,
        params: eip::ComputerUIAWindowCloseParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_window_close", &params.context, &params)
            .await
    }
    async fn computer_uia_window_state_set(
        &self,
        params: eip::ComputerUIAWindowStateSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.uia_window_state_set", &params.context, &params)
            .await
    }
    async fn computer_atspi_caret_set(
        &self,
        params: eip::ComputerAtspiCaretSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_caret_set", &params.context, &params)
            .await
    }
    async fn computer_atspi_component_extents_set(
        &self,
        params: eip::ComputerAtspiComponentExtentsSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_component_extents_set",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_component_position_set(
        &self,
        params: eip::ComputerAtspiComponentPositionSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_component_position_set",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_component_size_set(
        &self,
        params: eip::ComputerAtspiComponentSizeSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_component_size_set",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_do_action(
        &self,
        params: eip::ComputerAtspiDoActionParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_do_action", &params.context, &params)
            .await
    }
    async fn computer_atspi_document_selections_set(
        &self,
        params: eip::ComputerAtspiDocumentSelectionsSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_document_selections_set",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_focus(
        &self,
        params: eip::ComputerAtspiFocusParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_focus", &params.context, &params)
            .await
    }
    async fn computer_atspi_range_scroll_to(
        &self,
        params: eip::ComputerAtspiRangeScrollToParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_range_scroll_to", &params.context, &params)
            .await
    }
    async fn computer_atspi_range_scroll_to_point(
        &self,
        params: eip::ComputerAtspiRangeScrollToPointParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_range_scroll_to_point",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_scroll_to(
        &self,
        params: eip::ComputerAtspiScrollToParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_scroll_to", &params.context, &params)
            .await
    }
    async fn computer_atspi_scroll_to_point(
        &self,
        params: eip::ComputerAtspiScrollToPointParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_scroll_to_point", &params.context, &params)
            .await
    }
    async fn computer_atspi_selection_add_child(
        &self,
        params: eip::ComputerAtspiSelectionAddChildParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_selection_add_child",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_selection_all(
        &self,
        params: eip::ComputerAtspiSelectionAllParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_selection_all", &params.context, &params)
            .await
    }
    async fn computer_atspi_selection_clear(
        &self,
        params: eip::ComputerAtspiSelectionClearParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_selection_clear", &params.context, &params)
            .await
    }
    async fn computer_atspi_selection_remove_child(
        &self,
        params: eip::ComputerAtspiSelectionRemoveChildParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_selection_remove_child",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_selection_remove_selected(
        &self,
        params: eip::ComputerAtspiSelectionRemoveSelectedParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_selection_remove_selected",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_table_column_select(
        &self,
        params: eip::ComputerAtspiTableColumnSelectParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_table_column_select",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_table_column_unselect(
        &self,
        params: eip::ComputerAtspiTableColumnUnselectParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_table_column_unselect",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_table_row_select(
        &self,
        params: eip::ComputerAtspiTableRowSelectParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_table_row_select", &params.context, &params)
            .await
    }
    async fn computer_atspi_table_row_unselect(
        &self,
        params: eip::ComputerAtspiTableRowUnselectParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_table_row_unselect",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_text_contents_set(
        &self,
        params: eip::ComputerAtspiTextContentsSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_text_contents_set", &params.context, &params)
            .await
    }
    async fn computer_atspi_text_copy(
        &self,
        params: eip::ComputerAtspiTextCopyParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_text_copy", &params.context, &params)
            .await
    }
    async fn computer_atspi_text_cut(
        &self,
        params: eip::ComputerAtspiTextCutParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_text_cut", &params.context, &params)
            .await
    }
    async fn computer_atspi_text_delete(
        &self,
        params: eip::ComputerAtspiTextDeleteParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_text_delete", &params.context, &params)
            .await
    }
    async fn computer_atspi_text_insert(
        &self,
        params: eip::ComputerAtspiTextInsertParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_text_insert", &params.context, &params)
            .await
    }
    async fn computer_atspi_text_paste(
        &self,
        params: eip::ComputerAtspiTextPasteParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_text_paste", &params.context, &params)
            .await
    }
    async fn computer_atspi_text_selection_add(
        &self,
        params: eip::ComputerAtspiTextSelectionAddParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_text_selection_add",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_text_selection_remove(
        &self,
        params: eip::ComputerAtspiTextSelectionRemoveParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_text_selection_remove",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_text_selection_set(
        &self,
        params: eip::ComputerAtspiTextSelectionSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility(
            "computer.atspi_text_selection_set",
            &params.context,
            &params,
        )
        .await
    }
    async fn computer_atspi_value_set(
        &self,
        params: eip::ComputerAtspiValueSetParams,
    ) -> Result<eip::AccessibilityMutationResult, EIPError> {
        self.mutate_accessibility("computer.atspi_value_set", &params.context, &params)
            .await
    }
    async fn computer_read_clipboard(
        &self,
        params: eip::ComputerReadClipboardParams,
    ) -> Result<eip::ComputerReadClipboardResult, EIPError> {
        self.read_computer_clipboard(params).await
    }
    async fn computer_write_clipboard(
        &self,
        params: eip::ComputerWriteClipboardParams,
    ) -> Result<eip::ComputerWriteClipboardResult, EIPError> {
        self.write_computer_clipboard(params).await
    }
    async fn computer_describe(
        &self,
        params: eip::ComputerDescribeParams,
    ) -> Result<eip::ComputerDescribeResult, EIPError> {
        self.describe_computer(params).await
    }
    async fn computer_observe(
        &self,
        params: eip::ComputerObserveParams,
    ) -> Result<eip::ComputerObserveResult, EIPError> {
        let generation = TRANSFER_ROUTE_GENERATION.with(|generation| *generation);
        self.observe_computer(generation, params).await
    }
    async fn computer_open_screen_stream(
        &self,
        params: eip::ComputerOpenScreenStreamParams,
    ) -> Result<eip::ComputerOpenScreenStreamResult, EIPError> {
        let generation = TRANSFER_ROUTE_GENERATION.with(|generation| *generation);
        self.open_screen_stream(generation, params).await
    }
    async fn computer_close_screen_stream(
        &self,
        params: eip::ComputerCloseScreenStreamParams,
    ) -> Result<eip::ComputerCloseScreenStreamResult, EIPError> {
        self.close_screen_stream(params).await
    }
    async fn computer_zoom(
        &self,
        params: eip::ComputerZoomParams,
    ) -> Result<eip::ComputerZoomResult, EIPError> {
        let generation = TRANSFER_ROUTE_GENERATION.with(|generation| *generation);
        self.zoom_computer(generation, params).await
    }
    async fn computer_close_observation(
        &self,
        params: eip::FileReaderCloseParams,
    ) -> Result<eip::FileReaderCloseResult, EIPError> {
        self.close_computer_observation(params).await
    }
    async fn computer_click(
        &self,
        params: eip::ComputerClickParams,
    ) -> Result<eip::ComputerActionResult, EIPError> {
        self.execute_computer(
            "computer.click",
            &params.context,
            &params,
            crate::computer::Action::Click(params.clone()),
        )
        .await
    }
    async fn computer_move(
        &self,
        params: eip::ComputerMoveParams,
    ) -> Result<eip::ComputerActionResult, EIPError> {
        self.execute_computer(
            "computer.move",
            &params.context,
            &params,
            crate::computer::Action::Move(params.clone()),
        )
        .await
    }
    async fn computer_drag(
        &self,
        params: eip::ComputerDragParams,
    ) -> Result<eip::ComputerActionResult, EIPError> {
        self.execute_computer(
            "computer.drag",
            &params.context,
            &params,
            crate::computer::Action::Drag(params.clone()),
        )
        .await
    }
    async fn computer_scroll(
        &self,
        params: eip::ComputerScrollParams,
    ) -> Result<eip::ComputerActionResult, EIPError> {
        self.execute_computer(
            "computer.scroll",
            &params.context,
            &params,
            crate::computer::Action::Scroll(params.clone()),
        )
        .await
    }
    async fn computer_type_text(
        &self,
        params: eip::ComputerTypeTextParams,
    ) -> Result<eip::ComputerActionResult, EIPError> {
        self.execute_computer(
            "computer.type_text",
            &params.context,
            &params,
            crate::computer::Action::TypeText(params.clone()),
        )
        .await
    }
    async fn computer_press_keys(
        &self,
        params: eip::ComputerPressKeysParams,
    ) -> Result<eip::ComputerActionResult, EIPError> {
        self.execute_computer(
            "computer.press_keys",
            &params.context,
            &params,
            crate::computer::Action::PressKeys(params.clone()),
        )
        .await
    }

    async fn environment_readiness(
        &self,
        params: EnvironmentReadinessParams,
    ) -> Result<EnvironmentReadinessResult, EIPError> {
        let (operation, ready) = {
            let mut session = self.session.state();
            if !matches!(
                session.lifecycle,
                SessionState::Initialized | SessionState::Ready
            ) {
                return Err(protocol_error(
                    ErrorType::NotReady,
                    "session cannot perform readiness",
                ));
            }
            let (operation, ready) = self
                .operations
                .begin_readiness(
                    &params.context,
                    &params,
                    self.request_deadline(&params.context)?,
                )
                .map_err(map_ledger_error)?;
            session.lifecycle = if ready {
                SessionState::Ready
            } else {
                SessionState::NotReady
            };
            (operation, ready)
        };
        let operation = match operation {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let descriptor = &self.descriptor;
        let result = EnvironmentReadinessResult {
            ready,
            device_id: descriptor.device_id.clone(),
            session_id: descriptor.session_id.clone(),
            generation: descriptor.generation,
        };
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn environment_describe(
        &self,
        params: EnvironmentDescribeParams,
    ) -> Result<EnvironmentDescribeResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("environment.describe", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let result = EnvironmentDescribeResult {
            descriptor: self.current_descriptor()?,
        };
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn session_attach(
        &self,
        _params: eip::SessionAttachParams,
    ) -> Result<eip::SessionOpenResult, EIPError> {
        Ok(eip::SessionOpenResult {
            descriptor: self.current_descriptor()?,
        })
    }

    async fn session_detach(
        &self,
        _params: eip::SessionDetachParams,
    ) -> Result<eip::SessionDetachResult, EIPError> {
        let _cleanup = self.cleanup.lock().await;
        self.detach_route().await?;
        let mut state = self.session.state();
        state.owner = None;
        state.last_activity = Instant::now();
        Ok(eip::SessionDetachResult { detached: true })
    }

    async fn session_keepalive(
        &self,
        _params: eip::SessionKeepaliveParams,
    ) -> Result<eip::SessionKeepaliveResult, EIPError> {
        Ok(eip::SessionKeepaliveResult { alive: true })
    }

    async fn egress_update(
        &self,
        params: eip::EgressUpdateParams,
    ) -> Result<eip::EgressUpdateResult, EIPError> {
        #[cfg(target_os = "linux")]
        if self.descriptor.egress.is_some()
            && let Some(remote) = &self.remote
        {
            return remote
                .update(params)
                .map(|egress| eip::EgressUpdateResult { egress })
                .map_err(execution::policy_error);
        }
        #[cfg(not(target_os = "linux"))]
        let _ = params;
        Err(protocol_error(
            ErrorType::Unsupported,
            "Session has no egress policy",
        ))
    }

    async fn session_close(
        &self,
        _params: SessionCloseParams,
    ) -> Result<SessionCloseResult, EIPError> {
        if !self.close(Duration::from_secs(10)).await {
            return Err(protocol_error(
                ErrorType::InternalError,
                "session cleanup is incomplete",
            ));
        }
        Ok(SessionCloseResult { closed: true })
    }

    async fn file_open_reader(
        &self,
        params: eip::FileReaderOpenParams,
    ) -> Result<eip::FileReaderOpenResult, EIPError> {
        let _work = self
            .session
            .admit_work()
            .ok_or_else(|| protocol_error(ErrorType::NotReady, "session is not initialized"))?;
        self.prepare_start_history("file.open_reader", &params.context)
            .await?;
        let operation = self
            .begin_record("file.open_reader", &params.context, &params)
            .await?;
        let operation = match operation {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let filesystem = self.filesystem.clone();
        let generation = TRANSFER_ROUTE_GENERATION.with(|generation| *generation);
        let result = self
            .transfers
            .open_reader_for(&filesystem, &params, generation)
            .map_err(map_transfer_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_close_reader(
        &self,
        params: eip::FileReaderCloseParams,
    ) -> Result<eip::FileReaderCloseResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("file.close_reader", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let result = self
            .transfers
            .close_reader(&params.reader)
            .await
            .map_err(map_transfer_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_open_writer(
        &self,
        params: eip::FileWriterOpenParams,
    ) -> Result<eip::FileWriterOpenResult, EIPError> {
        let _work = self
            .session
            .admit_work()
            .ok_or_else(|| protocol_error(ErrorType::NotReady, "session is not initialized"))?;
        self.prepare_start_history("file.open_writer", &params.context)
            .await?;
        let operation = self
            .begin_record("file.open_writer", &params.context, &params)
            .await?;
        let operation = match operation {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let filesystem = self.filesystem.clone();
        let generation = TRANSFER_ROUTE_GENERATION.with(|generation| *generation);
        let result = self
            .transfers
            .open_writer_for(&filesystem, &params, generation, operation.deadline())
            .await
            .map_err(map_transfer_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_abort_writer(
        &self,
        params: eip::FileWriterAbortParams,
    ) -> Result<eip::FileWriterAbortResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("file.abort_writer", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let result = eip::FileWriterAbortResult {
            status: self
                .transfers
                .abort_writer(&params.writer)
                .await
                .map_err(map_transfer_error)?,
        };
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_commit_writer(
        &self,
        params: eip::FileWriterCommitParams,
    ) -> Result<eip::FileWriterCommitResult, EIPError> {
        let work = self
            .session
            .admit_work()
            .ok_or_else(|| protocol_error(ErrorType::NotReady, "session is not initialized"))?;
        let operation = match self
            .begin_record("file.commit_writer", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let (operation, receipt) = mutation_receipt(operation, "file.commit_writer")?;
        let commit = match self.transfers.prepare_commit(&params).await {
            Ok(commit) => commit,
            Err(error) => {
                return Err(mutation_failure(
                    operation,
                    "file.commit_writer",
                    map_transfer_error(error),
                ));
            }
        };
        let operation_id = params.context.operation_id.clone();
        let operations = self.operations.clone();
        let commit_operation_id = operation_id.clone();
        let owned = self
            .operations
            .spawn_owned(operation_id.clone(), async move {
                let committed = match commit.execute(operations, commit_operation_id).await {
                    Ok(committed) => committed,
                    Err(error) => {
                        return Err(mutation_failure(
                            operation,
                            "file.commit_writer",
                            map_transfer_error(error),
                        ));
                    }
                };
                let result = eip::FileWriterCommitResult {
                    info: committed.info,
                    transferred_bytes: committed.transferred_bytes,
                    transfer_digest: committed.transfer_digest,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            });
        drop(work);
        self.await_owned_operation(&operation_id, owned).await
    }

    async fn file_stat(
        &self,
        params: eip::FileStatParams,
    ) -> Result<eip::FileStatResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("file.stat", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let resources = self.resources.clone();
        let filesystem = self.filesystem.clone();
        let call = params.clone();
        let result = tokio::task::spawn_blocking(move || resources.stat(&filesystem, &call))
            .await
            .map_err(|_| protocol_error(ErrorType::InternalError, "resource worker failed"))?
            .map_err(map_resource_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_read_text(
        &self,
        params: eip::FileReadTextParams,
    ) -> Result<eip::FileReadTextResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("file.read_text", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let resources = self.resources.clone();
        let filesystem = self.filesystem.clone();
        let call = params.clone();
        let result = tokio::task::spawn_blocking(move || resources.read_text(&filesystem, &call))
            .await
            .map_err(|_| protocol_error(ErrorType::InternalError, "resource worker failed"))?
            .map_err(map_resource_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_discover_documents(
        &self,
        params: eip::FileDiscoverDocumentsParams,
    ) -> Result<eip::FileDiscoverDocumentsResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("file.discover_documents", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let resources = self.page_resources();
        let filesystem = self.filesystem.clone();
        let call = params.clone();
        let result =
            tokio::task::spawn_blocking(move || resources.discover_documents(&filesystem, &call))
                .await
                .map_err(|_| protocol_error(ErrorType::InternalError, "resource worker failed"))?
                .map_err(map_resource_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_list(
        &self,
        params: eip::FileListParams,
    ) -> Result<eip::FileListResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("file.list", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let resources = self.page_resources();
        let filesystem = self.filesystem.clone();
        let call = params.clone();
        let result = tokio::task::spawn_blocking(move || resources.list(&filesystem, &call))
            .await
            .map_err(|_| protocol_error(ErrorType::InternalError, "resource worker failed"))?
            .map_err(map_resource_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_tree(
        &self,
        params: eip::FileTreeParams,
    ) -> Result<eip::FileTreeResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("file.tree", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let resources = self.page_resources();
        let filesystem = self.filesystem.clone();
        let call = params.clone();
        let result = tokio::task::spawn_blocking(move || resources.tree(&filesystem, &call))
            .await
            .map_err(|_| protocol_error(ErrorType::InternalError, "resource worker failed"))?
            .map_err(map_resource_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_find(
        &self,
        params: eip::FileFindParams,
    ) -> Result<eip::FileFindResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("file.find", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let resources = self.page_resources();
        let filesystem = self.filesystem.clone();
        let call = params.clone();
        let result = tokio::task::spawn_blocking(move || resources.find(&filesystem, &call))
            .await
            .map_err(|_| protocol_error(ErrorType::InternalError, "resource worker failed"))?
            .map_err(map_resource_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_search(
        &self,
        params: eip::FileSearchParams,
    ) -> Result<eip::FileSearchResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("file.search", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let resources = self.page_resources();
        let filesystem = self.filesystem.clone();
        let call = params.clone();
        let result = tokio::task::spawn_blocking(move || resources.search(&filesystem, &call))
            .await
            .map_err(|_| protocol_error(ErrorType::InternalError, "resource worker failed"))?
            .map_err(map_resource_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn file_write_text(
        &self,
        params: eip::FileWriteTextParams,
    ) -> Result<eip::FileWriteTextResult, EIPError> {
        self.ensure_ready()?;
        let (work, operation) = self
            .admit_owned_record("file.write_text", &params.context, &params)
            .await?;
        let operation = match operation {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let (operation, receipt) = mutation_receipt(operation, "file.write_text")?;
        let operation_id = params.context.operation_id.clone();
        let resources = self.resources.clone();
        let filesystem = self.filesystem.clone();
        let owned = self
            .operations
            .spawn_owned(operation_id.clone(), async move {
                let write =
                    tokio::task::spawn_blocking(move || resources.write_text(&filesystem, &params))
                        .await;
                let (info, bytes_written) = match write {
                    Ok(Ok(result)) => result,
                    Ok(Err(error)) => {
                        return Err(mutation_failure(
                            operation,
                            "file.write_text",
                            map_resource_error(error),
                        ));
                    }
                    Err(_) => {
                        return Err(mutation_failure(
                            operation,
                            "file.write_text",
                            protocol_error(ErrorType::InternalError, "resource worker failed"),
                        ));
                    }
                };
                let result = eip::FileWriteTextResult {
                    info,
                    bytes_written,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            });
        drop(work);
        self.await_owned_operation(&operation_id, owned).await
    }

    async fn file_mkdir(
        &self,
        params: eip::FileMkdirParams,
    ) -> Result<eip::FileMkdirResult, EIPError> {
        self.ensure_ready()?;
        let (work, operation) = self
            .admit_owned_record("file.mkdir", &params.context, &params)
            .await?;
        let operation = match operation {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let (operation, receipt) = mutation_receipt(operation, "file.mkdir")?;
        let operation_id = params.context.operation_id.clone();
        let resources = self.resources.clone();
        let filesystem = self.filesystem.clone();
        let owned = self
            .operations
            .spawn_owned(operation_id.clone(), async move {
                let mkdir =
                    tokio::task::spawn_blocking(move || resources.mkdir(&filesystem, &params))
                        .await;
                let (info, created_directories) = match mkdir {
                    Ok(Ok(result)) => result,
                    Ok(Err(error)) => {
                        return Err(mutation_failure(
                            operation,
                            "file.mkdir",
                            map_resource_error(error),
                        ));
                    }
                    Err(_) => {
                        return Err(mutation_failure(
                            operation,
                            "file.mkdir",
                            protocol_error(ErrorType::InternalError, "resource worker failed"),
                        ));
                    }
                };
                let result = eip::FileMkdirResult {
                    info,
                    created_directories,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            });
        drop(work);
        self.await_owned_operation(&operation_id, owned).await
    }

    async fn file_patch_text(
        &self,
        params: eip::FilePatchTextParams,
    ) -> Result<eip::FilePatchTextResult, EIPError> {
        self.ensure_ready()?;
        let (work, operation) = self
            .admit_owned_record("file.patch_text", &params.context, &params)
            .await?;
        let operation = match operation {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let (operation, receipt) = mutation_receipt(operation, "file.patch_text")?;
        let operation_id = params.context.operation_id.clone();
        let resources = self.resources.clone();
        let filesystem = self.filesystem.clone();
        let owned = self
            .operations
            .spawn_owned(operation_id.clone(), async move {
                let patch =
                    tokio::task::spawn_blocking(move || resources.patch_text(&filesystem, &params))
                        .await;
                let (info, hunks_applied) = match patch {
                    Ok(Ok(result)) => result,
                    Ok(Err(error)) => {
                        return Err(mutation_failure(
                            operation,
                            "file.patch_text",
                            map_resource_error(error),
                        ));
                    }
                    Err(_) => {
                        return Err(mutation_failure(
                            operation,
                            "file.patch_text",
                            protocol_error(ErrorType::InternalError, "resource worker failed"),
                        ));
                    }
                };
                let result = eip::FilePatchTextResult {
                    info,
                    hunks_applied,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            });
        drop(work);
        self.await_owned_operation(&operation_id, owned).await
    }

    async fn file_copy(
        &self,
        params: eip::FileCopyParams,
    ) -> Result<eip::FileCopyResult, EIPError> {
        self.ensure_ready()?;
        let (work, operation) = self
            .admit_owned_record("file.copy", &params.context, &params)
            .await?;
        let operation = match operation {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let (operation, receipt) = mutation_receipt(operation, "file.copy")?;
        let operation_id = params.context.operation_id.clone();
        let resources = self.resources.clone();
        let filesystem = self.filesystem.clone();
        let owned = self
            .operations
            .spawn_owned(operation_id.clone(), async move {
                let copy =
                    tokio::task::spawn_blocking(move || resources.copy(&filesystem, &params)).await;
                let (destination, bytes_copied) = match copy {
                    Ok(Ok(result)) => result,
                    Ok(Err(error)) => {
                        return Err(mutation_failure(
                            operation,
                            "file.copy",
                            map_resource_error(error),
                        ));
                    }
                    Err(_) => {
                        return Err(mutation_failure(
                            operation,
                            "file.copy",
                            protocol_error(ErrorType::InternalError, "resource worker failed"),
                        ));
                    }
                };
                let result = eip::FileCopyResult {
                    destination,
                    bytes_copied,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            });
        drop(work);
        self.await_owned_operation(&operation_id, owned).await
    }

    async fn file_move(
        &self,
        params: eip::FileMoveParams,
    ) -> Result<eip::FileMoveResult, EIPError> {
        self.ensure_ready()?;
        let (work, operation) = self
            .admit_owned_record("file.move", &params.context, &params)
            .await?;
        let operation = match operation {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let (operation, receipt) = mutation_receipt(operation, "file.move")?;
        let operation_id = params.context.operation_id.clone();
        let resources = self.resources.clone();
        let filesystem = self.filesystem.clone();
        let owned = self
            .operations
            .spawn_owned(operation_id.clone(), async move {
                let moved =
                    tokio::task::spawn_blocking(move || resources.move_path(&filesystem, &params))
                        .await;
                let destination = match moved {
                    Ok(Ok(result)) => result,
                    Ok(Err(error)) => {
                        return Err(mutation_failure(
                            operation,
                            "file.move",
                            map_resource_error(error),
                        ));
                    }
                    Err(_) => {
                        return Err(mutation_failure(
                            operation,
                            "file.move",
                            protocol_error(ErrorType::InternalError, "resource worker failed"),
                        ));
                    }
                };
                let result = eip::FileMoveResult {
                    destination,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            });
        drop(work);
        self.await_owned_operation(&operation_id, owned).await
    }

    async fn file_remove(
        &self,
        params: eip::FileRemoveParams,
    ) -> Result<eip::FileRemoveResult, EIPError> {
        self.ensure_ready()?;
        let (work, operation) = self
            .admit_owned_record("file.remove", &params.context, &params)
            .await?;
        let operation = match operation {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let (operation, receipt) = mutation_receipt(operation, "file.remove")?;
        let operation_id = params.context.operation_id.clone();
        let resources = self.resources.clone();
        let filesystem = self.filesystem.clone();
        let owned = self
            .operations
            .spawn_owned(operation_id.clone(), async move {
                let removed =
                    tokio::task::spawn_blocking(move || resources.remove(&filesystem, &params))
                        .await;
                let removed_entries = match removed {
                    Ok(Ok(result)) => result,
                    Ok(Err(error)) => {
                        return Err(mutation_failure(
                            operation,
                            "file.remove",
                            map_resource_error(error),
                        ));
                    }
                    Err(_) => {
                        return Err(mutation_failure(
                            operation,
                            "file.remove",
                            protocol_error(ErrorType::InternalError, "resource worker failed"),
                        ));
                    }
                };
                let result = eip::FileRemoveResult {
                    removed_entries,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            });
        drop(work);
        self.await_owned_operation(&operation_id, owned).await
    }

    async fn operation_cancel(
        &self,
        params: eip::OperationCancelParams,
    ) -> Result<eip::OperationCancelResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("operation.cancel", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let deadline = operation.deadline();
        Self::check_deadline(deadline)?;
        let mut status = self.operations.cancel(&params.target_operation_id);
        if status == eip::OperationCancelStatus::NotFound {
            match self
                .operations
                .wait_for_admission(
                    &params.target_operation_id,
                    deadline,
                    self.subscribe_closed(),
                )
                .await
            {
                PendingAdmissionWait::Admitted => {
                    Self::check_deadline(deadline)?;
                    status = self.operations.cancel(&params.target_operation_id);
                }
                PendingAdmissionWait::Removed => {}
                PendingAdmissionWait::TimedOut => {
                    return Err(protocol_error(
                        ErrorType::Timeout,
                        "operation cancel deadline expired before target admission",
                    ));
                }
                PendingAdmissionWait::Closed => {
                    return Err(protocol_error(
                        ErrorType::NotReady,
                        "session closed before target operation admission",
                    ));
                }
            }
        }
        let result = eip::OperationCancelResult { status };
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn receipt_get(
        &self,
        params: eip::ReceiptGetParams,
    ) -> Result<eip::ReceiptGetResult, EIPError> {
        self.ensure_ready()?;
        // Snapshot the target before this observation competes for ledger capacity. The
        // target may itself be reclaimable reconciliation evidence.
        let receipt = self.operations.receipt_by_operation(&params.operation_id);
        let operation = match self
            .begin_record("receipt.get", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let receipt = receipt
            .ok_or_else(|| protocol_error(ErrorType::NotFoundOrDenied, "receipt was not found"))?;
        let result = eip::ReceiptGetResult { receipt };
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn output_read(
        &self,
        params: eip::OutputReadParams,
    ) -> Result<eip::OutputReadResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("output.read", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        // The worker also needs time to relay an empty page back to the broker.
        let response_headroom = if RELAY_DEADLINE.try_with(|_| ()).is_ok() {
            50
        } else {
            25
        };
        let result = self
            .retention
            .read(
                &params,
                operation.deadline(),
                Duration::from_millis(response_headroom),
                RESPONSE_BUDGET.try_with(|limit| *limit).ok(),
            )
            .await
            .map_err(map_retention_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn output_release(
        &self,
        params: eip::OutputReleaseParams,
    ) -> Result<eip::OutputReleaseResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("output.release", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let (operation, receipt) = mutation_receipt(operation, "output.release")?;
        let released = match self.retention.release_reference(&params.reference).await {
            Ok(released) => released,
            Err(error) => {
                return Err(mutation_failure(
                    operation,
                    "output.release",
                    map_retention_error(error),
                ));
            }
        };
        if released {
            self.operations
                .release_selector("output", &params.reference.0);
        }
        let result = eip::OutputReleaseResult {
            released,
            receipt: receipt.clone(),
        };
        operation
            .finish(&result, Some(receipt))
            .map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn port_inspect(
        &self,
        params: eip::PortInspectParams,
    ) -> Result<eip::PortInspectResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("port.inspect", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let deadline = operation.deadline();
        Self::check_deadline(deadline)?;
        let observation = inspect_port(&params.target, deadline).await;
        Self::check_deadline(deadline)?;
        let result = eip::PortInspectResult { observation };
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn port_wait(
        &self,
        params: eip::PortWaitParams,
    ) -> Result<eip::PortWaitResult, EIPError> {
        self.ensure_ready()?;
        params.context.timeout_ms.ok_or_else(|| {
            protocol_error(
                ErrorType::InvalidParams,
                "port.wait requires a finite context deadline",
            )
        })?;
        let operation = match self
            .begin_record("port.wait", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let deadline = operation.deadline();
        let wait = async {
            loop {
                Self::check_deadline(deadline)?;
                let observation = inspect_port(&params.target, deadline).await;
                Self::check_deadline(deadline)?;
                let desired = match params.desired_status {
                    eip::DesiredPortStatus::Listening => eip::PortStatus::Listening,
                    eip::DesiredPortStatus::NotListening => eip::PortStatus::NotListening,
                };
                if observation.status == desired {
                    break Ok(eip::PortWaitResult { observation });
                }
                let remaining = deadline.saturating_duration_since(Instant::now());
                tokio::time::sleep(remaining.min(Duration::from_millis(25))).await;
            }
        };
        let result = tokio::select! {
            biased;
            () = operation.cancelled() => return Err(protocol_error(ErrorType::Cancelled, "port wait was cancelled")),
            result = wait => result?,
        };
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn process_start(
        &self,
        params: eip::ProcessStartParams,
    ) -> Result<eip::ProcessStartResult, EIPError> {
        self.ensure_ready()?;
        self.prepare_start_history("process.start", &params.context)
            .await?;
        let execution = self.execution_manager()?;
        let filesystem = self.filesystem.clone();
        let operation = self
            .begin_record("process.start", &params.context, &params)
            .await?;
        let operation = match operation {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
        let request =
            crate::execution::worker::request_environment(&params.request).map_err(|()| {
                protocol_error(
                    ErrorType::InvalidParams,
                    "command cannot override egress environment variables",
                )
            })?;
        #[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "windows")))]
        let request = std::borrow::Cow::Borrowed(&params.request);
        let request = request.into_owned();
        let execution = execution.clone();
        let operations = self.operations.clone();
        let operation_id = params.context.operation_id.clone();
        // Own start confirmation independently of the response waiter.
        let (operation, _) =
            mutation_receipt_at(operation, "process.start", ReceiptStage::Accepted)?;
        let owned = self
            .operations
            .spawn_owned(operation_id.clone(), async move {
                let started = match execution
                    .start(&filesystem, &request, true, || {
                        match operations.interruption(&params.context.operation_id) {
                            Some(OperationInterruption::Cancelled) => {
                                return Err(ProcessError::PreDispatchCancelled);
                            }
                            Some(OperationInterruption::TimedOut) => {
                                return Err(ProcessError::PreDispatchTimeout);
                            }
                            None => {}
                        }
                        Ok(())
                    })
                    .await
                {
                    Ok(started) => started,
                    Err(StartFailure { error, started }) => {
                        let mapped = started.as_ref().map_or_else(
                            || map_process_error(error),
                            |started| map_initial_stdin_failure(error, started, &execution, true),
                        );
                        return Err(
                            if matches!(
                                error,
                                ProcessError::PreDispatchCancelled
                                    | ProcessError::PreDispatchTimeout
                            ) && started.is_none()
                            {
                                mutation_pre_dispatch_failure(operation, "process.start", mapped)
                            } else {
                                mutation_failure(operation, "process.start", mapped)
                            },
                        );
                    }
                };
                if let Some(interruption) = operations.interruption(&params.context.operation_id) {
                    return Err(mutation_failure(
                        operation,
                        "process.start",
                        interrupted_background_start(&execution, &started, interruption).await,
                    ));
                }
                let (operation, receipt) =
                    mutation_receipt_at(operation, "process.start", ReceiptStage::ExecConfirmed)?;
                let process = match started.info(&execution) {
                    Ok(process) => process,
                    Err(error) => {
                        return Err(mutation_failure(
                            operation,
                            "process.start",
                            map_process_error(error),
                        ));
                    }
                };
                let result = eip::ProcessStartResult {
                    process,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            });
        self.await_owned_operation(&operation_id, owned).await
    }

    async fn process_resolve_start(
        &self,
        params: eip::ProcessResolveStartParams,
    ) -> Result<eip::ProcessStartResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("process.resolve_start", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let value = self
            .operations
            .resolve("process.start", &params.target_operation_id)
            .map_err(|error| match error {
                LedgerError::TerminalFailure => {
                    let mut error = protocol_error(
                        ErrorType::UnknownOutcome,
                        "process start evidence is unavailable",
                    );
                    error.data.retry_hint = RetryHint::ReconcileFirst;
                    error.data.dispatch_stage = DispatchStage::Unknown;
                    error
                }
                error => map_ledger_error(error),
            })??;
        let mut result: eip::ProcessStartResult = self.decode_replay(value)?;
        result.process = self
            .execution_manager()?
            .inspect(&result.process.handle)
            .map_err(map_process_error)?;
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn process_inspect(
        &self,
        params: eip::ProcessInspectParams,
    ) -> Result<eip::ProcessInspectResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("process.inspect", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let result = eip::ProcessInspectResult {
            process: self
                .execution_manager()?
                .inspect(&params.handle)
                .map_err(map_process_error)?,
        };
        operation.finish(&result, None).map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn process_wait(
        &self,
        params: eip::ProcessWaitParams,
    ) -> Result<eip::ProcessWaitResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("process.wait", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let execution = self.execution_manager()?;
        let pinned = execution
            .pin_wait(&params.handle)
            .map_err(map_process_error)?;
        let process = tokio::select! {
            biased;
            () = operation.cancelled() => return Err(protocol_error(ErrorType::Cancelled, "process wait was cancelled")),
            result = execution.wait_started(&pinned.started, params.condition, operation.deadline()) => result.map_err(map_process_error)?,
        };
        let result = eip::ProcessWaitResult { process };
        operation.finish(&result, None).map_err(map_ledger_error)?;
        PROCESS_WAIT_PIN.with(|pin| *pin.borrow_mut() = Some(pinned));
        Ok(result)
    }

    async fn process_write_stdin(
        &self,
        params: eip::ProcessWriteStdinParams,
    ) -> Result<eip::ProcessWriteStdinResult, EIPError> {
        const METHOD: &str = "process.write_stdin";
        self.ensure_ready()?;
        let operation = match self.begin_record(METHOD, &params.context, &params).await? {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let operation_id = params.context.operation_id.clone();
        self.run_owned_control(
            METHOD,
            &operation_id,
            operation,
            |execution, deadline, operation| async move {
                let (accepted_bytes, stdin_open) = match execution
                    .write_stdin(
                        &params.handle,
                        &params.data,
                        params.close_after_write,
                        deadline,
                    )
                    .await
                {
                    Ok(result) => result,
                    Err(error) => {
                        let mapped = map_process_error(error);
                        return Err(if error == ProcessError::PreDispatchTimeout {
                            mutation_pre_dispatch_failure(operation, METHOD, mapped)
                        } else {
                            mutation_failure(operation, METHOD, mapped)
                        });
                    }
                };
                let (operation, receipt) =
                    mutation_receipt_at(operation, METHOD, ReceiptStage::Completed)?;
                let result = eip::ProcessWriteStdinResult {
                    accepted_bytes,
                    stdin_open,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            },
        )
        .await
    }

    async fn process_close_stdin(
        &self,
        params: eip::ProcessCloseStdinParams,
    ) -> Result<eip::ProcessCloseStdinResult, EIPError> {
        const METHOD: &str = "process.close_stdin";
        self.ensure_ready()?;
        let operation = match self.begin_record(METHOD, &params.context, &params).await? {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let operation_id = params.context.operation_id.clone();
        self.run_owned_control(
            METHOD,
            &operation_id,
            operation,
            |execution, deadline, operation| async move {
                let () = match execution.close_stdin(&params.handle, deadline).await {
                    Ok(result) => result,
                    Err(error) => {
                        let mapped = map_process_error(error);
                        return Err(if error == ProcessError::PreDispatchTimeout {
                            mutation_pre_dispatch_failure(operation, METHOD, mapped)
                        } else {
                            mutation_failure(operation, METHOD, mapped)
                        });
                    }
                };
                let (operation, receipt) =
                    mutation_receipt_at(operation, METHOD, ReceiptStage::Completed)?;
                let result = eip::ProcessCloseStdinResult {
                    stdin_open: false,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            },
        )
        .await
    }

    async fn process_signal(
        &self,
        params: eip::ProcessSignalParams,
    ) -> Result<eip::ProcessSignalResult, EIPError> {
        const METHOD: &str = "process.signal";
        self.ensure_ready()?;
        let operation = match self.begin_record(METHOD, &params.context, &params).await? {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let operation_id = params.context.operation_id.clone();
        self.run_owned_control(
            METHOD,
            &operation_id,
            operation,
            |execution, deadline, operation| async move {
                let (accepted, process) = match execution
                    .signal(&params.handle, params.signal, deadline)
                    .await
                {
                    Ok(result) => result,
                    Err(error) => {
                        let mapped = map_process_error(error);
                        return Err(if error == ProcessError::PreDispatchTimeout {
                            mutation_pre_dispatch_failure(operation, METHOD, mapped)
                        } else {
                            mutation_failure(operation, METHOD, mapped)
                        });
                    }
                };
                let (operation, receipt) =
                    mutation_receipt_at(operation, METHOD, ReceiptStage::Dispatched)?;
                let result = eip::ProcessSignalResult {
                    accepted,
                    process,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            },
        )
        .await
    }

    async fn process_kill(
        &self,
        params: eip::ProcessKillParams,
    ) -> Result<eip::ProcessKillResult, EIPError> {
        const METHOD: &str = "process.kill";
        self.ensure_ready()?;
        let operation = match self.begin_record(METHOD, &params.context, &params).await? {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let operation_id = params.context.operation_id.clone();
        self.run_owned_control(
            METHOD,
            &operation_id,
            operation,
            |execution, deadline, operation| async move {
                let process = match execution
                    .kill(
                        &params.handle,
                        crate::supervisor::StopReason::Kill,
                        deadline,
                    )
                    .await
                {
                    Ok(result) => result,
                    Err(error) => {
                        let mapped = execution.inspect(&params.handle).map_or_else(
                            |_| map_process_error(error),
                            |process| map_process_error_with_evidence(error, &process),
                        );
                        return Err(if error == ProcessError::PreDispatchTimeout {
                            mutation_pre_dispatch_failure(operation, METHOD, mapped)
                        } else {
                            mutation_failure(operation, METHOD, mapped)
                        });
                    }
                };
                let (operation, receipt) =
                    mutation_receipt_at(operation, METHOD, ReceiptStage::Completed)?;
                let result = eip::ProcessKillResult {
                    process,
                    receipt: receipt.clone(),
                };
                operation
                    .finish(&result, Some(receipt))
                    .map_err(map_ledger_error)?;
                Ok(result)
            },
        )
        .await
    }

    async fn process_release(
        &self,
        params: eip::ProcessReleaseParams,
    ) -> Result<eip::ProcessReleaseResult, EIPError> {
        self.ensure_ready()?;
        let operation = match self
            .begin_record("process.release", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let released = match self.execution_manager()?.release(&params.handle) {
            Ok(released) => released,
            Err(error) => {
                return Err(mutation_failure(
                    operation,
                    "process.release",
                    map_process_error(error),
                ));
            }
        };
        if released {
            self.operations
                .release_selector("process", &params.handle.0);
        }
        let (operation, receipt) = mutation_receipt(operation, "process.release")?;
        let result = eip::ProcessReleaseResult {
            released,
            receipt: receipt.clone(),
        };
        operation
            .finish(&result, Some(receipt))
            .map_err(map_ledger_error)?;
        Ok(result)
    }

    async fn shell_exec(
        &self,
        params: eip::ShellExecParams,
    ) -> Result<eip::ShellExecResult, EIPError> {
        self.ensure_ready()?;
        self.prepare_start_history("shell.exec", &params.context)
            .await?;
        let operation = match self
            .begin_record("shell.exec", &params.context, &params)
            .await?
        {
            BeginOutcome::Replay(value) => return self.decode_replay(value),
            BeginOutcome::ReplayFailure(error) => return Err(*error),
            BeginOutcome::New(operation) => operation,
        };
        let execution = self.execution_manager()?.clone();
        let filesystem = self.filesystem.clone();
        let hard_deadline = operation.deadline();
        let session = self.session.clone();
        #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
        let request =
            crate::execution::worker::request_environment(&params.request).map_err(|()| {
                protocol_error(
                    ErrorType::InvalidParams,
                    "command cannot override egress environment variables",
                )
            })?;
        #[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "windows")))]
        let request = std::borrow::Cow::Borrowed(&params.request);
        let request = request.into_owned();
        let operations = self.operations.clone();
        let operation_id = params.context.operation_id.clone();
        let (operation, _) = mutation_receipt_at(operation, "shell.exec", ReceiptStage::Accepted)?;
        let owned = self
            .operations
            .spawn_owned(operation_id.clone(), async move {
                let started = match execution
                    .start(&filesystem, &request, true, || {
                        match operations.interruption(&params.context.operation_id) {
                            Some(OperationInterruption::Cancelled) => {
                                return Err(ProcessError::PreDispatchCancelled);
                            }
                            Some(OperationInterruption::TimedOut) => {
                                return Err(ProcessError::PreDispatchTimeout);
                            }
                            None => {}
                        }
                        Ok(())
                    })
                    .await
                {
                    Ok(started) => started,
                    Err(StartFailure { error, started }) => {
                        let mapped = started.as_ref().map_or_else(
                            || map_process_error(error),
                            |started| map_initial_stdin_failure(error, started, &execution, false),
                        );
                        return Err(
                            if matches!(
                                error,
                                ProcessError::PreDispatchCancelled
                                    | ProcessError::PreDispatchTimeout
                            ) && started.is_none()
                            {
                                mutation_pre_dispatch_failure(operation, "shell.exec", mapped)
                            } else {
                                mutation_failure(operation, "shell.exec", mapped)
                            },
                        );
                    }
                };
                let (observation, stop_reason) = tokio::select! {
                    biased;
                    result = execution.wait_started(&started, eip::ProcessWaitCondition::TreeCleaned, hard_deadline) => {
                        (result, crate::supervisor::StopReason::Timeout)
                    }
                    () = operation.cancelled() => {
                        let reason = session.state().close_cause.map_or(
                            crate::supervisor::StopReason::Cancelled, CloseCause::stop_reason,
                        );
                        (Err(ProcessError::Timeout), reason)
                    }
                };
                let process = match observation {
                    Ok(process) => process,
                    Err(ProcessError::Timeout) => match execution
                        .interrupt_started(&started, stop_reason, Instant::now() + Duration::from_secs(3))
                        .await
                    {
                        Ok(process) => process,
                        Err(error) => return Err(mutation_failure(
                            operation, "shell.exec", map_started_process_error(error, &started, &execution),
                        )),
                    },
                    Err(error) => {
                        execution.release_started(&started);
                        return Err(mutation_failure(operation, "shell.exec", map_process_error(error)));
                    }
                };
                if process.status.termination_reason == Some(eip::TerminationReason::BackendLost) {
                    let release = execution.prepare_started_release(&started);
                    let error = if release.is_some() {
                        map_process_error_with_output_evidence(
                            ProcessError::UnknownOutcome,
                            &process,
                        )
                    } else {
                        map_process_error_with_evidence(ProcessError::UnknownOutcome, &process)
                    };
                    if let Some(release) = release {
                        release.preserve_output();
                    }
                    return Err(mutation_failure(operation, "shell.exec", error));
                }
                if process.status.termination_reason == Some(eip::TerminationReason::OutputLimit) {
                    let release = execution.prepare_started_release(&started);
                    let error = if release.is_some() {
                        map_process_error_with_output_evidence(ProcessError::OutputLimit, &process)
                    } else {
                        map_process_error_with_evidence(ProcessError::OutputLimit, &process)
                    };
                    if let Some(release) = release {
                        release.preserve_output();
                    }
                    return Err(mutation_failure(operation, "shell.exec", error));
                }
                let outcome = match process.status.phase {
                    eip::ProcessPhase::TimedOut => ReceiptOutcome::TimedOut,
                    eip::ProcessPhase::Cancelled => ReceiptOutcome::Cancelled,
                    eip::ProcessPhase::Failed => ReceiptOutcome::Failed,
                    _ => ReceiptOutcome::Succeeded,
                };
                let (operation, mut receipt) =
                    mutation_receipt_at(operation, "shell.exec", ReceiptStage::Completed)?;
                receipt.outcome = Some(outcome);
                let mut output = process.output;
                if outcome == ReceiptOutcome::Succeeded {
                    started.add_previews(&mut output);
                }
                let result = eip::ShellExecResult {
                    status: process.status,
                    output,
                    receipt: receipt.clone(),
                };
                let pending_release = execution.prepare_started_release(&started);
                if let Err(error) = operation.finish(&result, Some(receipt)) {
                    return Err(map_ledger_error(error));
                }
                if let Some(release) = pending_release {
                    release.preserve_output();
                }
                Ok(result)
            });
        self.await_owned_operation(&operation_id, owned).await
    }
}

#[allow(clippy::result_large_err)]
fn mutation_pre_dispatch_failure(
    operation: OperationLease,
    method: &str,
    mut error: EIPError,
) -> EIPError {
    let outcome = match error.data.error_type {
        ErrorType::Cancelled => ReceiptOutcome::Cancelled,
        ErrorType::Timeout => ReceiptOutcome::TimedOut,
        _ => ReceiptOutcome::Failed,
    };
    if let Ok(receipt) = operation.receipt(method, ReceiptStage::Accepted, Some(outcome)) {
        error.data.dispatch_stage = DispatchStage::PreDispatch;
        error.data.operation_id = Some(receipt.operation_id.clone());
        error.data.device_id = Some(receipt.device_id.clone());
        error.data.session_id = Some(receipt.session_id.clone());
        error.data.generation = Some(receipt.generation);
        error.data.receipt = Some(receipt.clone());
        operation.finish_failure(receipt, error.clone());
    }
    error
}

#[allow(clippy::result_large_err)]
fn mutation_failure(operation: OperationLease, method: &str, mut error: EIPError) -> EIPError {
    let (stage, outcome) = match error.data.error_type {
        ErrorType::UnknownOutcome => (ReceiptStage::Unknown, ReceiptOutcome::Unknown),
        ErrorType::Cancelled => (ReceiptStage::Completed, ReceiptOutcome::Cancelled),
        ErrorType::Timeout => (ReceiptStage::Completed, ReceiptOutcome::TimedOut),
        _ => (ReceiptStage::Completed, ReceiptOutcome::Failed),
    };
    if let Ok(receipt) = operation.receipt(method, stage, Some(outcome)) {
        error.data.dispatch_stage = if stage == ReceiptStage::Unknown {
            DispatchStage::Unknown
        } else {
            DispatchStage::Completed
        };
        error.data.operation_id = Some(receipt.operation_id.clone());
        error.data.device_id = Some(receipt.device_id.clone());
        error.data.session_id = Some(receipt.session_id.clone());
        error.data.generation = Some(receipt.generation);
        error.data.receipt = Some(receipt.clone());
        operation.finish_failure(receipt, error.clone());
    }
    error
}

#[allow(clippy::result_large_err)]
fn mutation_receipt(
    operation: OperationLease,
    method: &str,
) -> Result<(OperationLease, eip::OperationReceipt), EIPError> {
    mutation_receipt_at(operation, method, ReceiptStage::Completed)
}

#[allow(clippy::result_large_err)]
fn mutation_receipt_at(
    mut operation: OperationLease,
    method: &str,
    stage: ReceiptStage,
) -> Result<(OperationLease, eip::OperationReceipt), EIPError> {
    let receipt = operation
        .receipt(method, stage, Some(ReceiptOutcome::Succeeded))
        .map_err(map_ledger_error)?;
    let mut unknown_receipt = receipt.clone();
    unknown_receipt.stage = ReceiptStage::Unknown;
    unknown_receipt.outcome = Some(ReceiptOutcome::Unknown);
    unknown_receipt.observed_at = chrono::Utc::now();
    let failure = unknown_mutation_error(
        &unknown_receipt,
        "mutation completion evidence became unavailable before terminal recording",
    );
    operation.preserve_failure_on_drop(unknown_receipt, failure);
    Ok((operation, receipt))
}

pub(crate) fn unknown_mutation_error(receipt: &eip::OperationReceipt, message: &str) -> EIPError {
    let mut failure = protocol_error(ErrorType::UnknownOutcome, message);
    failure.data.retry_hint = RetryHint::ReconcileFirst;
    failure.data.dispatch_stage = DispatchStage::Unknown;
    failure.data.operation_id = Some(receipt.operation_id.clone());
    failure.data.device_id = Some(receipt.device_id.clone());
    failure.data.session_id = Some(receipt.session_id.clone());
    failure.data.generation = Some(receipt.generation);
    failure.data.receipt = Some(receipt.clone());
    failure
}

#[allow(clippy::result_large_err)]
fn creates_transfer(method: &str) -> bool {
    matches!(
        method,
        "file.open_reader"
            | "file.open_writer"
            | "computer.observe"
            | "computer.zoom"
            | "computer.open_screen_stream"
    )
}

fn port_connect_error(ip: IpAddr, error: &io::Error) -> eip::PortStatus {
    use io::ErrorKind::{AddrNotAvailable, ConnectionRefused, Unsupported};

    if error.kind() == ConnectionRefused {
        return eip::PortStatus::NotListening;
    }
    if ip == IpAddr::V6(Ipv6Addr::LOCALHOST) {
        // An unavailable IPv6 loopback cannot host a TCP listener.
        #[cfg(unix)]
        let family_unavailable = matches!(
            error.raw_os_error(),
            Some(libc::EAFNOSUPPORT | libc::EPROTONOSUPPORT)
        );
        #[cfg(windows)]
        let family_unavailable = {
            use windows_sys::Win32::Networking::WinSock::{WSAEAFNOSUPPORT, WSAEPROTONOSUPPORT};
            matches!(
                error.raw_os_error(),
                Some(WSAEAFNOSUPPORT | WSAEPROTONOSUPPORT)
            )
        };
        #[cfg(not(any(unix, windows)))]
        let family_unavailable = false;

        if matches!(error.kind(), AddrNotAvailable | Unsupported) || family_unavailable {
            return eip::PortStatus::NotListening;
        }
    }
    eip::PortStatus::Unknown
}

async fn loopback_probe_status<F: Future<Output = eip::PortStatus>>(
    v4: F,
    v6: F,
) -> eip::PortStatus {
    use eip::PortStatus::{Listening, NotListening, Unknown};

    tokio::pin!(v4, v6);
    let (first, other) = tokio::select! {
        status = &mut v4 => (status, v6.as_mut()),
        status = &mut v6 => (status, v4.as_mut()),
    };
    if first == Listening {
        return Listening;
    }
    match other.await {
        Listening => Listening,
        NotListening if first == NotListening => NotListening,
        _ => Unknown,
    }
}

async fn inspect_port(target: &eip::PortTarget, deadline: Instant) -> eip::PortObservation {
    async fn connect(ip: IpAddr, port: u16, deadline: Instant) -> eip::PortStatus {
        let timeout = deadline
            .saturating_duration_since(Instant::now())
            .min(Duration::from_millis(100));
        if timeout.is_zero() {
            return eip::PortStatus::Unknown;
        }
        match tokio::time::timeout(
            timeout,
            tokio::net::TcpStream::connect(SocketAddr::new(ip, port)),
        )
        .await
        {
            Ok(Ok(_)) => eip::PortStatus::Listening,
            Ok(Err(error)) => port_connect_error(ip, &error),
            Err(_) => eip::PortStatus::Unknown,
        }
    }

    #[cfg(windows)]
    fn no_loopback_listener(port: u16) -> bool {
        use std::mem::{offset_of, size_of};
        use windows_sys::Win32::{
            Foundation::ERROR_INSUFFICIENT_BUFFER,
            NetworkManagement::IpHelper::{
                GetTcp6Table2, GetTcpTable2, MIB_TCP_STATE_LISTEN, MIB_TCP6ROW2, MIB_TCP6TABLE2,
                MIB_TCPROW2, MIB_TCPTABLE2,
            },
        };

        macro_rules! has_listener {
            ($api:ident, $table:ty, $row:ty, $matches:expr) => {{
                (|| {
                    let mut size = 0;
                    if unsafe { $api(std::ptr::null_mut(), &mut size, 0) }
                        != ERROR_INSUFFICIENT_BUFFER
                        || !(4..=4 * 1024 * 1024).contains(&size)
                    {
                        return None;
                    }
                    // IP Helper writes an aligned header followed by native rows.
                    let mut buffer = vec![0_u64; (size as usize).div_ceil(8)];
                    if unsafe { $api(buffer.as_mut_ptr().cast(), &mut size, 0) } != 0 {
                        return None;
                    }
                    let header = buffer.as_ptr().cast::<$table>();
                    let count = unsafe { (*header).dwNumEntries } as usize;
                    let offset = offset_of!($table, table);
                    if count > (size as usize).checked_sub(offset)? / size_of::<$row>() {
                        return None;
                    }
                    let rows = unsafe {
                        std::slice::from_raw_parts(
                            buffer.as_ptr().cast::<u8>().add(offset).cast::<$row>(),
                            count,
                        )
                    };
                    Some(rows.iter().any($matches))
                })()
            }};
        }

        let ipv4 = has_listener!(GetTcpTable2, MIB_TCPTABLE2, MIB_TCPROW2, |row| {
            let ip = Ipv4Addr::from(row.dwLocalAddr.to_ne_bytes());
            row.dwState == MIB_TCP_STATE_LISTEN as u32
                && u16::from_be(row.dwLocalPort as u16) == port
                && (ip == Ipv4Addr::LOCALHOST || ip.is_unspecified())
        });
        ipv4 == Some(false)
            && has_listener!(GetTcp6Table2, MIB_TCP6TABLE2, MIB_TCP6ROW2, |row| {
                let ip = Ipv6Addr::from(unsafe { row.LocalAddr.u.Byte });
                row.State == MIB_TCP_STATE_LISTEN
                    && u16::from_be(row.dwLocalPort as u16) == port
                    && (ip == Ipv6Addr::LOCALHOST
                        || ip.is_unspecified()
                        || ip.to_ipv4_mapped() == Some(Ipv4Addr::LOCALHOST))
            }) == Some(false)
    }

    async fn loopback(port: u16, deadline: Instant) -> eip::PortStatus {
        // A refused Windows loopback connect can take seconds. A successful
        // table lookup can establish absence quickly. A listed socket still
        // needs a connect from this worker to honor its network boundary.
        #[cfg(windows)]
        if Instant::now() < deadline && no_loopback_listener(port) {
            return if Instant::now() < deadline {
                eip::PortStatus::NotListening
            } else {
                eip::PortStatus::Unknown
            };
        }

        loopback_probe_status(
            connect(Ipv4Addr::LOCALHOST.into(), port, deadline),
            connect(Ipv6Addr::LOCALHOST.into(), port, deadline),
        )
        .await
    }

    let port = target.port as u16;
    let status = match target.address {
        eip::PortAddress::Loopback => loopback(port, deadline).await,
        eip::PortAddress::Any => connect(Ipv4Addr::UNSPECIFIED.into(), port, deadline).await,
    };
    eip::PortObservation {
        target: target.clone(),
        status,
        managed_process: None,
        observed_at: chrono::Utc::now(),
    }
}

pub(crate) fn map_resource_error(error: ResourceError) -> EIPError {
    let error = match error {
        ResourceError::PartialRemove {
            removed_entries,
            cause,
        } => {
            let mut mapped = map_resource_error(*cause);
            mapped.data.emitted_items = Some(removed_entries);
            mapped.data.retry_hint = RetryHint::ReconcileFirst;
            return mapped;
        }
        error => error,
    };
    let (error_type, message, retry_hint) = match error {
        ResourceError::InvalidInput { field, reason } => {
            let mut mapped =
                protocol_error(ErrorType::InvalidParams, "invalid resource operation input");
            mapped.data.field = Some(field.to_owned());
            mapped.data.safe_detail = Some(reason.to_owned());
            return mapped;
        }
        ResourceError::Invalid => (
            ErrorType::InvalidParams,
            "invalid resource operation parameters",
            RetryHint::Never,
        ),
        ResourceError::Denied => (
            ErrorType::Denied,
            "resource access is denied",
            RetryHint::Never,
        ),
        ResourceError::NotFound => (
            ErrorType::NotFoundOrDenied,
            "resource was not found or is not visible",
            RetryHint::Never,
        ),
        ResourceError::Conflict => (
            ErrorType::Conflict,
            "resource state conflicts with the requested operation",
            RetryHint::ReconcileFirst,
        ),
        ResourceError::Unsupported => (
            ErrorType::Unsupported,
            "resource operation is unsupported",
            RetryHint::Never,
        ),
        ResourceError::Limit => (
            ErrorType::QuotaExceeded,
            "resource operation exceeded a finite limit",
            RetryHint::Never,
        ),
        ResourceError::OutputLimit => (
            ErrorType::OutputLimitExceeded,
            "resource result exceeds the daemon response limit",
            RetryHint::Never,
        ),
        ResourceError::Cancelled => (
            ErrorType::Cancelled,
            "resource operation was cancelled",
            RetryHint::Never,
        ),
        ResourceError::Timeout => (
            ErrorType::Timeout,
            "resource operation exceeded its deadline",
            RetryHint::Never,
        ),
        ResourceError::UnknownOutcome => (
            ErrorType::UnknownOutcome,
            "resource commit completed with uncertain durability evidence",
            RetryHint::ReconcileFirst,
        ),
        ResourceError::Io => (
            ErrorType::ProviderUnavailable,
            "resource provider I/O failed",
            RetryHint::SameRequest,
        ),
        ResourceError::Internal => (
            ErrorType::InternalError,
            "resource operation failed internally",
            RetryHint::Never,
        ),
        ResourceError::PartialRemove { .. } => unreachable!("handled before error mapping"),
    };
    let mut mapped = protocol_error(error_type, message);
    mapped.data.retry_hint = retry_hint;
    mapped
}

fn map_process_error(error: ProcessError) -> EIPError {
    let (error_type, message, retry_hint) = match error {
        ProcessError::Invalid => (
            ErrorType::InvalidParams,
            "command or process parameters are invalid",
            RetryHint::Never,
        ),
        ProcessError::Unsupported => (
            ErrorType::Unsupported,
            "requested command behavior is unsupported by the active backend",
            RetryHint::Never,
        ),
        ProcessError::Denied => (
            ErrorType::Denied,
            "command execution was denied by configured policy",
            RetryHint::AfterRefresh,
        ),
        ProcessError::NotFound => (
            ErrorType::NotFoundOrDenied,
            "process handle was not found",
            RetryHint::Never,
        ),
        ProcessError::Busy => (
            ErrorType::Busy,
            "process capacity is unavailable",
            RetryHint::AfterCapacity,
        ),
        ProcessError::Conflict => (
            ErrorType::Conflict,
            "process state conflicts with the requested operation",
            RetryHint::Never,
        ),
        ProcessError::OutputLimit => (
            ErrorType::OutputLimitExceeded,
            "process input or output limit was exceeded",
            RetryHint::Never,
        ),
        ProcessError::Timeout => (
            ErrorType::Timeout,
            "process operation deadline expired",
            RetryHint::Never,
        ),
        ProcessError::Cancelled | ProcessError::PreDispatchCancelled => (
            ErrorType::Cancelled,
            "process operation was cancelled",
            RetryHint::Never,
        ),
        ProcessError::PreDispatchTimeout => (
            ErrorType::Timeout,
            "process operation deadline expired before dispatch",
            RetryHint::Never,
        ),
        ProcessError::UnknownOutcome => (
            ErrorType::UnknownOutcome,
            "process control outcome could not be confirmed",
            RetryHint::ReconcileFirst,
        ),
        ProcessError::StartFailed => (
            ErrorType::CommandStartFailed,
            "requested executable could not be started",
            RetryHint::Never,
        ),
        ProcessError::CleanupFailed => (
            ErrorType::CleanupFailed,
            "command tree cleanup failed",
            RetryHint::ReconcileFirst,
        ),
        ProcessError::Internal => (
            ErrorType::InternalError,
            "process manager failed",
            RetryHint::Never,
        ),
    };
    let mut mapped = protocol_error(error_type, message);
    mapped.data.retry_hint = retry_hint;
    mapped
}

async fn interrupted_background_start(
    execution: &ExecutionManager,
    started: &crate::process::StartedProcess,
    interruption: OperationInterruption,
) -> EIPError {
    let error = match interruption {
        OperationInterruption::Cancelled => ProcessError::Cancelled,
        OperationInterruption::TimedOut => ProcessError::Timeout,
    };
    let failure = execution.finish_interrupted_start(started, error).await;
    map_initial_stdin_failure(failure.error, started, execution, true)
}

fn map_initial_stdin_failure(
    error: ProcessError,
    started: &crate::process::StartedProcess,
    execution: &ExecutionManager,
    background: bool,
) -> EIPError {
    let mut mapped = match started.info(execution) {
        Ok(process) => {
            let release = (!background)
                .then(|| execution.prepare_started_release(started))
                .flatten();
            match release {
                Some(release) => {
                    release.preserve_output();
                    map_process_error_with_output_evidence(error, &process)
                }
                None => map_process_error_with_evidence(error, &process),
            }
        }
        Err(_) => map_process_error(error),
    };
    mapped.data.accepted_stdin_bytes = started.acknowledged_initial_stdin();
    mapped
}

fn map_started_process_error(
    error: ProcessError,
    started: &crate::process::StartedProcess,
    execution: &ExecutionManager,
) -> EIPError {
    started.info(execution).map_or_else(
        |_| map_process_error(error),
        |process| map_process_error_with_evidence(error, &process),
    )
}

fn map_process_error_with_evidence(error: ProcessError, process: &eip::ProcessInfo) -> EIPError {
    let mut mapped = map_process_error_with_output_evidence(error, process);
    mapped.data.process = Some(process.clone());
    mapped
}

fn map_process_error_with_output_evidence(
    error: ProcessError,
    process: &eip::ProcessInfo,
) -> EIPError {
    let mut mapped = map_process_error(error);
    mapped.data.process_status = Some(process.status.clone());
    mapped.data.produced_bytes = Some(
        process
            .output
            .stdout
            .produced_bytes
            .saturating_add(process.output.stderr.produced_bytes),
    );
    mapped.data.output = Some(process.output.clone());
    mapped
}

fn map_retention_error(error: RetentionError) -> EIPError {
    let (error_type, message, retry_hint) = match error {
        RetentionError::InvalidSelector => (
            ErrorType::InvalidHandle,
            "output reference was not found",
            RetryHint::Never,
        ),
        RetentionError::InvalidOffset => (
            ErrorType::InvalidParams,
            "output start_offset exceeds retained bytes",
            RetryHint::Never,
        ),
        RetentionError::Timeout => return map_ledger_error(LedgerError::DeadlineExpired),
        RetentionError::Busy => (
            ErrorType::Busy,
            "output spool capacity is exhausted",
            RetryHint::AfterCapacity,
        ),
        RetentionError::Conflict => (
            ErrorType::Conflict,
            "output is active or remains attached to a process",
            RetryHint::AfterRefresh,
        ),
        RetentionError::CleanupFailed => (
            ErrorType::CleanupFailed,
            "output spool deletion could not be proven",
            RetryHint::SameRequest,
        ),
        RetentionError::Internal => (
            ErrorType::InternalError,
            "output spool operation failed internally",
            RetryHint::Never,
        ),
    };
    let mut mapped = protocol_error(error_type, message);
    mapped.data.retry_hint = retry_hint;
    mapped
}

fn map_dispatch_error(error: DispatchError, _method: &str) -> EIPError {
    match error {
        DispatchError::MethodNotFound => {
            protocol_error(ErrorType::MethodNotFound, "method not found")
        }
        DispatchError::InvalidParams(_) => {
            protocol_error(ErrorType::InvalidParams, "invalid method params")
        }
        DispatchError::InvalidResult(_) | DispatchError::Encode(_) => {
            protocol_error(ErrorType::InternalError, "method result encoding failed")
        }
        DispatchError::Method { error, .. } => error,
    }
}

fn map_ledger_error(error: LedgerError) -> EIPError {
    let (error_type, message, retry_hint) = match error {
        LedgerError::Collision => (
            ErrorType::Conflict,
            "operation_id is already active or retained",
            RetryHint::Never,
        ),
        LedgerError::DeadlineExpired => (
            ErrorType::Timeout,
            "operation deadline has expired",
            RetryHint::Never,
        ),
        LedgerError::InProgress => (
            ErrorType::OperationInProgress,
            "matching operation is still in progress",
            RetryHint::ReconcileFirst,
        ),
        LedgerError::TerminalFailure => (
            ErrorType::Conflict,
            "matching operation completed without a replayable success result",
            RetryHint::ReconcileFirst,
        ),
        LedgerError::Capacity | LedgerError::DeviceCapacity => (
            ErrorType::Busy,
            "operation record capacity is currently exhausted",
            RetryHint::AfterCapacity,
        ),
        LedgerError::Encoding => (
            ErrorType::InternalError,
            "operation evidence encoding failed",
            RetryHint::Never,
        ),
    };
    let mut mapped = protocol_error(error_type, message);
    mapped.data.retry_hint = retry_hint;
    mapped
}

fn map_transfer_error(error: TransferError) -> EIPError {
    let (error_type, message, retry_hint) = match error {
        TransferError::InvalidHandle | TransferError::WrongKind | TransferError::WrongState => (
            ErrorType::InvalidHandle,
            "file transfer handle or state is invalid",
            RetryHint::Never,
        ),
        TransferError::Conflict => (
            ErrorType::Conflict,
            "file transfer precondition changed",
            RetryHint::AfterRefresh,
        ),
        TransferError::IntegrityMismatch => (
            ErrorType::IntegrityMismatch,
            "file transfer count or digest did not match",
            RetryHint::Never,
        ),
        TransferError::Expired => (
            ErrorType::Timeout,
            "file transfer expired",
            RetryHint::Never,
        ),
        TransferError::Busy => (
            ErrorType::Busy,
            "file transfer capacity is exhausted",
            RetryHint::AfterCapacity,
        ),
        TransferError::Quota | TransferError::Limit => (
            ErrorType::QuotaExceeded,
            "file transfer quota is exhausted",
            RetryHint::AfterCapacity,
        ),
        TransferError::Unsupported => (
            ErrorType::Unsupported,
            "file transfer operation is unsupported",
            RetryHint::Never,
        ),
        TransferError::Denied => (
            ErrorType::Denied,
            "file transfer is denied",
            RetryHint::Never,
        ),
        TransferError::NotFound => (
            ErrorType::NotFoundOrDenied,
            "file resource was not found or is denied",
            RetryHint::Never,
        ),
        TransferError::Source => (
            ErrorType::ProviderUnavailable,
            "native file source became unavailable",
            RetryHint::AfterRefresh,
        ),
        TransferError::Protocol => (
            ErrorType::InvalidParams,
            "file transfer request is invalid",
            RetryHint::Never,
        ),
        TransferError::Cancelled => (
            ErrorType::Cancelled,
            "file transfer operation was cancelled",
            RetryHint::Never,
        ),
        TransferError::Timeout => (
            ErrorType::Timeout,
            "file transfer operation exceeded its deadline",
            RetryHint::Never,
        ),
        TransferError::UnknownOutcome => (
            ErrorType::UnknownOutcome,
            "file commit completed with uncertain durability evidence",
            RetryHint::ReconcileFirst,
        ),
        TransferError::CleanupFailed => (
            ErrorType::CleanupFailed,
            "staged file cleanup could not be proven",
            RetryHint::ReconcileFirst,
        ),
        TransferError::SessionClosed => (
            ErrorType::NotReady,
            "file transfer session is closed",
            RetryHint::Never,
        ),
        TransferError::Internal => (
            ErrorType::InternalError,
            "file transfer internal failure",
            RetryHint::Never,
        ),
    };
    let mut mapped = protocol_error(error_type, message);
    mapped.data.retry_hint = retry_hint;
    mapped
}

pub(crate) fn protocol_error(error_type: ErrorType, message: impl Into<String>) -> EIPError {
    EIPError {
        code: error_type.code(),
        message: message.into(),
        data: EIPErrorData {
            error_type,
            retry_hint: RetryHint::Never,
            dispatch_stage: DispatchStage::PreDispatch,
            operation_id: None,
            device_id: None,
            session_id: None,
            generation: None,
            field: None,
            handle_kind: None,
            produced_bytes: None,
            accepted_stdin_bytes: None,
            emitted_items: None,
            dropped_items: None,
            process_status: None,
            receipt: None,
            safe_detail: None,
            process: None,
            output: None,
        },
    }
}

fn response_read_only(method: &str) -> bool {
    matches!(
        method,
        "initialize"
            | "device.describe"
            | "directory.list"
            | "device.metrics"
            | "browser.describe"
            | "environment.describe"
            | "environment.readiness"
            | "file.stat"
            | "file.read_text"
            | "file.list"
            | "file.tree"
            | "file.find"
            | "file.search"
            | "file.discover_documents"
            | "process.inspect"
            | "process.wait"
            | "process.resolve_start"
            | "output.read"
            | "receipt.get"
            | "port.inspect"
            | "port.wait"
            | "computer.describe"
            | "computer.read_clipboard"
            | "computer.a11y_describe"
            | "computer.a11y_roots"
            | "computer.a11y_inspect"
            | "computer.a11y_find"
            | "computer.a11y_read"
            | "computer.a11y_range"
            | "computer.a11y_range_read"
    )
}

fn error_type_message(error_type: ErrorType) -> &'static str {
    match error_type {
        ErrorType::ParseError => "invalid JSON payload",
        ErrorType::InvalidRequest => "invalid JSON-RPC request",
        _ => "protocol error",
    }
}

fn valid_request_id(id: &JsonRpcId) -> bool {
    match id {
        JsonRpcId::String(value) => !value.is_empty() && value.len() <= MAX_STRING_REQUEST_ID_BYTES,
        JsonRpcId::Integer(_) => true,
    }
}

fn recover_request_id(payload: &str) -> Option<JsonRpcId> {
    let value = serde_json::from_str::<serde_json::Value>(payload).ok()?;
    let id = value.as_object()?.get("id")?.clone();
    let id = serde_json::from_value::<JsonRpcId>(id).ok()?;
    valid_request_id(&id).then_some(id)
}

fn fresh_generation() -> Result<u64, DaemonInitError> {
    loop {
        let mut bytes = [0_u8; 8];
        getrandom::fill(&mut bytes)
            .map_err(|_| DaemonInitError::new("secure random generation failed"))?;
        let generation = u64::from_ne_bytes(bytes);
        if generation != 0 {
            return Ok(generation);
        }
    }
}

#[derive(Debug)]
pub(crate) struct DaemonInitError {
    message: String,
}

impl DaemonInitError {
    fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
        }
    }
}

impl fmt::Display for DaemonInitError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.message)
    }
}

impl Error for DaemonInitError {}

#[cfg(test)]
mod tests {
    use std::{
        fs,
        path::PathBuf,
        sync::{
            Arc, Condvar, Mutex, PoisonError,
            atomic::{AtomicBool, Ordering},
        },
        time::Duration,
    };

    use serde_json::{Value, json};

    use crate::{
        config::Config,
        eip::{
            EIPCallContext, EIPPath, EipSessionHandler, EnvironmentDescribeParams, FileWriteMode,
            FileWriteTextParams, OperationCancelParams, OperationCancelStatus,
        },
        operation::{BeginOutcome, random_selector},
    };

    use super::{Daemon, mutation_receipt};

    #[tokio::test]
    async fn loopback_probe_distinguishes_unavailable_ipv6_from_unknown() {
        use std::{
            future::ready,
            io,
            net::{Ipv4Addr, Ipv6Addr},
        };

        use super::{loopback_probe_status, port_connect_error};
        use crate::eip::PortStatus::{NotListening, Unknown};

        let v4 = Ipv4Addr::LOCALHOST.into();
        let v6 = Ipv6Addr::LOCALHOST.into();
        let refused = port_connect_error(v4, &io::ErrorKind::ConnectionRefused.into());
        let unavailable = [
            io::ErrorKind::AddrNotAvailable.into(),
            io::ErrorKind::Unsupported.into(),
            #[cfg(unix)]
            io::Error::from_raw_os_error(libc::EAFNOSUPPORT),
            #[cfg(unix)]
            io::Error::from_raw_os_error(libc::EPROTONOSUPPORT),
            #[cfg(windows)]
            io::Error::from_raw_os_error(windows_sys::Win32::Networking::WinSock::WSAEAFNOSUPPORT),
            #[cfg(windows)]
            io::Error::from_raw_os_error(
                windows_sys::Win32::Networking::WinSock::WSAEPROTONOSUPPORT,
            ),
        ];
        for error in unavailable {
            assert_eq!(
                loopback_probe_status(ready(refused), ready(port_connect_error(v6, &error))).await,
                NotListening,
                "IPv6 probe: {error}"
            );
            assert_eq!(
                port_connect_error(v4, &error),
                Unknown,
                "IPv4 probe: {error}"
            );
        }
        for kind in [
            io::ErrorKind::PermissionDenied,
            io::ErrorKind::TimedOut,
            io::ErrorKind::Other,
        ] {
            assert_eq!(
                loopback_probe_status(ready(refused), ready(port_connect_error(v6, &kind.into())))
                    .await,
                Unknown,
                "IPv6 probe: {kind:?}"
            );
        }
    }

    #[test]
    fn command_error_with_status_and_output_references_fits_minimum_response_budget() {
        use crate::{eip, process::ProcessError, retention::minimum_response_bytes};

        let mut config = Config::for_test("process-error-preview");
        let preview_bytes = config.limits.max_output_preview_bytes;
        config.limits.max_response_bytes = minimum_response_bytes();
        let daemon = Daemon::with_generation(&config, 1).unwrap();
        let output = |reference: &str| eip::OutputInfo {
            reference: eip::OutputReference(reference.to_owned()),
            producer_complete: false,
            content_complete: false,
            produced_bytes: preview_bytes,
            retained_bytes: preview_bytes,
            preview: None,
        };
        let process = eip::ProcessInfo {
            handle: eip::ProcessHandle("process-test".to_owned()),
            device_id: config.device_id.clone(),
            generation: 1,
            status: eip::ProcessStatus {
                phase: eip::ProcessPhase::Running,
                cleanup: eip::CleanupOutcome::Pending,
                termination_reason: None,
                exit_code: None,
                signal: None,
                started_at: None,
                ended_at: None,
            },
            stdin_open: false,
            output: eip::ProcessOutput {
                stdout: output("output-stdout"),
                stderr: output("output-stderr"),
            },
            session_id: "session-test".to_owned(),
        };
        let error = super::map_process_error_with_evidence(ProcessError::UnknownOutcome, &process);
        let response = daemon.error_response(
            Some(eip::JsonRpcId::Integer(i64::MAX)),
            Some(process.session_id.clone()),
            error,
        );
        assert!(response.len() as u64 <= config.limits.max_response_bytes);
        let reply: eip::JsonRpcErrorResponse =
            eip::decode(std::str::from_utf8(&response).unwrap()).unwrap();
        let evidence = reply.error.data;
        for output in [evidence.output.unwrap(), evidence.process.unwrap().output] {
            assert_eq!(output.stdout.reference.0, "output-stdout");
            assert!(output.stdout.preview.is_none());
            assert_eq!(output.stderr.reference.0, "output-stderr");
            assert!(output.stderr.preview.is_none());
        }
    }

    struct TempTree(PathBuf);

    impl TempTree {
        fn new() -> Self {
            let path = std::env::temp_dir().join(
                random_selector("a13n-envd-daemon-test").expect("random temporary directory"),
            );
            fs::create_dir(&path).expect("creates temporary directory");
            Self(path)
        }

        fn child(&self, name: &str) -> PathBuf {
            self.0.join(name)
        }
    }

    impl Drop for TempTree {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    struct Fixture {
        device: Daemon,
        carrier: Arc<super::Carrier>,
        opened: std::sync::OnceLock<Arc<super::Session>>,
        _outbound: tokio::sync::Mutex<tokio::sync::mpsc::Receiver<crate::eip::DataFrame>>,
    }

    impl std::ops::Deref for Fixture {
        type Target = super::Session;
        fn deref(&self) -> &Self::Target {
            self.opened.get().expect("explicitly opened Session")
        }
    }

    impl Fixture {
        fn new(config: &Config, generation: u64) -> Self {
            let device = Daemon::with_generation(config, generation).unwrap();
            let (sender, receiver) = tokio::sync::mpsc::channel(16);
            let carrier = device.carrier(sender);
            Self {
                device,
                carrier,
                opened: std::sync::OnceLock::new(),
                _outbound: tokio::sync::Mutex::new(receiver),
            }
        }

        fn open_params(&self, required_methods: Value) -> Value {
            json!({"expected_device_id": self.device.descriptor.device_id,
                "expected_generation": self.device.descriptor.generation,
                "configuration": {"working_directory": self.device.descriptor.default_working_directory},
                "required_methods": required_methods})
        }

        fn scoped_payload(&self, payload: &str) -> String {
            let mut value: Value = serde_json::from_str(payload).unwrap();
            let method = value["method"].as_str().unwrap();
            if !crate::eip::METHODS
                .iter()
                .any(|m| m.name == method && m.device_scoped)
                && let Some(session) = self.opened.get()
            {
                value["eip_session"] = json!(session.descriptor.session_id);
                value["eip_owner_epoch"] = json!(session.descriptor.owner_epoch);
            }
            value.to_string()
        }

        async fn handle_payload_for_carrier(&self, payload: &str) -> super::CarrierResponse {
            self.device
                .handle_payload_for_carrier(&self.carrier, &self.scoped_payload(payload))
                .await
        }

        async fn handle_payload(&self, payload: &str) -> Vec<u8> {
            let (bytes, handoff) = self.handle_payload_for_carrier(payload).await.into_parts();
            if let Some(handoff) = handoff {
                handoff.complete();
            }
            bytes
        }

        async fn call(&self, method: &str, params: Value) -> Value {
            serde_json::from_slice(
                &self
                    .handle_payload(&request(json!(1), method, params))
                    .await,
            )
            .unwrap()
        }

        fn track_pending_payload(
            &self,
            payload: &str,
        ) -> Option<crate::operation::PendingOperationGuard> {
            self.device
                .track_pending_payload(&self.scoped_payload(payload))
        }
    }

    fn request(id: Value, method: &str, params: Value) -> String {
        json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}).to_string()
    }

    fn initialize_params() -> Value {
        json!({
            "client": {"name": "test", "version": "1"},
            "expected_device_id": "env-test"
        })
    }

    #[tokio::test]
    async fn disabled_browser_is_neither_advertised_nor_callable() {
        let fixture = Fixture::new(&Config::for_test("env-test"), 1);
        let initialized = fixture.call("initialize", initialize_params()).await;
        let methods = initialized["result"]["descriptor"]["available_methods"]
            .as_array()
            .unwrap();
        assert!(
            !methods
                .iter()
                .any(|method| method.as_str().unwrap().starts_with("browser."))
        );
        for (method, extra) in [
            ("browser.describe", json!({})),
            ("browser.prepare", json!({"expected_slot": "bs-test"})),
            (
                "browser.open_cdp",
                json!({"expected_slot": "bs-test", "tunnel_token": "mock-token"}),
            ),
            (
                "browser.open_resumable_cdp",
                json!({"expected_slot": "bs-test", "tunnel_token": "mock-token", "continuity_key": "mock-key"}),
            ),
            (
                "browser.stop",
                json!({"expected_slot": "bs-test", "action": "stop"}),
            ),
        ] {
            let mut params = json!({"expected_device_id": "env-test", "expected_generation": 1});
            params
                .as_object_mut()
                .unwrap()
                .extend(extra.as_object().unwrap().clone());
            let result = fixture.call(method, params).await;
            assert_eq!(
                result["error"]["data"]["error_type"], "unsupported",
                "{result}"
            );
        }
    }

    async fn initialize_protocol(daemon: &Fixture) -> Value {
        let bytes = daemon
            .handle_payload(&request(json!(1), "initialize", initialize_params()))
            .await;
        let initialized: Value = serde_json::from_slice(&bytes).expect("response is JSON");
        let opened = daemon
            .call("session.open", daemon.open_params(json!([])))
            .await;
        let id = opened["result"]["descriptor"]["session_id"]
            .as_str()
            .unwrap_or_else(|| panic!("opening Session: {opened}"));
        assert!(daemon.opened.set(daemon.device.lookup(id).unwrap()).is_ok());
        initialized
    }

    async fn readiness(daemon: &Fixture, request_id: u64, operation_id: &str) -> Value {
        let bytes = daemon
            .handle_payload(&request(
                json!(request_id),
                "environment.readiness",
                json!({
                    "context": {
                        "operation_id": operation_id,
                        "timeout_ms": 1_000
                    }
                }),
            ))
            .await;
        serde_json::from_slice(&bytes).expect("response is JSON")
    }

    async fn initialize(daemon: &Fixture) -> Value {
        let initialized = initialize_protocol(daemon).await;
        let ready = readiness(daemon, 2, "readiness-initial").await;
        assert_eq!(ready["result"]["ready"], true);
        initialized
    }

    #[tokio::test]
    async fn initialize_and_open_session_need_no_protocol_version() {
        let config = Config::for_test("env-test");
        let fixture = Fixture::new(&config, 7);
        let response = initialize_protocol(&fixture).await;
        assert!(response.get("error").is_none());
        assert!(response["result"].get("protocol_version").is_none());
        let ready = readiness(&fixture, 2, "readiness-unversioned").await;
        assert_eq!(ready["result"]["ready"], true);
    }

    #[tokio::test]
    async fn initialize_reports_registered_device_identity_mismatch() {
        let config = Config::for_test("env-test");
        let fixture = Fixture::new(&config, 7);
        let mut params = initialize_params();
        params["expected_device_id"] = json!("other");
        let response = fixture.call("initialize", params).await;
        assert_eq!(response["error"]["code"], -32003);
        assert_eq!(
            response["error"]["data"]["safe_detail"],
            "device_id_mismatch"
        );
        assert_eq!(
            response["error"]["message"],
            "Check the environment and use its registered Device ID with --device-id."
        );
        assert!(response.get("result").is_none());
    }

    #[tokio::test]
    async fn device_metadata_and_session_descriptor_are_distinct() {
        let mut config = Config::for_test("env-test");
        config.display_name = Some("Build Linux".into());
        config.description = Some("Build artifacts".into());
        let fixture = Fixture::new(&config, 7);
        let initialized = initialize(&fixture).await;
        let device = fixture.call("device.describe", json!({})).await;
        assert_eq!(
            device["result"]["descriptor"],
            initialized["result"]["descriptor"]
        );
        assert_eq!(
            device["result"]["descriptor"]["display_name"],
            "Build Linux"
        );
        assert_eq!(
            device["result"]["descriptor"]["description"],
            "Build artifacts"
        );
        let session = fixture
            .call(
                "environment.describe",
                json!({"context":{"operation_id":"describe"}}),
            )
            .await;
        assert_eq!(session["result"]["descriptor"]["device_id"], "env-test");
        assert!(session["result"]["descriptor"]["session_id"].is_string());
        assert!(device["result"]["descriptor"].get("session_id").is_none());
    }

    #[cfg(all(
        feature = "desktop",
        any(target_os = "linux", target_os = "macos", target_os = "windows")
    ))]
    #[tokio::test]
    async fn transfer_opens_waiting_for_history_cannot_publish_into_a_new_owner_route() {
        let mut config = Config::for_test("env-test");
        config.computer_use = true;
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        fixture.test_screen_capture.store(true, Ordering::Relaxed);
        let gate = fixture.history.write().await;
        let path = json!({"path": fixture.descriptor.working_directory});
        let requests = [
            (
                "computer.open_screen_stream",
                json!({"min_interval_ms":100}),
            ),
            ("file.open_reader", json!({"path":path})),
            ("file.open_writer", json!({"path":path, "mode":"create"})),
            ("computer.observe", json!({})),
            (
                "computer.zoom",
                json!({"observation_id":"old", "region":{"left":0,"top":0,"right":1,"bottom":1}}),
            ),
        ];
        let payloads: Vec<_> = requests
            .into_iter()
            .enumerate()
            .map(|(i, (method, mut params))| {
                params["context"] = json!({"operation_id": format!("old-{i}")});
                fixture.scoped_payload(&request(json!(12 + i), method, params))
            })
            .collect();
        let mut old_opens: Vec<_> = payloads
            .iter()
            .map(|payload| {
                Box::pin(
                    fixture
                        .device
                        .handle_payload_for_carrier(&fixture.carrier, payload),
                )
            })
            .collect();
        for open in &mut old_opens {
            assert!(
                futures_util::poll!(open).is_pending(),
                "old open waits at the history gate"
            );
        }

        fixture.device.detach(&fixture.carrier).await;
        let (sender, _outbound) = tokio::sync::mpsc::channel(16);
        let new_carrier = fixture.device.carrier(sender);
        fixture
            .device
            .handle_payload_for_carrier(
                &new_carrier,
                &request(json!(13), "initialize", initialize_params()),
            )
            .await;
        let attach = json!({"jsonrpc":"2.0", "id":14, "method":"session.attach", "params":{},
            "eip_session":fixture.descriptor.session_id, "eip_owner_epoch":2,
        })
        .to_string();
        let mut attaching = std::pin::pin!(
            fixture
                .device
                .handle_payload_for_carrier(&new_carrier, &attach)
        );
        assert!(futures_util::poll!(&mut attaching).is_pending());
        assert_eq!(
            fixture.session.state().owner_epoch,
            2,
            "takeover precedes history wait"
        );
        drop(gate);

        for open in old_opens {
            let response: Value = serde_json::from_slice(&open.await.payload).unwrap();
            assert_eq!(
                response["error"]["data"]["error_type"], "not_ready",
                "{response}"
            );
        }
        let (payload, handoff) = attaching.await.into_parts();
        handoff.unwrap().complete();
        assert_eq!(
            serde_json::from_slice::<Value>(&payload).unwrap()["result"]["descriptor"]["owner_epoch"],
            2
        );
        let mut open: Value = serde_json::from_str(&payloads[0]).unwrap();
        open["eip_owner_epoch"] = json!(2);
        open["params"]["context"]["operation_id"] = json!("new-screen");
        let response = fixture
            .device
            .handle_payload_for_carrier(&new_carrier, &open.to_string())
            .await;
        let response: Value = serde_json::from_slice(&response.payload).unwrap();
        assert!(response["result"]["reader"].is_string(), "{response}");
    }

    #[cfg(all(feature = "desktop", target_os = "linux"))]
    #[tokio::test]
    #[ignore = "requires a native X11 display (run under Xvfb)"]
    async fn closed_observations_and_zooms_do_not_exhaust_transfer_history() {
        use crate::eip::{DataFrame, DataFrameKind};
        let mut config = Config::for_test("env-test");
        config.computer_use = true;
        config.session_idle_timeout = Duration::from_secs(30);
        config.limits.max_concurrent_file_transfers = 1;
        config.limits.max_file_transfer_records = 1;
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        let mut observation = Value::Null;
        for (n, method) in [
            "computer.observe",
            "computer.zoom",
            "computer.observe",
            "computer.zoom",
        ]
        .into_iter()
        .enumerate()
        {
            let context = json!({"operation_id":format!("capture-{n}")});
            let params = if method == "computer.observe" {
                json!({"context":context, "max_dimension":256})
            } else {
                json!({"context":context, "observation_id":observation, "max_dimension":256,
                    "region":{"left":0,"top":0,"right":64,"bottom":64}})
            };
            let opened = fixture.call(method, params).await;
            let reader = opened["result"]["reader"]
                .as_str()
                .unwrap_or_else(|| panic!("{opened}"));
            if method == "computer.observe" {
                observation = opened["result"]["observation"]["observation_id"].clone();
            }
            let frame = |kind, offset| DataFrame {
                session_id: fixture.descriptor.session_id.clone(),
                kind,
                handle: reader.to_owned(),
                offset,
                payload: Vec::new(),
                reset_status: None,
            };
            fixture
                .transfers
                .handle_frame(frame(DataFrameKind::Attach, 0))
                .await
                .unwrap();
            loop {
                let output = tokio::time::timeout(
                    Duration::from_secs(3),
                    fixture._outbound.lock().await.recv(),
                )
                .await
                .unwrap()
                .unwrap();
                match output.kind {
                    DataFrameKind::Attached => {}
                    DataFrameKind::Chunk => fixture
                        .transfers
                        .handle_frame(frame(
                            DataFrameKind::Credit,
                            output.offset + output.payload.len() as u64,
                        ))
                        .await
                        .unwrap(),
                    DataFrameKind::End => break,
                    other => panic!("unexpected image frame: {other:?}"),
                }
            }
            let closed = fixture
                .call(
                    "file.close_reader",
                    json!({
                        "context":{"operation_id":format!("close-capture-{n}")}, "reader": reader,
                    }),
                )
                .await;
            assert!(closed.get("result").is_some(), "{closed}");
        }
    }

    #[cfg(all(feature = "desktop", target_os = "linux"))]
    #[tokio::test]
    #[ignore = "requires a native X11 display (run under Xvfb)"]
    async fn observe_and_zoom_recheck_interruptions_at_publication() {
        let mut config = Config::for_test("env-test");
        config.computer_use = true;
        config.session_idle_timeout = Duration::from_secs(30);
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        let baseline = fixture
            .call(
                "computer.observe",
                json!({"context":{"operation_id":"first-basis"},"max_dimension":256}),
            )
            .await;
        let basis = baseline["result"]["observation"]["observation_id"]
            .as_str()
            .unwrap_or_else(|| panic!("{baseline}"));
        let quota_before = fixture.filesystem.staging_usage();
        for method in ["computer.observe", "computer.zoom"] {
            let id = format!("{method}-cancelled-at-publication");
            let ledger = fixture.operations.clone();
            let target = id.clone();
            fixture.transfers.before_next_image_publication(move || {
                assert_eq!(
                    ledger.cancel(&target),
                    crate::eip::OperationCancelStatus::CancellationRequested
                );
            });
            let mut params = json!({"context":{"operation_id":id},"max_dimension":256});
            if method == "computer.zoom" {
                params["observation_id"] = json!(basis);
                params["region"] = json!({"left":0,"top":0,"right":64,"bottom":64});
            }
            let cancelled = fixture.call(method, params).await;
            assert_eq!(
                cancelled["error"]["data"]["error_type"], "cancelled",
                "{cancelled}"
            );
            assert_eq!(fixture.filesystem.staging_usage(), quota_before);
        }
        let zoomed = fixture.call("computer.zoom", json!({"context":{"operation_id":"zoom-with-original-basis"},
            "observation_id":basis,"max_dimension":256,"region":{"left":0,"top":0,"right":64,"bottom":64},
        })).await;
        assert!(zoomed["result"]["reader"].is_string(), "{zoomed}");
    }

    #[tokio::test]
    async fn request_deadlines_bound_history_and_output_io() {
        let tree = TempTree::new();
        let mut config = Config::for_test("env-test");
        config.runtime =
            Some(crate::runtime::RuntimeState::prepare(&tree.child("runtime")).unwrap());
        config.command = Some(
            serde_json::from_value(json!({
                "full_control": false, "base_environment": {}, "trusted_executable_roots": [],
                "shell_profiles": [], "max_arguments": 16, "max_argument_bytes": 4096,
                "max_environment_entries": 16, "max_environment_bytes": 4096,
            }))
            .unwrap(),
        );
        config.computer_use = true;
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        let (stdout, _stderr) = fixture.retention.create_live_pair().await.unwrap();
        let reference = serde_json::to_value(stdout.reference()).unwrap();
        let gate = fixture.history.write().await;
        let mut cases = vec![
            ("operation.cancel", json!({"target_operation_id":"missing"})),
            (
                "output.read",
                json!({"reference":reference,"start_offset":0,"wait_ms":0,"max_bytes":20}),
            ),
        ];
        if fixture
            .descriptor
            .available_methods
            .iter()
            .any(|method| method == "computer.describe")
        {
            cases.push(("computer.describe", json!({})));
        }
        for (i, (method, mut params)) in cases.into_iter().enumerate() {
            params["context"] =
                json!({"operation_id":format!("history-deadline-{i}"),"timeout_ms":15});
            let response =
                tokio::time::timeout(Duration::from_secs(2), fixture.call(method, params))
                    .await
                    .expect("history gate remains held");
            assert_eq!(
                response["error"]["data"]["error_type"], "timeout",
                "{method}: {response}"
            );
        }
        drop(gate);
        for wait_ms in [1, 120, 240] {
            let empty = fixture
                .call(
                    "output.read",
                    json!({"context":{"operation_id":format!("empty-poll-{wait_ms}"),"timeout_ms":120},
                    "reference":reference,"start_offset":0,"wait_ms":wait_ms,"max_bytes":20}),
                )
                .await;
            assert_eq!(empty["result"]["data"]["data"], "", "{empty}");
            assert_eq!(empty["result"]["next_offset"], 0, "{empty}");
            assert_eq!(
                empty["result"]["output"]["producer_complete"], false,
                "{empty}"
            );
        }
        stdout.append(b"data").await;
        let (locked, held) = tokio::sync::oneshot::channel();
        let (release, unlock) = tokio::sync::oneshot::channel();
        let retention = fixture.retention.clone();
        let output = stdout.reference().clone();
        let hold =
            tokio::spawn(async move { retention.hold_io_for_test(&output, locked, unlock).await });
        held.await.unwrap();
        let response = tokio::time::timeout(
            Duration::from_secs(2),
            fixture.call(
                "output.read",
                json!({
                    "context":{"operation_id":"output-io-timeout","timeout_ms":15},
                    "reference":reference,"start_offset":0,"wait_ms":100,"max_bytes":20,
                }),
            ),
        )
        .await
        .expect("I/O gate remains held");
        assert_eq!(
            response["error"]["data"]["error_type"], "timeout",
            "{response}"
        );
        release.send(()).unwrap();
        hold.await.unwrap();
    }

    #[tokio::test(start_paused = true)]
    async fn drain_waits_for_unpublished_session_cleanup_without_aborting_its_owner() {
        let config = Config::for_test("env-test");
        let fixture = Fixture::new(&config, 7);
        let slot = fixture
            .device
            .reserve_session_slot(&fixture.carrier)
            .await
            .unwrap();
        let (release, cleanup) = tokio::sync::oneshot::channel::<()>();
        let sandbox = tempfile::tempdir().unwrap();
        let recovery = sandbox.path().join("recovery.json");
        fs::write(&recovery, b"guest cleanup pending").unwrap();
        let path = recovery.clone();
        let owner = tokio::spawn(async move {
            cleanup.await.unwrap();
            fs::remove_file(path).unwrap();
            drop(slot);
        });

        let mut draining = std::pin::pin!(fixture.device.drain(Duration::from_secs(1)));
        assert!(futures_util::poll!(&mut draining).is_pending());
        fixture.device.admission_stopped().await;
        assert!(
            fixture
                .device
                .reserve_session_slot(&fixture.carrier)
                .await
                .is_err()
        );
        tokio::time::advance(Duration::from_secs(1)).await;
        assert!(!draining.await);
        assert!(recovery.is_file());
        assert!(!owner.is_finished());

        let mut draining = std::pin::pin!(fixture.device.drain(Duration::from_secs(1)));
        assert!(futures_util::poll!(&mut draining).is_pending());
        release.send(()).unwrap();
        owner.await.unwrap();
        assert!(draining.await);
        assert!(!recovery.exists());
    }

    #[cfg(any(unix, windows))]
    #[tokio::test]
    async fn process_wait_does_not_block_sibling_record_reclamation() {
        let tree = TempTree::new();
        let mut config = Config::for_test("env-test");
        config.runtime =
            Some(crate::runtime::RuntimeState::prepare(&tree.child("runtime")).unwrap());
        config.command = Some(
            serde_json::from_value(json!({
                "full_control": false, "base_environment": {}, "trusted_executable_roots": [],
                "shell_profiles": [], "max_arguments": 16, "max_argument_bytes": 4096,
                "max_environment_entries": 16, "max_environment_bytes": 4096,
            }))
            .unwrap(),
        );
        config.limits.max_processes = 2;
        config.limits.max_process_records = 2;
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        let execution = fixture.execution.as_ref().unwrap();
        let a = execution.test_completed_start(0, b"old").await;
        let a_handle = a.info(execution).unwrap().handle;
        drop(a);
        let b = execution
            .test_retained_process("proc-test-running", 0, b"", false)
            .await;
        let handle = b.info(execution).unwrap().handle;
        drop(b);
        let mut waiting =
            std::pin::pin!(fixture.call("process.wait", json!({
            "context":{"operation_id":"wait-on-b"}, "handle":handle, "condition":"tree_cleaned",
        })));
        assert!(futures_util::poll!(&mut waiting).is_pending());
        assert!(execution.needs_local_record());
        let c = crate::eip::EIPCallContext {
            operation_id: "start-c".into(),
            timeout_ms: Some(1000),
        };
        super::DEFERRED_HISTORY
            .scope(
                std::cell::RefCell::new(None),
                fixture.prepare_start_history("process.start", &c),
            )
            .await
            .unwrap();
        assert!(
            !execution.needs_local_record(),
            "C must be able to reserve a record"
        );
        assert!(execution.pin_wait(&a_handle).is_err(), "A was reclaimed");
        assert!(execution.pin_wait(&handle).is_ok());
        assert!(futures_util::poll!(&mut waiting).is_pending());
    }

    #[cfg(any(unix, windows))]
    #[tokio::test]
    async fn waiting_response_pins_released_process_outputs_until_handoff() {
        let tree = TempTree::new();
        let mut config = Config::for_test("env-test");
        config.runtime =
            Some(crate::runtime::RuntimeState::prepare(&tree.child("runtime")).unwrap());
        config.command = Some(serde_json::from_value(json!({
            "full_control":false,"base_environment":{},"trusted_executable_roots":[],"shell_profiles":[],
            "max_arguments":16,"max_argument_bytes":4096,"max_environment_entries":16,"max_environment_bytes":4096,
        })).unwrap());
        config.limits.max_spool_objects = 2;
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        let execution = fixture.execution.as_ref().unwrap();
        let process = execution
            .test_completed_start(0, b"output awaiting delivery")
            .await
            .info(execution)
            .unwrap();
        let waited = fixture.handle_payload_for_carrier(&request(json!(20), "process.wait", json!({
            "context":{"operation_id":"hold-wait-handoff"},"handle":process.handle,"condition":"tree_cleaned",
        }))).await;
        let (payload, handoff) = waited.into_parts();
        let reply: Value = serde_json::from_slice(&payload).unwrap();
        assert_eq!(
            reply["result"]["process"]["handle"], process.handle.0,
            "{reply}"
        );
        let released = fixture
            .call(
                "process.release",
                json!({
                    "context":{"operation_id":"release-before-handoff"},"handle":process.handle,
                }),
            )
            .await;
        assert_eq!(released["result"]["released"], true, "{released}");
        assert!(execution.pin_wait(&process.handle).is_err());
        let needed = || fixture.retention.pair_deficit().0;
        let pressure = || fixture.reclaim_history(super::HistoryResource::Spool, &needed);
        pressure().await;
        assert_eq!(fixture.retention.quota().1, 2);
        for output in [
            &process.output.stdout.reference,
            &process.output.stderr.reference,
        ] {
            let data = fixture
                .call(
                    "output.read",
                    json!({"context":{"operation_id":format!("held-{}",output.0)},
                "reference":output,"start_offset":0}),
                )
                .await;
            assert!(data.get("result").is_some(), "{data}");
        }
        handoff.unwrap().complete();
        pressure().await;
        assert_eq!(fixture.retention.quota().1, 0);
    }

    #[tokio::test]
    async fn authority_wait_is_bounded_by_the_request_deadline() {
        let fixture = Fixture::new(&Config::for_test("env-test"), 7);
        initialize(&fixture).await;
        let gate = fixture.authority.write().await;
        let response = tokio::time::timeout(
            Duration::from_secs(2),
            fixture.call(
                "port.wait",
                json!({"context":{"operation_id":"deadline-authority", "timeout_ms":10}, "port":9}),
            ),
        )
        .await
        .expect("request must time out before the authority gate is released");
        assert_eq!(
            response["error"]["data"]["error_type"], "timeout",
            "{response}"
        );
        drop(gate);
    }

    #[tokio::test]
    async fn carrier_loss_allows_attach_and_independent_open_in_the_same_generation() {
        let config = Config::for_test("env-test");
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        let original = fixture.descriptor.clone();
        fixture.device.detach(&fixture.carrier).await;
        let (sender, _receiver) = tokio::sync::mpsc::channel(16);
        let carrier = fixture.device.carrier(sender);
        let response = fixture
            .device
            .handle_payload_for_carrier(
                &carrier,
                &request(json!(1), "initialize", initialize_params()),
            )
            .await;
        assert!(
            serde_json::from_slice::<Value>(&response.payload)
                .unwrap()
                .get("result")
                .is_some()
        );
        let mut attach: Value =
            serde_json::from_str(&request(json!(2), "session.attach", json!({}))).unwrap();
        attach["eip_session"] = json!(original.session_id);
        attach["eip_owner_epoch"] = json!(original.owner_epoch + 1);
        let response = fixture
            .device
            .handle_payload_for_carrier(&carrier, &attach.to_string())
            .await;
        let attached: Value = serde_json::from_slice(&response.payload).unwrap();
        assert_eq!(
            attached["result"]["descriptor"],
            serde_json::to_value(crate::eip::SessionDescriptor {
                owner_epoch: original.owner_epoch + 1,
                ..original
            })
            .unwrap()
        );
        let response = fixture
            .device
            .handle_payload_for_carrier(
                &carrier,
                &request(json!(3), "session.open", fixture.open_params(json!([]))),
            )
            .await;
        let opened: Value = serde_json::from_slice(&response.payload).unwrap();
        assert_eq!(opened["result"]["descriptor"]["generation"], 7);
        assert_ne!(
            opened["result"]["descriptor"]["session_id"],
            attached["result"]["descriptor"]["session_id"]
        );
    }

    #[tokio::test]
    async fn takeover_does_not_block_controls_behind_a_data_frame() {
        let fixture = Fixture::new(&Config::for_test("env-test"), 7);
        initialize(&fixture).await;
        let data_frame = fixture.authority.read().await;
        let mut attach: Value = serde_json::from_str(&fixture.scoped_payload(&request(
            json!(2),
            "session.attach",
            json!({}),
        )))
        .unwrap();
        attach["eip_owner_epoch"] = json!(2);
        let response = tokio::time::timeout(
            Duration::from_secs(1),
            fixture
                .device
                .handle_payload_for_carrier(&fixture.carrier, &attach.to_string()),
        )
        .await
        .expect("takeover does not queue behind data I/O");
        let response: Value = serde_json::from_slice(&response.payload).unwrap();
        assert_eq!(response["error"]["data"]["error_type"], "busy");
        assert_eq!(fixture.session.state().owner_epoch, 1);
        let keepalive = tokio::time::timeout(
            Duration::from_secs(1),
            fixture.call("session.keepalive", json!({})),
        )
        .await
        .unwrap();
        assert_eq!(keepalive["result"]["alive"], true);
        let cancel = tokio::time::timeout(
            Duration::from_secs(1),
            fixture.call(
                "operation.cancel",
                json!({"context":{"operation_id":"cancel"},
                "target_operation_id":"missing"}),
            ),
        )
        .await
        .unwrap();
        assert!(cancel.get("result").is_some(), "{cancel}");
        drop(data_frame);
        let response = fixture
            .device
            .handle_payload_for_carrier(&fixture.carrier, &attach.to_string())
            .await;
        let response: Value = serde_json::from_slice(&response.payload).unwrap();
        assert_eq!(response["result"]["descriptor"]["owner_epoch"], 2);
    }

    #[tokio::test]
    async fn takeover_rejects_invalid_params_before_changing_owner() {
        let fixture = Fixture::new(&Config::for_test("env-test"), 7);
        initialize(&fixture).await;
        let mut attach: Value = serde_json::from_str(&fixture.scoped_payload(&request(
            json!(2),
            "session.attach",
            json!({}),
        )))
        .unwrap();
        attach["eip_owner_epoch"] = json!(2);
        attach["params"] = json!({"unexpected": true});
        let response = fixture
            .device
            .handle_payload_for_carrier(&fixture.carrier, &attach.to_string())
            .await;
        let response: Value = serde_json::from_slice(&response.payload).unwrap();
        assert_eq!(response["error"]["data"]["error_type"], "invalid_params");
        assert_eq!(fixture.session.state().owner_epoch, 1);
        assert_eq!(
            fixture.call("session.keepalive", json!({})).await["result"]["alive"],
            true
        );
    }

    #[tokio::test]
    async fn carrier_loss_does_not_wait_for_native_operations() {
        let fixture = Fixture::new(&Config::for_test("env-test"), 7);
        initialize(&fixture).await;
        let _in_flight = fixture.authority.read().await;
        tokio::time::timeout(
            Duration::from_secs(1),
            fixture.device.detach(&fixture.carrier),
        )
        .await
        .expect("carrier cleanup must not wait for a long shell operation");
        assert_eq!(fixture.session.state().owner, None);
        assert_eq!(
            fixture.session.state().lifecycle,
            super::SessionState::Ready
        );
    }

    #[tokio::test]
    async fn stale_carrier_cleanup_cannot_detach_a_new_owner() {
        let fixture = Fixture::new(&Config::for_test("env-test"), 7);
        initialize(&fixture).await;
        let (sender, _receiver) = tokio::sync::mpsc::channel(16);
        let successor = fixture.device.carrier(sender);
        fixture
            .device
            .handle_payload_for_carrier(
                &successor,
                &request(json!(1), "initialize", initialize_params()),
            )
            .await;
        let mut attach: Value = serde_json::from_str(&fixture.scoped_payload(&request(
            json!(2),
            "session.attach",
            json!({}),
        )))
        .unwrap();
        attach["eip_owner_epoch"] = json!(2);
        let response = fixture
            .device
            .handle_payload_for_carrier(&successor, &attach.to_string())
            .await;
        let response: Value = serde_json::from_slice(&response.payload).unwrap();
        assert_eq!(response["result"]["descriptor"]["owner_epoch"], 2);
        assert_eq!(
            fixture.call("session.close", json!({})).await["error"]["data"]["error_type"],
            "conflict"
        );
        fixture.device.detach(&fixture.carrier).await;
        assert_eq!(fixture.session.state().owner, Some(successor.id));
        assert_eq!(fixture.session.state().owner_epoch, 2);
    }

    #[tokio::test]
    async fn max_lifetime_expires_despite_recent_keepalive() {
        let config = Config::for_test("env-test");
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        let lifetime = Duration::from_secs(30);
        let original_creation = super::Instant::now() - lifetime / 2;
        {
            let mut state = fixture.session.state();
            state.max_lifetime = Some(lifetime);
            state.created_at = original_creation;
        }
        assert_eq!(
            fixture.call("session.keepalive", json!({})).await["result"]["alive"],
            true
        );
        {
            let mut state = fixture.session.state();
            assert_eq!(state.created_at, original_creation);
            assert!(!state.expired());
            // Advance the age of this Session, with idle activity still fresh.
            state.created_at -= lifetime / 2;
            assert!(state.expired());
        }
        let reply = fixture.call("session.keepalive", json!({})).await;
        assert_eq!(reply["error"]["data"]["error_type"], "session_expired");
    }

    #[tokio::test]
    async fn worker_publication_starts_idle_time_but_preserves_hard_deadline() {
        let fixture = Fixture::new(&Config::for_test("env-test"), 7);
        initialize(&fixture).await;
        let age = Duration::from_secs(30);
        {
            let mut state = fixture.session.state();
            state.created_at -= age;
            state.last_activity -= age;
            state.idle_timeout = age;
            state.max_lifetime = Some(age * 2);
            assert!(state.expired());
        }
        let creation = fixture.session.state().created_at;
        assert!(fixture.session.publish_worker());
        assert_eq!(fixture.session.state().created_at, creation);
        fixture.session.state().max_lifetime = Some(age);
        assert!(!fixture.session.publish_worker());
    }

    #[tokio::test]
    async fn expired_idle_deadline_rejects_attach_but_allows_open() {
        let config = Config::for_test("env-test");
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        let original = fixture.descriptor.clone();
        fixture.device.detach(&fixture.carrier).await;
        // Carrier loss preserves the previous Session's idle deadline.
        let (sender, _receiver) = tokio::sync::mpsc::channel(16);
        let carrier = fixture.device.carrier(sender);
        fixture.session.state().last_activity = super::Instant::now() - config.session_idle_timeout;
        let response = fixture
            .device
            .handle_payload_for_carrier(
                &carrier,
                &request(json!(1), "initialize", initialize_params()),
            )
            .await;
        assert!(
            serde_json::from_slice::<Value>(&response.payload)
                .unwrap()
                .get("result")
                .is_some()
        );
        let mut attach: Value =
            serde_json::from_str(&request(json!(2), "session.attach", json!({}))).unwrap();
        attach["eip_session"] = json!(original.session_id);
        attach["eip_owner_epoch"] = json!(original.owner_epoch + 1);
        let response = fixture
            .device
            .handle_payload_for_carrier(&carrier, &attach.to_string())
            .await;
        let expired: Value = serde_json::from_slice(&response.payload).unwrap();
        assert_eq!(
            expired["error"]["data"]["error_type"], "session_expired",
            "{expired}"
        );
        assert_eq!(expired["error"]["data"]["device_id"], original.device_id);
        assert_eq!(expired["error"]["data"]["generation"], original.generation);
        let response = fixture
            .device
            .handle_payload_for_carrier(
                &carrier,
                &request(json!(3), "session.open", fixture.open_params(json!([]))),
            )
            .await;
        let opened: Value = serde_json::from_slice(&response.payload).unwrap();
        assert_eq!(opened["result"]["descriptor"]["generation"], 7);
    }

    #[test]
    fn dispatch_fits_a_windows_sized_thread_stack() {
        std::thread::Builder::new()
            .name("eip-small-stack".to_owned())
            .stack_size(1024 * 1024)
            .spawn(|| {
                let runtime = tokio::runtime::Builder::new_current_thread()
                    .enable_all()
                    .build()
                    .expect("runtime builds");
                runtime.block_on(async {
                    let config = Config::for_test("env-test");
                    let daemon = Fixture::new(&config, 7);
                    let initialized = initialize(&daemon).await;
                    assert_eq!(initialized["result"]["descriptor"]["generation"], 7);
                });
            })
            .expect("small-stack thread starts")
            .join()
            .expect("dispatch completes on the bounded stack");
    }

    #[tokio::test]
    async fn initialize_creates_no_session_and_session_close_preserves_carrier() {
        let config = Config::for_test("env-test");
        let fixture = Fixture::new(&config, 7);
        fixture.call("initialize", initialize_params()).await;
        assert!(fixture.device.sessions().is_empty());
        initialize(&fixture).await;
        let sibling = fixture
            .call("session.open", fixture.open_params(json!([])))
            .await;
        let sibling_id = sibling["result"]["descriptor"]["session_id"]
            .as_str()
            .unwrap();
        let closed = fixture.call("session.close", json!({})).await;
        assert_eq!(closed["result"]["closed"], true);
        assert!(*fixture.subscribe_closed().borrow());
        assert!(!fixture.carrier.closed.load(Ordering::Acquire));
        assert!(fixture.device.lookup(sibling_id).is_ok());
        assert!(
            fixture
                .call("device.describe", json!({}))
                .await
                .get("result")
                .is_some()
        );
    }

    #[tokio::test]
    async fn readiness_gates_application_dispatch_and_reports_exact_generation() {
        let config = Config::for_test("env-test");
        let daemon = Fixture::new(&config, 7);

        let initialized = initialize_protocol(&daemon).await;
        assert_eq!(initialized["result"]["descriptor"]["generation"], 7);
        let rejected: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(2),
                    "environment.describe",
                    json!({"context": {"operation_id": "describe-before-ready"}}),
                ))
                .await,
        )
        .expect("response is JSON");
        assert_eq!(rejected["error"]["data"]["error_type"], "not_ready");

        let ready = readiness(&daemon, 3, "readiness-first").await;
        assert_eq!(ready["result"]["ready"], true);
        assert_eq!(ready["result"]["device_id"], "env-test");
        assert_eq!(ready["result"]["generation"], 7);

        let later = readiness(&daemon, 4, "readiness-later").await;
        assert_eq!(later["result"]["ready"], true);
    }

    #[tokio::test]
    async fn draining_readiness_returns_false_and_still_allows_session_close() {
        let config = Config::for_test("env-test");
        let daemon = Fixture::new(&config, 7);
        let _ = initialize_protocol(&daemon).await;
        daemon.operations.begin_drain();

        let readiness = readiness(&daemon, 2, "readiness-draining").await;
        assert_eq!(readiness["result"]["ready"], false);
        let closed: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(json!(3), "session.close", json!({})))
                .await,
        )
        .expect("response is JSON");
        assert_eq!(closed["result"]["closed"], true);
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[tokio::test]
    async fn session_teardown_serializes_transfer_and_mutation_admission() {
        let tree = TempTree::new();
        let native = tree.child("native");
        fs::create_dir(&native).expect("native root");
        let mut config = Config::for_test("env-test");
        config.default_working_directory = crate::device_path::from_native(&native).unwrap();
        let daemon = Arc::new(Fixture::new(&config, 71));
        let _ = initialize(&daemon).await;
        let opened = daemon.call("file.open_writer", json!({
            "context": {"operation_id": "open-before-close"},
            "path": {"path": crate::device_path::from_native(&native.join("candidate.bin")).unwrap()},
            "mode": "create",
        })).await;
        assert!(opened["result"]["writer"].is_string(), "{opened}");
        let in_flight = daemon
            .session
            .admit_work()
            .expect("admits work before teardown");
        let closing_daemon = Arc::clone(&daemon);
        let closing =
            tokio::spawn(async move { closing_daemon.close(Duration::from_secs(1)).await });
        tokio::task::yield_now().await;
        assert!(!closing.is_finished());
        drop(in_flight);
        assert!(closing.await.expect("close waits for admitted work"));
        assert!(daemon.transfers.close_session().await);
        assert_eq!(
            fs::read_dir(&native)
                .expect("native directory")
                .filter_map(Result::ok)
                .filter(|entry| entry
                    .file_name()
                    .to_string_lossy()
                    .starts_with(".eip-stage-"))
                .count(),
            0
        );

        let second = Arc::new(Fixture::new(&config, 72));
        let _ = initialize(&second).await;
        assert!(second.close(Duration::from_secs(1)).await);
        let rejected = EipSessionHandler::file_write_text(
            second.opened.get().unwrap().as_ref(),
            FileWriteTextParams {
                context: EIPCallContext {
                    operation_id: "write-after-close".to_owned(),
                    timeout_ms: None,
                },
                path: EIPPath {
                    path: crate::device_path::from_native(&native.join("too-late.txt")).unwrap(),
                },
                mode: FileWriteMode::Create,
                text: "too late".to_owned(),
                executable: None,
            },
        )
        .await
        .expect_err("post-close mutation is rejected before operation admission");
        assert_eq!(rejected.data.error_type, crate::eip::ErrorType::NotReady);
        assert!(!native.join("too-late.txt").exists());
    }

    #[tokio::test]
    async fn pending_operation_wait_observes_admission_deadline_and_close() {
        let config = Config::for_test("env-test");
        let daemon = Arc::new(Fixture::new(&config, 74));
        let _ = initialize(&daemon).await;

        let admission_guard = daemon
            .track_pending_payload(&request(
                json!(70),
                "environment.describe",
                json!({"context": {"operation_id": "pending-target"}}),
            ))
            .expect("transport-read payload registers a pending target");
        let cancelling = {
            let daemon = Arc::clone(&daemon);
            tokio::spawn(async move {
                daemon
                    .operation_cancel(OperationCancelParams {
                        context: EIPCallContext {
                            operation_id: "pending-cancel".to_owned(),
                            timeout_ms: Some(1_000),
                        },
                        target_operation_id: "pending-target".to_owned(),
                    })
                    .await
            })
        };
        daemon.operations.wait_until_admission_wait().await;
        let target_params = EnvironmentDescribeParams {
            context: EIPCallContext {
                operation_id: "pending-target".to_owned(),
                timeout_ms: None,
            },
        };
        let target = daemon
            .begin_record(
                "environment.describe",
                &target_params.context,
                &target_params,
            )
            .await
            .expect("target admission succeeds");
        let BeginOutcome::New(target) = target else {
            panic!("new target operation expected");
        };
        let cancelled = cancelling
            .await
            .expect("cancel task joins")
            .expect("cancel succeeds after admission");
        assert_eq!(
            cancelled.status,
            OperationCancelStatus::CancellationRequested
        );
        daemon.operations.complete_active_for_test("pending-cancel");
        drop(target);
        drop(admission_guard);

        let timeout_guard = daemon
            .track_pending_payload(&request(
                json!(71),
                "environment.describe",
                json!({"context": {"operation_id": "timeout-target"}}),
            ))
            .expect("transport-read payload registers a timeout target");
        let timing_out = {
            let daemon = Arc::clone(&daemon);
            tokio::spawn(async move {
                daemon
                    .operation_cancel(OperationCancelParams {
                        context: EIPCallContext {
                            operation_id: "timeout-cancel".to_owned(),
                            timeout_ms: Some(100),
                        },
                        target_operation_id: "timeout-target".to_owned(),
                    })
                    .await
            })
        };
        daemon.operations.wait_until_admission_wait().await;
        let timeout = timing_out
            .await
            .expect("timeout wait joins")
            .expect_err("pending admission wait respects the cancel deadline");
        assert_eq!(timeout.data.error_type, crate::eip::ErrorType::Timeout);
        daemon.operations.complete_active_for_test("timeout-cancel");
        drop(timeout_guard);

        let close_guard = daemon
            .track_pending_payload(&request(
                json!(72),
                "environment.describe",
                json!({"context": {"operation_id": "close-target"}}),
            ))
            .expect("transport-read payload registers a close target");
        let waiting = {
            let daemon = Arc::clone(&daemon);
            tokio::spawn(async move {
                daemon
                    .operation_cancel(OperationCancelParams {
                        context: EIPCallContext {
                            operation_id: "close-cancel".to_owned(),
                            timeout_ms: Some(1_000),
                        },
                        target_operation_id: "close-target".to_owned(),
                    })
                    .await
            })
        };
        daemon.operations.wait_until_admission_wait().await;
        daemon.closed.send_replace(true);
        let closed = waiting
            .await
            .expect("close wait joins")
            .expect_err("session close terminates pending admission wait");
        assert_eq!(closed.data.error_type, crate::eip::ErrorType::NotReady);
        daemon.operations.complete_active_for_test("close-cancel");
        drop(close_guard);
    }

    #[tokio::test]
    async fn transport_teardown_bounds_stalled_admission_handoffs() {
        let config = Config::for_test("env-test");
        let daemon = Fixture::new(&config, 73);
        let _ = initialize(&daemon).await;
        let stalled = daemon
            .session
            .admit_work()
            .expect("admits a handoff before close");
        let closed = tokio::time::timeout(
            Duration::from_secs(1),
            daemon.close(Duration::from_millis(20)),
        )
        .await
        .expect("transport teardown stays bounded");
        assert!(!closed);
        drop(stalled);
    }

    #[tokio::test]
    async fn abandoned_session_construction_keeps_its_reserved_slot() {
        let slots = std::sync::Arc::new(tokio::sync::Semaphore::new(1));
        let slot = super::OpeningSession {
            permit: Some(slots.clone().try_acquire_owned().unwrap()),
            finished: Arc::new(tokio::sync::Notify::new()),
        };
        let (started, wait_for_start) = tokio::sync::oneshot::channel();
        let (finish, continue_build) = std::sync::mpsc::channel();
        let waiter = super::spawn_session_construction(slot, move || {
            started.send(()).unwrap();
            continue_build.recv().unwrap();
            Ok::<_, ()>(())
        });
        wait_for_start.await.unwrap();
        drop(waiter);
        assert!(slots.clone().try_acquire_owned().is_err());
        finish.send(()).unwrap();
        assert!(
            tokio::time::timeout(Duration::from_secs(5), slots.acquire())
                .await
                .unwrap()
                .is_ok()
        );
    }

    #[tokio::test]
    async fn cleanup_mutex_wait_consumes_the_same_session_close_budget() {
        let fixture = Fixture::new(&Config::for_test("env-test"), 73);
        initialize(&fixture).await;
        let cleanup = fixture.cleanup.lock().await;
        let _work = fixture.session.admit_work().unwrap();
        tokio::time::pause();
        let mut close = std::pin::pin!(fixture.close(Duration::from_millis(100)));
        assert!(futures_util::poll!(&mut close).is_pending());
        tokio::time::advance(Duration::from_millis(75)).await;
        drop(cleanup);
        assert!(futures_util::poll!(&mut close).is_pending());
        tokio::time::advance(Duration::from_millis(26)).await;
        assert_eq!(
            futures_util::poll!(&mut close),
            std::task::Poll::Ready(false)
        );
    }

    #[tokio::test]
    async fn first_non_initialize_request_fails_before_any_session_exists() {
        let fixture = Fixture::new(&Config::for_test("env-test"), 8);
        let response = fixture.call("device.describe", json!({})).await;
        assert_eq!(response["error"]["code"], -32001);
        assert!(!fixture.carrier.initialized());
        assert!(fixture.device.sessions().is_empty());
    }

    #[tokio::test]
    async fn monitoring_skips_busy_session_registry_and_lifecycle() {
        use std::{
            future::Future,
            task::{Context, Poll, Waker},
        };
        let mut context = Context::from_waker(Waker::noop());
        let fixture = Fixture::new(&Config::for_test("env-test"), 8);
        initialize(&fixture).await;
        {
            let _busy_registry = fixture.device.sessions();
            assert!(fixture.device.local_resources().is_none());
            assert!(matches!(
                std::pin::pin!(fixture.device.resource_metrics()).poll(&mut context),
                Poll::Ready(None)
            ));
        }
        {
            let _busy_lifecycle = fixture.session.state();
            assert!(matches!(
                std::pin::pin!(fixture.device.resource_metrics()).poll(&mut context),
                Poll::Ready(None)
            ));
        }
        {
            let _busy_output = fixture.retention.hold_registry();
            assert!(matches!(
                std::pin::pin!(fixture.device.work_active()).poll(&mut context),
                Poll::Ready(Some(false))
            ));
            let Poll::Ready(Some(metrics)) =
                std::pin::pin!(fixture.device.resource_metrics()).poll(&mut context)
            else {
                panic!("session totals should remain available");
            };
            assert_eq!(
                (
                    metrics.processes,
                    metrics.transfers,
                    metrics.retained_output_bytes
                ),
                (None, None, None)
            );
        }
        assert_eq!(fixture.device.resource_metrics().await.unwrap().sessions, 1);
    }

    #[tokio::test]
    async fn slow_upload_stays_active_while_the_writer_is_locked() {
        use crate::eip::{DataFrame, DataFrameKind, FileWriterHandle};
        let tree = TempTree::new();
        let fixture = Fixture::new(&Config::for_test("env-test"), 8);
        initialize(&fixture).await;
        let opened = fixture
            .call(
                "file.open_writer",
                json!({
                    "context": {"operation_id":"slow-upload"},
                    "path": {"path":crate::device_path::from_native(&tree.child("file")).unwrap()},
                    "mode":"create",
                }),
            )
            .await;
        let handle = opened["result"]["writer"].as_str().unwrap().to_owned();
        fixture
            .transfers
            .handle_frame(DataFrame {
                session_id: fixture.descriptor.session_id.clone(),
                kind: DataFrameKind::Attach,
                handle: handle.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .unwrap();
        {
            let _syncing = fixture.transfers.hold_writer(&handle).await;
            assert_eq!(fixture.device.work_active().await, Some(true));
            assert!(fixture.device.local_resources().unwrap().work_active);
        }
        fixture
            .transfers
            .abort_writer(&FileWriterHandle(handle))
            .await
            .unwrap();
        assert_eq!(fixture.device.work_active().await, Some(false));
    }

    #[tokio::test]
    async fn keep_awake_follows_admission_and_survives_carrier_loss() {
        let mut config = Config::for_test("env-test");
        config.keep_awake = crate::config::KeepAwakeMode::Active;
        let fixture = Fixture::new(&config, 8);
        let activity = &fixture.device.activity;
        fixture.call("directory.list", json!({})).await;
        assert_eq!(activity.snapshot(), (0, None));
        initialize(&fixture).await;
        let tail = activity.snapshot();
        assert!(tail.1.is_some());
        assert_eq!(fixture.device.work_active().await, Some(false));
        fixture.call("session.keepalive", json!({})).await;
        let stale = json!({"jsonrpc":"2.0", "id":1, "method":"file.stat", "eip_session":fixture.descriptor.session_id, "eip_owner_epoch":999, "params":{}});
        fixture
            .device
            .handle_payload_for_carrier(&fixture.carrier, &stale.to_string())
            .await;
        assert_eq!(activity.snapshot(), tail);
        let gate = fixture.history.write().await;
        let mut business = Box::pin(fixture.call("file.stat", json!({})));
        assert!(futures_util::poll!(&mut business).is_pending());
        assert_eq!(activity.snapshot().0, 1);
        drop(business);
        drop(gate);
        let tail = activity.snapshot();
        assert_eq!(tail.0, 0);
        fixture.device.detach(&fixture.carrier).await;
        assert_eq!(activity.snapshot(), tail);
    }

    #[tokio::test]
    async fn monitoring_counts_observed_resources_not_reserved_allowances() {
        let tree = TempTree::new();
        let mut config = Config::for_test("env-test");
        config.runtime =
            Some(crate::runtime::RuntimeState::prepare(&tree.child("runtime")).unwrap());
        let fixture = Fixture::new(&config, 8);
        let empty = fixture.device.resource_metrics().await.unwrap();
        assert_eq!(
            (
                empty.sessions,
                empty.connections,
                empty.processes,
                empty.transfers
            ),
            (0, 0, Some(0), Some(0))
        );
        let connection = fixture.device.connection_guard();
        initialize(&fixture).await;
        let (output, other) = fixture.retention.create_live_pair().await.unwrap();
        output.append(b"hello").await;
        let usage = fixture.device.resource_metrics().await.unwrap();
        assert_eq!((usage.sessions, usage.connections), (1, 1));
        assert_eq!(usage.retained_output_bytes, Some(5));
        assert!(fixture.device.retention_quota.usage().0 > 5);
        fixture.session.state().owner = None;
        assert_eq!(fixture.device.resource_metrics().await.unwrap().sessions, 1);
        drop(connection);
        assert_eq!(
            fixture.device.resource_metrics().await.unwrap().connections,
            0
        );
        output.complete().await;
        other.complete().await;
        assert!(fixture.close(Duration::from_secs(1)).await);
        let closed = fixture.device.resource_metrics().await.unwrap();
        assert_eq!(closed.sessions, 0);
        assert_eq!(closed.retained_output_bytes, Some(0));
    }

    #[tokio::test]
    async fn session_keepalive_does_not_refresh_retained_output() {
        let tree = TempTree::new();
        let mut config = Config::for_test("env-test");
        config.runtime =
            Some(crate::runtime::RuntimeState::prepare(&tree.child("runtime")).unwrap());
        let fixture = Fixture::new(&config, 8);
        initialize(&fixture).await;
        let (stdout, stderr) = fixture.retention.create_live_pair().await.unwrap();
        for output in [&stdout, &stderr] {
            output.complete().await;
            output.detach();
        }
        let last_access = stdout.last_access();
        assert_eq!(
            fixture.call("session.keepalive", json!({})).await["result"]["alive"],
            true
        );
        assert_eq!(stdout.last_access(), last_access);
    }

    #[tokio::test]
    async fn pressure_reclaims_expired_owner_before_healthy_history() {
        let tree = TempTree::new();
        let mut config = Config::for_test("env-test");
        config.runtime =
            Some(crate::runtime::RuntimeState::prepare(&tree.child("runtime")).unwrap());
        config.limits.max_sessions = 2;
        config.limits.max_output_preview_bytes = 4;
        config.limits.max_output_bytes_per_stream = 4;
        config.limits.max_spool_bytes = 16;
        config.limits.max_device_spool_bytes = 16;
        let fixture = Fixture::new(&config, 8);
        initialize(&fixture).await;
        let opened = fixture
            .call("session.open", fixture.open_params(json!([])))
            .await;
        let abandoned = fixture
            .device
            .lookup(
                opened["result"]["descriptor"]["session_id"]
                    .as_str()
                    .unwrap(),
            )
            .unwrap();
        let (a, b) = abandoned.retention.create_live_pair().await.unwrap();
        a.append(b"1234").await;
        b.append(b"5678").await;
        a.complete().await;
        b.complete().await;
        let (kept, empty) = fixture.retention.create_live_pair().await.unwrap();
        kept.append(b"ok").await;
        kept.complete().await;
        empty.complete().await;
        kept.detach();
        empty.detach();
        assert!(fixture.retention.pair_deficit().1);
        abandoned.session.state().last_activity =
            super::Instant::now() - config.session_idle_timeout;
        let result = fixture
            .call("session.open", fixture.open_params(json!([])))
            .await;
        assert!(result.get("result").is_some(), "{result}");
        assert!(
            fixture
                .device
                .lookup(&abandoned.descriptor.session_id)
                .is_err()
        );
        assert!(
            fixture
                .retention
                .read(
                    &crate::eip::OutputReadParams {
                        context: EIPCallContext {
                            operation_id: "read-kept".into(),
                            timeout_ms: None
                        },
                        reference: kept.reference().clone(),
                        start_offset: 0,
                        wait_ms: 0,
                        max_bytes: 65536,
                    },
                    super::Instant::now() + Duration::from_secs(1),
                    Duration::from_millis(25),
                    None,
                )
                .await
                .is_ok()
        );
        assert_eq!(fixture.device.retention_quota.usage().0, 2);
        assert!(fixture.device.drain(Duration::from_secs(1)).await);
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn shell_admission_reclaims_expired_device_spool_before_healthy_history() {
        let tree = TempTree::new();
        let mut config = Config::for_test("env-test");
        config.runtime =
            Some(crate::runtime::RuntimeState::prepare(&tree.child("runtime")).unwrap());
        config.command = Some(
            serde_json::from_value(json!({
                "full_control": false, "base_environment": {},
                "trusted_executable_roots": ["/bin", "/usr/bin"], "shell_profiles": [],
                "max_arguments": 16, "max_argument_bytes": 4096,
                "max_environment_entries": 16, "max_environment_bytes": 4096
            }))
            .unwrap(),
        );
        config.limits.max_output_preview_bytes = 4;
        config.limits.max_output_bytes_per_stream = 4;
        config.limits.max_spool_bytes = 16;
        config.limits.max_device_spool_bytes = 16;
        let fixture = Fixture::new(&config, 8);
        initialize(&fixture).await;
        let opened = fixture
            .call("session.open", fixture.open_params(json!([])))
            .await;
        let expired_id = opened["result"]["descriptor"]["session_id"]
            .as_str()
            .unwrap();
        let expired = fixture.device.lookup(expired_id).unwrap();
        let slow = fixture
            .call("session.open", fixture.open_params(json!([])))
            .await;
        let slow = fixture
            .device
            .lookup(slow["result"]["descriptor"]["session_id"].as_str().unwrap())
            .unwrap();
        let slow_cleanup = slow.cleanup.lock().await;
        let (a, b) = expired.retention.create_live_pair().await.unwrap();
        a.append(b"1234").await;
        b.append(b"5678").await;
        a.complete().await;
        b.complete().await;
        let (kept, empty) = fixture.retention.create_live_pair().await.unwrap();
        kept.append(b"ok").await;
        kept.complete().await;
        empty.complete().await;
        kept.detach();
        empty.detach();
        assert_eq!(fixture.retention.pair_deficit(), (false, true));
        let expired_at = super::Instant::now() - config.session_idle_timeout;
        expired.session.state().last_activity = expired_at;
        slow.session.state().last_activity = expired_at;
        let ran = tokio::time::timeout(Duration::from_secs(2), fixture.call("shell.exec", json!({
            "context": {"operation_id": "pressure-shell"},
            "request": {"command": {"kind": "argv", "executable_spec": {"kind": "name", "name": "sh"}, "arguments": ["-c", "exit 0"]}},
        }))).await.expect("available capacity must not wait for unrelated cleanup");
        drop(slow_cleanup);
        // The test binary cannot handshake as the native supervisor. A receipt
        // establishes dispatch admission, independent of that native failure.
        assert!(
            fixture
                .operations
                .receipt_by_operation("pressure-shell")
                .is_some(),
            "{ran}"
        );
        assert!(fixture.device.lookup(expired_id).is_err());
        let output = fixture
            .call(
                "output.read",
                json!({
                    "context": {"operation_id": "read-kept"}, "reference": kept.reference(),
                    "start_offset": 0, "max_bytes": 2,
                }),
            )
            .await;
        assert_eq!(output["result"]["data"]["data"], "b2s", "{output}");
        assert!(fixture.device.drain(Duration::from_secs(1)).await);
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn timed_out_process_admission_leaves_reclamation_owned_until_both_outputs_settle() {
        for expired_history in [true, false] {
            let tree = TempTree::new();
            let mut config = Config::for_test("env-test");
            config.runtime =
                Some(crate::runtime::RuntimeState::prepare(&tree.child("runtime")).unwrap());
            config.command = Some(
                serde_json::from_value(json!({
                    "full_control": false, "base_environment": {},
                    "trusted_executable_roots": ["/bin", "/usr/bin"], "shell_profiles": [],
                    "max_arguments": 16, "max_argument_bytes": 4096,
                    "max_environment_entries": 16, "max_environment_bytes": 4096
                }))
                .unwrap(),
            );
            config.limits.max_spool_objects = 2;
            if expired_history {
                config.limits.max_device_spool_objects = 2;
                config.limits.operation_record_ttl_ms = 1;
            }
            let fixture = Fixture::new(&config, 8);
            initialize(&fixture).await;
            let execution = fixture.execution.as_ref().unwrap();
            let started = execution.test_completed_start(0, b"kept").await;
            let process = started.info(execution).unwrap();
            drop(started);
            let previous = EIPCallContext {
                operation_id: "old-process".into(),
                timeout_ms: None,
            };
            let crate::operation::BeginOutcome::New(operation) = fixture
                .begin_record("process.start", &previous, &json!({"context": previous}))
                .await
                .unwrap()
            else {
                panic!("expected a new ledger record");
            };
            operation
                .finish(&json!({"process": process}), None)
                .unwrap();
            assert_eq!(fixture.retention.quota(), (4, 2));
            if expired_history {
                let expired_at = super::Instant::now() + fixture.history_ttl;
                tokio::time::sleep_until(expired_at.into()).await;
            }

            let (locked, hold) = tokio::sync::oneshot::channel();
            let (release, unlock) = tokio::sync::oneshot::channel();
            let retention = fixture.retention.clone();
            let stderr = process.output.stderr.reference.clone();
            let blocking =
                tokio::spawn(
                    async move { retention.hold_io_for_test(&stderr, locked, unlock).await },
                );
            hold.await.unwrap();
            let launch = fixture.call("process.start", json!({
                "context": {"operation_id": "expired-start", "timeout_ms": 500},
                "request": {"command": {"kind": "argv", "executable_spec": {"kind": "name", "name": "sh"}, "arguments": ["-c", "exit 0"]}},
            }));
            tokio::pin!(launch);
            // stdout is physically gone; the hidden stderr still has a charged
            // owner until its I/O lock is released and unlink settles.
            tokio::select! {
                response = &mut launch => panic!("request completed before reclamation started: {response}"),
                () = async { while fixture.retention.quota() != (0, 1) { tokio::task::yield_now().await; } } => {}
            }
            let response = tokio::time::timeout(Duration::from_secs(2), &mut launch)
                .await
                .unwrap();
            assert_eq!(
                response["error"]["data"]["error_type"], "timeout",
                "{response}"
            );
            assert!(!fixture.operations.contains("expired-start"));
            assert!(
                fixture.history.try_read().is_err(),
                "the cleanup owner must retain the history gate"
            );
            release.send(()).unwrap();
            blocking.await.unwrap();
            let _history = tokio::time::timeout(Duration::from_secs(2), fixture.history.read())
                .await
                .unwrap();
            assert!(execution.inspect(&process.handle).is_err());
            assert_eq!(fixture.retention.quota(), (0, 0));
            fixture.operations.collect();
            if !expired_history {
                assert!(
                    fixture.operations.reclaim_ordinary(),
                    "old process must no longer pin its record"
                );
            }
        }
    }

    #[cfg(any(unix, windows))]
    #[tokio::test]
    async fn process_collection_hides_both_outputs_on_second_unlink_failure() {
        let tree = TempTree::new();
        let mut config = Config::for_test("env-test");
        config.runtime =
            Some(crate::runtime::RuntimeState::prepare(&tree.child("runtime")).unwrap());
        config.command = Some(
            serde_json::from_value(json!({
                "full_control": false, "base_environment": {}, "trusted_executable_roots": [],
                "shell_profiles": [], "max_arguments": 16, "max_argument_bytes": 4096,
                "max_environment_entries": 16, "max_environment_bytes": 4096
            }))
            .unwrap(),
        );
        let fixture = Fixture::new(&config, 8);
        initialize(&fixture).await;
        let execution = fixture.execution.as_ref().unwrap();
        let started = execution.test_completed_start(0, b"stdout").await;
        let process = started.info(execution).unwrap();
        drop(started);
        let reference = process.output.stderr.reference.clone();
        let path = config
            .runtime
            .as_ref()
            .unwrap()
            .spool()
            .join(format!("{}.spool", reference.0));
        #[cfg(windows)]
        let locked = {
            use std::os::windows::fs::OpenOptionsExt;
            std::fs::OpenOptions::new()
                .read(true)
                .share_mode(1)
                .open(&path)
                .unwrap()
        };
        #[cfg(not(windows))]
        {
            std::fs::remove_file(&path).unwrap();
            std::fs::create_dir(&path).unwrap();
        }
        let mut pins_released = false;
        let history = fixture.history.write().await;
        execution
            .collect(Duration::ZERO, || false, |_| true, |_| pins_released = true)
            .await;
        drop(history);
        assert!(pins_released);
        assert!(execution.inspect(&process.handle).is_err());
        assert!(path.exists());
        assert_eq!(fixture.retention.quota(), (0, 1));
        for output in [process.output.stdout, process.output.stderr] {
            let read = fixture
                .call(
                    "output.read",
                    json!({
                        "context": {"operation_id": format!("read-{}", output.reference.0)},
                        "reference": output.reference, "start_offset": 0, "max_bytes": 1
                    }),
                )
                .await;
            assert_eq!(
                read["error"]["data"]["error_type"], "invalid_handle",
                "{read}"
            );
        }
        #[cfg(windows)]
        drop(locked);
        #[cfg(not(windows))]
        std::fs::remove_dir(&path).unwrap();
        fixture
            .retention
            .collect(Duration::MAX, || false, |_| panic!("already unpinned"))
            .await;
        assert_eq!(fixture.retention.quota(), (0, 0));
        assert!(!path.exists());
    }

    #[tokio::test]
    async fn lost_open_expires_and_capacity_admission_reclaims_only_expired_sessions() {
        let mut config = Config::for_test("env-test");
        config.limits.max_sessions = 1;
        let fixture = Fixture::new(&config, 8);
        fixture.call("initialize", initialize_params()).await;
        // No requester retains this response or renews the new Session.
        drop(
            fixture
                .call("session.open", fixture.open_params(json!([])))
                .await,
        );
        let abandoned = fixture.device.sessions().values().next().unwrap().clone();
        let busy = fixture
            .call("session.open", fixture.open_params(json!([])))
            .await;
        assert_eq!(busy["error"]["data"]["error_type"], "busy");
        abandoned.session.state().last_activity =
            super::Instant::now() - config.session_idle_timeout;
        let replacement = fixture
            .call("session.open", fixture.open_params(json!([])))
            .await;
        let replacement_id = replacement["result"]["descriptor"]["session_id"]
            .as_str()
            .unwrap();
        assert_ne!(replacement_id, abandoned.descriptor.session_id);
        assert!(
            fixture
                .device
                .lookup(&abandoned.descriptor.session_id)
                .is_err()
        );
        assert_eq!(fixture.device.sessions().len(), 1);
        assert!(*abandoned.subscribe_closed().borrow());
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[tokio::test]
    async fn overlapping_response_handoffs_pin_mutation_and_replay_under_small_ledger_capacity() {
        let tree = TempTree::new();
        let mut config = Config::for_test("env-test");
        config.limits.max_concurrent_operations = 1;
        config.limits.max_operation_records = 2;
        let fixture = Fixture::new(&config, 8);
        initialize(&fixture).await;
        let write = |id: &str| {
            json!({
                "context":{"operation_id":id},
                "path":{"path":crate::device_path::from_native(&tree.child(id)).unwrap()},
                "mode":"create","text":id,
            })
        };
        assert!(
            fixture
                .call("file.write_text", write("reclaimable"))
                .await
                .get("result")
                .is_some()
        );
        let payload = request(json!(3), "file.write_text", write("held"));
        let (bytes, initial_handoff) = fixture
            .handle_payload_for_carrier(&payload)
            .await
            .into_parts();
        let response: Value = serde_json::from_slice(&bytes).unwrap();
        assert!(response.get("result").is_some(), "{response}");
        assert!(
            fixture
                .call("file.write_text", write("new"))
                .await
                .get("result")
                .is_some()
        );
        assert!(
            fixture
                .operations
                .receipt_by_operation("reclaimable")
                .is_none()
        );
        assert!(fixture.operations.receipt_by_operation("held").is_some());
        let (bytes, replay_handoff) = fixture
            .handle_payload_for_carrier(&payload)
            .await
            .into_parts();
        assert_eq!(serde_json::from_slice::<Value>(&bytes).unwrap(), response);
        initial_handoff.unwrap().complete();
        assert!(fixture.operations.reclaim_ordinary());
        assert!(fixture.operations.receipt_by_operation("held").is_some());
        assert!(!fixture.operations.reclaim_ordinary());
        drop(replay_handoff.unwrap());
        assert!(fixture.operations.reclaim_ordinary());
        assert!(fixture.operations.receipt_by_operation("held").is_none());
        assert_eq!(fs::read(tree.child("held")).unwrap(), b"held");
    }

    #[tokio::test]
    async fn active_only_operation_ids_are_reusable_after_response_handoff() {
        let config = Config::for_test("env-test");
        let daemon = Fixture::new(&config, 9);
        let _ = initialize(&daemon).await;
        let describe = request(
            json!(2),
            "environment.describe",
            json!({"context": {"operation_id": "describe-once"}}),
        );

        let first: Value = serde_json::from_slice(&daemon.handle_payload(&describe).await)
            .expect("response is JSON");
        assert_eq!(first["result"]["descriptor"]["generation"], 9);
        assert_eq!(daemon.operations.record_stats().1, 0);
        let repeated: Value = serde_json::from_slice(&daemon.handle_payload(&describe).await)
            .expect("response is JSON");
        assert_eq!(repeated["result"], first["result"]);
        assert_eq!(daemon.operations.record_stats().1, 0);
    }

    #[tokio::test]
    async fn explicit_defaults_use_typed_identity_for_active_handoff() {
        let config = Config::for_test("env-test");
        let daemon = Fixture::new(&config, 91);
        let _ = initialize(&daemon).await;
        let payload = request(
            json!(2),
            "environment.describe",
            json!({
                "context": {
                    "operation_id": "describe-explicit-default",
                    "timeout_ms": null
                }
            }),
        );

        for _ in 0..2 {
            let response = daemon.handle_payload_for_carrier(&payload).await;
            let (payload, handoff) = response.into_parts();
            let response: Value = serde_json::from_slice(&payload).expect("response is JSON");
            assert_eq!(response["result"]["descriptor"]["generation"], 91);
            handoff
                .expect("successful active-only response has an exact handoff")
                .complete();
            assert_eq!(daemon.operations.record_stats().1, 0);
        }
    }

    #[tokio::test]
    async fn operation_ledger_memory_is_bounded_by_id_and_record_limits() {
        let mut config = Config::for_test("env-test");
        config.limits.max_concurrent_operations = 1;
        config.limits.max_operation_records = 2;
        let daemon = Fixture::new(&config, 10);
        let _ = initialize(&daemon).await;

        for (request_id, suffix) in [(2, 'a'), (3, 'b')] {
            let operation_id = format!("{}{suffix}", "🧪".repeat(127));
            let response: Value = serde_json::from_slice(
                &daemon
                    .handle_payload(&request(
                        json!(request_id),
                        "environment.describe",
                        json!({"context": {"operation_id": operation_id}}),
                    ))
                    .await,
            )
            .expect("response is JSON");
            assert_eq!(response["result"]["descriptor"]["generation"], 10);
        }

        let too_long: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(4),
                    "environment.describe",
                    json!({"context": {"operation_id": "🧪".repeat(129)}}),
                ))
                .await,
        )
        .expect("response is JSON");
        assert_eq!(too_long["error"]["code"], -32602);

        let (active, records, identifier_bytes) = daemon.operations.record_stats();
        assert_eq!(active, 0);
        assert_eq!(records, 0);
        assert_eq!(identifier_bytes, 0);
    }

    #[tokio::test]
    async fn active_only_ids_do_not_consume_terminal_capacity() {
        let mut config = Config::for_test("env-test");
        config.limits.max_concurrent_operations = 1;
        config.limits.max_operation_records = 1;
        let daemon = Fixture::new(&config, 10);
        let _ = initialize(&daemon).await;
        for (request_id, operation_id) in [(2, "first"), (3, "second"), (4, "first")] {
            let response: Value = serde_json::from_slice(
                &daemon
                    .handle_payload(&request(
                        json!(request_id),
                        "environment.describe",
                        json!({"context": {"operation_id": operation_id}}),
                    ))
                    .await,
            )
            .expect("response is JSON");
            assert_eq!(response["result"]["descriptor"]["generation"], 10);
        }
    }

    #[tokio::test]
    async fn known_unadvertised_method_is_unsupported() {
        let config = Config::for_test("env-test");
        let daemon = Fixture::new(&config, 9);
        let _ = initialize(&daemon).await;

        let response: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(2),
                    "process.inspect",
                    json!({"context": {"operation_id": "list-1"}}),
                ))
                .await,
        )
        .expect("response is JSON");

        assert_eq!(response["error"]["code"], -32012);
        assert_eq!(response["error"]["data"]["error_type"], "unsupported");
    }

    #[tokio::test]
    async fn unknown_method_is_method_not_found() {
        let config = Config::for_test("env-test");
        let daemon = Fixture::new(&config, 9);
        let _ = initialize(&daemon).await;

        let response: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(2),
                    "vendor.unknown",
                    json!({"context": {"operation_id": "unknown-method"}}),
                ))
                .await,
        )
        .expect("response is JSON");

        assert_eq!(response["error"]["code"], -32601);
        assert_eq!(response["error"]["data"]["error_type"], "method_not_found");
    }

    #[cfg(target_os = "linux")]
    #[tokio::test]
    async fn oversized_reader_open_response_releases_transfer_capacity() {
        let tree = TempTree::new();
        let native = tree.child("native");
        let mut nested = native.clone();
        fs::create_dir(&native).unwrap();
        for _ in 0..16 {
            nested.push("d".repeat(230));
            fs::create_dir(&nested).unwrap();
        }
        let long = nested.join("f".repeat(160));
        let short = native.join("short.txt");
        fs::write(&long, "long").unwrap();
        fs::write(&short, "short").unwrap();
        let mut config = Config::for_test("env-test");
        config.default_working_directory = crate::device_path::from_native(&native).unwrap();
        config.limits.max_concurrent_file_transfers = 1;
        let daemon = Fixture::new(&config, 12);
        initialize(&daemon).await;

        let params = |id: &str, path: &std::path::Path| {
            json!({"context": {"operation_id": id},
                "path": {"path": crate::device_path::from_native(path).unwrap()}})
        };
        let mut request: Value = serde_json::from_str(&request(
            json!("\u{0001}".repeat(120)),
            "file.open_reader",
            params("oversize", &long),
        ))
        .unwrap();
        request["eip_max_response_bytes"] = json!(4096);
        let failed: Value =
            serde_json::from_slice(&daemon.handle_payload(&request.to_string()).await).unwrap();
        assert_eq!(
            failed["error"]["message"], "method response exceeds requested byte budget",
            "{failed}"
        );

        let opened = daemon
            .call("file.open_reader", params("next-open", &short))
            .await;
        assert!(opened["result"]["reader"].is_string(), "{opened}");
    }

    #[tokio::test]
    async fn operation_namespace_and_session_resource_replay_are_unified() {
        let tree = TempTree::new();
        let native = tree.child("native");
        fs::create_dir(&native).expect("native root");
        fs::write(native.join("replay.txt"), "replay").expect("replay source");
        let mut config = Config::for_test("env-test");
        config.default_working_directory = crate::device_path::from_native(&native).unwrap();
        let daemon = Fixture::new(&config, 12);
        let _ = initialize(&daemon).await;

        let described: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(10),
                    "environment.describe",
                    json!({"context": {"operation_id": "cross-method"}}),
                ))
                .await,
        )
        .expect("describe response");
        assert_eq!(described["result"]["descriptor"]["generation"], 12);
        let collided: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(11),
                    "file.stat",
                    json!({
                        "context": {"operation_id": "cross-method"},
                        "path": {"path": crate::device_path::from_native(&native).unwrap()}
                    }),
                ))
                .await,
        )
        .expect("collision response");
        assert!(collided.get("result").is_some());

        let open_params = |operation_id: &str| {
            json!({
                "context": {"operation_id": operation_id},
                "path": {"path": crate::device_path::from_native(&native.join("replay.txt")).unwrap()}
            })
        };
        let opened: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(12),
                    "file.open_reader",
                    open_params("reader-open-1"),
                ))
                .await,
        )
        .expect("reader open response");
        let reader = opened["result"]["reader"].clone();
        assert_eq!(reader, "reader-c-1");
        let repeated: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(13),
                    "file.open_reader",
                    open_params("reader-open-1"),
                ))
                .await,
        )
        .expect("reader repeat response");
        assert_eq!(repeated["result"]["reader"], "reader-c-2");
        let independently_opened: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(14),
                    "file.open_reader",
                    open_params("reader-open-2"),
                ))
                .await,
        )
        .expect("independent reader response");
        assert_eq!(independently_opened["result"]["reader"], "reader-c-3");
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[tokio::test]
    async fn resource_and_transfer_candidates_share_one_candidate_quota() {
        let tree = TempTree::new();
        let native = tree.child("native");
        fs::create_dir(&native).expect("native root");
        let mut config = Config::for_test("env-test");
        config.limits.max_staged_file_objects = 1;
        config.limits.max_staged_file_bytes = 1024;
        config.default_working_directory = crate::device_path::from_native(&native).unwrap();
        let daemon = Fixture::new(&config, 73);
        let _ = initialize(&daemon).await;

        let opened: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(2),
                    "file.open_writer",
                    json!({
                        "context": {"operation_id": "quota-writer-open"},
                        "path": {"path": crate::device_path::from_native(&native.join("writer.bin")).unwrap()},
                        "mode": "create"
                    }),
                ))
                .await,
        )
        .expect("writer response");
        let writer = opened["result"]["writer"].clone();
        assert_eq!(writer, "writer-21-1");

        let blocked: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(3),
                    "file.write_text",
                    json!({
                        "context": {"operation_id": "quota-write-blocked"},
                        "path": {"path": crate::device_path::from_native(&native.join("inline.txt")).unwrap()},
                        "mode": "create",
                        "text": "blocked"
                    }),
                ))
                .await,
        )
        .expect("blocked write response");
        assert_eq!(blocked["error"]["data"]["error_type"], "quota_exceeded");
        assert!(!native.join("inline.txt").exists());

        let aborted: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(4),
                    "file.abort_writer",
                    json!({
                        "context": {"operation_id": "quota-writer-abort"},
                        "writer": writer
                    }),
                ))
                .await,
        )
        .expect("abort response");
        assert_eq!(aborted["result"]["status"], "aborted");

        let written: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(5),
                    "file.write_text",
                    json!({
                        "context": {"operation_id": "quota-write-after-abort"},
                        "path": {"path": crate::device_path::from_native(&native.join("inline.txt")).unwrap()},
                        "mode": "create",
                        "text": "released"
                    }),
                ))
                .await,
        )
        .expect("write response");
        assert_eq!(written["result"]["bytes_written"], 8);
        assert_eq!(
            fs::read_to_string(native.join("inline.txt")).expect("inline target"),
            "released"
        );
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[tokio::test]
    async fn configured_resource_handlers_return_receipts_and_reconcile() {
        let tree = TempTree::new();
        let native = tree.child("native");
        fs::create_dir(&native).expect("native root");
        let mut config = Config::for_test("env-test");
        // This test exercises real filesystem I/O and reconciliation, not idle expiry.
        config.session_idle_timeout = std::time::Duration::from_secs(60);
        config.default_working_directory = crate::device_path::from_native(&native).unwrap();
        let daemon = Fixture::new(&config, 12);
        let initialized = initialize(&daemon).await;
        let available_methods = initialized["result"]["descriptor"]["available_methods"]
            .as_array()
            .expect("available methods array");
        for method in ["file.stat", "file.write_text", "file.find", "file.search"] {
            assert!(available_methods.iter().any(|value| value == method));
        }

        let write: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(2),
                    "file.write_text",
                    json!({
                        "context": {"operation_id": "write-e2e"},
                        "path": {"path": crate::device_path::from_native(&native.join("block2.txt")).unwrap()},
                        "mode": "create",
                        "text": "block2\n"
                    }),
                ))
                .await,
        )
        .expect("write response");
        assert_eq!(write["result"]["bytes_written"], 7);
        assert_eq!(
            fs::read_to_string(native.join("block2.txt")).expect("file"),
            "block2\n"
        );
        let receipt: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(3),
                    "receipt.get",
                    json!({
                        "context": {"operation_id": "receipt-e2e"},
                        "operation_id": "write-e2e"
                    }),
                ))
                .await,
        )
        .expect("receipt response");
        assert!(receipt.get("error").is_none(), "{receipt}");
        assert_eq!(receipt["result"]["receipt"]["operation_id"], "write-e2e");
        assert_eq!(receipt["result"]["receipt"]["outcome"], "succeeded");

        let read: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(4),
                    "file.read_text",
                    json!({
                        "context": {"operation_id": "read-e2e"},
                        "path": {"path": crate::device_path::from_native(&native.join("block2.txt")).unwrap()},
                        "line_offset": 0,
                        "line_limit": 1,
                        "max_line_length": 2000
                    }),
                ))
                .await,
        )
        .expect("read response");
        assert_eq!(read["result"]["text"], "block2\n");
        assert_eq!(read["result"]["line_offset"], 0);
        assert_eq!(read["result"]["lines_read"], 1);
        assert_eq!(read["result"]["has_more"], false);

        let failed: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(41),
                    "file.write_text",
                    json!({
                        "context": {"operation_id": "failed-write"},
                        "path": {"path": crate::device_path::from_native(&native.join("missing.txt")).unwrap()},
                        "mode": "replace",
                        "text": "never committed"
                    }),
                ))
                .await,
        )
        .expect("failed mutation response");
        assert_eq!(
            failed["error"]["data"]["receipt"]["operation_id"],
            "failed-write"
        );
        assert_eq!(failed["error"]["data"]["receipt"]["outcome"], "failed");
        let failed_receipt: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(42),
                    "receipt.get",
                    json!({
                        "context": {"operation_id": "failed-receipt"},
                        "operation_id": "failed-write"
                    }),
                ))
                .await,
        )
        .expect("failed receipt response");
        assert_eq!(failed_receipt["result"]["receipt"]["outcome"], "failed");
        let failed_replay: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(43),
                    "file.write_text",
                    json!({
                        "context": {"operation_id": "failed-write"},
                        "path": {"path": crate::device_path::from_native(&native.join("missing.txt")).unwrap()},
                        "mode": "replace",
                        "text": "never committed"
                    }),
                ))
                .await,
        )
        .expect("failed replay response");
        assert_eq!(
            failed_replay["error"]["data"]["error_type"],
            failed["error"]["data"]["error_type"]
        );
        assert_eq!(
            failed_replay["error"]["data"]["receipt"],
            failed["error"]["data"]["receipt"]
        );
        assert_eq!(
            failed_replay["error"]["data"]["operation_id"],
            "failed-write"
        );

        let cancelled: Value = serde_json::from_slice(
            &daemon
                .handle_payload(&request(
                    json!(5),
                    "operation.cancel",
                    json!({
                        "context": {"operation_id": "cancel-e2e"},
                        "target_operation_id": "write-e2e"
                    }),
                ))
                .await,
        )
        .expect("cancel response");
        assert_eq!(cancelled["result"]["status"], "already_terminal");
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn interruption_after_initial_ack_preserves_background_evidence() {
        let tree = TempTree::new();
        let mut config = Config::for_test("env-test");
        config.runtime =
            Some(crate::runtime::RuntimeState::prepare(&tree.child("runtime")).unwrap());
        config.command = Some(
            serde_json::from_value(json!({
                "full_control": false, "base_environment": {},
                "trusted_executable_roots": ["/bin", "/usr/bin"], "shell_profiles": [],
                "max_arguments": 16, "max_argument_bytes": 4096,
                "max_environment_entries": 16, "max_environment_bytes": 4096
            }))
            .unwrap(),
        );
        let fixture = Fixture::new(&config, 8);
        initialize(&fixture).await;
        let execution = fixture.execution.as_ref().unwrap();
        let started = execution.test_completed_start(7, b"kept").await;
        let error = super::interrupted_background_start(
            execution,
            &started,
            super::OperationInterruption::Cancelled,
        )
        .await;
        assert_eq!(error.data.error_type, crate::eip::ErrorType::Cancelled);
        assert_eq!(error.data.accepted_stdin_bytes, Some(7));
        let process = error
            .data
            .process
            .expect("confirmed process evidence survives cancellation");
        assert_eq!(
            execution.inspect(&process.handle).unwrap().handle,
            process.handle
        );
        let output = fixture.call("output.read", json!({
            "context": {"operation_id": "read-after-ack"}, "reference": process.output.stdout.reference,
            "start_offset": 0, "max_bytes": 4,
        })).await;
        assert_eq!(output["result"]["data"]["data"], "a2VwdA", "{output}");
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn abandoned_process_start_waiter_retains_terminal_evidence() {
        use std::{future::Future, task::Poll};
        for draining in [false, true] {
            let mut config = Config::for_test("env-test");
            config.command = Some(
                serde_json::from_value(json!({
                    "full_control": false, "base_environment": {},
                    "trusted_executable_roots": ["/bin", "/usr/bin"], "shell_profiles": [],
                    "max_arguments": 16, "max_argument_bytes": 4096,
                    "max_environment_entries": 16, "max_environment_bytes": 4096
                }))
                .unwrap(),
            );
            let daemon = Fixture::new(&config, 13);
            initialize(&daemon).await;
            let params: crate::eip::ProcessStartParams = serde_json::from_value(json!({
                "context": {"operation_id": "abandoned-start"},
                "request": {"command": {"kind": "argv",
                    "executable_spec": {"kind": "name", "name": "sh"},
                    "arguments": ["-c", "exit 0"]}}
            }))
            .unwrap();
            let payload = request(
                json!(3),
                "process.start",
                serde_json::to_value(&params).unwrap(),
            );
            let mut waiter = Box::pin(daemon.handle_payload_for_carrier(&payload));
            // Poll exactly once on the current-thread runtime: ownership must
            // transfer before the response waiter's first suspension.
            std::future::poll_fn(|cx| {
                assert!(waiter.as_mut().poll(cx).is_pending());
                Poll::Ready(())
            })
            .await;
            drop(waiter);
            assert_eq!(
                daemon.operations.active_owned_ids(),
                vec!["abandoned-start"]
            );
            if draining {
                daemon.operations.begin_drain();
            }
            tokio::time::timeout(
                Duration::from_secs(5),
                daemon.operations.wait_until_owned_idle(),
            )
            .await
            .expect("owned start settles without its waiter");
            // The unit-test executable cannot run the internal supervisor. Its
            // failed handshake must still publish a terminal failure, not leave
            // the original start permanently in the Completing state.
            assert!(
                daemon
                    .operations
                    .resolve("process.start", "abandoned-start")
                    .expect("terminal evidence remains available")
                    .is_err()
            );
            assert!(matches!(
                daemon
                    .begin_record("process.start", &params.context, &params)
                    .await
                    .unwrap(),
                BeginOutcome::ReplayFailure(_)
            ));
        }
    }

    #[tokio::test]
    async fn abandoned_waiter_does_not_end_owned_native_mutation_early() {
        let config = Config::for_test("env-test");
        let daemon = Fixture::new(&config, 13);
        let _ = initialize(&daemon).await;
        let params = FileWriteTextParams {
            context: EIPCallContext {
                operation_id: "drain-write".to_owned(),
                timeout_ms: None,
            },
            path: EIPPath {
                path: "/drain.txt".to_owned(),
            },
            mode: FileWriteMode::Create,
            text: "drain".to_owned(),
            executable: None,
        };
        let operation = match daemon
            .begin_record("file.write_text", &params.context, &params)
            .await
            .expect("operation is admitted")
        {
            BeginOutcome::New(operation) => operation,
            BeginOutcome::Replay(_) | BeginOutcome::ReplayFailure(_) => {
                panic!("new operation expected")
            }
        };
        let (operation, receipt) =
            mutation_receipt(operation, "file.write_text").expect("receipt is armed");
        let gate = Arc::new((Mutex::new(false), Condvar::new()));
        let blocking_gate = Arc::clone(&gate);
        let (started_tx, started_rx) = tokio::sync::oneshot::channel();
        let owned =
            daemon
                .operations
                .spawn_owned(params.context.operation_id.clone(), async move {
                    tokio::task::spawn_blocking(move || {
                        let _ = started_tx.send(());
                        let (released, changed) = &*blocking_gate;
                        let mut released = released.lock().unwrap_or_else(PoisonError::into_inner);
                        while !*released {
                            released = changed
                                .wait(released)
                                .unwrap_or_else(PoisonError::into_inner);
                        }
                    })
                    .await
                    .expect("blocking worker exits");
                    operation
                        .finish(&json!({"completed": true}), Some(receipt))
                        .expect("operation finishes");
                    Ok(json!({"completed": true}))
                });
        let response_waiter = tokio::spawn(async move {
            let _ = owned.await;
        });
        started_rx.await.expect("blocking worker starts");
        response_waiter.abort();
        assert!(
            response_waiter
                .await
                .expect_err("response waiter is cancelled")
                .is_cancelled()
        );
        assert_eq!(daemon.operations.record_stats().0, 1);
        assert_eq!(
            daemon.operations.active_owned_ids(),
            vec!["drain-write".to_owned()]
        );
        // An accepted native effect keeps its identity across takeover, even
        // after the response waiter disappears.
        let mut attach: Value = serde_json::from_str(&daemon.scoped_payload(&request(
            json!(9),
            "session.attach",
            json!({}),
        )))
        .unwrap();
        attach["eip_owner_epoch"] = json!(2);
        let attached = daemon
            .device
            .handle_payload_for_carrier(&daemon.carrier, &attach.to_string())
            .await;
        let attached: Value = serde_json::from_slice(&attached.payload).unwrap();
        assert_eq!(attached["result"]["descriptor"]["owner_epoch"], 2);
        let activity = daemon.session.state().last_activity;
        let stale = daemon.call("session.keepalive", json!({})).await;
        assert_eq!(stale["error"]["data"]["error_type"], "conflict");
        assert_eq!(daemon.session.state().last_activity, activity);
        daemon.operations.begin_drain();
        let ledger = daemon.operations.clone();
        let draining = tokio::spawn(async move {
            ledger.wait_until_owned_idle().await;
        });
        tokio::task::yield_now().await;
        assert!(!draining.is_finished());

        let (released, changed) = &*gate;
        *released.lock().unwrap_or_else(PoisonError::into_inner) = true;
        changed.notify_all();
        draining
            .await
            .expect("owned mutation reaches native completion");

        let retry = params;
        let replay = daemon
            .begin_record("file.write_text", &retry.context, &retry)
            .await
            .expect("same operation identity replays");
        let BeginOutcome::Replay(result) = replay else {
            panic!("completed result replay expected");
        };
        assert_eq!(result["completed"], true);
    }

    #[tokio::test]
    async fn mutation_registered_after_drain_is_reconciled_before_dispatch() {
        let config = Config::for_test("env-test");
        let daemon = Fixture::new(&config, 14);
        let _ = initialize(&daemon).await;
        daemon.operations.begin_drain();
        let params = FileWriteTextParams {
            context: EIPCallContext {
                operation_id: "late-write".to_owned(),
                timeout_ms: None,
            },
            path: EIPPath {
                path: "/late.txt".to_owned(),
            },
            mode: FileWriteMode::Create,
            text: "late".to_owned(),
            executable: None,
        };
        let operation = match daemon
            .begin_record("file.write_text", &params.context, &params)
            .await
            .expect("operation is admitted")
        {
            BeginOutcome::New(operation) => operation,
            BeginOutcome::Replay(_) | BeginOutcome::ReplayFailure(_) => {
                panic!("new operation expected")
            }
        };
        let (operation, receipt) =
            mutation_receipt(operation, "file.write_text").expect("receipt is armed");
        let dispatched = Arc::new(AtomicBool::new(false));
        let worker_dispatched = Arc::clone(&dispatched);
        let owned =
            daemon
                .operations
                .spawn_owned(params.context.operation_id.clone(), async move {
                    worker_dispatched.store(true, Ordering::SeqCst);
                    operation
                        .finish(&json!({"completed": true}), Some(receipt))
                        .expect("operation finishes");
                    Ok(json!({"completed": true}))
                });
        let error = daemon
            .await_owned_operation(&params.context.operation_id, owned)
            .await
            .expect_err("late registration is reconciled");
        assert_eq!(error.data.error_type, crate::eip::ErrorType::UnknownOutcome);
        assert!(!dispatched.load(Ordering::SeqCst));
        daemon.operations.wait_until_owned_idle().await;
    }

    #[test]
    fn computer_method_negotiation_requires_opt_in_and_platform_text_support() {
        let mut config = Config::for_test("computer-methods");
        assert!(
            !super::session_methods(&config)
                .iter()
                .any(|m| m.starts_with("computer."))
        );
        config.computer_use = true;
        let methods = super::session_methods(&config);
        for method in [
            "computer.observe",
            "computer.open_screen_stream",
            "computer.close_screen_stream",
            "computer.read_clipboard",
            "computer.write_clipboard",
        ] {
            assert_eq!(
                methods.iter().any(|m| m == method),
                cfg!(feature = "desktop")
                    && cfg!(any(
                        target_os = "macos",
                        target_os = "linux",
                        target_os = "windows"
                    ))
            );
        }
        assert_eq!(
            methods.iter().any(|m| m == "computer.type_text"),
            cfg!(feature = "desktop") && cfg!(any(target_os = "macos", target_os = "windows"))
        );
    }

    #[tokio::test]
    async fn clipboard_budget_charges_session_and_device_until_close() {
        const BYTES: u64 = 512 * 1024;
        let mut config = Config::for_test("env-test");
        config.limits.max_staged_file_bytes = BYTES;
        config.limits.max_device_staged_file_bytes = BYTES;
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        let busy = fixture.filesystem.reserve_staging(1).unwrap();
        assert!(
            fixture
                .computer
                .reserve_clipboard(&fixture.filesystem)
                .is_err()
        );
        drop(busy);
        fixture
            .computer
            .reserve_clipboard(&fixture.filesystem)
            .unwrap();
        fixture
            .computer
            .reserve_clipboard(&fixture.filesystem)
            .unwrap();
        assert_eq!(fixture.filesystem.staging_usage(), (BYTES, 1));
        assert_eq!(fixture.device.filesystem.staging_usage(), (BYTES, 1));
        let opened = fixture
            .call("session.open", fixture.open_params(json!([])))
            .await;
        let sibling = fixture
            .device
            .lookup(
                opened["result"]["descriptor"]["session_id"]
                    .as_str()
                    .unwrap(),
            )
            .unwrap();
        assert!(
            sibling
                .computer
                .reserve_clipboard(&sibling.filesystem)
                .is_err()
        );
        assert_eq!(sibling.filesystem.staging_usage(), (0, 0));
        assert!(fixture.close(Duration::from_secs(2)).await);
        assert_eq!(fixture.device.filesystem.staging_usage(), (0, 0));
        sibling
            .computer
            .reserve_clipboard(&sibling.filesystem)
            .unwrap();
        assert!(sibling.close(Duration::from_secs(2)).await);
        assert_eq!(fixture.device.filesystem.staging_usage(), (0, 0));
    }

    #[tokio::test]
    #[ignore = "changes the native clipboard; run on an isolated desktop"]
    async fn clipboard_eip_evidence_and_active_reads() {
        let mut config = Config::for_test("env-test");
        config.computer_use = true;
        let fixture = Fixture::new(&config, 7);
        initialize(&fixture).await;
        let write = json!({"context": {"operation_id": "clipboard-write-a", "timeout_ms": 1000},
            "text": "café 中文 🦀\r\n"});
        let first = fixture
            .call("computer.write_clipboard", write.clone())
            .await;
        assert_eq!(first["result"]["effect"], "executed", "{first}");
        assert_eq!(first["result"]["cleanup_complete"], true);
        assert_eq!(first["result"]["receipt"]["outcome"], "succeeded");
        let read = json!({"context": {"operation_id": "clipboard-read", "timeout_ms": 1000}});
        let result = fixture.call("computer.read_clipboard", read.clone()).await;
        assert_eq!(result["result"]["text"], "café 中文 🦀\n", "{result}");
        let second = fixture
            .call(
                "computer.write_clipboard",
                json!({
            "context": {"operation_id": "clipboard-write-b", "timeout_ms": 1000}, "text": ""}),
            )
            .await;
        assert_eq!(second["result"]["effect"], "executed", "{second}");
        // A retained write returns its original evidence without republishing A.
        assert_eq!(fixture.call("computer.write_clipboard", write).await, first);
        // Active-only read identity may be reused; it returns current content.
        let result = fixture.call("computer.read_clipboard", read.clone()).await;
        assert_eq!(result["result"]["status"], "text", "{result}");
        assert_eq!(result["result"]["text"], "");
        let missing = fixture
            .call(
                "computer.write_clipboard",
                json!({
            "context": {"operation_id": "clipboard-missing", "timeout_ms": 1000}}),
            )
            .await;
        assert_eq!(
            missing["error"]["data"]["error_type"], "invalid_params",
            "{missing}"
        );
        for maximum in [0, 16385] {
            let mut invalid = read.clone();
            invalid["max_bytes"] = json!(maximum);
            let result = fixture.call("computer.read_clipboard", invalid).await;
            assert_eq!(
                result["error"]["data"]["error_type"], "invalid_params",
                "{result}"
            );
        }
        for (index, value) in ["a\0b".to_string(), "é".repeat(8193)].iter().enumerate() {
            let result = fixture.call("computer.write_clipboard", json!({
                "context": {"operation_id": format!("clipboard-invalid-{index}"), "timeout_ms": 1000},
                "text": value})).await;
            assert_eq!(
                result["error"]["data"]["error_type"], "invalid_params",
                "{result}"
            );
            assert_eq!(
                result["error"]["data"]["dispatch_stage"], "pre_dispatch",
                "{result}"
            );
        }
        assert!(fixture.close(Duration::from_secs(2)).await);
    }

    #[tokio::test]
    async fn failed_open_negotiation_does_not_poison_carrier_or_siblings() {
        let fixture = Fixture::new(&Config::for_test("env-test"), 10);
        initialize(&fixture).await;
        let response = fixture
            .call(
                "session.open",
                fixture.open_params(json!(["vendor.unknown"])),
            )
            .await;
        assert_eq!(response["error"]["data"]["error_type"], "unsupported");
        assert!(!fixture.carrier.closed.load(Ordering::Acquire));
        assert_eq!(
            readiness(&fixture, 3, "ready-after-failed-open").await["result"]["ready"],
            true
        );
        assert!(
            fixture
                .call("session.open", fixture.open_params(json!([])))
                .await
                .get("result")
                .is_some()
        );
    }
}
