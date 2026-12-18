use std::{collections::BTreeMap, io, path::PathBuf, process::Stdio, time::Duration};

use base64::Engine as _;
use serde::{Deserialize, Serialize};
use tokio::{
    io::{AsyncBufRead, AsyncBufReadExt, AsyncRead, AsyncReadExt, AsyncWriteExt, BufReader},
    process::{Child, ChildStdin, Command},
    sync::mpsc,
};

const PROTOCOL_VERSION: u32 = 1;
const MAX_PROTOCOL_LINE_BYTES: usize = 32 * 1024 * 1024;
const CLEANUP_GRACE: Duration = Duration::from_secs(2);
const EVENT_QUEUE_CAPACITY: usize = 16;
// One start, one outstanding stdin ACK and one outstanding signal ACK (the
// worker serializes each independently), plus the terminal and cleanup events.
const RESERVED_CONTROL_EVENTS: usize = 5;
const OUTPUT_CHUNK_BYTES: usize = 16 * 1024;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct LaunchPlan {
    #[serde(default)]
    pub(crate) drop_supervisor_capabilities: bool,
    pub(crate) executable: PathBuf,
    pub(crate) arguments: Vec<String>,
    pub(crate) cwd: PathBuf,
    pub(crate) environment: BTreeMap<String, String>,
    pub(crate) initial_stdin: Option<String>,
    pub(crate) keep_stdin_open: bool,
    pub(crate) wall_time_ms: u64,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum ControlSignal {
    Interrupt,
    Terminate,
    Kill,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum StopReason {
    Kill,
    Cancelled,
    Timeout,
    OutputLimit,
    SessionClosed,
    SessionExpired,
    Shutdown,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub(crate) enum SupervisorRequest {
    Prepare {
        version: u32,
        plan: LaunchPlan,
    },
    Start,
    WriteStdin {
        request_id: u64,
        data: String,
        close_after_write: bool,
    },
    CloseStdin {
        request_id: u64,
    },
    Signal {
        request_id: u64,
        signal: ControlSignal,
    },
    Kill {
        reason: StopReason,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum StdinControlKind {
    Write,
    Close,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub(crate) enum SupervisorEvent {
    Booted {
        version: u32,
    },
    Prepared,
    Started {
        stdin_open: bool,
        accepted_stdin_bytes: Option<u64>,
        initial_stdin_complete: bool,
    },
    StartFailed {
        message: String,
    },
    Output {
        stream: OutputStream,
        data: String,
    },
    StreamClosed {
        stream: OutputStream,
    },
    StdinResult {
        request_id: u64,
        kind: StdinControlKind,
        accepted_bytes: u64,
        open: bool,
    },
    SignalResult {
        request_id: u64,
        accepted: bool,
    },
    Terminal {
        exit_code: Option<i32>,
        signal: Option<ControlSignal>,
        native_signaled: bool,
        stop_reason: Option<StopReason>,
    },
    Cleaned {
        cleanup: SupervisorCleanup,
        output_complete: bool,
    },
    ProtocolError {
        message: String,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum SupervisorCleanup {
    Complete,
    ResidualConfined,
    Failed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum OutputStream {
    Stdout,
    Stderr,
}

enum StreamEvent {
    Data(OutputStream, Vec<u8>),
    Closed(OutputStream),
}

struct StdinDeliveryResult {
    stdin: Option<ChildStdin>,
    accepted_bytes: u64,
    complete: bool,
}

struct BoundedBuffer {
    bytes: Vec<u8>,
    limit: usize,
    exceeded: bool,
}

impl io::Write for BoundedBuffer {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        if data.len() > self.limit.saturating_sub(self.bytes.len()) {
            self.exceeded = true;
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "supervisor message exceeds its byte limit",
            ));
        }
        self.bytes.extend_from_slice(data);
        Ok(data.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

#[derive(Default)]
struct StreamClosures {
    stdout: bool,
    stderr: bool,
}

impl StreamClosures {
    fn observe(&mut self, event: &StreamEvent) {
        match event {
            StreamEvent::Closed(OutputStream::Stdout) => self.stdout = true,
            StreamEvent::Closed(OutputStream::Stderr) => self.stderr = true,
            StreamEvent::Data(_, _) => {}
        }
    }

    fn complete(&self) -> bool {
        self.stdout && self.stderr
    }
}

pub(crate) async fn run_internal() -> io::Result<()> {
    #[cfg(unix)]
    // A stopped cleanup owner can receive HUP when daemon exit orphans its
    // process group. Stay alive to observe EOF and reap the separate payload.
    set_hangup(libc::SIG_IGN)?;
    #[cfg(target_os = "linux")]
    {
        crate::execution::namespace::protect_process()?;
        // Reap orphaned group members ourselves, including sudo's root children.
        // A sandbox PID 1 need not be a service manager or a reliable reaper.
        if unsafe { libc::prctl(libc::PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) } != 0 {
            return Err(io::Error::last_os_error());
        }
    }
    #[cfg(windows)]
    if unsafe { windows_sys::Win32::System::Console::SetConsoleCtrlHandler(None, 1) } == 0 {
        let error = io::Error::last_os_error();
        if error.raw_os_error() != Some(windows_sys::Win32::Foundation::ERROR_INVALID_HANDLE as i32)
        {
            return Err(error);
        }
    }
    let stdin = tokio::io::stdin();
    let mut requests = RequestReader::new(BufReader::new(stdin));
    let mut stdout = tokio::io::stdout();
    write_event(
        &mut stdout,
        &SupervisorEvent::Booted {
            version: PROTOCOL_VERSION,
        },
    )
    .await?;

    let request = requests.required().await?;
    let SupervisorRequest::Prepare { version, plan } = request else {
        return protocol_failure(&mut stdout, "prepare must be the first supervisor request").await;
    };
    if version != PROTOCOL_VERSION {
        return protocol_failure(&mut stdout, "unsupported supervisor protocol version").await;
    }
    validate_plan(&plan)?;
    write_event(&mut stdout, &SupervisorEvent::Prepared).await?;

    let request = requests.required().await?;
    if !matches!(request, SupervisorRequest::Start) {
        return protocol_failure(&mut stdout, "start must follow prepare").await;
    }
    run_payload(plan, requests, stdout).await
}

async fn run_payload<R: AsyncBufRead + Unpin, W: AsyncWriteExt + Unpin>(
    plan: LaunchPlan,
    requests: RequestReader<R>,
    mut stdout: W,
) -> io::Result<()> {
    let mut command = Command::new(&plan.executable);
    command
        .args(&plan.arguments)
        .current_dir(&plan.cwd)
        .env_clear()
        .envs(&plan.environment)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);
    configure_command_tree(&mut command);
    #[cfg(target_os = "linux")]
    if plan.drop_supervisor_capabilities {
        unsafe {
            command.pre_exec(crate::execution::clear_payload_capabilities);
        }
    }

    let (mut child, tree) = match spawn_command_tree(&mut command).await {
        Ok(started) => started,
        Err(error) => {
            write_event(
                &mut stdout,
                &SupervisorEvent::StartFailed {
                    message: bounded_message(&error),
                },
            )
            .await?;
            return Ok(());
        }
    };
    let (events, mut outgoing) = mpsc::channel(EVENT_QUEUE_CAPACITY);
    let writer = async {
        while let Some(event) = outgoing.recv().await {
            write_event(&mut stdout, &event).await?;
        }
        Ok(())
    };
    tokio::pin!(writer);
    let result = {
        let control = supervise_payload(plan, requests, events, &mut child, &tree);
        tokio::pin!(control);
        tokio::select! {
            biased;
            result = &mut control => result,
            result = &mut writer => result.and(Err(io::Error::other("supervisor event sink closed"))),
        }
    };
    if result.is_err() {
        // The worker can disappear during any event write, not only while
        // reading control EOF. An I/O failure must still terminate the group.
        force_tree(&tree, &mut child).await;
        let _ = child.wait().await;
        cleanup_tree(&tree, &mut child).await;
        return result;
    }
    // The payload has been reaped; do not stay alive waiting for an abandoned sink.
    tokio::time::timeout(CLEANUP_GRACE, writer)
        .await
        .map_err(|_| io::Error::new(io::ErrorKind::TimedOut, "supervisor event sink stalled"))?
}

async fn supervise_payload<R: AsyncBufRead + Unpin>(
    plan: LaunchPlan,
    mut requests: RequestReader<R>,
    events: mpsc::Sender<SupervisorEvent>,
    child: &mut Child,
    tree: &CommandTree,
) -> io::Result<()> {
    let tree_id = child.id();
    let mut payload_stdin = child.stdin.take();
    let payload_stdout = child
        .stdout
        .take()
        .ok_or_else(|| io::Error::other("payload stdout pipe is unavailable"))?;
    let payload_stderr = child
        .stderr
        .take()
        .ok_or_else(|| io::Error::other("payload stderr pipe is unavailable"))?;

    let (stream_tx, mut stream_rx) = mpsc::channel(16);
    let mut stream_closures = StreamClosures::default();
    tokio::spawn(drain_stream(
        payload_stdout,
        OutputStream::Stdout,
        stream_tx.clone(),
    ));
    tokio::spawn(drain_stream(
        payload_stderr,
        OutputStream::Stderr,
        stream_tx,
    ));

    let wall_deadline = tokio::time::Instant::now() + Duration::from_millis(plan.wall_time_ms);
    let initial_stdin = plan
        .initial_stdin
        .as_deref()
        .map(decode_bytes)
        .transpose()?
        .unwrap_or_default();
    let initial_stdin_bytes = initial_stdin.len() as u64;
    let (cancel_initial, cancelled) = tokio::sync::oneshot::channel();
    let mut initial_delivery = tokio::spawn(deliver_stdin(
        payload_stdin.take(),
        initial_stdin,
        !plan.keep_stdin_open,
        Some(cancelled),
    ));
    let mut stop_reason = None;
    let mut forced_cleanup_proven = false;
    let delivered = loop {
        tokio::select! {
            delivered = &mut initial_delivery => break Some(delivered),
            _ = queue_stream_event(&events, &mut stream_rx, &mut stream_closures), if !stream_closures.complete() => {}
            request = requests.next() => {
                match request? {
                    Some(SupervisorRequest::Signal { request_id, signal }) => {
                        let accepted = signal_tree(tree_id, signal, child).await;
                        queue_event(&events, SupervisorEvent::SignalResult { request_id, accepted })?;
                    }
                    Some(SupervisorRequest::Kill { reason }) => {
                        stop_reason = Some(reason);
                        break None;
                    }
                    None => {
                        stop_reason = Some(StopReason::Shutdown);
                        break None;
                    }
                    Some(_) => {
                        stop_reason = Some(StopReason::Shutdown);
                        queue_event(&events, SupervisorEvent::ProtocolError {
                            message: "invalid request during initial stdin delivery".to_owned(),
                        })?;
                        break None;
                    }
                }
            }
            _ = tokio::time::sleep_until(wall_deadline) => {
                stop_reason = Some(StopReason::Timeout);
                break None;
            }
        }
    };
    let delivered = match delivered {
        Some(result) => result,
        None => {
            let _ = cancel_initial.send(());
            forced_cleanup_proven |= force_tree(tree, child).await;
            initial_delivery.await
        }
    };
    let (accepted_stdin_bytes, initial_stdin_complete) = match delivered {
        Ok(result) => {
            payload_stdin = result.stdin;
            (
                Some(result.accepted_bytes),
                stop_reason.is_none()
                    && result.complete
                    && result.accepted_bytes == initial_stdin_bytes,
            )
        }
        Err(_) => (None, false),
    };
    // The executable could already have run even if initial stdin failed.
    queue_event(
        &events,
        SupervisorEvent::Started {
            stdin_open: payload_stdin.is_some(),
            accepted_stdin_bytes,
            initial_stdin_complete,
        },
    )?;

    let timeout = tokio::time::sleep_until(wall_deadline);
    tokio::pin!(timeout);
    let mut stdin_delivery: Option<(u64, tokio::task::JoinHandle<StdinDeliveryResult>)> = None;
    let status = loop {
        tokio::select! {
            biased;
            status = child.wait() => break status?,
            delivered = async {
                (&mut stdin_delivery
                    .as_mut()
                    .expect("stdin delivery branch requires a task").1).await
            }, if stdin_delivery.is_some() => {
                let delivered = delivered.unwrap_or(StdinDeliveryResult {
                    stdin: None,
                    accepted_bytes: 0,
                    complete: false,
                });
                let (request_id, _) = stdin_delivery.take().expect("completed stdin delivery");
                payload_stdin = queue_stdin_write_result(&events, request_id, delivered)?;
            }
            _ = &mut timeout, if stop_reason.is_none() => {
                stop_reason = Some(StopReason::Timeout);
                abort_stdin_delivery(&mut stdin_delivery).await;
                close_payload_stdin(&mut payload_stdin).await;
                forced_cleanup_proven |= force_tree(tree, child).await;
            }
            request = requests.next(), if stop_reason.is_none() => {
                match request? {
                    Some(SupervisorRequest::WriteStdin { request_id, data, close_after_write }) => {
                        if stdin_delivery.is_some() {
                            queue_event(&events, SupervisorEvent::ProtocolError {
                                message: "concurrent stdin delivery is invalid".to_owned(),
                            })?;
                        } else {
                            let bytes = decode_bytes(&data)?;
                            stdin_delivery = Some((request_id, tokio::spawn(deliver_stdin(
                                payload_stdin.take(), bytes, close_after_write, None,
                            ))));
                        }
                    }
                    Some(SupervisorRequest::CloseStdin { request_id }) => {
                        close_payload_stdin(&mut payload_stdin).await;
                        queue_event(&events, SupervisorEvent::StdinResult {
                            request_id, kind: StdinControlKind::Close,
                            accepted_bytes: 0,
                            open: false,
                        })?;
                    }
                    Some(SupervisorRequest::Signal { request_id, signal }) => {
                        let accepted = signal_tree(tree_id, signal, child).await;
                        queue_event(&events, SupervisorEvent::SignalResult { request_id, accepted })?;
                    }
                    Some(SupervisorRequest::Kill { reason }) => {
                        if let Some(status) = child.try_wait()? {
                            break status;
                        }
                        stop_reason = Some(reason);
                        abort_stdin_delivery(&mut stdin_delivery).await;
                        close_payload_stdin(&mut payload_stdin).await;
                        forced_cleanup_proven |= force_tree(tree, child).await;
                    }
                    Some(SupervisorRequest::Prepare { .. } | SupervisorRequest::Start) => {
                        queue_event(&events, SupervisorEvent::ProtocolError {
                            message: "invalid request after payload start".to_owned(),
                        })?;
                    }
                    None => {
                        stop_reason = Some(StopReason::Shutdown);
                        abort_stdin_delivery(&mut stdin_delivery).await;
                        close_payload_stdin(&mut payload_stdin).await;
                        forced_cleanup_proven |= force_tree(tree, child).await;
                    }
                }
            }
            _ = queue_stream_event(&events, &mut stream_rx, &mut stream_closures), if !stream_closures.complete() => {}
        }
    };
    publish_terminal(
        &events,
        &mut stdin_delivery,
        &mut payload_stdin,
        status,
        stop_reason,
    )
    .await?;

    let cleanup_complete = forced_cleanup_proven || cleanup_tree(tree, child).await;
    let drain_deadline = tokio::time::sleep(CLEANUP_GRACE);
    tokio::pin!(drain_deadline);
    while !stream_closures.complete() {
        tokio::select! {
            _ = queue_stream_event(&events, &mut stream_rx, &mut stream_closures) => {}
            _ = &mut drain_deadline => break,
        }
    }
    let cleanup = classify_cleanup(cleanup_complete);
    tokio::time::timeout(
        CLEANUP_GRACE,
        events.send(SupervisorEvent::Cleaned {
            cleanup,
            output_complete: stream_closures.complete(),
        }),
    )
    .await
    .map_err(|_| io::Error::new(io::ErrorKind::TimedOut, "supervisor event sink stalled"))?
    .map_err(io::Error::other)
}

fn classify_cleanup(cleanup_complete: bool) -> SupervisorCleanup {
    if cleanup_complete {
        SupervisorCleanup::Complete
    } else {
        SupervisorCleanup::Failed
    }
}

fn validate_plan(plan: &LaunchPlan) -> io::Result<()> {
    if !plan.executable.is_absolute()
        || !plan.cwd.is_absolute()
        || plan.wall_time_ms == 0
        || plan.arguments.iter().any(|value| value.contains('\0'))
        || plan
            .environment
            .iter()
            .any(|(name, value)| name.contains(['\0', '=']) || value.contains('\0'))
    {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "invalid supervisor launch plan",
        ));
    }
    Ok(())
}

async fn drain_stream<R>(mut reader: R, stream: OutputStream, sender: mpsc::Sender<StreamEvent>)
where
    R: AsyncRead + Unpin,
{
    let mut buffer = vec![0_u8; OUTPUT_CHUNK_BYTES];
    loop {
        match reader.read(&mut buffer).await {
            Ok(0) | Err(_) => break,
            Ok(read) => {
                if sender
                    .send(StreamEvent::Data(stream, buffer[..read].to_vec()))
                    .await
                    .is_err()
                {
                    return;
                }
            }
        }
    }
    let _ = sender.send(StreamEvent::Closed(stream)).await;
}

fn queue_event(events: &mpsc::Sender<SupervisorEvent>, event: SupervisorEvent) -> io::Result<()> {
    events.try_send(event).map_err(io::Error::other)
}

async fn queue_stream_event(
    events: &mpsc::Sender<SupervisorEvent>,
    streams: &mut mpsc::Receiver<StreamEvent>,
    closures: &mut StreamClosures,
) {
    // Output can consume only the stream budget, even when the sink is stalled.
    let Ok(mut slots) = events.reserve_many(RESERVED_CONTROL_EVENTS + 1).await else {
        return;
    };
    let Some(stream) = streams.recv().await else {
        return;
    };
    closures.observe(&stream);
    let event = match stream {
        StreamEvent::Data(stream, data) => SupervisorEvent::Output {
            stream,
            data: base64::engine::general_purpose::STANDARD.encode(data),
        },
        StreamEvent::Closed(stream) => SupervisorEvent::StreamClosed { stream },
    };
    slots.next().expect("reserved event slot").send(event);
}

async fn deliver_stdin(
    mut stdin: Option<ChildStdin>,
    bytes: Vec<u8>,
    close_after_write: bool,
    mut cancelled: Option<tokio::sync::oneshot::Receiver<()>>,
) -> StdinDeliveryResult {
    let mut accepted = 0_usize;
    let mut complete = true;
    while accepted < bytes.len() {
        let Some(open) = stdin.as_mut() else {
            complete = false;
            break;
        };
        let written = tokio::select! {
            biased;
            () = async {
                match &mut cancelled {
                    Some(cancelled) => { let _ = cancelled.await; }
                    None => std::future::pending().await,
                }
            } => {
                // write is cancellation-safe; this count includes only successful writes.
                return StdinDeliveryResult { stdin: None, accepted_bytes: accepted as u64, complete: false };
            }
            written = open.write(&bytes[accepted..]) => written,
        };
        match written {
            Ok(0) | Err(_) => {
                complete = false;
                close_payload_stdin(&mut stdin).await;
                break;
            }
            Ok(written) => accepted = accepted.saturating_add(written),
        }
    }
    if close_after_write {
        close_payload_stdin(&mut stdin).await;
    }
    StdinDeliveryResult {
        stdin,
        accepted_bytes: accepted as u64,
        complete,
    }
}

fn queue_stdin_write_result(
    events: &mpsc::Sender<SupervisorEvent>,
    request_id: u64,
    delivered: StdinDeliveryResult,
) -> io::Result<Option<ChildStdin>> {
    queue_event(
        events,
        SupervisorEvent::StdinResult {
            request_id,
            kind: StdinControlKind::Write,
            accepted_bytes: delivered.accepted_bytes,
            open: delivered.stdin.is_some(),
        },
    )?;
    Ok(delivered.stdin)
}

async fn publish_terminal(
    events: &mpsc::Sender<SupervisorEvent>,
    stdin_delivery: &mut Option<(u64, tokio::task::JoinHandle<StdinDeliveryResult>)>,
    payload_stdin: &mut Option<ChildStdin>,
    status: std::process::ExitStatus,
    stop_reason: Option<StopReason>,
) -> io::Result<()> {
    if stop_reason.is_none() {
        if let Some((request_id, delivered)) = take_stdin_delivery(stdin_delivery).await {
            *payload_stdin = queue_stdin_write_result(events, request_id, delivered)?;
        }
    } else {
        abort_stdin_delivery(stdin_delivery).await;
    }
    close_payload_stdin(payload_stdin).await;

    let (exit_code, signal, native_signaled) = portable_exit_status(status);
    queue_event(
        events,
        SupervisorEvent::Terminal {
            exit_code,
            signal,
            native_signaled,
            stop_reason,
        },
    )
}

async fn take_stdin_delivery(
    delivery: &mut Option<(u64, tokio::task::JoinHandle<StdinDeliveryResult>)>,
) -> Option<(u64, StdinDeliveryResult)> {
    let (request_id, delivery) = delivery.take()?;
    // Joining a completed task still returns its result after abort. A write
    // that is still waiting on the child pipe is cancelled without blocking exit.
    delivery.abort();
    Some((request_id, delivery.await.ok()?))
}

async fn abort_stdin_delivery(
    delivery: &mut Option<(u64, tokio::task::JoinHandle<StdinDeliveryResult>)>,
) {
    let _ = take_stdin_delivery(delivery).await;
}

async fn close_payload_stdin(stdin: &mut Option<ChildStdin>) {
    if let Some(mut open) = stdin.take() {
        let _ = open.shutdown().await;
    }
}

struct RequestReader<R> {
    reader: R,
    // A losing select branch may already have consumed bytes from the reader.
    partial: Vec<u8>,
}

impl<R: AsyncBufRead + Unpin> RequestReader<R> {
    fn new(reader: R) -> Self {
        Self {
            reader,
            partial: Vec::new(),
        }
    }

    async fn required(&mut self) -> io::Result<SupervisorRequest> {
        self.next()
            .await?
            .ok_or_else(|| io::Error::new(io::ErrorKind::UnexpectedEof, "supervisor control EOF"))
    }

    async fn next(&mut self) -> io::Result<Option<SupervisorRequest>> {
        if !read_bounded_line(
            &mut self.reader,
            &mut self.partial,
            MAX_PROTOCOL_LINE_BYTES,
            "supervisor request exceeds its byte limit",
        )
        .await?
        {
            return Ok(None);
        }
        let request = serde_json::from_slice(&self.partial);
        self.partial.clear();
        request
            .map(Some)
            .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid supervisor request"))
    }
}

pub(crate) async fn write_request<W: AsyncWriteExt + Unpin>(
    writer: &mut W,
    request: &SupervisorRequest,
) -> io::Result<()> {
    write_json_line(writer, request).await
}

pub(crate) async fn read_event<R: AsyncBufRead + Unpin>(
    reader: &mut R,
) -> io::Result<Option<SupervisorEvent>> {
    let mut line = Vec::new();
    if !read_bounded_line(
        reader,
        &mut line,
        MAX_PROTOCOL_LINE_BYTES,
        "supervisor event exceeds its byte limit",
    )
    .await?
    {
        return Ok(None);
    }
    serde_json::from_slice(&line)
        .map(Some)
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid supervisor event"))
}

async fn read_bounded_line<R: AsyncBufRead + Unpin>(
    reader: &mut R,
    line: &mut Vec<u8>,
    max_payload_bytes: usize,
    limit_message: &'static str,
) -> io::Result<bool> {
    let max_wire_bytes = max_payload_bytes
        .checked_add(2)
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "invalid line byte limit"))?;
    loop {
        let available = reader.fill_buf().await?;
        if available.is_empty() {
            if line.is_empty() {
                return Ok(false);
            }
            break;
        }
        let newline = available.iter().position(|byte| *byte == b'\n');
        let consumed = newline.map_or(available.len(), |index| index + 1);
        if line.len().saturating_add(consumed) > max_wire_bytes {
            return Err(io::Error::new(io::ErrorKind::InvalidData, limit_message));
        }
        line.extend_from_slice(&available[..consumed]);
        reader.consume(consumed);
        if newline.is_some() {
            break;
        }
        if line.len() > max_payload_bytes
            && !(line.len() == max_payload_bytes + 1 && line.last() == Some(&b'\r'))
        {
            return Err(io::Error::new(io::ErrorKind::InvalidData, limit_message));
        }
    }
    if line.last() == Some(&b'\n') {
        line.pop();
        if line.last() == Some(&b'\r') {
            line.pop();
        }
    }
    if line.len() > max_payload_bytes {
        return Err(io::Error::new(io::ErrorKind::InvalidData, limit_message));
    }
    Ok(true)
}

async fn write_event<W: AsyncWriteExt + Unpin>(
    writer: &mut W,
    event: &SupervisorEvent,
) -> io::Result<()> {
    write_json_line(writer, event).await
}

async fn write_json_line<W, T>(writer: &mut W, value: &T) -> io::Result<()>
where
    W: AsyncWriteExt + Unpin,
    T: Serialize,
{
    let mut encoded = encode_bounded_json(value, MAX_PROTOCOL_LINE_BYTES)?;
    encoded.push(b'\n');
    writer.write_all(&encoded).await?;
    writer.flush().await
}

fn encode_bounded_json<T: Serialize>(value: &T, limit: usize) -> io::Result<Vec<u8>> {
    let mut output = BoundedBuffer {
        bytes: Vec::new(),
        limit,
        exceeded: false,
    };
    let result = serde_json::to_writer(&mut output, value);
    if output.exceeded {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "supervisor message exceeds its byte limit",
        ));
    }
    result.map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "supervisor encoding failed"))?;
    Ok(output.bytes)
}

