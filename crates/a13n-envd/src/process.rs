use std::{
    collections::BTreeMap,
    path::{Path, PathBuf},
    process::Stdio,
    sync::{Arc, Mutex, PoisonError, Weak},
    time::{Duration, Instant},
};

use base64::Engine as _;
use tokio::{
    io::BufReader,
    process::{Child, ChildStdin},
    sync::{Mutex as AsyncMutex, Notify, oneshot},
};

use crate::{
    capacity::{ResourceCapacity, ResourcePermit},
    config::{CommandConfig, Config, reserved_environment_name, valid_environment_name},
    eip::{
        self, CleanupOutcome, CommandRequest, CommandSpec, EncodedBytes, ProcessHandle,
        ProcessInfo, ProcessOutput, ProcessPhase, ProcessSignal, ProcessStatus,
        ProcessWaitCondition, RequestedProcessSignal, TerminationReason,
    },
    filesystem::{DeviceFilesystem, PathError},
    operation::ShortIdAllocator,
    retention::{AppendOutcome, LiveOutput, RetentionError, RetentionStore},
    supervisor::{
        self, ControlSignal, LaunchPlan, OutputStream, StdinControlKind, StopReason,
        SupervisorCleanup, SupervisorEvent, SupervisorRequest,
    },
};

const SUPERVISOR_HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(5);
pub(crate) const PROCESS_CONTROL_TIMEOUT: Duration = Duration::from_secs(5);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum ProcessError {
    Invalid,
    Unsupported,
    Denied,
    NotFound,

    Busy,
    Conflict,
    OutputLimit,
    Timeout,
    Cancelled,
    PreDispatchTimeout,
    PreDispatchCancelled,
    UnknownOutcome,
    StartFailed,
    CleanupFailed,
    Internal,
}

#[derive(Clone)]
pub(crate) struct ExecutionManager {
    inner: Arc<ExecutionInner>,
}

struct ExecutionInner {
    state: Mutex<ManagerState>,
    start_finished: Notify,
    retention: RetentionStore,
    command: CommandConfig,
    device_id: String,
    session_id: String,
    working_directory: eip::EIPPath,
    generation: u64,
    max_active: usize,
    max_records: usize,
    capacity: ResourceCapacity,
    max_operation_duration: Duration,
    max_stdin_bytes: u64,
    ids: ShortIdAllocator,
}

struct ManagerState {
    records: BTreeMap<String, Arc<ProcessRecord>>,
    active: usize,
    residual_active: usize,
    starts_in_progress: usize,
    draining: bool,
}

struct ProcessRecord {
    handle: ProcessHandle,
    exposed: bool,
    state: Mutex<RecordState>,
    stdout: StreamOutput,
    stderr: StreamOutput,
    control: Arc<AsyncMutex<ChildStdin>>,
    stdin_operation: AsyncMutex<()>,
    signal_operation: AsyncMutex<()>,
    changed: Notify,
    manager: Weak<ExecutionInner>,
}

struct RecordState {
    capacity: ResourcePermit,
    last_access: Instant,
    #[cfg(test)]
    snapshots: usize,
    status: ProcessStatus,
    stdin_open: bool,
    stdin_bytes: u64,
    stdin_limit: u64,
    terminal_recorded: bool,
    active_released: bool,
    initial_stdin_accepted: Option<u64>,
    next_request_id: u64,
    pending_controls: BTreeMap<u64, (ControlKind, oneshot::Sender<ControlResult>)>,
    output_limit_crossed: bool,
    output_write_failed: bool,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ControlKind {
    Stdin(StdinControlKind),
    Signal,
}

enum ControlCommand {
    Write(Vec<u8>, bool),
    Close,
    Signal(ControlSignal),
}

// Distinct from the public EIP result: only an exact supervisor ACK settles a slot.
enum ControlResult {
    Stdin { accepted: u64, open: bool },
    Signal(bool),
}

struct StreamOutput {
    output: LiveOutput,
}

#[derive(Clone)]
pub(crate) struct StartedProcess {
    record: Arc<ProcessRecord>,
}

pub(crate) struct ProcessWaitPin {
    pub(crate) started: StartedProcess,
    _outputs: [crate::retention::OutputHandoff; 2],
}

pub(crate) struct StartFailure {
    pub(crate) error: ProcessError,
    pub(crate) started: Option<StartedProcess>,
}

pub(crate) struct StartedRecordRelease {
    record: Option<Arc<ProcessRecord>>,
    retention: RetentionStore,
}

struct PreparedCommand {
    plan: LaunchPlan,
    stdin_limit: u64,
}

struct ResolvedCommand {
    executable: PathBuf,
    arguments: Vec<String>,
    roots: Vec<PathBuf>,
    environment: BTreeMap<String, String>,
}

struct StartReservation {
    manager: Arc<ExecutionInner>,
    capacity: Option<ResourcePermit>,
    active: bool,
}

impl ExecutionManager {
    /// Capacity includes confined residuals; only live groups represent ongoing work.
    pub(crate) fn resources(&self) -> Option<(u64, bool)> {
        let state = self.inner.state.try_lock().ok()?;
        Some((
            (state.active + state.residual_active) as u64,
            state.active != 0,
        ))
    }

    pub(crate) fn new(
        config: &Config,
        generation: u64,
        session_id: String,
        working_directory: String,
        ids: ShortIdAllocator,
        retention: RetentionStore,
        capacity: ResourceCapacity,
    ) -> Result<Option<Self>, ProcessError> {
        let Some(command) = config.command.clone() else {
            return Ok(None);
        };
        let max_active =
            usize::try_from(config.limits.max_processes).map_err(|_| ProcessError::Internal)?;
        let max_records = usize::try_from(config.limits.max_process_records)
            .map_err(|_| ProcessError::Internal)?;
        if max_active == 0 || max_records < max_active {
            return Err(ProcessError::Internal);
        }
        Ok(Some(Self {
            inner: Arc::new(ExecutionInner {
                state: Mutex::new(ManagerState {
                    records: BTreeMap::new(),
                    active: 0,
                    residual_active: 0,
                    starts_in_progress: 0,
                    draining: false,
                }),
                start_finished: Notify::new(),
                retention,
                command,
                device_id: config.device_id.clone(),
                session_id,
                working_directory: eip::EIPPath {
                    path: working_directory,
                },
                generation,
                max_active,
                max_records,
                capacity,
                max_operation_duration: Duration::from_millis(
                    config.limits.max_operation_duration_ms,
                ),
                max_stdin_bytes: config.limits.max_request_bytes,
                ids,
            }),
        }))
    }

    pub(crate) fn shell_profiles(&self) -> Vec<eip::ShellProfileDescriptor> {
        self.inner
            .command
            .shell_profiles
            .iter()
            .map(|profile| eip::ShellProfileDescriptor {
                profile_id: profile.profile_id.clone(),
                display_name: profile.display_name.clone(),
                supports_login_mode: profile.allow_login_mode,
                max_script_bytes: profile.max_script_bytes,
            })
            .collect()
    }

    pub(crate) async fn start<F>(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        request: &CommandRequest,
        exposed: bool,
        dispatch_guard: F,
    ) -> Result<StartedProcess, StartFailure>
    where
        F: Fn() -> Result<(), ProcessError>,
    {
        let prepared = self.prepare_request(filesystem, request)?;
        let mut reservation = self.reserve_start()?;
        self.start_reserved(prepared, exposed, &mut reservation, dispatch_guard)
            .await
    }

