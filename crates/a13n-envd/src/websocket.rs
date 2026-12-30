use std::{
    collections::VecDeque,
    future::pending,
    io::{self, BufReader, Write},
    sync::Arc,
    time::{Duration, Instant},
};

use futures_util::{Sink, SinkExt, StreamExt, future::BoxFuture, stream::SplitSink};
use tokio::{
    net::TcpStream,
    sync::{mpsc, watch},
    task::JoinSet,
    time::{MissedTickBehavior, timeout},
};
use tokio_tungstenite::{
    Connector, MaybeTlsStream, WebSocketStream, connect_async_tls_with_config,
    tungstenite::{
        Error as WebSocketError, Message,
        client::IntoClientRequest,
        http::{HeaderValue, StatusCode, header},
        protocol::{WebSocketConfig, frame::coding::CloseCode},
    },
};

use crate::{
    config::{Config, ReverseWebSocketConfig},
    daemon::{Carrier, Daemon, ResponseHandoff},
    data_dispatch::DataDispatcher,
    eip::{DataFrame, DataFrameKind, decode_data_frame, encode_data_frame},
    transfer::reset_status,
};

const EIP_SUBPROTOCOL: &str = "eip.v1";
const MAX_CREDENTIAL_BYTES: usize = 8 * 1024;
const CONNECT_TIMEOUT: Duration = Duration::from_secs(10);
pub(crate) const PING_INTERVAL: Duration = Duration::from_secs(20);
pub(crate) const PONG_TIMEOUT: Duration = Duration::from_secs(60);
const WRITE_TIMEOUT: Duration = Duration::from_secs(10);
// A prior Host carrier can survive until its next Ping and full Pong deadline.
const COLLISION_WINDOW: Duration = PING_INTERVAL
    .saturating_add(PONG_TIMEOUT)
    .saturating_add(WRITE_TIMEOUT);
const RECONNECT_BASE: Duration = Duration::from_millis(250);
const RECONNECT_CAP: Duration = Duration::from_secs(30);
const STABILITY_INTERVAL: Duration = Duration::from_secs(60);
const SESSION_DRAIN_TIMEOUT: Duration = Duration::from_secs(1);
const MAX_CONTROL_BURST: usize = 8;
// A successful socket flush is not peer consumption. Fence each 64 KiB data batch
// with Ping/Pong across a bounded queue-delay window so bulk bytes cannot bury
// liveness or control frames in TCP and proxy buffers.
const DATA_BATCH_BYTES: usize = 64 * 1024;
const INITIAL_DATA_WINDOW_BATCHES: usize = 2;
const MAX_DATA_WINDOW_BATCHES: usize = 16;
const EXPAND_QUEUE_DELAY: Duration = Duration::from_millis(20);
const SHRINK_QUEUE_DELAY: Duration = Duration::from_millis(35);
const MIN_RTT_WINDOW: Duration = Duration::from_secs(10);

type Socket = WebSocketStream<MaybeTlsStream<TcpStream>>;

struct ControlResponse {
    payload: Vec<u8>,
    handoff: Option<ResponseHandoff>,
}

enum Outbound {
    Control(ControlResponse),
    Data(DataFrame),
    Ping(Vec<u8>),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Sent {
    Control,
    Data(usize),
    Ping,
}

type SocketSink<S> = SplitSink<WebSocketStream<S>, Message>;
type WriteCompletion<S> = (SocketSink<S>, Result<Sent, ConnectionFailure>);

/// One application send owner. The future survives every read/timer/dispatch turn;
/// split releases its socket lock on Pending, allowing the physical reader to run.
struct ConnectionWriter<S> {
    sink: Option<SocketSink<S>>,
    sending: Option<BoxFuture<'static, WriteCompletion<S>>>,
    stop: watch::Sender<bool>,
    max_response_bytes: usize,
    max_data_bytes: usize,
}

impl<S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send + 'static> ConnectionWriter<S> {
    fn new(sink: SocketSink<S>, max_response_bytes: usize, max_data_bytes: usize) -> Self {
        let (stop, _) = watch::channel(false);
        Self {
            sink: Some(sink),
            sending: None,
            stop,
            max_response_bytes,
            max_data_bytes,
        }
    }

    fn idle(&self) -> bool {
        self.sending.is_none()
    }

    fn start(&mut self, message: Outbound) {
        let mut sink = self.sink.take().expect("one pending application write");
        let mut stop = self.stop.subscribe();
        let (max_response_bytes, max_data_bytes) = (self.max_response_bytes, self.max_data_bytes);
        self.sending = Some(Box::pin(async move {
            let result = match message {
                Outbound::Control(response) => send_control(
                    &mut sink,
                    response.payload,
                    response.handoff,
                    max_response_bytes,
                    &mut stop,
                )
                .await
                .map(|()| Sent::Control),
                Outbound::Data(frame) => {
                    let bytes = crate::eip::EIP_DATA_FRAME_HEADER_BYTES
                        + frame.session_id.len()
                        + frame.handle.len()
                        + frame.payload.len();
                    send_data(&mut sink, frame, max_data_bytes, &mut stop)
                        .await
                        .map(|()| Sent::Data(bytes))
                }
                Outbound::Ping(nonce) => send_message(
                    &mut sink,
                    Message::Ping(nonce.into()),
                    &mut stop,
                    WRITE_TIMEOUT,
                )
                .await
                .map(|()| Sent::Ping),
            };
            (sink, result)
        }));
    }

    async fn finish(&mut self) -> Result<Sent, ConnectionFailure> {
        let (sink, result) = match &mut self.sending {
            Some(sending) => sending.await,
            None => pending().await,
        };
        self.sending = None;
        self.sink = Some(sink);
        result
    }
}

enum PingState {
    Queued,
    Flushing {
        dispatched_at: tokio::time::Instant,
        pong_at: Option<(tokio::time::Instant, bool)>,
    },
    InFlight {
        dispatched_at: tokio::time::Instant,
        deadline: tokio::time::Instant,
    },
}

struct InFlightPing {
    nonce: [u8; 8],
    data_bytes: usize,
    solo: bool,
    state: PingState,
}

struct MinRtt {
    current: Duration,
    solo_window_started: tokio::time::Instant,
    solo_window_min: Option<Duration>,
}

impl MinRtt {
    fn observe(&mut self, now: tokio::time::Instant, sample: Duration, solo: bool) -> Duration {
        if sample <= self.current {
            self.current = sample;
            self.solo_window_started = now;
            self.solo_window_min = None;
            return self.current;
        }
        if solo {
            let window_min = self
                .solo_window_min
                .map_or(sample, |existing| existing.min(sample));
            self.solo_window_min = Some(window_min);
            if now.saturating_duration_since(self.solo_window_started) >= MIN_RTT_WINDOW {
                self.current = window_min;
                self.solo_window_started = now;
                self.solo_window_min = None;
            }
        }
        self.current
    }
}

/// Bounded FIFO of Ping/Pong fences. A Pong may be read before its send reports flush complete.
struct Heartbeat {
    inflight: VecDeque<InFlightPing>,
    window_batches: usize,
    min_rtt: Option<MinRtt>,
}

impl Default for Heartbeat {
    fn default() -> Self {
        Self {
            inflight: VecDeque::with_capacity(MAX_DATA_WINDOW_BATCHES),
            window_batches: INITIAL_DATA_WINDOW_BATCHES,
            min_rtt: None,
        }
    }
}

impl Heartbeat {
    fn idle(&self) -> bool {
        self.inflight.is_empty()
    }

    fn has_unsent_ping(&self) -> bool {
        self.inflight
            .iter()
            .any(|entry| matches!(entry.state, PingState::Queued | PingState::Flushing { .. }))
    }

    fn can_queue_data_ping(&self) -> bool {
        !self.has_unsent_ping() && self.inflight.len() < MAX_DATA_WINDOW_BATCHES
    }

    fn inflight_data_bytes(&self) -> usize {
        self.inflight.iter().fold(0_usize, |total, entry| {
            total.saturating_add(entry.data_bytes)
        })
    }

    fn window_budget_bytes(&self) -> usize {
        self.window_batches.saturating_mul(DATA_BATCH_BYTES)
    }

    fn window_utilized(&self) -> bool {
        self.inflight.len() >= self.window_batches
            || self.inflight_data_bytes() >= self.window_budget_bytes()
    }

    fn should_queue_data_ping(&self, unpinged_data_bytes: usize) -> bool {
        unpinged_data_bytes > 0
            && self.can_queue_data_ping()
            && (unpinged_data_bytes >= DATA_BATCH_BYTES
                || self
                    .inflight_data_bytes()
                    .saturating_add(unpinged_data_bytes)
                    >= self.window_budget_bytes())
    }

    fn can_send_data(&self, unpinged_data_bytes: usize) -> bool {
        unpinged_data_bytes < DATA_BATCH_BYTES
            && !self.has_unsent_ping()
            && self.inflight.len() < self.window_batches
            && self
                .inflight_data_bytes()
                .saturating_add(unpinged_data_bytes)
                < self.window_budget_bytes()
    }

    fn queue_ping(&mut self, data_bytes: usize) {
        debug_assert!(!self.has_unsent_ping());
        let mut nonce = random_bytes();
        while self.inflight.iter().any(|entry| entry.nonce == nonce) {
            nonce = random_bytes();
        }
        let solo = self.inflight.is_empty();
        self.inflight.push_back(InFlightPing {
            nonce,
            data_bytes,
            solo,
            state: PingState::Queued,
        });
    }

    fn start(&mut self) {
        self.queue_ping(0);
    }

    fn queue_data_ping(&mut self, data_bytes: usize) {
        debug_assert!(data_bytes > 0);
        self.queue_ping(data_bytes);
    }

    fn take_ping(&mut self) -> Option<Vec<u8>> {
        let now = tokio::time::Instant::now();
        let entry = self
            .inflight
            .iter_mut()
            .find(|entry| matches!(entry.state, PingState::Queued))?;
        entry.state = PingState::Flushing {
            dispatched_at: now,
            pong_at: None,
        };
        Some(entry.nonce.to_vec())
    }