async fn protocol_failure<W: AsyncWriteExt + Unpin>(
    writer: &mut W,
    message: &str,
) -> io::Result<()> {
    write_event(
        writer,
        &SupervisorEvent::ProtocolError {
            message: message.to_owned(),
        },
    )
    .await
}

fn decode_bytes(value: &str) -> io::Result<Vec<u8>> {
    base64::engine::general_purpose::STANDARD
        .decode(value)
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid supervisor bytes"))
}

fn bounded_message(error: &io::Error) -> String {
    let message = error.to_string();
    message.chars().take(512).collect()
}

struct CommandTree {
    #[cfg(unix)]
    id: Option<u32>,
    #[cfg(windows)]
    job: crate::windows_job::WindowsJob,
}

async fn spawn_command_tree(command: &mut Command) -> io::Result<(Child, CommandTree)> {
    #[cfg(windows)]
    {
        let (child, job) = crate::windows_job::WindowsJob::spawn(command).await?;
        Ok((child, CommandTree { job }))
    }
    #[cfg(not(windows))]
    {
        let child = command.spawn()?;
        let tree = CommandTree {
            #[cfg(unix)]
            id: child.id(),
        };
        Ok((child, tree))
    }
}

#[cfg(unix)]
fn set_hangup(disposition: libc::sighandler_t) -> io::Result<()> {
    let mut action: libc::sigaction = unsafe { std::mem::zeroed() };
    action.sa_sigaction = disposition;
    unsafe { libc::sigemptyset(&mut action.sa_mask) };
    if unsafe { libc::sigaction(libc::SIGHUP, &action, std::ptr::null_mut()) } == 0 {
        Ok(())
    } else {
        Err(io::Error::last_os_error())
    }
}