    async fn start_reserved<F>(
        &self,
        prepared: PreparedCommand,
        exposed: bool,
        reservation: &mut StartReservation,
        dispatch_guard: F,
    ) -> Result<StartedProcess, StartFailure>
    where
        F: Fn() -> Result<(), ProcessError>,
    {
        let executable = std::env::current_exe().map_err(|_| ProcessError::Internal)?;
        let mut supervisor = tokio::process::Command::new(executable);
        supervisor.arg("--internal-supervisor").env_clear();
        #[cfg(windows)]
        {
            use windows_sys::Win32::System::Threading::CREATE_NEW_PROCESS_GROUP;
            supervisor.creation_flags(CREATE_NEW_PROCESS_GROUP);
            crate::windows_path::inherit_system_directories(&mut supervisor);
        }
        let mut supervisor = supervisor
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .kill_on_drop(true)
            .spawn()
            .map_err(|_| ProcessError::StartFailed)?;
        let mut supervisor_stdin = supervisor.stdin.take().ok_or(ProcessError::Internal)?;
        let supervisor_stdout = supervisor.stdout.take().ok_or(ProcessError::Internal)?;
        let mut reader = BufReader::new(supervisor_stdout);

        let booted = tokio::time::timeout(
            SUPERVISOR_HANDSHAKE_TIMEOUT,
            supervisor::read_event(&mut reader),
        )
        .await
        .map_err(|_| ProcessError::StartFailed)?
        .map_err(|_| ProcessError::StartFailed)?;
        if !matches!(booted, Some(SupervisorEvent::Booted { version: 1 })) {
            return Err(ProcessError::StartFailed.into());
        }
        supervisor::write_request(
            &mut supervisor_stdin,
            &SupervisorRequest::Prepare {
                version: 1,
                plan: prepared.plan.clone(),
            },
        )
        .await
        .map_err(|_| ProcessError::StartFailed)?;
        let ready = tokio::time::timeout(
            SUPERVISOR_HANDSHAKE_TIMEOUT,
            supervisor::read_event(&mut reader),
        )
        .await
        .map_err(|_| ProcessError::StartFailed)?
        .map_err(|_| ProcessError::StartFailed)?;
        if !matches!(ready, Some(SupervisorEvent::Prepared)) {
            return Err(ProcessError::StartFailed.into());
        }

        let handle = ProcessHandle(
            self.inner
                .ids
                .next("process")
                .map_err(|_| ProcessError::Internal)?,
        );
        let (retained_stdout, retained_stderr) = self
            .inner
            .retention
            .create_live_pair()
            .await
            .map_err(|error| match error {
                RetentionError::Busy => ProcessError::Busy,
                _ => ProcessError::Internal,
            })?;
        let stdout = StreamOutput::new(retained_stdout);
        let stderr = StreamOutput::new(retained_stderr);
        let control = Arc::new(AsyncMutex::new(supervisor_stdin));
        let record = Arc::new(ProcessRecord {
            handle: handle.clone(),
            exposed,
            state: Mutex::new(RecordState::starting(
                reservation
                    .capacity
                    .take()
                    .expect("start reservation transfers once"),
                prepared.stdin_limit,
            )),
            stdout,
            stderr,
            control: Arc::clone(&control),
            stdin_operation: AsyncMutex::new(()),
            signal_operation: AsyncMutex::new(()),
            changed: Notify::new(),
            manager: Arc::downgrade(&self.inner),
        });

        let mut start_writer = match self.admit_start(&record, &dispatch_guard).await {
            Ok(writer) => writer,
            Err(error) => {
                self.inner
                    .retention
                    .abort_pair([&record.stdout.output, &record.stderr.output])
                    .await;
                return Err(error.into());
            }
        };
        reservation.commit();

        let started = StartedProcess {
            record: Arc::clone(&record),
        };
        let (confirmation_tx, confirmation_rx) = oneshot::channel();
        tokio::spawn(run_event_pump(
            supervisor,
            reader,
            Arc::clone(&record),
            confirmation_tx,
        ));

        let submitted =
            supervisor::write_request(&mut *start_writer, &SupervisorRequest::Start).await;
        drop(start_writer);
        if submitted.is_err() {
            let _ = self.stop_started(&started, StopReason::Shutdown).await;
            return Err(StartFailure::with_evidence(
                ProcessError::UnknownOutcome,
                &started,
            ));
        }
        let handshake_deadline = Instant::now() + SUPERVISOR_HANDSHAKE_TIMEOUT;
        let mut confirmation_rx = confirmation_rx;
        loop {
            let remaining = handshake_deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return Err(self
                    .finish_interrupted_start(&started, ProcessError::UnknownOutcome)
                    .await);
            }
            let slice = remaining.min(Duration::from_millis(25));
            match tokio::time::timeout(slice, &mut confirmation_rx).await {
                Ok(Ok(Ok(()))) => return Ok(started),
                Ok(Ok(Err(ProcessError::StartFailed))) => {
                    return Err(self.proven_unstarted_failure(&started));
                }
                Ok(Ok(Err(error))) => {
                    return Err(self.finish_interrupted_start(&started, error).await);
                }
                Ok(Err(_)) => {
                    return Err(self
                        .finish_interrupted_start(&started, ProcessError::UnknownOutcome)
                        .await);
                }
                Err(_) => {
                    if let Err(error) = dispatch_guard() {
                        return Err(self.finish_interrupted_start(&started, error).await);
                    }
                }
            }
        }
    }