    fn sent(&mut self) {
        let now = tokio::time::Instant::now();
        let Some(index) = self
            .inflight
            .iter()
            .position(|entry| matches!(entry.state, PingState::Flushing { .. }))
        else {
            return;
        };
        match self.inflight[index].state {
            PingState::Flushing {
                dispatched_at,
                pong_at: Some((received_at, window_full)),
            } => {
                let entry = self.inflight.remove(index).expect("indexed flushing ping");
                let sample = received_at.saturating_duration_since(dispatched_at);
                self.record_rtt(
                    received_at,
                    sample,
                    entry.solo,
                    entry.data_bytes > 0,
                    window_full,
                );
            }
            PingState::Flushing {
                dispatched_at,
                pong_at: None,
            } => {
                self.inflight[index].state = PingState::InFlight {
                    dispatched_at,
                    deadline: now + PONG_TIMEOUT,
                };
            }
            PingState::Queued | PingState::InFlight { .. } => {}
        }
    }

    fn receive(&mut self, payload: &[u8]) -> bool {
        let now = tokio::time::Instant::now();
        let Some(index) = self.inflight.iter().position(|entry| {
            !matches!(entry.state, PingState::Queued) && entry.nonce.as_slice() == payload
        }) else {
            return false;
        };
        let window_full = self.inflight[index].data_bytes > 0 && self.window_utilized();
        match &mut self.inflight[index].state {
            PingState::Queued => false,
            PingState::Flushing { pong_at, .. } => {
                if pong_at.is_none() {
                    *pong_at = Some((now, window_full));
                }
                // RFC 6455 §5.5.3 allows a single Pong for the latest processed Ping;
                // older in-flight Pings on the same ordered stream are implicitly acked.
                self.inflight.drain(..index);
                false
            }
            PingState::InFlight { dispatched_at, .. } => {
                let dispatched_at = *dispatched_at;
                let solo = self.inflight[index].solo;
                let is_data_batch = self.inflight[index].data_bytes > 0;
                self.inflight.drain(..=index);
                let sample = now.saturating_duration_since(dispatched_at);
                self.record_rtt(now, sample, solo, is_data_batch, window_full);
                true
            }
        }
    }

    fn record_rtt(
        &mut self,
        now: tokio::time::Instant,
        sample: Duration,
        solo: bool,
        is_data_batch: bool,
        window_full: bool,
    ) {
        let min_rtt = match &mut self.min_rtt {
            Some(tracker) => tracker.observe(now, sample, solo),
            None => {
                self.min_rtt = Some(MinRtt {
                    current: sample,
                    solo_window_started: now,
                    solo_window_min: None,
                });
                sample
            }
        };
        if !is_data_batch {
            return;
        }
        let queue_delay = sample.saturating_sub(min_rtt);
        if queue_delay > SHRINK_QUEUE_DELAY {
            self.window_batches = self.window_batches.saturating_sub(1).max(1);
        } else if window_full && queue_delay <= EXPAND_QUEUE_DELAY {
            self.window_batches = (self.window_batches + 1).min(MAX_DATA_WINDOW_BATCHES);
        }
    }