#[cfg(unix)]
fn configure_command_tree(command: &mut Command) {
    unsafe {
        command.pre_exec(|| {
            // Cleanup-owner signal protection is not payload policy.
            set_hangup(libc::SIG_DFL)?;
            if libc::setpgid(0, 0) == 0 {
                Ok(())
            } else {
                Err(io::Error::last_os_error())
            }
        });
    }
}

#[cfg(not(unix))]
fn configure_command_tree(_command: &mut Command) {}

#[cfg(unix)]
async fn signal_tree(tree_id: Option<u32>, signal: ControlSignal, _child: &mut Child) -> bool {
    let Some(tree_id) = tree_id else {
        return false;
    };
    let native_signal = match signal {
        ControlSignal::Interrupt => libc::SIGINT,
        ControlSignal::Terminate => libc::SIGTERM,
        ControlSignal::Kill => libc::SIGKILL,
    };
    let result = unsafe { libc::kill(-(tree_id as i32), native_signal) };
    result == 0
}

#[cfg(not(unix))]
async fn signal_tree(_tree_id: Option<u32>, _signal: ControlSignal, _child: &mut Child) -> bool {
    false
}

#[cfg(unix)]
async fn force_tree(tree: &CommandTree, child: &mut Child) -> bool {
    if let Some(tree_id) = tree.id {
        unsafe {
            libc::kill(-(tree_id as i32), libc::SIGKILL);
        }
    }
    let _ = child.start_kill();
    false
}