    async fn admit_start<'a>(
        &self,
        record: &'a Arc<ProcessRecord>,
        dispatch_guard: &impl Fn() -> Result<(), ProcessError>,
    ) -> Result<tokio::sync::MutexGuard<'a, ChildStdin>, ProcessError> {
        // Once the record is visible, drain may send Kill. Keep the writer from
        // admission through Start so it can never send the first frame.
        let writer = record.control.lock().await;
        let mut state = self.state();
        if state.draining || state.records.len() >= self.inner.max_records {
            return Err(ProcessError::Busy);
        }
        dispatch_guard()?;
        state.active += 1;
        state
            .records
            .insert(record.handle.0.clone(), record.clone());
        Ok(writer)
    }

    #[cfg(all(test, any(unix, windows)))]
    pub(crate) async fn test_completed_start(
        &self,
        accepted: u64,
        output: &[u8],
    ) -> StartedProcess {
        self.test_retained_process("proc-test-acknowledged", accepted, output, true)
            .await
    }

    #[cfg(all(test, any(unix, windows)))]
    pub(crate) async fn test_retained_process(
        &self,
        handle: &str,
        accepted: u64,
        output: &[u8],
        completed: bool,
    ) -> StartedProcess {
        let (stdout, stderr) = self.inner.retention.create_live_pair().await.unwrap();
        stdout.append(output).await;
        if completed {
            stdout.complete().await;
            stderr.complete().await;
        }
        // Supply a control pipe without executing the internal supervisor in the test binary.
        #[cfg(unix)]
        let (shell, args) = ("sh", ["-c", "exit 0"]);
        #[cfg(windows)]
        let (shell, args) = ("cmd.exe", ["/c", "exit 0"]);
        let mut child = tokio::process::Command::new(shell)
            .args(args)
            .stdin(Stdio::piped())
            .kill_on_drop(true)
            .spawn()
            .unwrap();
        let control = child.stdin.take().unwrap();
        child.wait().await.unwrap();
        let mut state = RecordState::starting(self.inner.capacity.reserve().unwrap(), accepted);
        state.status.phase = if completed {
            ProcessPhase::Exited
        } else {
            ProcessPhase::Running
        };
        if completed {
            state.status.cleanup = CleanupOutcome::Complete;
            state.capacity.active.take();
        }
        state.initial_stdin_accepted = Some(accepted);
        let handle = ProcessHandle(handle.to_owned());
        let record = Arc::new(ProcessRecord {
            handle: handle.clone(),
            exposed: true,
            state: Mutex::new(state),
            stdout: StreamOutput::new(stdout),
            stderr: StreamOutput::new(stderr),
            control: Arc::new(AsyncMutex::new(control)),
            stdin_operation: AsyncMutex::new(()),
            signal_operation: AsyncMutex::new(()),
            changed: Notify::new(),
            manager: Arc::downgrade(&self.inner),
        });
        self.state().records.insert(handle.0, record.clone());
        StartedProcess { record }
    }

    fn prepare_request(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        request: &CommandRequest,
    ) -> Result<PreparedCommand, ProcessError> {
        if request.limits.memory_bytes.is_some()
            || request.limits.cpu_time_ms.is_some()
            || request.limits.process_count.is_some()
        {
            return Err(ProcessError::Unsupported);
        }
        let cwd = filesystem
            .resolve_command_cwd(
                request
                    .cwd
                    .as_ref()
                    .unwrap_or(&self.inner.working_directory),
            )
            .map_err(map_path_error)?;
        let ResolvedCommand {
            executable,
            arguments,
            roots,
            mut environment,
        } = self.resolve_command(filesystem, &request.command)?;
        let arguments = prepare_arguments(
            &request.command,
            &executable,
            arguments,
            self.inner.command.max_arguments,
            self.inner.command.max_argument_bytes,
        )?;
        if !self.inner.command.full_control && !roots.is_empty() {
            let paths = roots.iter().map(PathBuf::as_path);
            #[cfg(windows)]
            let paths = paths.map(|root| crate::windows_path::ordinary_path(root).into_owned());
            let path = std::env::join_paths(paths).map_err(|_| ProcessError::Invalid)?;
            insert_environment(
                &mut environment,
                "PATH".to_owned(),
                path.to_string_lossy().into_owned(),
            );
        }
        apply_request_environment(
            &mut environment,
            request,
            self.inner.command.max_environment_entries,
            self.inner.command.max_environment_bytes,
        )?;
        validate_final_environment(
            &environment,
            self.inner.command.max_environment_entries,
            self.inner.command.max_environment_bytes,
        )?;

        let wall_time_ms = request
            .limits
            .wall_time_ms
            .unwrap_or(self.inner.max_operation_duration.as_millis() as u64);
        if wall_time_ms == 0 || wall_time_ms > self.inner.max_operation_duration.as_millis() as u64
        {
            return Err(ProcessError::Invalid);
        }
        let stdin_limit = request
            .limits
            .stdin_bytes
            .unwrap_or(self.inner.max_stdin_bytes)
            .min(self.inner.max_stdin_bytes);
        if stdin_limit == 0 {
            return Err(ProcessError::Invalid);
        }
        let initial_stdin = request
            .initial_stdin
            .as_ref()
            .map(decode_eip_bytes)
            .transpose()?;
        if initial_stdin.as_ref().map_or(0, Vec::len) as u64 > stdin_limit {
            return Err(ProcessError::Invalid);
        }
        let cwd = cwd.native_path;
        #[cfg(windows)]
        let cwd = crate::windows_path::ordinary_path(&cwd).into_owned();
        Ok(PreparedCommand {
            plan: LaunchPlan {
                drop_supervisor_capabilities: self.inner.command.drop_supervisor_capabilities,
                executable,
                arguments,
                cwd,
                environment,
                initial_stdin: initial_stdin
                    .map(|bytes| base64::engine::general_purpose::STANDARD.encode(bytes)),
                keep_stdin_open: request.keep_stdin_open,
                wall_time_ms,
            },
            stdin_limit,
        })
    }

    fn resolve_command(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        command: &CommandSpec,
    ) -> Result<ResolvedCommand, ProcessError> {
        match command {
            CommandSpec::Argv(argv) => {
                let executable = match &argv.executable_spec {
                    eip::ExecutableSpec::Name(selector) => {
                        if !valid_bare_executable_name(&selector.name) {
                            return Err(ProcessError::Invalid);
                        }
                        resolve_bare_executable(
                            &selector.name,
                            &self.inner.command.trusted_executable_roots,
                            self.inner.command.full_control,
                        )?
                    }
                    eip::ExecutableSpec::Path(selector) => filesystem
                        .resolve_executable(&selector.path)
                        .map_err(map_path_error)?,
                };
                Ok(ResolvedCommand {
                    executable,
                    arguments: argv.arguments.clone(),
                    roots: self.inner.command.trusted_executable_roots.clone(),

                    environment: self.inner.command.base_environment.clone(),
                })
            }
            CommandSpec::Shell(shell) => {
                let profile = self
                    .inner
                    .command
                    .shell_profiles
                    .iter()
                    .find(|profile| profile.profile_id == shell.profile_id)
                    .ok_or(ProcessError::Unsupported)?;
                if shell.script.contains('\0')
                    || shell.script.len() as u64 > profile.max_script_bytes
                    || (shell.login && !profile.allow_login_mode)
                {
                    return Err(ProcessError::Invalid);
                }
                let mut arguments = profile.fixed_arguments.clone();
                if shell.login {
                    arguments.insert(0, "-l".to_owned());
                }
                arguments.push(shell.script.clone());
                let mut environment = self.inner.command.base_environment.clone();
                for (name, value) in &profile.safe_base_environment {
                    insert_environment(&mut environment, name.clone(), value.clone());
                }
                Ok(ResolvedCommand {
                    executable: profile.native_executable.clone(),
                    arguments,
                    roots: profile.executable_search_roots.clone(),

                    environment,
                })
            }
        }
    }

    pub(crate) fn inspect(&self, handle: &ProcessHandle) -> Result<ProcessInfo, ProcessError> {
        let record = self.record(handle)?;
        record.info(&self.inner)
    }

    pub(crate) fn pin_wait(&self, handle: &ProcessHandle) -> Result<ProcessWaitPin, ProcessError> {
        // Pin both outputs while explicit process release is still excluded.
        let state = self.state();
        let record = state
            .records
            .get(&handle.0)
            .filter(|record| record.exposed)
            .ok_or(ProcessError::NotFound)?;
        Ok(ProcessWaitPin {
            started: StartedProcess {
                record: record.clone(),
            },
            _outputs: [
                record.stdout.output.pin_handoff(),
                record.stderr.output.pin_handoff(),
            ],
        })
    }

    async fn wait(
        &self,
        handle: &ProcessHandle,
        condition: ProcessWaitCondition,
        deadline: Instant,
    ) -> Result<ProcessInfo, ProcessError> {
        let record = self.record(handle)?;
        record.wait_for(condition, deadline).await?;
        record.info(&self.inner)
    }

    pub(crate) async fn write_stdin(
        &self,
        handle: &ProcessHandle,
        data: &EncodedBytes,
        close_after_write: bool,
        deadline: Instant,
    ) -> Result<(u64, bool), ProcessError> {
        let record = self.record(handle)?;
        let bytes = decode_eip_bytes(data)?;
        match record
            .send_control(ControlCommand::Write(bytes, close_after_write), deadline)
            .await?
        {
            ControlResult::Stdin { accepted, open } => Ok((accepted, open)),
            ControlResult::Signal(_) => unreachable!("stdin ACK kind is checked"),
        }
    }

    pub(crate) async fn close_stdin(
        &self,
        handle: &ProcessHandle,
        deadline: Instant,
    ) -> Result<(), ProcessError> {
        self.record(handle)?
            .send_control(ControlCommand::Close, deadline)
            .await?;
        Ok(())
    }

    pub(crate) async fn signal(
        &self,
        handle: &ProcessHandle,
        signal: RequestedProcessSignal,
        deadline: Instant,
    ) -> Result<(bool, ProcessInfo), ProcessError> {
        let record = self.record(handle)?;
        let signal = match signal {
            RequestedProcessSignal::Interrupt => ControlSignal::Interrupt,
            RequestedProcessSignal::Terminate => ControlSignal::Terminate,
        };
        match record
            .send_control(ControlCommand::Signal(signal), deadline)
            .await?
        {
            ControlResult::Signal(accepted) => Ok((accepted, record.info(&self.inner)?)),
            ControlResult::Stdin { .. } => unreachable!("signal ACK kind is checked"),
        }
    }

    pub(crate) async fn kill(
        &self,
        handle: &ProcessHandle,
        reason: StopReason,
        deadline: Instant,
    ) -> Result<ProcessInfo, ProcessError> {
        let record = self.record(handle)?;
        record.send_kill(reason, deadline).await?;
        let process = self
            .wait(handle, ProcessWaitCondition::TreeCleaned, deadline)
            .await
            .map_err(|_| ProcessError::UnknownOutcome)?;
        if process.status.cleanup == CleanupOutcome::Failed {
            Err(ProcessError::CleanupFailed)
        } else {
            Ok(process)
        }
    }

    pub(crate) fn release(&self, handle: &ProcessHandle) -> Result<bool, ProcessError> {
        let record = {
            let mut state = self.state();
            let Some(record) = state.records.get(&handle.0) else {
                return Err(ProcessError::NotFound);
            };
            if !record.fully_cleaned() {
                return Err(ProcessError::Conflict);
            }
            let record = Arc::clone(record);
            state.records.remove(&handle.0);
            record
        };
        record.detach_output();
        Ok(true)
    }

    pub(crate) async fn wait_started(
        &self,
        started: &StartedProcess,
        condition: ProcessWaitCondition,
        deadline: Instant,
    ) -> Result<ProcessInfo, ProcessError> {
        started.record.wait_for(condition, deadline).await?;
        started.record.info(&self.inner)
    }

    pub(crate) async fn stop_started(
        &self,
        started: &StartedProcess,
        reason: StopReason,
    ) -> Result<(), ProcessError> {
        started
            .record
            .send_kill(reason, Instant::now() + PROCESS_CONTROL_TIMEOUT)
            .await
    }

    pub(crate) async fn interrupt_started(
        &self,
        started: &StartedProcess,
        reason: StopReason,
        deadline: Instant,
    ) -> Result<ProcessInfo, ProcessError> {
        started.record.send_kill(reason, deadline).await?;
        match self
            .wait_started(started, ProcessWaitCondition::TreeCleaned, deadline)
            .await
        {
            Ok(process)
                if matches!(
                    process.status.cleanup,
                    CleanupOutcome::Complete | CleanupOutcome::ResidualConfined
                ) =>
            {
                Ok(process)
            }
            Ok(_) | Err(_) => Err(ProcessError::UnknownOutcome),
        }
    }

    pub(crate) async fn finish_interrupted_start(
        &self,
        started: &StartedProcess,
        error: ProcessError,
    ) -> StartFailure {
        let (reason, reported_error) = match error {
            ProcessError::Cancelled | ProcessError::PreDispatchCancelled => {
                (StopReason::Cancelled, ProcessError::Cancelled)
            }
            ProcessError::Timeout | ProcessError::PreDispatchTimeout => {
                (StopReason::Timeout, ProcessError::Timeout)
            }
            _ => (StopReason::Shutdown, error),
        };
        match self
            .interrupt_started(started, reason, Instant::now() + Duration::from_secs(3))
            .await
        {
            Ok(_) => StartFailure::with_evidence(reported_error, started),
            Err(_) => StartFailure::with_evidence(ProcessError::UnknownOutcome, started),
        }
    }

    fn proven_unstarted_failure(&self, started: &StartedProcess) -> StartFailure {
        self.release_started(started);
        StartFailure::without_evidence(ProcessError::StartFailed)
    }

    pub(crate) fn release_started(&self, started: &StartedProcess) {
        drop(self.prepare_started_release(started));
    }

    pub(crate) fn prepare_started_release(
        &self,
        started: &StartedProcess,
    ) -> Option<StartedRecordRelease> {
        if !started.record.fully_cleaned() {
            return None;
        }
        let record = {
            let mut state = self.state();
            state.records.remove(&started.record.handle.0)
        }?;
        Some(StartedRecordRelease {
            record: Some(record),
            retention: self.inner.retention.clone(),
        })
    }

    pub(crate) fn has_active_slot(&self) -> bool {
        let state = self.state();
        !state.draining
            && state.active + state.residual_active + state.starts_in_progress
                < self.inner.max_active
            && self.inner.capacity.has_active_slot()
    }

    pub(crate) fn needs_local_record(&self) -> bool {
        let state = self.state();
        state.records.len() + state.starts_in_progress >= self.inner.max_records
    }

    /// Called with the Session history gate held exclusively. Native owners keep
    /// their record Arc, so only completed, unobserved groups can be reclaimed.
    pub(crate) async fn collect(
        &self,
        ttl: Duration,
        needed: impl Fn() -> bool,
        eligible: impl Fn([(&str, &str); 3]) -> bool,
        mut release_pins: impl FnMut([(&str, &str); 3]),
    ) {
        let candidates = {
            let state = self.state();
            let mut candidates: Vec<_> = state
                .records
                .iter()
                .filter_map(|(handle, record)| {
                    if Arc::strong_count(record) != 1 {
                        return None;
                    }
                    let status = record.record_state();
                    let access = status
                        .last_access
                        .max(record.stdout.output.last_access())
                        .max(record.stderr.output.last_access());
                    (is_terminal_phase(status.status.phase)
                        && status.status.cleanup == CleanupOutcome::Complete
                        && eligible(record.history_selectors()))
                    .then(|| (access, handle.clone()))
                })
                .collect();
            candidates.sort_by_key(|(access, _)| *access);
            candidates
        };
        for (access, handle) in candidates {
            if access.elapsed() < ttl && !needed() {
                break;
            }
            let record = {
                let mut state = self.state();
                let Some(record) = state.records.get(&handle) else {
                    continue;
                };
                if Arc::strong_count(record) != 1 || !eligible(record.history_selectors()) {
                    continue;
                }
                state
                    .records
                    .remove(&handle)
                    .expect("selected process exists")
            };
            let outputs = [&record.stdout.output, &record.stderr.output];
            // Hide the whole group under the history gate before unlinking either
            // stream. The retention store still owns any failed native unlink.
            for output in outputs {
                output.hide();
            }
            release_pins(record.history_selectors());
            for output in outputs {
                let _ = self
                    .inner
                    .retention
                    .reclaim_reference(output.reference())
                    .await;
            }
        }
    }

    pub(crate) async fn drain(&self, budget: Duration, reason: StopReason) -> bool {
        let deadline = Instant::now() + budget;
        let records = {
            let mut state = self.state();
            state.draining = true;
            state.records.values().cloned().collect::<Vec<_>>()
        };
        // One broken or congested control pipe must not prevent the other kills.
        futures_util::future::join_all(
            records
                .iter()
                .map(|record| record.send_kill(reason, deadline)),
        )
        .await;
        for record in records {
            loop {
                let notified = record.changed.notified();
                if record.cleanup_terminal() {
                    break;
                }
                if tokio::time::timeout_at(deadline.into(), notified)
                    .await
                    .is_err()
                {
                    if !record.cleanup_terminal() {
                        return false;
                    }
                    break;
                }
            }
            if !record.fully_cleaned() {
                return false;
            }
        }
        loop {
            let finished = self.inner.start_finished.notified();
            {
                let state = self.state();
                if state.starts_in_progress == 0 {
                    return state.residual_active == 0;
                }
            }
            if tokio::time::timeout_at(deadline.into(), finished)
                .await
                .is_err()
            {
                return false;
            }
        }
    }
    fn record(&self, handle: &ProcessHandle) -> Result<Arc<ProcessRecord>, ProcessError> {
        let state = self.state();
        let record = state
            .records
            .get(&handle.0)
            .filter(|record| record.exposed)
            .cloned()
            .ok_or(ProcessError::NotFound)?;
        Ok(record)
    }

    fn reserve_start(&self) -> Result<StartReservation, ProcessError> {
        let mut state = self.state();
        if state.draining
            || state
                .active
                .saturating_add(state.residual_active)
                .saturating_add(state.starts_in_progress)
                >= self.inner.max_active
        {
            return Err(ProcessError::Busy);
        }
        if state.records.len().saturating_add(state.starts_in_progress) >= self.inner.max_records {
            return Err(ProcessError::Busy);
        }
        let capacity = self.inner.capacity.reserve().ok_or(ProcessError::Busy)?;
        state.starts_in_progress = state
            .starts_in_progress
            .checked_add(1)
            .ok_or(ProcessError::Internal)?;
        Ok(StartReservation {
            manager: Arc::clone(&self.inner),
            capacity: Some(capacity),
            active: true,
        })
    }

    fn state(&self) -> std::sync::MutexGuard<'_, ManagerState> {
        self.inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
    }
}