    fn deadline(&self) -> Option<tokio::time::Instant> {
        self.inflight.iter().find_map(|entry| match entry.state {
            PingState::InFlight { deadline, .. } => Some(deadline),
            PingState::Queued | PingState::Flushing { .. } => None,
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ConnectionFailure {
    Transient,
    WriteTimeout,
    WriteSocket(&'static str),
    Collision,
    Fatal(&'static str),
}

pub(crate) async fn serve(
    daemon: Arc<Daemon>,
    config: &Config,
    websocket: &ReverseWebSocketConfig,
) -> io::Result<()> {
    let connector = build_tls_connector(websocket)?;
    let (shutdown_sender, shutdown) = watch::channel(false);
    let supervised = config.supervised;
    let shutdown_deadline = Arc::new(std::sync::OnceLock::new());
    let signal_deadline = shutdown_deadline.clone();
    let signal_daemon = daemon.clone();
    let signal_task = tokio::spawn(async move {
        let _ = crate::shutdown::wait(supervised).await;
        let _ = signal_deadline.set(tokio::time::Instant::now() + SESSION_DRAIN_TIMEOUT);
        signal_daemon.stop_admission();
        shutdown_sender.send_replace(true);
    });

    let maintenance_daemon = Arc::clone(&daemon);
    let maintenance_task = tokio::spawn(async move {
        let mut interval = tokio::time::interval(Duration::from_millis(100));
        interval.set_missed_tick_behavior(MissedTickBehavior::Skip);
        loop {
            interval.tick().await;
            maintenance_daemon.maintenance().await;
        }
    });

    let mut backoff = RECONNECT_BASE;
    let mut collision_since = None;
    let result = loop {
        if *shutdown.borrow() {
            break Ok(());
        }
        let credential = match read_credential(&websocket.credential_file).await {
            Ok(credential) => credential,
            Err(error) => break Err(error),
        };
        crate::connect::launcher::emit("connecting", serde_json::json!({}));
        let connected = connect(
            websocket,
            &credential,
            connector.clone(),
            config,
            shutdown.clone(),
        )
        .await;
        let browser_target = if config.browser.mode != crate::eip::BrowserPolicy::Off
            && matches!(connected, Ok(Some(_)))
        {
            Some(
                crate::browser::Target::new(websocket, connector.clone(), &credential).map_err(
                    |()| {
                        io::Error::new(io::ErrorKind::InvalidInput, "invalid attachment credential")
                    },
                )?,
            )
        } else {
            None
        };
        drop(credential);

        let mut collision = false;
        match connected {
            Ok(None) => break Ok(()),
            Ok(Some(socket)) => {
                let started = Instant::now();
                match serve_connection(
                    socket,
                    Arc::clone(&daemon),
                    config,
                    shutdown.clone(),
                    browser_target,
                )
                .await
                {
                    Err(ConnectionFailure::Collision) => collision = true,
                    Ok(())
                    | Err(
                        ConnectionFailure::Transient
                        | ConnectionFailure::WriteTimeout
                        | ConnectionFailure::WriteSocket(_),
                    ) => {
                        if started.elapsed() >= STABILITY_INTERVAL {
                            backoff = RECONNECT_BASE;
                        }
                    }
                    Err(ConnectionFailure::Fatal(class)) => {
                        break Err(io::Error::new(io::ErrorKind::InvalidData, class));
                    }
                }
            }
            Err(
                ConnectionFailure::Transient
                | ConnectionFailure::Collision
                | ConnectionFailure::WriteTimeout
                | ConnectionFailure::WriteSocket(_),
            ) => {}
            Err(ConnectionFailure::Fatal(class)) => {
                break Err(io::Error::new(io::ErrorKind::InvalidData, class));
            }
        }

        crate::connect::launcher::emit("reconnecting", serde_json::json!({}));
        let delay = reconnect_delay(
            &mut backoff,
            &mut collision_since,
            collision,
            Instant::now(),
        );
        let mut reconnect_shutdown = shutdown.clone();
        tokio::select! {
            _ = tokio::time::sleep(delay) => {}
            changed = reconnect_shutdown.changed() => {
                if changed.is_err() || *reconnect_shutdown.borrow() {
                    break Ok(());
                }
            }
        }
    };

    if result.is_err() {
        // A fatal reconnect (including 401/403) revokes retention before Session drain.
        daemon.revoke_browser();
    }
    signal_task.abort();
    let _ = signal_task.await;
    maintenance_task.abort();
    let _ = maintenance_task.await;
    let deadline = shutdown_deadline
        .get()
        .copied()
        .unwrap_or_else(|| tokio::time::Instant::now() + SESSION_DRAIN_TIMEOUT);
    if !daemon.drain_until(deadline).await {
        return Err(io::Error::new(
            io::ErrorKind::TimedOut,
            "reverse WebSocket generation drain exceeded its deadline",
        ));
    }
    result
}

async fn connect(
    websocket: &ReverseWebSocketConfig,
    credential: &str,
    connector: Connector,
    config: &Config,
    mut shutdown: watch::Receiver<bool>,
) -> Result<Option<Socket>, ConnectionFailure> {
    let mut authorization = HeaderValue::from_str(&format!("Bearer {credential}"))
        .map_err(|_| ConnectionFailure::Fatal("invalid attachment credential"))?;
    authorization.set_sensitive(true);
    let request = outbound_request(&websocket.endpoint, authorization, EIP_SUBPROTOCOL)
        .map_err(|()| ConnectionFailure::Fatal("invalid reverse WebSocket endpoint"))?;

    let max_message_bytes = usize::try_from(
        config
            .limits
            .max_request_bytes
            .max(config.limits.max_response_bytes)
            .max(config.limits.max_transfer_frame_bytes),
    )
    .map_err(|_| ConnectionFailure::Fatal("WebSocket message limit does not fit this platform"))?;
    let socket_config = WebSocketConfig::default()
        .max_message_size(Some(max_message_bytes))
        .max_frame_size(Some(max_message_bytes))
        .max_write_buffer_size(
            max_message_bytes
                .saturating_mul(2)
                .max(max_message_bytes + 1),
        );
    let connecting = timeout(
        CONNECT_TIMEOUT,
        connect_async_tls_with_config(request, Some(socket_config), false, Some(connector)),
    );
    let connected = tokio::select! {
        result = connecting => result,
        changed = shutdown.changed() => {
            if changed.is_err() || *shutdown.borrow() {
                return Ok(None);
            }
            return Err(ConnectionFailure::Transient);
        }
    };
    let (socket, response) = match connected {
        Ok(Ok(connected)) => connected,
        Ok(Err(error)) => return Err(classify_connect_error(&error)),
        Err(_) => return Err(ConnectionFailure::Transient),
    };
    let selected = response
        .headers()
        .get(header::SEC_WEBSOCKET_PROTOCOL)
        .and_then(|value| value.to_str().ok());
    if selected != Some(EIP_SUBPROTOCOL) {
        return Err(ConnectionFailure::Fatal(
            "reverse WebSocket peer did not select eip.v1",
        ));
    }
    if response
        .headers()
        .contains_key(header::SEC_WEBSOCKET_EXTENSIONS)
    {
        return Err(ConnectionFailure::Fatal(
            "reverse WebSocket peer selected an unsupported extension",
        ));
    }
    Ok(Some(socket))
}

pub(crate) fn outbound_request(
    endpoint: &str,
    authorization: HeaderValue,
    protocol: &'static str,
) -> Result<tokio_tungstenite::tungstenite::handshake::client::Request, ()> {
    let mut request = endpoint.into_client_request().map_err(|_| ())?;
    request
        .headers_mut()
        .insert(header::AUTHORIZATION, authorization);
    request.headers_mut().insert(
        header::SEC_WEBSOCKET_PROTOCOL,
        HeaderValue::from_static(protocol),
    );
    Ok(request)
}

async fn receive_initialize_message<S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin>(
    socket: &mut WebSocketStream<S>,
    max_request_bytes: usize,
) -> Result<String, ConnectionFailure> {
    loop {
        match socket.next().await {
            Some(Ok(Message::Text(payload))) if payload.len() <= max_request_bytes => {
                return Ok(payload.to_string());
            }
            Some(Ok(Message::Ping(payload))) => socket
                .send(Message::Pong(payload))
                .await
                .map_err(|_| ConnectionFailure::Transient)?,
            Some(Ok(Message::Pong(_))) => {}
            Some(Ok(Message::Close(Some(frame)))) if frame.code == CloseCode::Again => {
                return Err(ConnectionFailure::Collision);
            }
            Some(Ok(Message::Close(_))) | None => return Err(ConnectionFailure::Transient),
            Some(Ok(Message::Frame(_))) => {
                return Err(ConnectionFailure::Fatal("unexpected raw WebSocket frame"));
            }
            Some(Ok(_)) => {
                return Err(ConnectionFailure::Fatal(
                    "initialize must be the first EIP WebSocket message",
                ));
            }
            Some(Err(error)) => return Err(classify_session_error(&error)),
        }
    }
}

async fn serve_connection<
    S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send + 'static,
>(
    mut socket: WebSocketStream<S>,
    daemon: Arc<Daemon>,
    config: &Config,
    mut shutdown: watch::Receiver<bool>,
    browser_target: Option<Arc<crate::browser::Target>>,
) -> Result<(), ConnectionFailure> {
    let max_request_bytes = usize::try_from(config.limits.max_request_bytes)
        .map_err(|_| ConnectionFailure::Fatal("request limit does not fit this platform"))?;
    let max_response_bytes = usize::try_from(config.limits.max_response_bytes)
        .map_err(|_| ConnectionFailure::Fatal("response limit does not fit this platform"))?;
    let max_data_bytes = usize::try_from(config.limits.max_transfer_frame_bytes)
        .map_err(|_| ConnectionFailure::Fatal("data limit does not fit this platform"))?;
    let max_concurrency = usize::try_from(config.limits.max_concurrent_operations)
        .map_err(|_| ConnectionFailure::Fatal("operation limit does not fit this platform"))?;
    let max_transfers = usize::try_from(config.limits.max_device_file_transfers)
        .map_err(|_| ConnectionFailure::Fatal("transfer limit does not fit this platform"))?;

    let (control_tx, mut control_rx) = mpsc::channel::<ControlResponse>(max_concurrency);
    let data_capacity = max_transfers.saturating_mul(crate::eip::EIP_TRANSFER_WINDOW_CHUNKS + 2);

    let (data_tx, mut data_rx) = mpsc::channel::<DataFrame>(data_capacity);
    let (inbound_data_tx, mut inbound_data_rx) = mpsc::channel::<DataFrame>(data_capacity);
    let _connection = daemon.connection_guard();
    let carrier = daemon.reverse_carrier(data_tx.clone(), browser_target);

    let mut inbound_dispatch =
        DataDispatcher::new(daemon.clone(), carrier.clone(), data_tx.clone(), config);
    let inbound_responses = data_tx.clone();
    let mut inbound_data_task = tokio::spawn(async move {
        while let Some(frame) = inbound_data_rx.recv().await {
            match inbound_dispatch.enqueue(frame.clone()) {
                Ok(()) => {}
                Err(error) => {
                    let reset = DataFrame {
                        session_id: frame.session_id,
                        kind: DataFrameKind::Reset,
                        handle: frame.handle,
                        offset: frame.offset,
                        payload: Vec::new(),
                        reset_status: Some(reset_status(error)),
                    };
                    if !matches!(
                        timeout(SESSION_DRAIN_TIMEOUT, inbound_responses.send(reset)).await,
                        Ok(Ok(()))
                    ) {
                        break;
                    }
                }
            }
        }
    });

    let (device_id, generation) = daemon.transport_identity();
    let diagnostic = TransportDiagnostic::new(device_id, generation, EIP_SUBPROTOCOL);
    let first = tokio::select! {
        message = timeout(
            config.initialization_timeout,
            receive_initialize_message(&mut socket, max_request_bytes),
        ) => message.map_err(|_| ConnectionFailure::Transient).and_then(|message| message),
        changed = shutdown.changed() => {
            if changed.is_err() || *shutdown.borrow() {
                cleanup_connection(
                    &mut socket,
                    &daemon,
                    inbound_data_tx,
                    &mut inbound_data_task,
                    &carrier,
                    JoinSet::new(),
                    shutdown.clone(),
                )
                .await;
                return Ok(());
            }
            return Err(ConnectionFailure::Transient);
        }
    };
    let first = match first {
        Ok(payload) => payload,
        Err(failure) => {
            diagnostic.record(
                "reverse_websocket_initialize_ended",
                serde_json::json!({
                    "outcome": format!("{failure:?}"),
                    "close_code": (failure == ConnectionFailure::Collision).then_some(1013),
                }),
            );
            cleanup_connection(
                &mut socket,
                &daemon,
                inbound_data_tx,
                &mut inbound_data_task,
                &carrier,
                JoinSet::new(),
                shutdown.clone(),
            )
            .await;
            return Err(failure);
        }
    };
    let response = daemon
        .handle_payload_for_carrier(&carrier, first.as_str())
        .await;
    let (payload, handoff) = response.into_parts();
    if let Err(failure) = send_control(
        &mut socket,
        payload,
        handoff,
        max_response_bytes,
        &mut shutdown,
    )
    .await
    {
        cleanup_connection(
            &mut socket,
            &daemon,
            inbound_data_tx,
            &mut inbound_data_task,
            &carrier,
            JoinSet::new(),
            shutdown.clone(),
        )
        .await;
        return Err(failure);
    }
    if !carrier.initialized() {
        cleanup_connection(
            &mut socket,
            &daemon,
            inbound_data_tx,
            &mut inbound_data_task,
            &carrier,
            JoinSet::new(),
            shutdown.clone(),
        )
        .await;
        return Err(ConnectionFailure::Transient);
    }

    crate::connect::launcher::emit("online", serde_json::json!({}));
    let mut requests = JoinSet::new();
    let mut ping_interval = tokio::time::interval(PING_INTERVAL);
    ping_interval.set_missed_tick_behavior(MissedTickBehavior::Delay);
    ping_interval.tick().await;
    let (sink, mut reader) = socket.split();
    let mut writer = ConnectionWriter::new(sink, max_response_bytes, max_data_bytes);
    let mut heartbeat = Heartbeat::default();
    let mut immediate = VecDeque::new();
    let mut control_burst = 0_usize;
    let mut unpinged_data_bytes = 0_usize;
    let mut close_initiator = "envd";
    let mut close_code = None;
    let mut timeout_kind = None;
    let mut exception_type = None;
    let outcome = loop {
        if heartbeat.should_queue_data_ping(unpinged_data_bytes) {
            let batch_bytes = std::mem::take(&mut unpinged_data_bytes);
            heartbeat.queue_data_ping(batch_bytes);
        }
        let data_ready = heartbeat.can_send_data(unpinged_data_bytes);
        if writer.idle() {
            let next = if let Some(nonce) = heartbeat.take_ping() {
                Some(Outbound::Ping(nonce))
            } else if let Some(message) = immediate.pop_front() {
                Some(message)
            } else if control_burst >= MAX_CONTROL_BURST && data_ready {
                data_rx
                    .try_recv()
                    .ok()
                    .map(Outbound::Data)
                    .or_else(|| control_rx.try_recv().ok().map(Outbound::Control))
            } else {
                control_rx
                    .try_recv()
                    .ok()
                    .map(Outbound::Control)
                    .or_else(|| {
                        data_ready
                            .then(|| data_rx.try_recv().ok().map(Outbound::Data))
                            .flatten()
                    })
            };
            if let Some(message) = next {
                writer.start(message);
            }
        }
        let writing = !writer.idle();
        let pong_deadline = async {
            match heartbeat.deadline() {
                Some(deadline) => tokio::time::sleep_until(deadline).await,
                None => pending::<()>().await,
            }
        };
        tokio::select! {
            changed = shutdown.changed() => {
                if changed.is_err() || *shutdown.borrow() {
                    break Ok(());
                }
            }
            sent = writer.finish(), if writing => {
                match sent {
                    Ok(Sent::Ping) => heartbeat.sent(),
                    Ok(Sent::Control) => control_burst = control_burst.saturating_add(1),
                    Ok(Sent::Data(bytes)) => {
                        control_burst = 0;
                        unpinged_data_bytes = unpinged_data_bytes.saturating_add(bytes);
                    },
                    Err(error) => {
                        match error {
                            ConnectionFailure::WriteTimeout => timeout_kind = Some("write"),
                            ConnectionFailure::WriteSocket(kind) => exception_type = Some(kind),
                            _ => (),
                        }
                        break Err(error);
                    }
                }
            }
            _ = pong_deadline => {
                timeout_kind = Some("pong");
                break Err(ConnectionFailure::Transient);
            },
            _ = ping_interval.tick(), if heartbeat.idle() => {
                unpinged_data_bytes = 0;
                heartbeat.start();
            },
            response = control_rx.recv(), if !writing => {
                let Some(response) = response else {
                    break Err(ConnectionFailure::Transient);
                };
                writer.start(Outbound::Control(response));
            }
            frame = data_rx.recv(), if !writing && data_ready => {
                let Some(frame) = frame else {
                    break Err(ConnectionFailure::Transient);
                };
                writer.start(Outbound::Data(frame));
            }
            completed = requests.join_next(), if !requests.is_empty() => {
                if completed.is_none() {
                    break Err(ConnectionFailure::Transient);
                }
            }
            message = reader.next() => {
                match message {
                    Some(Ok(Message::Text(payload))) if payload.len() <= max_request_bytes => {
                        let Some(permit) = daemon.admit_payload(payload.as_str()) else {
                            if immediate.len() >= MAX_CONTROL_BURST {
                                break Err(ConnectionFailure::Transient);
                            }
                            immediate.push_back(Outbound::Control(ControlResponse {
                                payload: daemon.busy_response(payload.as_str()), handoff: None,
                            }));
                            continue;
                        };
                        let payload = payload.to_string();
                        let pending_operation = daemon.track_pending_payload(&payload);
                        let request_daemon = Arc::clone(&daemon);
                        let request_carrier = carrier.clone();
                        let responses = control_tx.clone();
                        requests.spawn(async move {
                            let _pending_operation = pending_operation;
                            let response = request_daemon.handle_payload_for_carrier(&request_carrier, &payload).await;
                            let (payload, handoff) = response.into_parts();
                            let _ = responses
                                .send(ControlResponse {
                                    payload,
                                    handoff,
                                })
                                .await;
                            drop(permit);
                        });
                    }
                    Some(Ok(Message::Binary(payload))) if payload.len() <= max_data_bytes => {
                        let frame = match decode_data_frame(&payload, max_data_bytes) {
                            Ok(frame) => frame,
                            Err(_) => break Err(ConnectionFailure::Fatal("invalid EIP WebSocket data frame")),
                        };
                        if let Err(error) = inbound_data_tx.try_send(frame) {
                            let frame = error.into_inner();
                            daemon.fail_data_session(&carrier, &frame.session_id);
                            let reset = DataFrame { kind: DataFrameKind::Reset, session_id: frame.session_id,
                                handle: frame.handle, offset: frame.offset, payload: Vec::new(),
                                reset_status: Some(reset_status(crate::transfer::TransferError::Busy)) };
                            if immediate.len() >= MAX_CONTROL_BURST {
                                break Err(ConnectionFailure::Transient);
                            }
                            immediate.push_back(Outbound::Data(reset));
                        }
                    }
                    // Tungstenite queues and flushes its bounded automatic Pong even when a
                    // data write is pending. Keep polling the reader; do not queue a second Pong.
                    Some(Ok(Message::Ping(_))) => {}
                    Some(Ok(Message::Pong(payload))) => {
                        heartbeat.receive(&payload);
                    }
                    Some(Ok(Message::Close(frame))) => {
                        close_initiator = "host";
                        if let Some(frame) = frame {
                            close_code = Some(u16::from(frame.code));
                            if frame.code == CloseCode::Error && frame.reason == "keepalive ping timeout" {
                                timeout_kind = Some("pong");
                            }
                        }
                        break Err(ConnectionFailure::Transient);
                    }
                    None => {
                        close_initiator = "transport";
                        break Err(ConnectionFailure::Transient);
                    }
                    Some(Ok(Message::Frame(_))) => break Err(ConnectionFailure::Fatal("unexpected raw WebSocket frame")),
                    Some(Ok(_)) => break Err(ConnectionFailure::Fatal("WebSocket message exceeds its EIP limit")),
                    Some(Err(error)) => {
                        close_initiator = "transport";
                        exception_type = Some(websocket_error_kind(&error));
                        break Err(classify_session_error(&error));
                    }
                }
            }
        }
    };

    diagnostic.record(
        "reverse_websocket_ended",
        serde_json::json!({
            "close_initiator": close_initiator, "close_code": close_code,
            "timeout_kind": timeout_kind, "exception_type": exception_type,
            "outcome": format!("{outcome:?}"),
        }),
    );
    daemon.close_reverse_carrier(&carrier).await;

    // Cancellation abandons this attachment, never reconstructs/retries its partial write.
    // Recover the same sink only to run the existing bounded close/Session cleanup.
    writer.stop.send_replace(true);
    if !writer.idle() {
        let _ = writer.finish().await;
    }
    let mut socket = writer
        .sink
        .take()
        .expect("settled writer")
        .reunite(reader)
        .expect("halves of the same connection");
    // Release queued response and output pins before draining the Session.
    drop(control_rx);
    drop(data_rx);
    cleanup_connection(
        &mut socket,
        &daemon,
        inbound_data_tx,
        &mut inbound_data_task,
        &carrier,
        requests,
        shutdown.clone(),
    )
    .await;
    outcome
}

async fn cleanup_connection<S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin>(
    socket: &mut WebSocketStream<S>,
    daemon: &Daemon,
    inbound_data_tx: mpsc::Sender<DataFrame>,
    inbound_data_task: &mut tokio::task::JoinHandle<()>,
    carrier: &Carrier,
    mut requests: JoinSet<()>,
    mut shutdown: watch::Receiver<bool>,
) {
    daemon.close_reverse_carrier(carrier).await;
    drop(inbound_data_tx);
    if *shutdown.borrow() {
        inbound_data_task.abort();
        requests.abort_all();
        return;
    }
    let deadline = tokio::time::Instant::now() + SESSION_DRAIN_TIMEOUT;
    // Shutdown interrupts any stage of reconnect-only cleanup. Leave the
    // generation's deadline for draining the daemon's actual Session owners.
    tokio::select! {
        biased;
        _ = shutdown.changed() => {
            inbound_data_task.abort();
            requests.abort_all();
        }
        () = async {
            if tokio::time::timeout_at(deadline, &mut *inbound_data_task).await.is_err() {
                inbound_data_task.abort();
            }
            if tokio::time::timeout_at(deadline, async {
                while requests.join_next().await.is_some() {}
            }).await.is_err() {
                requests.abort_all();
            }
            daemon.detach(carrier).await;
            let _ = tokio::time::timeout_at(deadline, socket.close(None)).await;
        } => {}
    }
}

async fn send_control<S: Sink<Message, Error = WebSocketError> + Unpin>(
    socket: &mut S,
    payload: Vec<u8>,
    handoff: Option<ResponseHandoff>,
    max_response_bytes: usize,
    shutdown: &mut watch::Receiver<bool>,
) -> Result<(), ConnectionFailure> {
    if payload.len() > max_response_bytes {
        return Err(ConnectionFailure::Fatal(
            "EIP response exceeds its WebSocket limit",
        ));
    }
    let payload = String::from_utf8(payload)
        .map_err(|_| ConnectionFailure::Fatal("EIP response is not UTF-8 JSON"))?;
    send_message(
        socket,
        Message::Text(payload.into()),
        shutdown,
        WRITE_TIMEOUT,
    )
    .await?;
    if let Some(handoff) = handoff {
        handoff.complete();
    }
    Ok(())
}

async fn send_data<S: Sink<Message, Error = WebSocketError> + Unpin>(
    socket: &mut S,
    frame: DataFrame,
    max_data_bytes: usize,
    shutdown: &mut watch::Receiver<bool>,
) -> Result<(), ConnectionFailure> {
    let payload = encode_data_frame(&frame, max_data_bytes)
        .map_err(|_| ConnectionFailure::Fatal("invalid outbound EIP data frame"))?;
    send_message(
        socket,
        Message::Binary(payload.into()),
        shutdown,
        WRITE_TIMEOUT,
    )
    .await
}

// Cancellation or timeout abandons this attachment; a partially sent message is never retried.
async fn send_message<S: Sink<Message, Error = WebSocketError> + Unpin>(
    socket: &mut S,
    message: Message,
    shutdown: &mut watch::Receiver<bool>,
    budget: Duration,
) -> Result<(), ConnectionFailure> {
    if *shutdown.borrow() {
        return Err(ConnectionFailure::Transient);
    }
    tokio::select! {
        _ = shutdown.changed() => Err(ConnectionFailure::Transient),
        result = timeout(budget, socket.send(message)) => {
            result.map_err(|_| ConnectionFailure::WriteTimeout)?
                .map_err(|error| ConnectionFailure::WriteSocket(websocket_error_kind(&error)))
        }
    }
}

fn build_tls_connector(config: &ReverseWebSocketConfig) -> io::Result<Connector> {
    if config.endpoint.starts_with("ws://") {
        return Ok(Connector::Plain);
    }
    Ok(Connector::Rustls(tls_client_config(
        config.tls_ca_file.as_deref(),
    )?))
}

pub(crate) fn tls_client_config(
    ca_file: Option<&std::path::Path>,
) -> io::Result<Arc<rustls::ClientConfig>> {
    let native = rustls_native_certs::load_native_certs();
    let mut roots = rustls::RootCertStore::empty();
    let (accepted, _) = roots.add_parsable_certificates(native.certs);
    if let Some(path) = ca_file {
        let file = std::fs::File::open(path).map_err(|_| {
            io::Error::new(
                io::ErrorKind::InvalidInput,
                "cannot read configured TLS CA file",
            )
        })?;
        let certificates = rustls_pemfile::certs(&mut BufReader::new(file))
            .collect::<Result<Vec<_>, _>>()
            .map_err(|_| {
                io::Error::new(
                    io::ErrorKind::InvalidInput,
                    "configured TLS CA file is not valid PEM",
                )
            })?;
        if certificates.is_empty() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "configured TLS CA file contains no certificates",
            ));
        }
        roots.add_parsable_certificates(certificates);
    } else if accepted == 0 && !native.errors.is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::NotFound,
            "no platform TLS trust roots are available",
        ));
    }
    let tls = rustls::ClientConfig::builder_with_provider(Arc::new(
        rustls::crypto::ring::default_provider(),
    ))
    .with_safe_default_protocol_versions()
    .map_err(io::Error::other)?
    .with_root_certificates(roots)
    .with_no_client_auth();
    Ok(Arc::new(tls))
}

