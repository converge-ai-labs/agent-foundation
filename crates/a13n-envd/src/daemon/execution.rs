//! Parent-side lifecycle and policy ownership; filesystem and execution stay in the worker.
#![allow(
    clippy::result_large_err,
    reason = "generated EIP errors are the public protocol contract"
)]
use super::*;
use crate::execution::{runtime::Runtime, worker::WorkerConfig};

fn worker_start_error(error: &std::io::Error) -> EIPError {
    use std::io::ErrorKind;
    let kind = match error.kind() {
        ErrorKind::InvalidInput => ErrorType::InvalidParams,
        ErrorKind::Unsupported => ErrorType::Unsupported,
        ErrorKind::TimedOut => ErrorType::Timeout,
        _ => ErrorType::InternalError,
    };
    protocol_error(
        kind,
        format!("Session worker initialization failed: {error}"),
    )
}

pub(crate) struct Reservation {
    _operations: tokio::sync::OwnedSemaphorePermit,
    _processes: crate::capacity::ResourcePermit,
    _transfers: crate::capacity::ResourcePermit,
    _spool: crate::retention::SessionSpoolReservation,
    staging: crate::filesystem::SessionStagingReservation,
    pub clean: Arc<AtomicBool>,
    pub started: bool,
    pub opening_slot: Option<Arc<Mutex<Option<OpeningSession>>>>,
}
impl Drop for Reservation {
    fn drop(&mut self) {
        if self.started && !self.clean.load(Ordering::Acquire) {
            self.staging.retain();
            #[cfg(any(target_os = "macos", target_os = "windows"))]
            if let Some(active) = self._processes.active.take() {
                // Keep the charge until Device restart when native worker or
                // command cleanup is unconfirmed.
                active.forget();
            }
        }
    }
}
impl Daemon {
    fn reserve_worker(&self) -> Option<Reservation> {
        let limits = &self.config.limits;
        Some(Reservation {
            _operations: self
                .capacity
                .operations
                .clone()
                .try_acquire_many_owned(u32::try_from(limits.max_operation_records).ok()?)
                .ok()?,
            _processes: self
                .capacity
                .processes
                .reserve_session(limits.max_processes, limits.max_process_records)?,
            _transfers: self.capacity.transfers.reserve_session(
                limits.max_concurrent_file_transfers,
                limits.max_file_transfer_records,
            )?,
            _spool: self.retention_quota.reserve_session(
                limits.max_spool_bytes,
                usize::try_from(limits.max_spool_objects).ok()?,
            )?,
            staging: self
                .filesystem
                .reserve_session_staging(
                    limits.max_staged_file_bytes,
                    limits.max_staged_file_objects,
                )
                .ok()?,
            clean: Arc::new(AtomicBool::new(false)),
            started: false,
            opening_slot: None,
        })
    }