impl From<ProcessError> for StartFailure {
    fn from(error: ProcessError) -> Self {
        Self::without_evidence(error)
    }
}

impl StartFailure {
    fn without_evidence(error: ProcessError) -> Self {
        Self {
            error,
            started: None,
        }
    }

    fn with_evidence(error: ProcessError, started: &StartedProcess) -> Self {
        Self {
            error,
            started: Some(started.clone()),
        }
    }
}

impl StartReservation {
    fn commit(&mut self) {
        if self.active {
            let mut state = self
                .manager
                .state
                .lock()
                .unwrap_or_else(PoisonError::into_inner);
            state.starts_in_progress = state.starts_in_progress.saturating_sub(1);
            drop(state);
            self.manager.start_finished.notify_waiters();
            self.active = false;
        }
    }
}

impl Drop for StartReservation {
    fn drop(&mut self) {
        self.commit();
    }
}

impl StartedProcess {
    pub(crate) fn acknowledged_initial_stdin(&self) -> Option<u64> {
        self.record.record_state().initial_stdin_accepted
    }

    pub(crate) fn add_previews(&self, output: &mut ProcessOutput) {
        output.stdout.preview = self.record.stdout.output.preview();
        output.stderr.preview = self.record.stderr.output.preview();
    }

    pub(crate) fn info(&self, manager: &ExecutionManager) -> Result<ProcessInfo, ProcessError> {
        self.record.info(&manager.inner)
    }
}

impl StartedRecordRelease {
    pub(crate) fn preserve_output(mut self) {
        if let Some(record) = self.record.take() {
            record.detach_output();
        }
    }
}

impl Drop for StartedRecordRelease {
    fn drop(&mut self) {
        let Some(record) = self.record.take() else {
            return;
        };
        let retention = self.retention.clone();
        let stdout = record.stdout.output.clone();
        let stderr = record.stderr.output.clone();
        if let Ok(runtime) = tokio::runtime::Handle::try_current() {
            runtime.spawn(async move {
                retention.abort_pair([&stdout, &stderr]).await;
            });
        }
    }
}

impl RecordState {
    fn ack_control(&mut self, request_id: u64, kind: ControlKind, result: ControlResult) {
        if self
            .pending_controls
            .get(&request_id)
            .is_none_or(|(expected, _)| *expected != kind)
        {
            return;
        }
        let (_, tx) = self
            .pending_controls
            .remove(&request_id)
            .expect("matching pending control");
        if let ControlResult::Stdin { accepted, open } = result {
            self.stdin_bytes = self.stdin_bytes.saturating_add(accepted);
            self.stdin_open = open;
        }
        let _ = tx.send(result);
    }

    fn starting(capacity: ResourcePermit, stdin_limit: u64) -> Self {
        Self {
            capacity,
            stdin_limit,
            last_access: Instant::now(),
            #[cfg(test)]
            snapshots: 0,
            status: ProcessStatus {
                phase: ProcessPhase::Starting,
                termination_reason: None,
                exit_code: None,
                signal: None,
                started_at: None,
                ended_at: None,
                cleanup: CleanupOutcome::Pending,
            },
            stdin_open: false,
            stdin_bytes: 0,
            terminal_recorded: false,
            active_released: false,
            initial_stdin_accepted: None,
            next_request_id: 0,
            pending_controls: BTreeMap::new(),
            output_limit_crossed: false,
            output_write_failed: false,
        }
    }
}

impl ProcessRecord {
    fn history_selectors(&self) -> [(&str, &str); 3] {
        [
            ("process", &self.handle.0),
            ("output", &self.stdout.output.reference().0),
            ("output", &self.stderr.output.reference().0),
        ]
    }

    /// Called by the ledger's owned task. Deadlines can stop queued work or
    /// release its waiter, but never drop a partial frame or its in-flight fence.
    async fn send_control(
        &self,
        command: ControlCommand,
        deadline: Instant,
    ) -> Result<ControlResult, ProcessError> {
        let (lock, kind) = match command {
            ControlCommand::Write(..) => (
                &self.stdin_operation,
                ControlKind::Stdin(StdinControlKind::Write),
            ),
            ControlCommand::Close => (
                &self.stdin_operation,
                ControlKind::Stdin(StdinControlKind::Close),
            ),
            ControlCommand::Signal(_) => (&self.signal_operation, ControlKind::Signal),
        };
        let _operation = tokio::time::timeout_at(deadline.into(), lock.lock())
            .await
            .map_err(|_| ProcessError::PreDispatchTimeout)?;
        let mut control = tokio::time::timeout_at(deadline.into(), self.control.lock())
            .await
            .map_err(|_| ProcessError::PreDispatchTimeout)?;
        let (request, ack, id) = {
            let mut state = self.record_state();
            if Instant::now() >= deadline {
                return Err(ProcessError::PreDispatchTimeout);
            }
            let id = state
                .next_request_id
                .checked_add(1)
                .ok_or(ProcessError::Internal)?;
            let request = match command {
                ControlCommand::Write(bytes, close_after_write) => {
                    if !state.stdin_open {
                        return Err(ProcessError::Conflict);
                    }
                    if state.stdin_bytes.saturating_add(bytes.len() as u64) > state.stdin_limit {
                        return Err(ProcessError::OutputLimit);
                    }
                    SupervisorRequest::WriteStdin {
                        request_id: id,
                        data: base64::engine::general_purpose::STANDARD.encode(bytes),
                        close_after_write,
                    }
                }
                ControlCommand::Close if !state.stdin_open => {
                    return Ok(ControlResult::Stdin {
                        accepted: 0,
                        open: false,
                    });
                }
                ControlCommand::Close => SupervisorRequest::CloseStdin { request_id: id },
                ControlCommand::Signal(_) if is_terminal_phase(state.status.phase) => {
                    return Ok(ControlResult::Signal(false));
                }
                ControlCommand::Signal(signal) => SupervisorRequest::Signal {
                    request_id: id,
                    signal,
                },
            };
            let (tx, ack) = oneshot::channel();
            state.next_request_id = id;
            state.pending_controls.insert(id, (kind, tx));
            (request, ack, id)
        };
        if supervisor::write_request(&mut *control, &request)
            .await
            .is_err()
        {
            self.record_state().pending_controls.remove(&id);
            return Err(ProcessError::UnknownOutcome);
        }
        // Kill uses only the frame writer, not either of the ACK fences.
        drop(control);
        ack.await.map_err(|_| ProcessError::UnknownOutcome)
    }