pub(crate) async fn read_credential(path: &std::path::Path) -> io::Result<String> {
    let metadata = tokio::fs::symlink_metadata(path).await.map_err(|_| {
        io::Error::new(
            io::ErrorKind::NotFound,
            "attachment credential file is unavailable",
        )
    })?;
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "attachment credential source is not a regular file",
        ));
    }
    if metadata.len() > MAX_CREDENTIAL_BYTES as u64 {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "attachment credential exceeds its byte limit",
        ));
    }
    let bytes = tokio::fs::read(path).await.map_err(|_| {
        io::Error::new(
            io::ErrorKind::PermissionDenied,
            "attachment credential cannot be read",
        )
    })?;
    let credential = std::str::from_utf8(&bytes)
        .map_err(|_| {
            io::Error::new(
                io::ErrorKind::InvalidInput,
                "attachment credential is not UTF-8",
            )
        })?
        .strip_suffix('\n')
        .unwrap_or_else(|| std::str::from_utf8(&bytes).expect("validated UTF-8"));
    let credential = credential.strip_suffix('\r').unwrap_or(credential);
    if credential.is_empty()
        || credential.len() > MAX_CREDENTIAL_BYTES
        || credential
            .bytes()
            .any(|byte| byte.is_ascii_whitespace() || byte.is_ascii_control())
    {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "attachment credential is empty or malformed",
        ));
    }
    Ok(credential.to_owned())
}