    #[allow(
        clippy::too_many_arguments,
        reason = "worker admission consumes the resolved Session configuration"
    )]
    pub(super) async fn open_worker(
        &self,
        carrier: &Carrier,
        config: &Config,
        cwd: String,
        policy: Option<eip::EgressPolicy>,
        lifecycle: eip::SessionLifecyclePolicy,
        required_methods: &[String],
        vm: Option<eip::VmIsolation>,
        slot: OpeningSession,
    ) -> Result<eip::SessionOpenResult, EIPError> {
        #[cfg(not(target_os = "linux"))]
        let _ = policy;
        #[cfg(target_os = "linux")]
        let policy = policy
            .map(crate::egress::policy::Policy::from_request)
            .transpose()
            .map_err(policy_error)?;
        #[cfg(target_os = "linux")]
        let controlled = policy.is_some();
        let mut reservation = self.reserve_worker().ok_or_else(|| {
            protocol_error(ErrorType::Busy, "Session worker capacity is exhausted")
        })?;
        // Parent records own routing and lifecycle only. Guest executable paths
        // must never be opened or validated against the Host filesystem.
        let mut parent_config = config.clone();
        if vm.is_some() {
            parent_config.command = None;
        }
        let (mut session, slot) = self
            .build_session(
                parent_config,
                carrier.id,
                cwd.clone(),
                lifecycle.clone(),
                slot,
            )
            .await?;
        // Remote bootstraps may also own work beyond the caller's await.
        let opening_slot = Arc::new(Mutex::new(Some(slot)));
        reservation.opening_slot = Some(opening_slot.clone());
        let id = session.descriptor.session_id.clone();
        #[cfg(target_os = "linux")]
        let mut hide = self.config.bootstrap_files.clone();
        #[cfg(target_os = "linux")]
        if !self.config.managed {
            match &self.config.transport {
                crate::config::TransportConfig::Http(http) => {
                    hide.push(http.credential_file.clone());
                    hide.extend(http.tls_private_key_file.iter().cloned());
                }
                crate::config::TransportConfig::ReverseWebSocket(ws) => {
                    hide.push(ws.credential_file.clone())
                }
                crate::config::TransportConfig::Stdio => {}
            }

            if let Some(runtime) = &self.config.runtime {
                hide.push(runtime.generation().to_path_buf());
            }
            if let Some(home) = std::env::var_os("HOME") {
                hide.push(std::path::PathBuf::from(home).join(".a13n"));
            }
        }
        let worker = WorkerConfig {
            computer_use: config.computer_use,
            managed: config.managed,
            sandbox: config.sandbox.clone(),
            grant_sources: config.grant_sources.clone(),
            egress: config.egress,
            execution: config.execution,
            groups: vm.as_ref().map(|_| Vec::new()),
            allow_sudo: config.allow_sudo,
            runtime_directory: "/run/a13n-session-state".into(),
            device_id: config.device_id.clone(),
            generation: self.descriptor.generation,
            session_id: id.clone(),
            working_directory: cwd,
            limits: config.limits.clone(),
            command: config.command.clone(),
            lifecycle,
        };
        #[cfg(target_os = "linux")]
        let runtime = if let Some(vm) = &vm {
            #[cfg(any(feature = "vm-boxlite", feature = "vm-microsandbox"))]
            {
                Runtime::start_vm(vm.clone(), worker, self.config.clone(), hide, reservation).await
            }
            #[cfg(not(any(feature = "vm-boxlite", feature = "vm-microsandbox")))]
            {
                let _ = vm;
                Err(std::io::Error::new(
                    std::io::ErrorKind::Unsupported,
                    "VM backend is unavailable",
                ))
            }
        } else {
            Runtime::start(
                worker,
                policy,
                hide,
                self.config.runtime.clone(),
                reservation,
            )
            .await
        };
        #[cfg(target_os = "macos")]
        let runtime = Runtime::start(worker, self.config.runtime.as_ref(), reservation).await;
        #[cfg(windows)]
        let runtime = Runtime::start(
            worker,
            &self.config.bootstrap_files,
            self.config.runtime.as_ref(),
            reservation,
        )
        .await;
        let runtime = runtime.map_err(|error| {
            eprintln!(
                "{}",
                serde_json::json!({
                    "level": "warn", "event": "a13n-envd.worker_start_failed",
                    "session_id": id, "error": error.to_string(),
                })
            );
            if vm.is_some() {
                worker_start_error(&error)
            } else {
                protocol_error(
                    ErrorType::Unsupported,
                    "Session worker initialization failed",
                )
            }
        })?;
        if let Some(vm) = vm {
            session.descriptor.boundary.backend = match vm.backend {
                eip::VmBackend::Boxlite => eip::ExecutionBackend::Boxlite,
                eip::VmBackend::Microsandbox => eip::ExecutionBackend::Microsandbox,
            };
            session.descriptor.boundary.vm = Some(vm);
            crate::execution::boundary::digest(&mut session.descriptor.boundary)
                .map_err(|_| protocol_error(ErrorType::InternalError, "invalid VM boundary"))?;
        }
        let ready = &runtime.client.ready;
        if config.sandbox.filesystem() {
            if ready.landlock_abi.is_none_or(|abi| abi < 3) {
                runtime.close(CloseCause::Closed).await;
                return Err(protocol_error(
                    ErrorType::Unsupported,
                    "Worker did not confirm Landlock enforcement",
                ));
            }
            session.descriptor.boundary.landlock_abi = ready.landlock_abi;
            crate::execution::boundary::digest(&mut session.descriptor.boundary).map_err(|_| {
                protocol_error(ErrorType::InternalError, "invalid Landlock boundary")
            })?;
        }
        session.descriptor.working_directory = ready.working_directory.clone();
        session.descriptor.path_style = ready.path_style;
        session.descriptor.system_info = ready.system_info.clone();
        session.descriptor.available_methods = ready.available_methods.clone();
        session.descriptor.shell_profiles = ready.shell_profiles.clone();
        session.descriptor.execution_features = ready.execution_features.clone();
        runtime
            .client
            .attach(carrier.outbound.clone(), self.activity.clone());
        #[cfg(target_os = "linux")]
        if controlled {
            session.descriptor.egress =
                Some(runtime.status().map_err(|_| {
                    protocol_error(ErrorType::InternalError, "egress broker closed")
                })?);
            session
                .descriptor
                .available_methods
                .push("egress.update".to_owned());
        }
        if required_methods
            .iter()
            .any(|method| !session.descriptor.available_methods.contains(method))
        {
            runtime.close(CloseCause::Closed).await;
            return Err(protocol_error(
                ErrorType::Unsupported,
                "required session method is unavailable",
            ));
        }
        session.remote = Some(runtime);
        let descriptor = session.descriptor.clone();
        let session = Arc::new(session);
        let admission = {
            let mut sessions = self.sessions();
            if carrier.closed.load(Ordering::Acquire) || self.draining.load(Ordering::Acquire) {
                Err(protocol_error(
                    ErrorType::Busy,
                    "Session admission changed while opening",
                ))
            } else if !session.session.publish_worker() {
                Err(protocol_error(
                    ErrorType::Timeout,
                    "Session maximum lifetime expired during startup",
                ))
            } else {
                opening_slot
                    .lock()
                    .unwrap_or_else(PoisonError::into_inner)
                    .take();
                sessions.insert(id, session.clone());
                Ok(())
            }
        };
        if let Err(error) = admission {
            session.close(Duration::from_secs(10)).await;
            return Err(error);
        }
        Ok(eip::SessionOpenResult { descriptor })
    }
}