    async fn send_kill(
        self: &Arc<Self>,
        reason: StopReason,
        deadline: Instant,
    ) -> Result<(), ProcessError> {
        if self.cleanup_terminal() {
            return Ok(());
        }
        let mut control =
            tokio::time::timeout_at(deadline.into(), self.control.clone().lock_owned())
                .await
                .map_err(|_| ProcessError::PreDispatchTimeout)?;
        if self.cleanup_terminal() {
            return Ok(());
        }
        let (begin_frame, mut dispatched) = oneshot::channel();
        let send = tokio::spawn(async move {
            if Instant::now() >= deadline || begin_frame.send(()).is_err() {
                return Err(ProcessError::PreDispatchTimeout);
            }
            supervisor::write_request(&mut *control, &SupervisorRequest::Kill { reason })
                .await
                .map_err(|_| ProcessError::UnknownOutcome)
        });
        match tokio::time::timeout_at(deadline.into(), send).await {
            Ok(Ok(result)) => result,
            _ => {
                // Closing the gate prevents a late task from starting a frame.
                // If it already committed to writing, it retains the writer.
                dispatched.close();
                if dispatched.try_recv().is_ok() {
                    Err(ProcessError::UnknownOutcome)
                } else {
                    Err(ProcessError::PreDispatchTimeout)
                }
            }
        }
    }

    async fn wait_for(
        &self,
        condition: ProcessWaitCondition,
        deadline: Instant,
    ) -> Result<(), ProcessError> {
        loop {
            let changed = self.changed.notified();
            if wait_satisfied(&self.record_state().status, condition) {
                return Ok(());
            }
            tokio::time::timeout_at(deadline.into(), changed)
                .await
                .map_err(|_| ProcessError::Timeout)?;
        }
    }

    fn info(&self, manager: &ExecutionInner) -> Result<ProcessInfo, ProcessError> {
        let mut state = self.record_state();
        state.last_access = Instant::now();
        #[cfg(test)]
        {
            state.snapshots += 1;
        }
        Ok(ProcessInfo {
            handle: self.handle.clone(),
            device_id: manager.device_id.clone(),
            session_id: manager.session_id.clone(),
            generation: manager.generation,
            status: state.status.clone(),
            stdin_open: state.stdin_open,
            output: ProcessOutput {
                stdout: self.stdout.snapshot()?,
                stderr: self.stderr.snapshot()?,
            },
        })
    }

    fn record_state(&self) -> std::sync::MutexGuard<'_, RecordState> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn cleanup_terminal(&self) -> bool {
        let state = self.record_state();
        is_terminal_phase(state.status.phase) && state.status.cleanup != CleanupOutcome::Pending
    }

    fn fully_cleaned(&self) -> bool {
        let state = self.record_state();
        is_terminal_phase(state.status.phase)
            && matches!(
                state.status.cleanup,
                CleanupOutcome::Complete | CleanupOutcome::ResidualConfined
            )
    }

    fn detach_output(&self) {
        self.stdout.output.detach();
        self.stderr.output.detach();
    }
}

impl StreamOutput {
    fn new(output: LiveOutput) -> Self {
        Self { output }
    }

    async fn append(&self, bytes: &[u8]) -> AppendOutcome {
        self.output.append(bytes).await
    }

    fn mark_incomplete_if_open(&self) {
        // StreamClosed is definitive for this stream even if its peer never drains.
        if self
            .output
            .snapshot()
            .is_ok_and(|info| !info.producer_complete)
        {
            self.output.mark_incomplete();
        }
    }

    async fn complete(&self) {
        self.output.complete().await;
    }

    fn snapshot(&self) -> Result<eip::OutputInfo, ProcessError> {
        self.output.snapshot().map_err(|error| match error {
            RetentionError::InvalidSelector => ProcessError::NotFound,
            _ => ProcessError::Internal,
        })
    }
}

async fn run_event_pump(
    mut supervisor_process: Child,
    mut reader: BufReader<tokio::process::ChildStdout>,
    record: Arc<ProcessRecord>,
    confirmation: oneshot::Sender<Result<(), ProcessError>>,
) {
    let mut confirmation = Some(confirmation);
    let mut saw_cleaned = false;
    loop {
        let event = match supervisor::read_event(&mut reader).await {
            Ok(Some(event)) => event,
            Ok(None) | Err(_) => break,
        };
        match event {
            SupervisorEvent::Output { stream, data } => {
                let bytes = match base64::engine::general_purpose::STANDARD.decode(data) {
                    Ok(bytes) => bytes,
                    Err(_) => break,
                };
                let output = match stream {
                    OutputStream::Stdout => &record.stdout,
                    OutputStream::Stderr => &record.stderr,
                };
                match output.append(&bytes).await {
                    AppendOutcome::LimitCrossed if mark_output_limit(&record) => {
                        let control = Arc::clone(&record.control);
                        tokio::spawn(async move {
                            let mut control = control.lock().await;
                            let _ = supervisor::write_request(
                                &mut *control,
                                &SupervisorRequest::Kill {
                                    reason: StopReason::OutputLimit,
                                },
                            )
                            .await;
                        });
                    }
                    AppendOutcome::Complete | AppendOutcome::LimitCrossed => {}
                    AppendOutcome::WriteFailed if mark_output_failure(&record) => {
                        let control = Arc::clone(&record.control);
                        tokio::spawn(async move {
                            let mut control = control.lock().await;
                            let _ = supervisor::write_request(
                                &mut *control,
                                &SupervisorRequest::Kill {
                                    reason: StopReason::Shutdown,
                                },
                            )
                            .await;
                        });
                    }
                    AppendOutcome::WriteFailed => {}
                }
                continue;
            }
            SupervisorEvent::StreamClosed { stream } => {
                match stream {
                    OutputStream::Stdout => record.stdout.complete().await,
                    OutputStream::Stderr => record.stderr.complete().await,
                }
                continue;
            }
            SupervisorEvent::StdinResult {
                request_id,
                kind,
                accepted_bytes,
                open,
            } => {
                record.record_state().ack_control(
                    request_id,
                    ControlKind::Stdin(kind),
                    ControlResult::Stdin {
                        accepted: accepted_bytes,
                        open,
                    },
                );
            }
            SupervisorEvent::SignalResult {
                request_id,
                accepted,
            } => {
                record.record_state().ack_control(
                    request_id,
                    ControlKind::Signal,
                    ControlResult::Signal(accepted),
                );
            }
            SupervisorEvent::Started {
                stdin_open,
                accepted_stdin_bytes,
                initial_stdin_complete,
            } => {
                {
                    let mut state = record.record_state();
                    if state.status.phase == ProcessPhase::Starting {
                        state.status.phase = ProcessPhase::Running;
                        state.status.started_at = Some(chrono::Utc::now());
                        state.stdin_open = stdin_open;
                        state.initial_stdin_accepted = accepted_stdin_bytes;
                        state.stdin_bytes = accepted_stdin_bytes.unwrap_or_default();
                    }
                }
                if let Some(confirmation) = confirmation.take() {
                    let result = if initial_stdin_complete {
                        Ok(())
                    } else {
                        Err(ProcessError::UnknownOutcome)
                    };
                    let _ = confirmation.send(result);
                }
            }
            SupervisorEvent::StartFailed { .. } => {
                {
                    let mut state = record.record_state();
                    state.status.phase = ProcessPhase::Failed;
                    state.status.termination_reason = Some(TerminationReason::BackendLost);
                    state.status.ended_at = Some(chrono::Utc::now());
                    state.status.cleanup = CleanupOutcome::Complete;
                    state.stdin_open = false;
                }
                record.stdout.complete().await;
                record.stderr.complete().await;
                release_active_and_mark_terminal(&record);
                saw_cleaned = true;
                record.changed.notify_waiters();
                if let Some(confirmation) = confirmation.take() {
                    let _ = confirmation.send(Err(ProcessError::StartFailed));
                }
                break;
            }
            SupervisorEvent::Terminal {
                exit_code,
                signal,
                native_signaled,
                stop_reason,
            } => {
                let mut state = record.record_state();
                apply_terminal_status(&mut state, exit_code, signal, native_signaled, stop_reason);
                state.stdin_open = false;
                state.pending_controls.clear();
                if !state.terminal_recorded {
                    state.terminal_recorded = true;
                }
            }
            SupervisorEvent::Cleaned {
                cleanup,
                output_complete,
            } => {
                {
                    let mut state = record.record_state();
                    state.status.cleanup = match cleanup {
                        SupervisorCleanup::Complete => CleanupOutcome::Complete,
                        SupervisorCleanup::ResidualConfined => CleanupOutcome::ResidualConfined,
                        SupervisorCleanup::Failed => CleanupOutcome::Failed,
                    };
                    if !output_complete {
                        state.status.phase = ProcessPhase::Failed;
                        state.status.termination_reason = Some(TerminationReason::BackendLost);
                        state.status.exit_code = None;
                        state.status.signal = None;
                    }
                    state.stdin_open = false;
                }
                if !output_complete {
                    record.stdout.mark_incomplete_if_open();
                    record.stderr.mark_incomplete_if_open();
                }
                record.stdout.complete().await;
                record.stderr.complete().await;
                release_active_and_mark_terminal(&record);
                saw_cleaned = true;
                record.changed.notify_waiters();
                break;
            }
            SupervisorEvent::Booted { .. }
            | SupervisorEvent::Prepared
            | SupervisorEvent::ProtocolError { .. } => break,
        }
        record.changed.notify_waiters();
    }
    record.record_state().pending_controls.clear();
    let mut supervisor_reaped = false;
    if !saw_cleaned {
        record.stdout.mark_incomplete_if_open();
        record.stderr.mark_incomplete_if_open();
        record.stdout.complete().await;
        record.stderr.complete().await;
        {
            let mut state = record.record_state();
            if !is_terminal_phase(state.status.phase) {
                state.status.phase = ProcessPhase::Failed;
                state.status.termination_reason = Some(TerminationReason::BackendLost);
                state.status.ended_at = Some(chrono::Utc::now());
            }
            state.status.cleanup = CleanupOutcome::Failed;
            state.stdin_open = false;
        }
        release_active_and_mark_terminal(&record);
        record.changed.notify_waiters();
        {
            let mut control = record.control.lock().await;
            let _ = supervisor::write_request(
                &mut *control,
                &SupervisorRequest::Kill {
                    reason: StopReason::Shutdown,
                },
            )
            .await;
        }
        supervisor_reaped =
            tokio::time::timeout(PROCESS_CONTROL_TIMEOUT, supervisor_process.wait())
                .await
                .is_ok();
    }
    if let Some(confirmation) = confirmation.take() {
        let _ = confirmation.send(Err(ProcessError::UnknownOutcome));
    }
    if !supervisor_reaped {
        let _ = supervisor_process.start_kill();
        let _ = supervisor_process.wait().await;
    }
}