fn classify_connect_error(error: &WebSocketError) -> ConnectionFailure {
    match error {
        WebSocketError::Http(response) => match response.status() {
            StatusCode::UNAUTHORIZED | StatusCode::FORBIDDEN => {
                ConnectionFailure::Fatal("reverse WebSocket attachment authorization failed")
            }
            StatusCode::REQUEST_TIMEOUT
            | StatusCode::TOO_EARLY
            | StatusCode::TOO_MANY_REQUESTS
            | StatusCode::INTERNAL_SERVER_ERROR
            | StatusCode::BAD_GATEWAY
            | StatusCode::SERVICE_UNAVAILABLE
            | StatusCode::GATEWAY_TIMEOUT => ConnectionFailure::Transient,
            status if status.is_redirection() => {
                ConnectionFailure::Fatal("reverse WebSocket redirect is forbidden")
            }
            _ => ConnectionFailure::Fatal("reverse WebSocket upgrade was rejected"),
        },
        // tokio-tungstenite carries rustls handshake failures inside I/O errors.
        WebSocketError::Io(error)
            if error
                .get_ref()
                .is_some_and(|source| source.is::<rustls::Error>()) =>
        {
            ConnectionFailure::Fatal("reverse WebSocket TLS validation failed")
        }
        WebSocketError::Io(_) => ConnectionFailure::Transient,
        WebSocketError::Tls(_) => {
            ConnectionFailure::Fatal("reverse WebSocket TLS validation failed")
        }
        WebSocketError::Url(_) | WebSocketError::HttpFormat(_) => {
            ConnectionFailure::Fatal("invalid reverse WebSocket endpoint")
        }
        _ => ConnectionFailure::Fatal("reverse WebSocket upgrade is incompatible"),
    }
}

fn classify_session_error(error: &WebSocketError) -> ConnectionFailure {
    match error {
        WebSocketError::ConnectionClosed
        | WebSocketError::Io(_)
        | WebSocketError::Protocol(
            tokio_tungstenite::tungstenite::error::ProtocolError::ResetWithoutClosingHandshake,
        ) => ConnectionFailure::Transient,
        WebSocketError::Tls(_) => ConnectionFailure::Fatal("reverse WebSocket TLS session failed"),
        WebSocketError::Capacity(_)
        | WebSocketError::Protocol(_)
        | WebSocketError::Utf8(_)
        | WebSocketError::AttackAttempt => {
            ConnectionFailure::Fatal("reverse WebSocket peer violated the carrier profile")
        }
        _ => ConnectionFailure::Transient,
    }
}

fn reconnect_delay(
    backoff: &mut Duration,
    collision_since: &mut Option<Instant>,
    collision: bool,
    now: Instant,
) -> Duration {
    if !collision {
        *collision_since = None;
    } else if now.duration_since(*collision_since.get_or_insert(now)) < COLLISION_WINDOW {
        return Duration::from_secs(1) + full_jitter(Duration::from_secs(2));
    }
    let delay = full_jitter(*backoff);
    *backoff = backoff.saturating_mul(2).min(RECONNECT_CAP);
    delay
}

fn full_jitter(cap: Duration) -> Duration {
    let random = u64::from_le_bytes(random_bytes());
    let cap_millis = u64::try_from(cap.as_millis()).unwrap_or(u64::MAX);
    Duration::from_millis(random % cap_millis.saturating_add(1))
}

/// IDs are local diagnostic correlation only, independent of protocol tokens and slots.
pub(crate) struct TransportDiagnostic<'a> {
    device_id: &'a str,
    generation: u64,
    profile: &'static str,
    session_id: u64,
}

impl<'a> TransportDiagnostic<'a> {
    pub(crate) fn new(device_id: &'a str, generation: u64, profile: &'static str) -> Self {
        Self {
            device_id,
            generation,
            profile,
            session_id: u64::from_le_bytes(random_bytes()),
        }
    }

    pub(crate) fn record(&self, event: &'static str, fields: serde_json::Value) {
        let _ = writeln!(
            std::io::stderr().lock(),
            "{}",
            serde_json::json!({
                "event": event, "profile": self.profile, "device_id": self.device_id,
                "session_id": format!("{:016x}", self.session_id),
                "generation": self.generation, "data": fields,
            })
        );
    }
}

pub(crate) fn websocket_error_kind(error: &WebSocketError) -> &'static str {
    match error {
        WebSocketError::Io(_) => "io",
        WebSocketError::Tls(_) => "tls",
        WebSocketError::Protocol(_) => "protocol",
        WebSocketError::Capacity(_) => "capacity",
        WebSocketError::Utf8(_) => "utf8",
        WebSocketError::ConnectionClosed | WebSocketError::AlreadyClosed => "connection_closed",
        _ => "websocket_error",
    }
}