#[cfg(windows)]
async fn force_tree(tree: &CommandTree, child: &mut Child) -> bool {
    let complete = tree.job.terminate_and_wait(CLEANUP_GRACE).await.is_ok();
    let _ = child.start_kill();
    complete
}

#[cfg(not(any(unix, windows)))]
async fn force_tree(_tree: &CommandTree, child: &mut Child) -> bool {
    let _ = child.start_kill();
    false
}

#[cfg(unix)]
async fn cleanup_tree(tree: &CommandTree, child: &mut Child) -> bool {
    let Some(tree_id) = tree.id else {
        return false;
    };
    let group = -(tree_id as i32);
    let present = unsafe { libc::kill(group, 0) } == 0
        || io::Error::last_os_error().raw_os_error() != Some(libc::ESRCH);
    if !present {
        return true;
    }
    unsafe {
        libc::kill(group, libc::SIGKILL);
    }
    let _ = child.start_kill();
    let deadline = tokio::time::Instant::now() + CLEANUP_GRACE;
    loop {
        #[cfg(target_os = "linux")]
        // The initial child has already been awaited. These are now our adopted
        // descendants, not Tokio-owned direct children or sibling commands.
        while unsafe { libc::waitpid(group, std::ptr::null_mut(), libc::WNOHANG) } > 0 {}
        let result = unsafe { libc::kill(group, 0) };
        if result != 0 && io::Error::last_os_error().raw_os_error() == Some(libc::ESRCH) {
            return true;
        }
        if tokio::time::Instant::now() >= deadline {
            return false;
        }
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
}

#[cfg(windows)]
async fn cleanup_tree(tree: &CommandTree, child: &mut Child) -> bool {
    // Root exit is not tree completion: detached descendants still belong to
    // the Job even after the requested executable is terminal.
    force_tree(tree, child).await
}

#[cfg(not(any(unix, windows)))]
async fn cleanup_tree(tree: &CommandTree, child: &mut Child) -> bool {
    force_tree(tree, child).await
}

#[cfg(unix)]
fn portable_exit_status(
    status: std::process::ExitStatus,
) -> (Option<i32>, Option<ControlSignal>, bool) {
    use std::os::unix::process::ExitStatusExt;
    let native_signal = status.signal();
    let signal = match native_signal {
        Some(libc::SIGINT) => Some(ControlSignal::Interrupt),
        Some(libc::SIGTERM) => Some(ControlSignal::Terminate),
        Some(libc::SIGKILL) => Some(ControlSignal::Kill),
        _ => None,
    };
    (status.code(), signal, native_signal.is_some())
}

#[cfg(not(unix))]
fn portable_exit_status(
    status: std::process::ExitStatus,
) -> (Option<i32>, Option<ControlSignal>, bool) {
    (status.code(), None, false)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn bounded_line_rejects_a_silent_overlong_peer() {
        let (mut writer, reader) = tokio::io::duplex(32);
        writer
            .write_all(b"012345678")
            .await
            .expect("writes overlong line without closing the peer");
        let mut reader = BufReader::new(reader);

        let error = tokio::time::timeout(
            Duration::from_millis(100),
            read_bounded_line(&mut reader, &mut Vec::new(), 8, "line too long"),
        )
        .await
        .expect("line limit is enforced without waiting for EOF")
        .expect_err("overlong line is rejected");
        assert_eq!(error.kind(), io::ErrorKind::InvalidData);
        assert_eq!(error.to_string(), "line too long");
    }

    #[tokio::test]
    async fn stdout_event_does_not_discard_partial_control_frame() {
        let (mut control, reader) = tokio::io::duplex(64);
        let mut requests = RequestReader::new(BufReader::new(reader));
        let (streams, mut stream_rx) = mpsc::channel(1);
        let (events, mut event_rx) = mpsc::channel(EVENT_QUEUE_CAPACITY);
        let mut closures = StreamClosures::default();
        control
            .write_all(br#"{"type":"kill","reason":"#)
            .await
            .unwrap();
        streams
            .send(StreamEvent::Data(OutputStream::Stdout, b"hello".to_vec()))
            .await
            .unwrap();
        tokio::select! {
            biased;
            _ = requests.next() => panic!("incomplete frame must be pending"),
            () = queue_stream_event(&events, &mut stream_rx, &mut closures) => {}
        }
        assert!(matches!(
            event_rx.recv().await,
            Some(SupervisorEvent::Output { .. })
        ));
        control.write_all(b"\"kill\"}\n").await.unwrap();
        assert!(matches!(
            requests.next().await.unwrap(),
            Some(SupervisorRequest::Kill {
                reason: StopReason::Kill
            })
        ));
    }

    #[tokio::test]
    async fn stalled_output_leaves_room_for_both_control_acks_and_exit() {
        let (events, mut sink) = mpsc::channel(EVENT_QUEUE_CAPACITY);
        let (streams, mut incoming) = mpsc::channel(EVENT_QUEUE_CAPACITY);
        let mut closures = StreamClosures::default();
        queue_event(
            &events,
            SupervisorEvent::Started {
                stdin_open: true,
                accepted_stdin_bytes: Some(0),
                initial_stdin_complete: true,
            },
        )
        .unwrap();
        for _ in 0..EVENT_QUEUE_CAPACITY {
            streams
                .try_send(StreamEvent::Data(OutputStream::Stdout, vec![b'x']))
                .unwrap();
        }
        let mut queued_output = 0;
        while tokio::time::timeout(
            Duration::ZERO,
            queue_stream_event(&events, &mut incoming, &mut closures),
        )
        .await
        .is_ok()
        {
            queued_output += 1;
        }
        assert!(queued_output > 0);
        for event in [
            SupervisorEvent::SignalResult {
                request_id: 1,
                accepted: true,
            },
            SupervisorEvent::StdinResult {
                request_id: 2,
                kind: StdinControlKind::Close,
                accepted_bytes: 0,
                open: false,
            },
            SupervisorEvent::Terminal {
                exit_code: Some(0),
                signal: None,
                native_signaled: false,
                stop_reason: None,
            },
            SupervisorEvent::Cleaned {
                cleanup: SupervisorCleanup::Complete,
                output_complete: false,
            },
        ] {
            queue_event(&events, event).unwrap();
        }
        assert!(matches!(
            sink.recv().await,
            Some(SupervisorEvent::Started { .. })
        ));
        for _ in 0..queued_output {
            assert!(matches!(
                sink.recv().await,
                Some(SupervisorEvent::Output { .. })
            ));
        }
        assert!(matches!(
            sink.recv().await,
            Some(SupervisorEvent::SignalResult {
                request_id: 1,
                accepted: true
            })
        ));
        assert!(matches!(
            sink.recv().await,
            Some(SupervisorEvent::StdinResult { open: false, .. })
        ));
        assert!(matches!(
            sink.recv().await,
            Some(SupervisorEvent::Terminal {
                stop_reason: None,
                ..
            })
        ));
        assert!(matches!(
            sink.recv().await,
            Some(SupervisorEvent::Cleaned { .. })
        ));
    }

    #[cfg(any(unix, windows))]
    #[tokio::test]
    async fn natural_exit_publishes_completed_stdin_before_terminal() {
        #[cfg(unix)]
        let (shell, args) = ("/bin/sh", ["-c", "IFS= read -r line"]);
        #[cfg(windows)]
        let (shell, args) = ("cmd.exe", ["/c", "set /p line="]);
        let mut child = tokio::process::Command::new(shell)
            .args(args)
            .stdin(std::process::Stdio::piped())
            .kill_on_drop(true)
            .spawn()
            .unwrap();
        let data = b"input\n".to_vec();
        let size = data.len() as u64;
        let writing = tokio::spawn(deliver_stdin(child.stdin.take(), data, true, None));
        let status = tokio::time::timeout(Duration::from_secs(5), child.wait())
            .await
            .unwrap()
            .unwrap();
        // Hold the join result unread until it and child.wait() are both ready.
        tokio::time::timeout(Duration::from_secs(5), async {
            while !writing.is_finished() {
                tokio::task::yield_now().await;
            }
        })
        .await
        .unwrap();
        let (events, mut queued) = mpsc::channel(4);
        publish_terminal(&events, &mut Some((17, writing)), &mut None, status, None)
            .await
            .unwrap();
        assert!(
            matches!(queued.try_recv(), Ok(SupervisorEvent::StdinResult {
            request_id:17, accepted_bytes, ..
        }) if accepted_bytes == size)
        );
        assert!(matches!(
            queued.try_recv(),
            Ok(SupervisorEvent::Terminal {
                stop_reason: None,
                ..
            })
        ));
    }

    #[cfg(unix)]
    fn shell_plan(script: &str, wall_time_ms: u64) -> LaunchPlan {
        LaunchPlan {
            drop_supervisor_capabilities: false,
            executable: "/bin/sh".into(),
            arguments: vec!["-c".into(), script.into()],
            cwd: std::env::current_dir().unwrap(),
            environment: BTreeMap::new(),
            initial_stdin: None,
            keep_stdin_open: false,
            wall_time_ms,
        }
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn wall_deadline_reaps_payload_even_when_event_sink_is_stalled() {
        let (_control, reader) = tokio::io::duplex(64);
        let (writer, _stalled) = tokio::io::duplex(1);
        let plan = shell_plan("while :; do printf '%01024d' 0; done", 50);
        let result = tokio::time::timeout(
            Duration::from_secs(7),
            run_payload(plan, RequestReader::new(BufReader::new(reader)), writer),
        )
        .await
        .expect("stalled writer cannot prevent payload cleanup");
        assert_eq!(result.unwrap_err().kind(), io::ErrorKind::TimedOut);
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn kill_is_processed_after_both_output_streams_close() {
        let (mut control, reader) = tokio::io::duplex(256);
        let (writer, sink) = tokio::io::duplex(4096);
        let mut sink = BufReader::new(sink);
        tokio::time::timeout(Duration::from_secs(4), async {
            let running = tokio::spawn(run_payload(
                shell_plan("exec 1>&- 2>&-; exec /bin/sleep 30", 30_000),
                RequestReader::new(BufReader::new(reader)),
                writer,
            ));
            let mut closed = Vec::new();
            while closed.len() < 2 {
                if let SupervisorEvent::StreamClosed { stream } =
                    read_event(&mut sink).await.unwrap().unwrap()
                {
                    closed.push(stream);
                }
            }
            assert_ne!(closed[0], closed[1]);
            write_request(
                &mut control,
                &SupervisorRequest::Kill {
                    reason: StopReason::Kill,
                },
            )
            .await
            .unwrap();
            assert!(matches!(
                read_event(&mut sink).await.unwrap(),
                Some(SupervisorEvent::Terminal {
                    stop_reason: Some(StopReason::Kill),
                    ..
                })
            ));
            assert!(matches!(
                read_event(&mut sink).await.unwrap(),
                Some(SupervisorEvent::Cleaned {
                    output_complete: true,
                    ..
                })
            ));
            running.await.unwrap().unwrap();
        })
        .await
        .expect("closed pipe branches cannot starve kill");
    }

    #[test]
    fn cleanup_requires_proven_native_group_exit() {
        assert_eq!(classify_cleanup(true), SupervisorCleanup::Complete);
        assert_eq!(classify_cleanup(false), SupervisorCleanup::Failed);
    }

    #[test]
    fn bounded_json_encoding_rejects_before_growing_past_its_limit() {
        let error = encode_bounded_json(&"oversized", 4).expect_err("encoding exceeds limit");
        assert_eq!(error.kind(), io::ErrorKind::InvalidData);
        assert_eq!(
            error.to_string(),
            "supervisor message exceeds its byte limit"
        );
    }
}