fn release_active_and_mark_terminal(record: &ProcessRecord) {
    if !record.fully_cleaned() {
        return;
    }
    let Some(manager) = record.manager.upgrade() else {
        return;
    };
    let release = {
        let mut state = record.record_state();
        if state.active_released {
            None
        } else {
            state.active_released = true;
            state.last_access = Instant::now();
            let residual = state.status.cleanup == CleanupOutcome::ResidualConfined;
            if !residual {
                state.capacity.active.take();
            }
            Some(residual)
        }
    };
    if let Some(residual) = release {
        let mut state = manager.state.lock().unwrap_or_else(PoisonError::into_inner);
        state.active = state.active.saturating_sub(1);
        if residual {
            state.residual_active = state.residual_active.saturating_add(1);
        }
    }
}

fn mark_output_limit(record: &ProcessRecord) -> bool {
    let mut state = record.record_state();
    if std::mem::replace(&mut state.output_limit_crossed, true) {
        return false;
    }
    if is_terminal_phase(state.status.phase)
        && state.status.termination_reason != Some(TerminationReason::BackendLost)
    {
        state.status.phase = ProcessPhase::Failed;
        state.status.termination_reason = Some(TerminationReason::OutputLimit);
        state.status.exit_code = None;
        state.status.signal = None;
    }
    true
}

fn mark_output_failure(record: &ProcessRecord) -> bool {
    let mut state = record.record_state();
    if std::mem::replace(&mut state.output_write_failed, true) {
        return false;
    }
    if is_terminal_phase(state.status.phase) {
        // The child already exited, but the tail of its output was still draining.
        state.status.phase = ProcessPhase::Failed;
        state.status.termination_reason = Some(TerminationReason::BackendLost);
        state.status.exit_code = None;
        state.status.signal = None;
        return false;
    }
    true
}

fn apply_terminal_status(
    state: &mut RecordState,
    exit_code: Option<i32>,
    signal: Option<ControlSignal>,
    native_signaled: bool,
    stop_reason: Option<StopReason>,
) {
    let output_limited = state.output_limit_crossed;
    let output_write_failed = state.output_write_failed;
    state.status.ended_at = Some(chrono::Utc::now());
    state.status.exit_code = exit_code;
    state.status.cleanup = CleanupOutcome::Pending;
    if output_write_failed {
        state.status.phase = ProcessPhase::Failed;
        state.status.termination_reason = Some(TerminationReason::BackendLost);
        state.status.exit_code = None;
        state.status.signal = None;
        return;
    }
    if output_limited {
        state.status.phase = ProcessPhase::Failed;
        state.status.termination_reason = Some(TerminationReason::OutputLimit);
        state.status.exit_code = None;
        state.status.signal = None;
        return;
    }
    match stop_reason {
        Some(StopReason::Timeout) => {
            state.status.phase = ProcessPhase::TimedOut;
            state.status.termination_reason = Some(TerminationReason::Timeout);
            state.status.exit_code = None;
        }
        Some(StopReason::Cancelled) => {
            state.status.phase = ProcessPhase::Cancelled;
            state.status.termination_reason = Some(TerminationReason::Cancelled);
            state.status.exit_code = None;
        }
        Some(StopReason::OutputLimit) => {
            state.status.phase = ProcessPhase::Failed;
            state.status.termination_reason = Some(TerminationReason::OutputLimit);
            state.status.exit_code = None;
        }
        Some(StopReason::SessionClosed | StopReason::SessionExpired) => {
            state.status.phase = ProcessPhase::Cancelled;
            state.status.termination_reason = Some(match stop_reason {
                Some(StopReason::SessionExpired) => TerminationReason::SessionExpired,
                _ => TerminationReason::SessionClosed,
            });
            state.status.exit_code = None;
            state.status.signal = None;
        }
        Some(StopReason::Kill | StopReason::Shutdown) => {
            state.status.phase = ProcessPhase::Signaled;
            state.status.termination_reason = Some(TerminationReason::Signal);
            state.status.signal = Some(ProcessSignal::Kill);
            state.status.exit_code = None;
        }
        None if native_signaled => {
            state.status.phase = ProcessPhase::Signaled;
            state.status.termination_reason = Some(TerminationReason::Signal);
            state.status.signal = signal.map(|signal| match signal {
                ControlSignal::Interrupt => ProcessSignal::Interrupt,
                ControlSignal::Terminate => ProcessSignal::Terminate,
                ControlSignal::Kill => ProcessSignal::Kill,
            });
            state.status.exit_code = None;
        }
        None => {
            state.status.phase = ProcessPhase::Exited;
            state.status.termination_reason = Some(TerminationReason::Exit);
        }
    }
}

fn remove_environment(environment: &mut BTreeMap<String, String>, name: &str) {
    #[cfg(windows)]
    environment.retain(|existing, _| !existing.eq_ignore_ascii_case(name));
    #[cfg(not(windows))]
    environment.remove(name);
}

fn insert_environment(environment: &mut BTreeMap<String, String>, name: String, value: String) {
    #[cfg(windows)]
    remove_environment(environment, &name);
    environment.insert(name, value);
}

fn apply_request_environment(
    environment: &mut BTreeMap<String, String>,
    request: &CommandRequest,
    max_entries: usize,
    max_bytes: usize,
) -> Result<(), ProcessError> {
    if request
        .environment
        .set
        .len()
        .saturating_add(request.environment.unset.len())
        > max_entries
        || request
            .environment
            .set
            .iter()
            .map(|(name, value)| name.len().saturating_add(value.len()))
            .sum::<usize>()
            > max_bytes
    {
        return Err(ProcessError::Invalid);
    }
    for name in &request.environment.unset {
        validate_request_environment_name(name)?;
        remove_environment(environment, name);
    }
    for (name, value) in &request.environment.set {
        validate_request_environment_name(name)?;
        if value.contains('\0') {
            return Err(ProcessError::Invalid);
        }
        insert_environment(environment, name.clone(), value.clone());
    }
    Ok(())
}

fn validate_final_environment(
    environment: &BTreeMap<String, String>,
    max_entries: usize,
    max_bytes: usize,
) -> Result<(), ProcessError> {
    if environment.len() > max_entries
        || environment
            .iter()
            .map(|(name, value)| name.len().saturating_add(value.len()))
            .sum::<usize>()
            > max_bytes
    {
        return Err(ProcessError::Invalid);
    }
    Ok(())
}