fn random_bytes() -> [u8; 8] {
    let mut bytes = [0_u8; 8];
    if getrandom::fill(&mut bytes).is_err() {
        bytes.copy_from_slice(&Instant::now().elapsed().as_nanos().to_le_bytes()[..8]);
    }
    bytes
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use super::{RECONNECT_CAP, classify_connect_error, classify_session_error, full_jitter};
    use tokio_tungstenite::tungstenite::{Error, error::ProtocolError, http::Response};

    #[tokio::test]
    async fn pre_initialize_collision_has_a_bounded_retry_window() {
        use super::*;
        use tokio_tungstenite::tungstenite::protocol::{CloseFrame, Role};
        let (client, server) = tokio::io::duplex(128);
        let mut peer = WebSocketStream::from_raw_socket(server, Role::Server, None).await;
        let mut socket = WebSocketStream::from_raw_socket(client, Role::Client, None).await;
        peer.close(Some(CloseFrame {
            code: CloseCode::Again,
            reason: "".into(),
        }))
        .await
        .unwrap();
        assert_eq!(
            receive_initialize_message(&mut socket, 1024).await,
            Err(ConnectionFailure::Collision)
        );
        let start = Instant::now();
        let mut since = None;
        let mut backoff = RECONNECT_BASE;
        for seconds in [0, 44, 79, 89] {
            let delay = reconnect_delay(
                &mut backoff,
                &mut since,
                true,
                start + Duration::from_secs(seconds),
            );
            assert!((Duration::from_secs(1)..=Duration::from_secs(3)).contains(&delay));
            assert_eq!(backoff, RECONNECT_BASE);
        }
        assert!(
            reconnect_delay(&mut backoff, &mut since, true, start + COLLISION_WINDOW)
                <= RECONNECT_BASE
        );
        assert_eq!(backoff, RECONNECT_BASE * 2);
    }

    #[tokio::test]
    async fn stalled_socket_sends_observe_shutdown_and_deadline() {
        use tokio::io::{AsyncReadExt, duplex};
        use tokio_tungstenite::{
            WebSocketStream,
            tungstenite::{Message, protocol::Role},
        };

        for signal in [true, false] {
            let (writer, mut reader) = duplex(1);
            let mut socket = WebSocketStream::from_raw_socket(writer, Role::Server, None).await;
            let (shutdown_tx, mut shutdown) = tokio::sync::watch::channel(false);
            let sending = tokio::spawn(async move {
                super::send_message(
                    &mut socket,
                    Message::Binary(vec![0; 1024].into()),
                    &mut shutdown,
                    if signal {
                        Duration::from_secs(60)
                    } else {
                        Duration::from_millis(100)
                    },
                )
                .await
            });
            // One observed byte proves the sender reached the full, deliberately unread buffer.
            reader.read_u8().await.unwrap();
            assert!(!sending.is_finished());
            if signal {
                shutdown_tx.send(true).unwrap();
            }
            let result = tokio::time::timeout(Duration::from_secs(1), sending)
                .await
                .unwrap()
                .unwrap();
            assert_eq!(
                result,
                Err(if signal {
                    super::ConnectionFailure::Transient
                } else {
                    super::ConnectionFailure::WriteTimeout
                })
            );
        }
    }

    #[tokio::test]
    async fn cancelling_a_partial_frame_abandons_it_without_replay() {
        use super::*;
        use tokio::io::AsyncReadExt;
        use tokio_tungstenite::tungstenite::protocol::Role;
        let (io, mut peer) = tokio::io::duplex(4);
        let socket = WebSocketStream::from_raw_socket(io, Role::Server, None).await;
        let (sink, reader) = socket.split();
        let mut writer = ConnectionWriter::new(sink, 8192, 8192);
        writer.start(Outbound::Control(ControlResponse {
            payload: vec![b'a'; 4096],
            handoff: None,
        }));
        assert!(futures_util::poll!(std::pin::pin!(writer.finish())).is_pending());
        let first = peer.read_u8().await.unwrap();
        writer.stop.send_replace(true);
        assert_eq!(writer.finish().await, Err(ConnectionFailure::Transient));
        drop(writer);
        drop(reader);
        let mut wire = vec![first];
        peer.read_to_end(&mut wire).await.unwrap();
        let mut expected = vec![0x81, 126, 16, 0];
        expected.extend(vec![b'a'; 4096]);
        assert!(wire.len() < expected.len());
        assert_eq!(
            wire,
            expected[..wire.len()],
            "the partial frame was not restarted"
        );
    }

    #[derive(Default)]
    struct WriteGate {
        blocked: std::sync::atomic::AtomicBool,
        reached: std::sync::atomic::AtomicBool,
        waker: futures_util::task::AtomicWaker,
    }

    impl WriteGate {
        fn block(&self) {
            self.reached
                .store(false, std::sync::atomic::Ordering::SeqCst);
            self.blocked
                .store(true, std::sync::atomic::Ordering::SeqCst);
        }

        fn release(&self) {
            self.blocked
                .store(false, std::sync::atomic::Ordering::SeqCst);
            self.waker.wake();
        }

        fn poll(&self, cx: &std::task::Context<'_>) -> bool {
            self.waker.register(cx.waker());
            let blocked = self.blocked.load(std::sync::atomic::Ordering::SeqCst);
            if blocked {
                self.reached
                    .store(true, std::sync::atomic::Ordering::SeqCst);
            }
            blocked
        }
    }

    struct GatedIo {
        stream: tokio::io::DuplexStream,
        gate: std::sync::Arc<WriteGate>,
        flush_only: bool,
    }

    impl tokio::io::AsyncRead for GatedIo {
        fn poll_read(
            mut self: std::pin::Pin<&mut Self>,
            cx: &mut std::task::Context<'_>,
            buf: &mut tokio::io::ReadBuf<'_>,
        ) -> std::task::Poll<std::io::Result<()>> {
            std::pin::Pin::new(&mut self.stream).poll_read(cx, buf)
        }
    }

    impl tokio::io::AsyncWrite for GatedIo {
        fn poll_write(
            mut self: std::pin::Pin<&mut Self>,
            cx: &mut std::task::Context<'_>,
            buf: &[u8],
        ) -> std::task::Poll<std::io::Result<usize>> {
            if !self.flush_only && self.gate.poll(cx) {
                return std::task::Poll::Pending;
            }
            std::pin::Pin::new(&mut self.stream).poll_write(cx, buf)
        }
        fn poll_flush(
            mut self: std::pin::Pin<&mut Self>,
            cx: &mut std::task::Context<'_>,
        ) -> std::task::Poll<std::io::Result<()>> {
            if self.gate.poll(cx) {
                return std::task::Poll::Pending;
            }
            std::pin::Pin::new(&mut self.stream).poll_flush(cx)
        }
        fn poll_shutdown(
            mut self: std::pin::Pin<&mut Self>,
            cx: &mut std::task::Context<'_>,
        ) -> std::task::Poll<std::io::Result<()>> {
            std::pin::Pin::new(&mut self.stream).poll_shutdown(cx)
        }
    }

    async fn spin_until(mut condition: impl FnMut() -> bool) {
        for _ in 0..1000 {
            if condition() {
                return;
            }
            tokio::task::yield_now().await;
        }
        panic!("expected progress without completing the blocked write");
    }

    #[tokio::test]
    async fn pending_response_keeps_dispatching_sessions_and_ping_bursts() {
        use super::*;
        use std::sync::atomic::Ordering;
        use tokio_tungstenite::tungstenite::protocol::Role;
        let config = Config::for_test("env-test");
        let daemon = Arc::new(Daemon::new(&config).unwrap());
        let observed = daemon.clone();
        let cwd = config.default_working_directory.clone();
        let (io, peer) = tokio::io::duplex(128 * 1024);
        let gate = Arc::new(WriteGate::default());
        let socket = WebSocketStream::from_raw_socket(
            GatedIo {
                stream: io,
                gate: gate.clone(),
                flush_only: false,
            },
            Role::Server,
            None,
        )
        .await;
        let mut peer = WebSocketStream::from_raw_socket(peer, Role::Client, None).await;
        let (stop, shutdown) = watch::channel(false);
        let serving =
            tokio::spawn(
                async move { serve_connection(socket, daemon, &config, shutdown, None).await },
            );
        peer.send(Message::text(serde_json::json!({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"client":{"name":"test","version":"1"},"expected_device_id":"env-test"}}).to_string())).await.unwrap();
        let initialized: serde_json::Value =
            serde_json::from_str(peer.next().await.unwrap().unwrap().to_text().unwrap()).unwrap();
        let generation = initialized["result"]["descriptor"]["generation"].clone();
        gate.block();
        peer.send(Message::text(
            r#"{"jsonrpc":"2.0","id":2,"method":"device.describe","params":{}}"#,
        ))
        .await
        .unwrap();
        spin_until(|| gate.reached.load(Ordering::SeqCst)).await;
        for n in 0..9 {
            peer.send(Message::Ping(vec![n].into())).await.unwrap();
        }
        peer.send(Message::text(serde_json::json!({"jsonrpc":"2.0","id":3,"method":"session.open","params":{"expected_device_id":"env-test","expected_generation":generation,"configuration":{"working_directory":cwd},"required_methods":[]}}).to_string())).await.unwrap();
        let opened = tokio::time::timeout(Duration::from_secs(2), async {
            loop {
                if observed.resource_metrics().await.unwrap().sessions == 1 {
                    break;
                }
                tokio::time::sleep(Duration::from_millis(5)).await;
            }
        })
        .await;
        gate.release();
        assert!(
            opened.is_ok(),
            "session.open must dispatch while the earlier response is blocked"
        );
        let mut ids = Vec::new();
        while ids.len() < 2 {
            match tokio::time::timeout(Duration::from_secs(1), peer.next())
                .await
                .unwrap()
                .unwrap()
                .unwrap()
            {
                Message::Text(text) => ids.push(
                    serde_json::from_str::<serde_json::Value>(&text).unwrap()["id"]
                        .as_u64()
                        .unwrap(),
                ),
                Message::Pong(_) => {}
                other => panic!("unexpected {other:?}"),
            }
        }
        assert_eq!(
            ids,
            [2, 3],
            "one ordered response per request, without retries"
        );
        stop.send_replace(true);
        assert_eq!(
            tokio::time::timeout(Duration::from_secs(4), serving)
                .await
                .unwrap()
                .unwrap(),
            Ok(())
        );
    }

    #[tokio::test]
    async fn only_matching_pong_completes_the_data_delivery_fence() {
        let mut heartbeat = super::Heartbeat::default();
        assert!(!heartbeat.receive(b"unsolicited"));
        heartbeat.start();
        let nonce = heartbeat.take_ping().unwrap();
        heartbeat.sent();
        assert!(!heartbeat.receive(b"old-nonce"));
        assert!(!heartbeat.idle());
        assert!(heartbeat.receive(&nonce));
        assert!(heartbeat.idle());
        assert!(
            !heartbeat.receive(&nonce),
            "a duplicate cannot reset a later data batch"
        );
    }

    #[tokio::test(start_paused = true)]
    async fn early_pong_and_handoff_survive_pending_flush() {
        use super::*;
        use tokio_tungstenite::tungstenite::protocol::Role;
        let (io, peer) = tokio::io::duplex(128 * 1024);
        let gate = Arc::new(WriteGate::default());
        let socket = WebSocketStream::from_raw_socket(
            GatedIo {
                stream: io,
                gate: gate.clone(),
                flush_only: true,
            },
            Role::Server,
            None,
        )
        .await;
        let (sink, mut reader) = socket.split();
        let mut peer = WebSocketStream::from_raw_socket(peer, Role::Client, None).await;
        let mut writer = ConnectionWriter::new(sink, 64 * 1024, 64 * 1024);
        let mut heartbeat = Heartbeat::default();
        heartbeat.start();
        let nonce = heartbeat.take_ping().unwrap();
        gate.block();
        writer.start(Outbound::Ping(nonce.clone()));
        assert!(futures_util::poll!(std::pin::pin!(writer.finish())).is_pending());
        assert_eq!(
            peer.next().await.unwrap().unwrap(),
            Message::Ping(nonce.clone().into())
        );
        peer.flush().await.unwrap();
        let pong = reader.next().await.unwrap().unwrap();
        heartbeat.receive(&pong.into_data());
        gate.release();
        assert_eq!(writer.finish().await, Ok(Sent::Ping));
        heartbeat.sent();
        assert!(heartbeat.idle());
        assert!(heartbeat.deadline().is_none());

        // A response envelope owns its history handoff until flush, not merely write acceptance.
        let history = Arc::new(tokio::sync::RwLock::new(()));
        let handoff = ResponseHandoff::Local {
            operation: None,
            _history: Some(history.clone().read_owned().await),
            _process: None,
        };
        gate.block();
        writer.start(Outbound::Control(ControlResponse {
            payload: b"{}".to_vec(),
            handoff: Some(handoff),
        }));
        assert!(futures_util::poll!(std::pin::pin!(writer.finish())).is_pending());
        assert_eq!(peer.next().await.unwrap().unwrap(), Message::text("{}"));
        assert!(history.try_write().is_err());
        gate.release();
        assert_eq!(writer.finish().await, Ok(Sent::Control));
        assert!(history.try_write().is_ok());
    }

    #[tokio::test(start_paused = true)]
    async fn pong_before_deadline_remains_valid_when_data_flush_crosses_deadline() {
        use super::*;
        use tokio_tungstenite::tungstenite::protocol::Role;
        let (io, peer) = tokio::io::duplex(128 * 1024);
        let gate = Arc::new(WriteGate::default());
        let socket = WebSocketStream::from_raw_socket(
            GatedIo {
                stream: io,
                gate: gate.clone(),
                flush_only: true,
            },
            Role::Server,
            None,
        )
        .await;
        let (sink, mut reader) = socket.split();
        let mut peer = WebSocketStream::from_raw_socket(peer, Role::Client, None).await;
        let mut writer = ConnectionWriter::new(sink, 64 * 1024, 64 * 1024);
        let mut heartbeat = Heartbeat::default();
        heartbeat.start();
        let nonce = heartbeat.take_ping().unwrap();
        writer.start(Outbound::Ping(nonce.clone()));
        writer.finish().await.unwrap();
        heartbeat.sent();
        assert_eq!(
            peer.next().await.unwrap().unwrap(),
            Message::Ping(nonce.into())
        );
        tokio::time::advance(PONG_TIMEOUT - Duration::from_secs(2)).await;
        gate.block();
        writer.start(Outbound::Data(DataFrame {
            session_id: "s".into(),
            handle: "r".into(),
            kind: DataFrameKind::Chunk,
            offset: 0,
            payload: vec![3; 1024],
            reset_status: None,
        }));
        assert!(futures_util::poll!(std::pin::pin!(writer.finish())).is_pending());
        peer.flush().await.unwrap();
        heartbeat.receive(&reader.next().await.unwrap().unwrap().into_data());
        tokio::time::advance(Duration::from_secs(3)).await;
        assert!(heartbeat.idle());
        gate.release();
        assert!(matches!(writer.finish().await, Ok(Sent::Data(_))));
        assert!(matches!(
            peer.next().await.unwrap().unwrap(),
            Message::Binary(_)
        ));
    }

    #[test]
    fn abrupt_disconnect_reconnects_but_invalid_frames_remain_fatal() {
        assert!(matches!(
            classify_session_error(&Error::Protocol(
                ProtocolError::ResetWithoutClosingHandshake
            )),
            super::ConnectionFailure::Transient
        ));
        assert!(matches!(
            classify_session_error(&Error::Protocol(ProtocolError::UnmaskedFrameFromClient)),
            super::ConnectionFailure::Fatal(_)
        ));
    }

    #[test]
    fn unauthorized_upgrade_is_fatal() {
        let response = Response::builder()
            .status(401)
            .body(Some(Vec::new()))
            .expect("response builds");
        assert!(matches!(
            classify_connect_error(&Error::Http(Box::new(response))),
            super::ConnectionFailure::Fatal(_)
        ));
    }

    #[test]
    fn rustls_certificate_errors_wrapped_in_io_are_fatal() {
        for certificate_error in [
            rustls::CertificateError::UnknownIssuer,
            rustls::CertificateError::NotValidForName,
        ] {
            // tokio-rustls wraps TLS handshake errors in io::Error; tungstenite preserves it.
            let error = Error::Io(std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                rustls::Error::InvalidCertificate(certificate_error),
            ));
            assert_eq!(
                classify_connect_error(&error),
                super::ConnectionFailure::Fatal("reverse WebSocket TLS validation failed")
            );
        }
    }

    #[test]
    fn ordinary_connect_io_errors_remain_transient() {
        for kind in [
            std::io::ErrorKind::ConnectionRefused,
            std::io::ErrorKind::ConnectionReset,
            std::io::ErrorKind::UnexpectedEof,
            std::io::ErrorKind::TimedOut,
            std::io::ErrorKind::InvalidData,
        ] {
            let error = Error::Io(std::io::Error::new(kind, "ordinary I/O error"));
            assert_eq!(
                classify_connect_error(&error),
                super::ConnectionFailure::Transient
            );
        }
    }

    #[test]
    fn reconnect_jitter_never_exceeds_its_cap() {
        for _ in 0..100 {
            assert!(full_jitter(RECONNECT_CAP) <= RECONNECT_CAP);
            assert!(full_jitter(Duration::ZERO).is_zero());
        }
    }

    #[tokio::test(start_paused = true)]
    async fn pipelined_data_window_expands_under_low_queue_delay_and_caps_at_sixteen() {
        use super::*;
        let mut heartbeat = Heartbeat::default();
        assert_eq!(heartbeat.window_batches, INITIAL_DATA_WINDOW_BATCHES);
        assert!(heartbeat.can_send_data(0));
        assert!(!heartbeat.can_send_data(DATA_BATCH_BYTES));

        // Seed min_rtt at 50 ms with an initial solo keepalive Ping.
        heartbeat.start();
        let seed = heartbeat.take_ping().unwrap();
        heartbeat.sent();
        tokio::time::advance(Duration::from_millis(50)).await;
        assert!(heartbeat.receive(&seed));
        assert_eq!(heartbeat.window_batches, INITIAL_DATA_WINDOW_BATCHES);

        // Fill each window completely and acknowledge with 12 ms standing queue (<= 20 ms).
        for expected in (INITIAL_DATA_WINDOW_BATCHES + 1)..=MAX_DATA_WINDOW_BATCHES {
            let target = heartbeat.window_batches;
            let mut nonces = Vec::with_capacity(target);
            for _ in 0..target {
                assert!(heartbeat.can_send_data(0));
                heartbeat.queue_data_ping(DATA_BATCH_BYTES);
                let nonce = heartbeat.take_ping().unwrap();
                heartbeat.sent();
                nonces.push(nonce);
            }
            assert!(!heartbeat.can_send_data(0));
            tokio::time::advance(Duration::from_millis(62)).await;
            assert!(heartbeat.receive(&nonces[0]));
            assert_eq!(heartbeat.window_batches, expected);
            for nonce in nonces.iter().skip(1) {
                assert!(heartbeat.receive(nonce));
            }
            assert!(heartbeat.idle());
        }

        // One more full 16-batch flight stays capped at MAX_DATA_WINDOW_BATCHES (1 MiB).
        let mut nonces = Vec::with_capacity(MAX_DATA_WINDOW_BATCHES);
        for _ in 0..MAX_DATA_WINDOW_BATCHES {
            heartbeat.queue_data_ping(DATA_BATCH_BYTES);
            nonces.push(heartbeat.take_ping().unwrap());
            heartbeat.sent();
        }
        assert!(!heartbeat.can_send_data(0));
        assert!(!heartbeat.can_queue_data_ping());
        tokio::time::advance(Duration::from_millis(55)).await;
        for nonce in &nonces {
            assert!(heartbeat.receive(nonce));
        }
        assert_eq!(heartbeat.window_batches, MAX_DATA_WINDOW_BATCHES);

        // Sub-64 KiB (48 KiB) frames pair into 96 KiB batches, yet total unacknowledged
        // bytes still stop at the 1 MiB window ceiling (plus at most the frame just sent).
        let frame_48k = 48 * 1024;
        let max_window_bytes = MAX_DATA_WINDOW_BATCHES * DATA_BATCH_BYTES;
        let mut unpinged = 0_usize;
        let mut total_sent = 0_usize;
        while heartbeat.can_send_data(unpinged) {
            unpinged += frame_48k;
            total_sent += frame_48k;
            if heartbeat.should_queue_data_ping(unpinged) {
                heartbeat.queue_data_ping(std::mem::take(&mut unpinged));
                let _ = heartbeat.take_ping().unwrap();
                heartbeat.sent();
            }
        }
        assert_eq!(unpinged, 0);
        assert!(heartbeat.inflight.len() < MAX_DATA_WINDOW_BATCHES);
        assert!(total_sent >= max_window_bytes);
        assert!(
            total_sent < max_window_bytes + frame_48k,
            "48 KiB frames must stop at 1 MiB + <1 frame ({total_sent} bytes), never 1.5 MiB"
        );
    }

    #[tokio::test(start_paused = true)]
    async fn standing_queue_shrinks_window_to_one_and_recovers_after_base_rtt_shift() {
        use super::*;
        let mut heartbeat = Heartbeat::default();

        // Establish 20 ms base RTT and grow window_batches from 2 to 4.
        heartbeat.start();
        let seed = heartbeat.take_ping().unwrap();
        heartbeat.sent();
        tokio::time::advance(Duration::from_millis(20)).await;
        assert!(heartbeat.receive(&seed));

        for _ in 0..2 {
            let count = heartbeat.window_batches;
            let mut nonces = Vec::new();
            for _ in 0..count {
                heartbeat.queue_data_ping(DATA_BATCH_BYTES);
                nonces.push(heartbeat.take_ping().unwrap());
                heartbeat.sent();
            }
            tokio::time::advance(Duration::from_millis(30)).await;
            for nonce in &nonces {
                assert!(heartbeat.receive(nonce));
            }
        }
        assert_eq!(heartbeat.window_batches, 4);

        // Continuous pipelined (non-solo) 45 ms samples over > MIN_RTT_WINDOW must not inflate min_rtt.
        heartbeat.queue_data_ping(DATA_BATCH_BYTES);
        let mut pending = heartbeat.take_ping().unwrap();
        heartbeat.sent();
        for _ in 0..300 {
            heartbeat.queue_data_ping(DATA_BATCH_BYTES);
            let next = heartbeat.take_ping().unwrap();
            heartbeat.sent();
            tokio::time::advance(Duration::from_millis(45)).await;
            assert!(heartbeat.receive(&pending));
            pending = next;
        }
        tokio::time::advance(Duration::from_millis(45)).await;
        assert!(heartbeat.receive(&pending));
        assert_eq!(
            heartbeat.min_rtt.as_ref().unwrap().current,
            Duration::from_millis(20)
        );

        // Congestion spike (queue_delay = 55 ms > 35 ms) drains window_batches down to 1.
        let mut congested = Vec::new();
        for _ in 0..4 {
            heartbeat.queue_data_ping(DATA_BATCH_BYTES);
            congested.push(heartbeat.take_ping().unwrap());
            heartbeat.sent();
        }
        tokio::time::advance(Duration::from_millis(75)).await;
        for nonce in &congested {
            assert!(heartbeat.receive(nonce));
        }
        assert_eq!(heartbeat.window_batches, 1);

        // Upward route shift to 80 ms base RTT: solo batches refresh min_rtt after MIN_RTT_WINDOW.
        for _ in 0..130 {
            heartbeat.queue_data_ping(DATA_BATCH_BYTES);
            let nonce = heartbeat.take_ping().unwrap();
            heartbeat.sent();
            tokio::time::advance(Duration::from_millis(80)).await;
            assert!(heartbeat.receive(&nonce));
        }
        assert_eq!(
            heartbeat.min_rtt.as_ref().unwrap().current,
            Duration::from_millis(80)
        );
        assert!(
            heartbeat.window_batches >= 2,
            "refreshed min_rtt lets the window expand again"
        );
    }

    #[tokio::test(start_paused = true)]
    async fn pipelined_pongs_support_cumulative_ack_and_oldest_ping_deadline() {
        use super::*;
        let mut heartbeat = Heartbeat::default();
        let start = tokio::time::Instant::now();

        heartbeat.queue_data_ping(DATA_BATCH_BYTES);
        let first = heartbeat.take_ping().unwrap();
        heartbeat.sent();

        // A long scheduling/transport spike does not release the data fence or end the carrier.
        tokio::time::advance(Duration::from_secs(45)).await;
        assert_eq!(heartbeat.deadline(), Some(start + Duration::from_secs(60)));
        assert!(tokio::time::Instant::now() < heartbeat.deadline().unwrap());
        heartbeat.queue_data_ping(DATA_BATCH_BYTES);
        let second = heartbeat.take_ping().unwrap();
        heartbeat.sent();

        // A queued-only 3rd Ping has not hit the wire yet and cannot be acknowledged early.
        heartbeat.queue_data_ping(DATA_BATCH_BYTES);
        let queued_nonce = heartbeat.inflight.back().unwrap().nonce;
        assert!(!heartbeat.receive(&queued_nonce));

        let third = heartbeat.take_ping().unwrap();

        assert_eq!(heartbeat.deadline(), Some(start + PONG_TIMEOUT));
        assert!(!heartbeat.receive(b"spoofed!"));
        assert_eq!(heartbeat.deadline(), Some(start + PONG_TIMEOUT));

        // RFC 6455 §5.5.3: a coalesced Pong for `second` cumulatively retires `first` and `second`,
        // leaving the flushing `third` Ping at the front.
        tokio::time::advance(Duration::from_millis(25)).await;
        assert!(heartbeat.receive(&second));
        assert!(!heartbeat.receive(&first), "already cumulatively retired");
        assert!(!heartbeat.receive(&second), "duplicate Pong is ignored");
        assert!(
            heartbeat.deadline().is_none(),
            "only the unflushed third Ping remains"
        );

        let third_sent_at = tokio::time::Instant::now();
        heartbeat.sent();
        assert_eq!(heartbeat.deadline(), Some(third_sent_at + PONG_TIMEOUT));
        assert!(heartbeat.receive(&third));
        assert!(heartbeat.deadline().is_none());
        assert!(heartbeat.idle());

        // Early coalesced Pong for a still-flushing newer Ping also retires older in-flight Pings.
        heartbeat.queue_data_ping(DATA_BATCH_BYTES);
        let older = heartbeat.take_ping().unwrap();
        heartbeat.sent();
        heartbeat.queue_data_ping(DATA_BATCH_BYTES);
        let flushing = heartbeat.take_ping().unwrap();
        assert!(!heartbeat.receive(&flushing));
        assert!(!heartbeat.receive(&older), "older Ping was already drained");
        heartbeat.sent();
        assert!(heartbeat.idle());
        assert!(heartbeat.deadline().is_none());
    }

    struct DropMaskedPongIo {
        stream: tokio::io::DuplexStream,
        drop_pongs: std::sync::Arc<std::sync::atomic::AtomicBool>,
    }

    impl tokio::io::AsyncRead for DropMaskedPongIo {
        fn poll_read(
            mut self: std::pin::Pin<&mut Self>,
            cx: &mut std::task::Context<'_>,
            buf: &mut tokio::io::ReadBuf<'_>,
        ) -> std::task::Poll<std::io::Result<()>> {
            std::pin::Pin::new(&mut self.stream).poll_read(cx, buf)
        }
    }

    impl tokio::io::AsyncWrite for DropMaskedPongIo {
        fn poll_write(
            mut self: std::pin::Pin<&mut Self>,
            cx: &mut std::task::Context<'_>,
            buf: &[u8],
        ) -> std::task::Poll<std::io::Result<usize>> {
            // Masked client Pong with an 8-byte nonce is [0x8a, 0x88, mask(4), payload(8)] = 14 bytes.
            if self.drop_pongs.load(std::sync::atomic::Ordering::SeqCst)
                && buf.len() >= 14
                && buf[0] == 0x8a
                && buf[1] == 0x88
            {
                return std::task::Poll::Ready(Ok(14));
            }
            std::pin::Pin::new(&mut self.stream).poll_write(cx, buf)
        }

        fn poll_flush(
            mut self: std::pin::Pin<&mut Self>,
            cx: &mut std::task::Context<'_>,
        ) -> std::task::Poll<std::io::Result<()>> {
            std::pin::Pin::new(&mut self.stream).poll_flush(cx)
        }

        fn poll_shutdown(
            mut self: std::pin::Pin<&mut Self>,
            cx: &mut std::task::Context<'_>,
        ) -> std::task::Poll<std::io::Result<()>> {
            std::pin::Pin::new(&mut self.stream).poll_shutdown(cx)
        }
    }

    #[tokio::test]
    async fn pipelined_batches_stream_ahead_of_first_pong_while_interleaving_control() {
        use super::*;
        use std::sync::atomic::{AtomicBool, Ordering};
        use tokio_tungstenite::tungstenite::protocol::Role;

        let tempdir = tempfile::tempdir().unwrap();
        let mut config = Config::for_test("env-test");
        config.default_working_directory = crate::device_path::from_native(tempdir.path()).unwrap();
        config.limits.max_transfer_frame_bytes = 128 * 1024;
        let payload_path = tempdir.path().join("pipelined.bin");
        let total_bytes = 3 * DATA_BATCH_BYTES;
        std::fs::write(&payload_path, vec![0x5a; total_bytes]).unwrap();

        let daemon = Arc::new(Daemon::new(&config).unwrap());
        let cwd = config.default_working_directory.clone();
        let (io, peer_io) = tokio::io::duplex(512 * 1024);
        let socket = WebSocketStream::from_raw_socket(io, Role::Server, None).await;
        let drop_pongs = Arc::new(AtomicBool::new(true));
        let mut peer = WebSocketStream::from_raw_socket(
            DropMaskedPongIo {
                stream: peer_io,
                drop_pongs: drop_pongs.clone(),
            },
            Role::Client,
            None,
        )
        .await;
        let (stop, shutdown) = watch::channel(false);
        let serving =
            tokio::spawn(
                async move { serve_connection(socket, daemon, &config, shutdown, None).await },
            );

        peer.send(Message::text(
            serde_json::json!({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "client": {"name": "test", "version": "1"},
                    "expected_device_id": "env-test"
                }
            })
            .to_string(),
        ))
        .await
        .unwrap();
        let initialized: serde_json::Value =
            serde_json::from_str(peer.next().await.unwrap().unwrap().to_text().unwrap()).unwrap();
        let generation = initialized["result"]["descriptor"]["generation"].clone();

        peer.send(Message::text(
            serde_json::json!({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "session.open",
                "params": {
                    "expected_device_id": "env-test",
                    "expected_generation": generation,
                    "configuration": {"working_directory": cwd},
                    "required_methods": []
                }
            })
            .to_string(),
        ))
        .await
        .unwrap();
        let opened: serde_json::Value =
            serde_json::from_str(peer.next().await.unwrap().unwrap().to_text().unwrap()).unwrap();
        let session_id = opened["result"]["descriptor"]["session_id"]
            .as_str()
            .unwrap()
            .to_owned();

        peer.send(Message::text(
            serde_json::json!({
                "jsonrpc": "2.0",
                "id": 3,
                "eip_session": session_id,
                "eip_owner_epoch": 1,
                "method": "environment.readiness",
                "params": {"context": {"operation_id": "ready"}}
            })
            .to_string(),
        ))
        .await
        .unwrap();
        let readiness: serde_json::Value =
            serde_json::from_str(peer.next().await.unwrap().unwrap().to_text().unwrap()).unwrap();
        assert_eq!(readiness["result"]["ready"], true);

        peer.send(Message::text(
            serde_json::json!({
                "jsonrpc": "2.0",
                "id": 4,
                "eip_session": session_id,
                "eip_owner_epoch": 1,
                "method": "file.open_reader",
                "params": {
                    "context": {"operation_id": "open"},
                    "path": {"path": crate::device_path::from_native(&payload_path).unwrap()}
                }
            })
            .to_string(),
        ))
        .await
        .unwrap();
        let reader_opened: serde_json::Value =
            serde_json::from_str(peer.next().await.unwrap().unwrap().to_text().unwrap()).unwrap();
        let handle = reader_opened["result"]["reader"]
            .as_str()
            .unwrap()
            .to_owned();

        let attach = encode_data_frame(
            &DataFrame {
                kind: DataFrameKind::Attach,
                session_id: session_id.clone(),
                handle: handle.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            },
            128 * 1024,
        )
        .unwrap();
        peer.send(Message::Binary(attach.into())).await.unwrap();

        // Drain outbound frames while withholding Pongs: verify 2 full 64 KiB batches and
        // 2 Pings stream ahead of Pong 1, then pause before the 3rd batch.
        let mut withheld_pings = Vec::new();
        let mut received_payload = 0_usize;
        while withheld_pings.len() < INITIAL_DATA_WINDOW_BATCHES {
            match tokio::time::timeout(Duration::from_secs(2), peer.next())
                .await
                .unwrap()
                .unwrap()
                .unwrap()
            {
                Message::Binary(raw) => {
                    let frame = decode_data_frame(&raw, 128 * 1024).unwrap();
                    if frame.kind == DataFrameKind::Chunk {
                        received_payload += frame.payload.len();
                    }
                }
                Message::Ping(nonce) => withheld_pings.push(nonce),
                other => panic!("unexpected frame before window pause: {other:?}"),
            }
        }
        assert_eq!(received_payload, 2 * DATA_BATCH_BYTES);
        assert!(
            tokio::time::timeout(Duration::from_millis(40), peer.next())
                .await
                .is_err(),
            "3rd batch must wait while the 2-batch window is unacknowledged"
        );

        // With the 2-batch data window full and Pongs suppressed, control RPC still succeeds.
        peer.send(Message::text(
            r#"{"jsonrpc":"2.0","id":99,"method":"device.describe","params":{}}"#,
        ))
        .await
        .unwrap();
        let control_reply = tokio::time::timeout(Duration::from_secs(2), peer.next())
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        let control_json: serde_json::Value =
            serde_json::from_str(control_reply.to_text().unwrap()).unwrap();
        assert_eq!(control_json["id"], 99);

        // Releasing the withheld Pongs and returning cumulative EIP credit unblocks the 3rd batch and END.
        drop_pongs.store(false, Ordering::SeqCst);
        for nonce in withheld_pings {
            peer.send(Message::Pong(nonce)).await.unwrap();
        }
        let credit = encode_data_frame(
            &DataFrame {
                kind: DataFrameKind::Credit,
                session_id: session_id.clone(),
                handle: handle.clone(),
                offset: received_payload as u64,
                payload: Vec::new(),
                reset_status: None,
            },
            128 * 1024,
        )
        .unwrap();
        peer.send(Message::Binary(credit.into())).await.unwrap();

        let mut saw_end = false;
        while !saw_end {
            match tokio::time::timeout(Duration::from_secs(2), peer.next())
                .await
                .unwrap()
                .unwrap()
                .unwrap()
            {
                Message::Binary(raw) => {
                    let frame = decode_data_frame(&raw, 128 * 1024).unwrap();
                    match frame.kind {
                        DataFrameKind::Chunk => {
                            received_payload += frame.payload.len();
                            let credit = encode_data_frame(
                                &DataFrame {
                                    kind: DataFrameKind::Credit,
                                    session_id: session_id.clone(),
                                    handle: handle.clone(),
                                    offset: received_payload as u64,
                                    payload: Vec::new(),
                                    reset_status: None,
                                },
                                128 * 1024,
                            )
                            .unwrap();
                            peer.send(Message::Binary(credit.into())).await.unwrap();
                        }
                        DataFrameKind::End => saw_end = true,
                        _ => {}
                    }
                }
                Message::Ping(nonce) => peer.send(Message::Pong(nonce)).await.unwrap(),
                Message::Pong(_) => {}
                other => panic!("unexpected frame after Pong release: {other:?}"),
            }
        }
        assert_eq!(received_payload, total_bytes);

        stop.send_replace(true);
        assert_eq!(
            tokio::time::timeout(Duration::from_secs(4), serving)
                .await
                .unwrap()
                .unwrap(),
            Ok(())
        );
    }
}