#[cfg(target_os = "linux")]
pub(super) fn policy_error(error: crate::egress::policy::PolicyError) -> EIPError {
    use crate::egress::policy::PolicyError;
    match error {
        PolicyError::Conflict => {
            protocol_error(ErrorType::Conflict, "egress revision does not match")
        }
        PolicyError::Closed => protocol_error(ErrorType::NotReady, "egress broker is closed"),
        _ => protocol_error(ErrorType::InvalidParams, "invalid egress policy"),
    }
}

impl SessionAdmission {
    pub(super) fn publish_worker(&self) -> bool {
        let mut state = self.state();
        state.last_activity = Instant::now();
        !state.expired()
    }
}

impl Session {
    pub(super) async fn relay(
        &self,
        carrier: &Carrier,
        activity: &crate::keep_awake::Activity,
        request: &JsonRpcRequest,
        deadline: Instant,
    ) -> Result<CarrierResponse, EIPError> {
        let remote = self.remote.as_ref().expect("Session worker");
        if request.method == "session.attach" {
            remote
                .client
                .attach(carrier.outbound.clone(), activity.clone());
        }
        let environment = if matches!(request.method.as_str(), "process.start" | "shell.exec") {
            remote
                .environment()
                .map_err(|_| protocol_error(ErrorType::NotReady, "egress broker is closed"))?
        } else {
            Default::default()
        };
        let payload = serde_json::to_value(request).map_err(|_| {
            protocol_error(ErrorType::InternalError, "request serialization failed")
        })?;
        Self::check_deadline(deadline)?;
        // Relay the hard deadline; the worker shortens only the silent poll.
        let relayed = remote
            .client
            .request_with_budget(payload, environment, Some(deadline));
        let read_only = response_read_only(&request.method);
        let response = if read_only {
            let response = tokio::time::timeout_at(deadline.into(), relayed)
                .await
                .map_err(|_| map_ledger_error(LedgerError::DeadlineExpired))?;
            Self::check_deadline(deadline)?;
            response
        } else {
            relayed.await
        }
        .map_err(|_| {
            let mut state = self.session.state();
            if state.lifecycle != SessionState::Closed {
                state.lifecycle = SessionState::NotReady;
            }
            if read_only {
                protocol_error(ErrorType::NotReady, "isolated worker disconnected")
            } else {
                let mut error =
                    protocol_error(ErrorType::UnknownOutcome, "isolated worker disconnected");
                error.data.dispatch_stage = DispatchStage::Unknown;
                error.data.retry_hint = RetryHint::ReconcileFirst;
                error.data.operation_id = request
                    .params
                    .get("context")
                    .and_then(|v| v.get("operation_id"))
                    .and_then(serde_json::Value::as_str)
                    .map(str::to_owned);
                error
            }
        })?;
        if !matches!(
            request.method.as_str(),
            "environment.readiness" | "environment.describe" | "session.attach"
        ) {
            return Ok(CarrierResponse {
                payload: response.payload,
                handoff: Some(ResponseHandoff::Remote(response.handoff)),
            });
        }
        let mut payload: serde_json::Value = serde_json::from_slice(&response.payload)
            .map_err(|_| protocol_error(ErrorType::InternalError, "invalid worker response"))?;
        if request.method == "environment.readiness"
            && let Some(ready) = payload["result"]["ready"].as_bool()
        {
            let mut state = self.session.state();
            if state.lifecycle != SessionState::Closed {
                state.lifecycle = if ready {
                    SessionState::Ready
                } else {
                    SessionState::NotReady
                };
            }
        }
        if matches!(
            request.method.as_str(),
            "session.attach" | "environment.describe"
        ) && payload.get("result").is_some()
        {
            payload["result"]["descriptor"] = serde_json::to_value(self.current_descriptor()?)
                .map_err(|_| {
                    protocol_error(ErrorType::InternalError, "descriptor serialization failed")
                })?;
        }
        let payload = serde_json::to_vec(&payload).map_err(|_| {
            protocol_error(ErrorType::InternalError, "response serialization failed")
        })?;
        Ok(CarrierResponse {
            payload,
            handoff: Some(ResponseHandoff::Remote(response.handoff)),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn defaults_reserve_capacity_for_four_idle_isolated_workers() {
        let device = Daemon::with_generation(&Config::for_test("worker-capacity"), 1).unwrap();
        let mut reservations: Vec<_> = (0..4)
            .map(|_| device.reserve_worker().expect("idle worker reservation"))
            .collect();
        assert!(device.reserve_worker().is_none());
        assert_eq!(device.work_active().await, Some(false));
        drop(reservations.pop());
        assert!(device.reserve_worker().is_some());
    }

    #[test]
    fn vm_start_errors_preserve_actionable_classification() {
        for (kind, expected) in [
            (std::io::ErrorKind::InvalidInput, ErrorType::InvalidParams),
            (std::io::ErrorKind::Unsupported, ErrorType::Unsupported),
            (std::io::ErrorKind::TimedOut, ErrorType::Timeout),
            (std::io::ErrorKind::Other, ErrorType::InternalError),
        ] {
            let error = worker_start_error(&std::io::Error::new(kind, "bootstrap_copy failed"));
            assert_eq!(error.data.error_type, expected);
            assert!(error.message.contains("bootstrap_copy"));
        }
    }
}