fn validate_request_environment_name(name: &str) -> Result<(), ProcessError> {
    if !valid_environment_name(name) || reserved_environment_name(name) {
        return Err(ProcessError::Invalid);
    }
    Ok(())
}

fn validate_arguments(
    arguments: &[String],
    max_arguments: usize,
    max_bytes: usize,
) -> Result<(), ProcessError> {
    if arguments.len() > max_arguments
        || arguments.iter().map(String::len).sum::<usize>() > max_bytes
        || arguments.iter().any(|argument| argument.contains('\0'))
    {
        return Err(ProcessError::Invalid);
    }
    Ok(())
}

fn prepare_arguments(
    _command: &CommandSpec,
    _executable: &Path,
    arguments: Vec<String>,
    max_arguments: usize,
    max_bytes: usize,
) -> Result<Vec<String>, ProcessError> {
    validate_arguments(&arguments, max_arguments, max_bytes)?;
    #[cfg(windows)]
    if matches!(_command, CommandSpec::Shell(_)) {
        return Ok(powershell_command_arguments(_executable, arguments));
    }
    Ok(arguments)
}

#[cfg(windows)]
fn powershell_command_arguments(executable: &Path, mut arguments: Vec<String>) -> Vec<String> {
    let powershell = executable.file_stem().is_some_and(|stem| {
        stem.eq_ignore_ascii_case("pwsh") || stem.eq_ignore_ascii_case("powershell")
    });
    if powershell
        && let [.., flag, script] = arguments.as_mut_slice()
        && flag.eq_ignore_ascii_case("-Command")
    {
        // Validate the original arguments before adding the ASCII loader.
        let encoded = base64::engine::general_purpose::STANDARD.encode(script.as_bytes());
        *script = format!(
            concat!(
                "try {{ [Console]::InputEncoding = [Console]::OutputEncoding = ",
                "[System.Text.UTF8Encoding]::new($false) }} catch {{}}; ",
                "$OutputEncoding = [System.Text.UTF8Encoding]::new($false); ",
                ". ([scriptblock]::Create([scriptblock]::Create([Text.Encoding]::UTF8.GetString(",
                "[Convert]::FromBase64String('{}'))).ToString() + [char]10 + [char]10 + 'if (-not $?) {{ exit 1 }}'))"
            ),
            encoded
        );
    }
    arguments
}

fn valid_bare_executable_name(name: &str) -> bool {
    !name.is_empty()
        && !matches!(name, "." | "..")
        && !name
            .chars()
            .any(|character| matches!(character, '\0' | '/' | '\\' | ':'))
}

fn resolve_bare_executable(
    name: &str,
    roots: &[PathBuf],
    full_control: bool,
) -> Result<PathBuf, ProcessError> {
    #[cfg(windows)]
    let names = windows_executable_names(name, full_control);
    #[cfg(not(windows))]
    let names = [name];
    for (root, candidate) in roots
        .iter()
        .flat_map(|root| names.iter().map(move |name| (root, root.join(name))))
    {
        let Ok(canonical) = crate::device_path::canonicalize(&candidate) else {
            continue;
        };
        if (!full_control && !canonical.starts_with(root)) || !canonical.is_file() {
            continue;
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            if std::fs::metadata(&canonical)
                .map_err(|_| ProcessError::Denied)?
                .permissions()
                .mode()
                & 0o111
                == 0
            {
                continue;
            }
        }
        return Ok(canonical);
    }
    Err(ProcessError::Denied)
}

#[cfg(windows)]
fn windows_executable_names(name: &str, full_control: bool) -> Vec<std::ffi::OsString> {
    let mut names = vec![std::ffi::OsString::from(name)];
    let mut append = |extension: &str| {
        let mut candidate = std::ffi::OsString::from(name);
        candidate.push(extension);
        if !names
            .iter()
            .any(|existing| existing.eq_ignore_ascii_case(&candidate))
        {
            names.push(candidate);
        }
    };
    append(".exe");
    if full_control && let Ok(extensions) = std::env::var("PATHEXT") {
        for extension in extensions.split(';') {
            if extension.starts_with('.') && valid_bare_executable_name(extension) {
                append(extension);
            }
        }
    }
    names
}

fn decode_eip_bytes(value: &EncodedBytes) -> Result<Vec<u8>, ProcessError> {
    if value.encoding != "base64" {
        return Err(ProcessError::Invalid);
    }
    base64::engine::general_purpose::STANDARD_NO_PAD
        .decode(&value.data)
        .map_err(|_| ProcessError::Invalid)
}

fn wait_satisfied(status: &ProcessStatus, condition: ProcessWaitCondition) -> bool {
    match condition {
        ProcessWaitCondition::InitialTerminal => is_terminal_phase(status.phase),
        ProcessWaitCondition::TreeCleaned => {
            is_terminal_phase(status.phase) && status.cleanup != CleanupOutcome::Pending
        }
    }
}

fn is_terminal_phase(phase: ProcessPhase) -> bool {
    !matches!(phase, ProcessPhase::Starting | ProcessPhase::Running)
}

fn map_path_error(error: PathError) -> ProcessError {
    match error {
        PathError::Unsupported => ProcessError::Unsupported,
        PathError::Quota => ProcessError::Busy,
        PathError::Denied | PathError::NotFound | PathError::NotRegular => ProcessError::Denied,
        PathError::UnknownOutcome | PathError::Io | PathError::Internal => ProcessError::Internal,
        PathError::Invalid | PathError::AlreadyExists => ProcessError::Invalid,
    }
}

#[cfg(test)]
mod tests {
    use super::valid_bare_executable_name;

    #[tokio::test]
    async fn failed_drain_preserves_individually_closed_streams() {
        use super::*;
        let directory = tempfile::tempdir().unwrap();
        let mut config = Config::for_test("failed-drain");
        config.runtime = Some(crate::runtime::RuntimeState::prepare(directory.path()).unwrap());
        let quota = crate::retention::RetentionQuota::new(&config).unwrap();
        let retention =
            RetentionStore::new(&config, ShortIdAllocator::for_generation(1), quota).unwrap();
        let (stdout, stderr) = retention.create_live_pair().await.unwrap();
        let stdout = StreamOutput::new(stdout);
        let stderr = StreamOutput::new(stderr);
        stdout.complete().await;
        assert!(stdout.snapshot().unwrap().content_complete);
        for stream in [&stdout, &stderr] {
            stream.mark_incomplete_if_open();
            stream.complete().await;
        }
        assert!(stdout.snapshot().unwrap().content_complete);
        assert!(!stderr.snapshot().unwrap().content_complete);
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn drain_cannot_send_kill_before_start_reaches_the_prepared_supervisor() {
        use super::*;
        use tokio::io::AsyncBufReadExt;

        let directory = tempfile::tempdir().unwrap();
        let mut config = Config::for_test("start-drain");
        config.runtime = Some(crate::runtime::RuntimeState::prepare(directory.path()).unwrap());
        config.command = Some(
            serde_json::from_value(serde_json::json!({
                "full_control": false, "base_environment": {}, "trusted_executable_roots": [],
                "shell_profiles": [], "max_arguments": 16, "max_argument_bytes": 4096,
                "max_environment_entries": 16, "max_environment_bytes": 4096,
            }))
            .unwrap(),
        );
        let ids = ShortIdAllocator::for_generation(1);
        let capacity = crate::capacity::DeviceCapacity::new(&config.limits).processes;
        let quota = crate::retention::RetentionQuota::new(&config).unwrap();
        let retention = RetentionStore::new(&config, ids.clone(), quota).unwrap();
        let manager = ExecutionManager::new(
            &config,
            1,
            "session-start-drain".into(),
            config.default_working_directory.clone(),
            ids,
            retention.clone(),
            capacity.clone(),
        )
        .unwrap()
        .unwrap();
        let (stdout, stderr) = retention.create_live_pair().await.unwrap();
        // A real subprocess pipe relays the frames so the assertion also checks
        // the wire order, not just which side obtained a mutex.
        let mut relay = tokio::process::Command::new("cat")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .kill_on_drop(true)
            .spawn()
            .unwrap();
        let record = Arc::new(ProcessRecord {
            handle: ProcessHandle("proc-start-drain".into()),
            exposed: true,
            state: Mutex::new(RecordState::starting(capacity.reserve().unwrap(), 0)),
            stdout: StreamOutput::new(stdout),
            stderr: StreamOutput::new(stderr),
            control: Arc::new(AsyncMutex::new(relay.stdin.take().unwrap())),
            stdin_operation: AsyncMutex::new(()),
            signal_operation: AsyncMutex::new(()),
            changed: Notify::new(),
            manager: Arc::downgrade(&manager.inner),
        });
        assert_eq!(manager.resources(), Some((0, false)));
        let mut writer = manager.admit_start(&record, &|| Ok(())).await.unwrap();
        assert_eq!(manager.resources(), Some((1, true)));
        assert!(manager.pin_wait(&record.handle).is_ok());
        let budget = Duration::from_secs(5);
        let mut draining = std::pin::pin!(manager.drain(budget, StopReason::Shutdown));
        // Drain has now captured the published record and attempted its first kill.
        assert!(futures_util::poll!(&mut draining).is_pending());
        assert!(manager.state().draining);
        supervisor::write_request(&mut *writer, &SupervisorRequest::Start)
            .await
            .unwrap();
        drop(writer);
        assert!(futures_util::poll!(&mut draining).is_pending());
        let mut frames = BufReader::new(relay.stdout.take().unwrap()).lines();
        for kind in ["start", "kill"] {
            let frame = tokio::time::timeout(budget, frames.next_line())
                .await
                .unwrap()
                .unwrap()
                .unwrap();
            let actual: serde_json::Value = serde_json::from_str(&frame).unwrap();
            assert_eq!(actual["type"], kind, "{frame}");
        }
        {
            let mut state = record.record_state();
            apply_terminal_status(&mut state, Some(0), None, false, Some(StopReason::Shutdown));
            state.status.cleanup = CleanupOutcome::Complete;
        }
        record.changed.notify_waiters();
        assert!(draining.await);
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn wait_takes_one_snapshot_after_status_satisfies_condition() {
        use super::*;
        use std::{future::Future, task::Poll};

        let directory = tempfile::tempdir().unwrap();
        let mut config = Config::for_test("wait-snapshot");
        config.runtime = Some(crate::runtime::RuntimeState::prepare(directory.path()).unwrap());
        config.command = Some(
            serde_json::from_value(serde_json::json!({
                "full_control": false, "base_environment": {},
                "trusted_executable_roots": [], "shell_profiles": [],
                "max_arguments": 16, "max_argument_bytes": 4096,
                "max_environment_entries": 16, "max_environment_bytes": 4096
            }))
            .unwrap(),
        );
        let ids = ShortIdAllocator::for_generation(1);
        let quota = crate::retention::RetentionQuota::new(&config).unwrap();
        let retention = RetentionStore::new(&config, ids.clone(), quota).unwrap();
        let capacity = crate::capacity::DeviceCapacity::new(&config.limits).processes;
        let manager = ExecutionManager::new(
            &config,
            1,
            "session-wait".into(),
            config.default_working_directory.clone(),
            ids,
            retention.clone(),
            capacity.clone(),
        )
        .unwrap()
        .unwrap();
        let (stdout, stderr) = retention.create_live_pair().await.unwrap();
        // The child supplies only the stdin pipe; the status transitions drive the wait.
        let mut child = tokio::process::Command::new("sh")
            .args(["-c", "exit 0"])
            .stdin(Stdio::piped())
            .kill_on_drop(true)
            .spawn()
            .unwrap();
        let handle = ProcessHandle("proc-wait".into());
        let mut state = RecordState::starting(capacity.reserve().unwrap(), 4096);
        state.status.phase = ProcessPhase::Running;
        state.stdin_open = true;
        let record = Arc::new(ProcessRecord {
            handle: handle.clone(),
            exposed: true,
            state: Mutex::new(state),
            stdout: StreamOutput::new(stdout),
            stderr: StreamOutput::new(stderr),
            control: Arc::new(AsyncMutex::new(child.stdin.take().unwrap())),
            stdin_operation: AsyncMutex::new(()),
            signal_operation: AsyncMutex::new(()),
            changed: Notify::new(),
            manager: Arc::downgrade(&manager.inner),
        });
        manager
            .state()
            .records
            .insert(handle.0.clone(), record.clone());
        let deadline = Instant::now() + Duration::from_secs(5);
        let mut waiting =
            Box::pin(manager.wait(&handle, ProcessWaitCondition::TreeCleaned, deadline));
        for _ in 0..64 {
            record.changed.notify_waiters();
            std::future::poll_fn(|cx| {
                assert!(waiting.as_mut().poll(cx).is_pending());
                Poll::Ready(())
            })
            .await;
        }
        assert_eq!(record.record_state().snapshots, 0);
        drop(waiting);
        assert_eq!(record.record_state().status.phase, ProcessPhase::Running);

        let mut waiting =
            Box::pin(manager.wait(&handle, ProcessWaitCondition::TreeCleaned, deadline));
        std::future::poll_fn(|cx| {
            assert!(waiting.as_mut().poll(cx).is_pending());
            Poll::Ready(())
        })
        .await;
        assert!(
            mark_output_failure(&record),
            "first failure requests termination"
        );
        assert!(
            !mark_output_failure(&record),
            "subsequent chunks do not request another kill"
        );
        {
            let mut state = record.record_state();
            assert_eq!(state.status.phase, ProcessPhase::Running);
            assert!(state.status.ended_at.is_none());
            assert!(state.stdin_open);
            apply_terminal_status(&mut state, Some(0), None, false, Some(StopReason::Shutdown));
            state.stdin_open = false;
            state.status.cleanup = CleanupOutcome::Complete;
        }
        record.changed.notify_waiters();
        let terminal = waiting.await.unwrap();
        assert_eq!(terminal.status.phase, ProcessPhase::Failed);
        assert_eq!(
            terminal.status.termination_reason,
            Some(TerminationReason::BackendLost)
        );
        assert!(terminal.status.ended_at.is_some());
        assert_eq!(record.record_state().snapshots, 1);
        child.wait().await.unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn powershell_wraps_shell_only_after_validating_original_arguments() {
        use super::*;

        let script = "param(); Write-Output '中文 \"quoted\"'`";
        let command: CommandSpec = serde_json::from_value(serde_json::json!({
            "kind": "shell", "profile_id": "test", "script": script
        }))
        .unwrap();
        let args = vec!["-cOmMaNd".into(), script.into()];
        let max = "-cOmMaNd".len() + script.len();
        for name in ["PwSh.EXE", "PoWeRsHeLl.exe"] {
            let executable = Path::new(name);
            let prepared = prepare_arguments(&command, executable, args.clone(), 2, max).unwrap();
            let loader = &prepared[1];
            assert_eq!(prepared[0], "-cOmMaNd");
            assert!(loader.is_ascii() && !loader.contains('"'));
            assert!(loader.starts_with("try { [Console]::InputEncoding"));
            assert!(loader.contains("} catch {}; $OutputEncoding ="));
            assert!(
                loader.contains(".ToString() + [char]10 + [char]10 + 'if (-not $?) { exit 1 }'")
            );
            let encoded = loader
                .split_once("FromBase64String('")
                .unwrap()
                .1
                .split_once("')")
                .unwrap()
                .0;
            assert_eq!(
                base64::engine::general_purpose::STANDARD
                    .decode(encoded)
                    .unwrap(),
                script.as_bytes()
            );
            assert!(prepare_arguments(&command, executable, args.clone(), 2, max - 1).is_err());
        }
        let unchanged = vec!["-File".to_owned(), "file.ps1".to_owned()];
        assert_eq!(
            powershell_command_arguments(Path::new("pwsh.exe"), unchanged.clone()),
            unchanged
        );
        assert_eq!(
            powershell_command_arguments(Path::new("helper.exe"), args.clone()),
            args
        );
    }

    #[cfg(windows)]
    #[test]
    fn environment_overlay_replaces_and_unsets_all_case_variants() {
        use super::*;

        let mut environment = BTreeMap::from([
            ("Path".to_owned(), "first".to_owned()),
            ("PATH".to_owned(), "second".to_owned()),
            ("UnSeT_Me".to_owned(), "discard".to_owned()),
        ]);
        insert_environment(&mut environment, "pAtH".to_owned(), "override".to_owned());
        let request: CommandRequest = serde_json::from_value(serde_json::json!({
            "command": { "kind": "shell", "profile_id": "test", "script": "test" },
            "environment": { "set": { "PaTh": "selected" }, "unset": ["unset_me"] }
        }))
        .unwrap();
        apply_request_environment(&mut environment, &request, 4, 1024).unwrap();
        assert_eq!(
            environment,
            BTreeMap::from([("PaTh".to_owned(), "selected".to_owned())])
        );
    }

    #[cfg(windows)]
    #[test]
    fn executable_resolution_probes_exact_name_then_appends_to_dotted_name() {
        use super::*;

        let root = std::env::temp_dir()
            .join(crate::operation::random_selector("dotted-executable").unwrap());
        std::fs::create_dir(&root).unwrap();
        let suffixed = root.join("python3.13.exe");
        std::fs::write(&suffixed, b"exe").unwrap();
        let canonical = std::fs::canonicalize(&root).unwrap();
        let roots = &[canonical];
        assert_eq!(
            resolve_bare_executable("python3.13", roots, false).unwrap(),
            std::fs::canonicalize(&suffixed).unwrap()
        );
        let exact = root.join("python3.13");
        std::fs::write(&exact, b"exact").unwrap();
        assert_eq!(
            resolve_bare_executable("python3.13", roots, true).unwrap(),
            std::fs::canonicalize(&exact).unwrap()
        );
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn executable_names_are_single_portable_path_components() {
        assert!(valid_bare_executable_name("python3"));
        assert!(valid_bare_executable_name("tool-name.exe"));
        for invalid in [
            "",
            ".",
            "..",
            "subdir/tool",
            "subdir\\tool",
            "../tool",
            "C:tool.exe",
            "C:\\tool.exe",
            "/bin/tool",
            "tool\0suffix",
        ] {
            assert!(!valid_bare_executable_name(invalid), "accepted {invalid:?}");
        }
    }
}
