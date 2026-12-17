use std::{
    collections::HashMap,
    convert::Infallible,
    future::Future,
    io::{self, BufReader, IoSlice},
    pin::Pin,
    sync::{Arc, Mutex, PoisonError},
    task::{Context, Poll},
    time::Duration,
};

use bytes::Bytes;
use futures_util::stream;
use http_body_util::{BodyExt, Full, StreamBody, combinators::BoxBody};
use hyper::{
    Method, Request, Response, StatusCode,
    body::{Body, Frame, Incoming, SizeHint},
    header::{self, HeaderName, HeaderValue},
    server::conn::http1,
    service::service_fn,
};
use hyper_util::rt::{TokioIo, TokioTimer};
use tokio::{
    io::{AsyncRead, AsyncWrite, ReadBuf},
    net::TcpListener,
    sync::{OwnedSemaphorePermit, Semaphore, mpsc},
    task::JoinSet,
    time::{Instant, MissedTickBehavior, Sleep, timeout, timeout_at},
};
use tokio_rustls::{TlsAcceptor, rustls};

use crate::{
    config::{Config, HttpConfig},
    daemon::{Carrier, Daemon, ResponseHandoff},
    eip::{DataFrame, DataFrameKind, DataResetStatus},
};

const METRICS_PATH: &str = "/metrics";
const CONTROL_PATH: &str = "/eip/control";
const TRANSFER_PATH: &str = "/eip/transfer";
const SESSION_HEADER: HeaderName = HeaderName::from_static("eip-session");
const TRANSFER_HANDLE_HEADER: HeaderName = HeaderName::from_static("eip-transfer-handle");
const TRANSFER_DIRECTION_HEADER: HeaderName = HeaderName::from_static("eip-transfer-direction");
const JSON_CONTENT_TYPE: &str = "application/json";
const BINARY_CONTENT_TYPE: &str = "application/octet-stream";
const MAX_HTTP_CONNECTIONS: usize = 256;
// Streaming attachments must leave room for new control and DELETE connections.
const MAX_HTTP_STREAMS: usize = MAX_HTTP_CONNECTIONS - 32;
const HTTP_HEADER_TIMEOUT: Duration = Duration::from_secs(10);
const HTTP_BODY_TIMEOUT: Duration = Duration::from_secs(10);
const HTTP_WRITE_IDLE_TIMEOUT: Duration = Duration::from_secs(30);
const TLS_HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(10);
const SESSION_DRAIN_TIMEOUT: Duration = Duration::from_secs(1);
const TRANSFER_WAIT_TIMEOUT: Duration = Duration::from_secs(30);

type HttpBody = BoxBody<Bytes, io::Error>;
type HttpResponse = Response<HttpBody>;

struct ControlResponseBody {
    payload: Option<Bytes>,
    handoff: Option<ResponseHandoff>,
}

impl Body for ControlResponseBody {
    type Data = Bytes;
    type Error = io::Error;

    fn poll_frame(
        self: Pin<&mut Self>,
        _context: &mut Context<'_>,
    ) -> Poll<Option<Result<Frame<Self::Data>, Self::Error>>> {
        let this = self.get_mut();
        let Some(payload) = this.payload.take() else {
            return Poll::Ready(None);
        };
        if let Some(handoff) = this.handoff.take() {
            handoff.complete();
        }
        Poll::Ready(Some(Ok(Frame::data(payload))))
    }

    fn size_hint(&self) -> SizeHint {
        let mut hint = SizeHint::new();
        let size = self.payload.as_ref().map_or(0, Bytes::len) as u64;
        hint.set_exact(size);
        hint
    }
}

type TransferKey = (String, String);
// A disabled sender still owns its key until the attachment finishes or resets.
type TransferRoutes = Mutex<HashMap<TransferKey, Option<mpsc::Sender<DataFrame>>>>;

struct TransferRoute {
    state: Arc<HttpState>,
    key: Option<TransferKey>,
    offset: u64,
    permit: Option<OwnedSemaphorePermit>,
}

impl TransferRoute {
    fn register(
        state: Arc<HttpState>,
        key: TransferKey,
        permit: OwnedSemaphorePermit,
    ) -> Option<(Self, mpsc::Receiver<DataFrame>)> {
        let (tx, rx) = mpsc::channel(crate::transfer::TRANSFER_ROUTE_FRAMES);
        {
            let mut routes = state.routes.lock().unwrap_or_else(PoisonError::into_inner);
            match routes.entry(key.clone()) {
                std::collections::hash_map::Entry::Occupied(_) => return None,
                std::collections::hash_map::Entry::Vacant(route) => route.insert(Some(tx)),
            };
        }
        Some((
            Self {
                state,
                key: Some(key),
                offset: 0,
                permit: Some(permit),
            },
            rx,
        ))
    }

    fn finish(&mut self) {
        if let Some(key) = self.key.take() {
            self.state.remove_route(&key);
        }
    }
}

impl Drop for TransferRoute {
    fn drop(&mut self) {
        let Some(key) = self.key.take() else { return };
        let state = self.state.clone();
        let offset = self.offset;
        let permit = self.permit.take();
        tokio::spawn(async move {
            let _permit = permit;
            let _ = timeout(
                TRANSFER_WAIT_TIMEOUT,
                reset_http_transfer(&state.daemon, &state.carrier, &key.0, &key.1, offset),
            )
            .await;
            state.remove_route(&key);
        });
    }
}

struct ReaderBodyState {
    receiver: mpsc::Receiver<DataFrame>,
    route: TransferRoute,
    route_changed: tokio::sync::watch::Receiver<()>,
}

struct HttpState {
    daemon: Arc<Daemon>,
    credential: Vec<u8>,
    max_request_bytes: usize,
    max_response_bytes: usize,
    max_transfer_bytes: u64,
    max_transfer_chunk_bytes: usize,
    transfer_timeout: Duration,
    control_admission: Arc<Semaphore>,
    transfer_admission: Arc<Semaphore>,
    carrier: Arc<Carrier>,
    routes: Arc<TransferRoutes>,
}

impl HttpState {
    fn remove_route(&self, key: &TransferKey) {
        self.routes
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .remove(key);
    }
}

pub(crate) async fn serve(
    daemon: Arc<Daemon>,
    config: &Config,
    http: &HttpConfig,
) -> io::Result<()> {
    let credential = read_credential(&http.credential_file).await?;
    let listener = TcpListener::bind(http.bind).await?;
    let tls = build_tls_acceptor(http)?;
    let routes = Arc::new(TransferRoutes::default());
    let (data_tx, mut data_rx) = mpsc::channel::<DataFrame>(128);
    let carrier = daemon.http_carrier(data_tx);
    let state = Arc::new(HttpState {
        daemon: Arc::clone(&daemon),
        credential,
        max_request_bytes: usize::try_from(config.limits.max_request_bytes)
            .map_err(|_| invalid_data("max_request_bytes does not fit this platform"))?,
        max_response_bytes: usize::try_from(config.limits.max_response_bytes)
            .map_err(|_| invalid_data("max_response_bytes does not fit this platform"))?,
        max_transfer_bytes: config.limits.max_staged_file_bytes,
        max_transfer_chunk_bytes: usize::try_from(config.limits.max_transfer_frame_bytes)
            .map_err(|_| invalid_data("max_transfer_frame_bytes does not fit this platform"))?
            .saturating_sub(1024)
            .max(1),
        transfer_timeout: Duration::from_millis(config.limits.max_file_transfer_duration_ms),
        control_admission: Arc::new(Semaphore::new(
            usize::try_from(config.limits.max_device_concurrent_operations).map_err(|_| {
                invalid_data("max_device_concurrent_operations does not fit this platform")
            })?,
        )),
        transfer_admission: Arc::new(Semaphore::new(
            usize::try_from(config.limits.max_device_file_transfers)
                .unwrap_or(usize::MAX)
                .min(MAX_HTTP_STREAMS),
        )),
        carrier,
        routes,
    });
    let dispatcher_routes = state.routes.clone();
    let dispatcher = tokio::spawn(async move {
        while let Some(frame) = data_rx.recv().await {
            let key = (frame.session_id.clone(), frame.handle.clone());
            let mut routes = dispatcher_routes
                .lock()
                .unwrap_or_else(PoisonError::into_inner);
            if let Some(route) = routes.get_mut(&key)
                && let Some(sender) = route
                && sender.try_send(frame).is_err()
            {
                // Wake the owning HTTP attachment; its guard handles reset and removal.
                *route = None;
            }
        }
    });
    let maintenance = tokio::spawn({
        let daemon = daemon.clone();
        async move {
            let mut interval = tokio::time::interval(Duration::from_secs(1));
            interval.set_missed_tick_behavior(MissedTickBehavior::Skip);
            loop {
                interval.tick().await;
                daemon.maintenance().await;
            }
        }
    });
    let mut shutdown = std::pin::pin!(crate::shutdown::wait(config.supervised));
    let mut connections = JoinSet::new();
    let outcome = loop {
        tokio::select! {
            biased;
            signal = &mut shutdown => break signal,
            _ = connections.join_next(), if !connections.is_empty() => {},
            accepted = listener.accept(), if connections.len() < MAX_HTTP_CONNECTIONS => {
                let (stream, _) = match accepted {
                    Ok(accepted) => accepted,
                    Err(error) => break Err(error),
                };
                if stream.set_nodelay(true).is_err() {
                    continue;
                }
                let state = Arc::clone(&state);
                let tls = tls.clone();
                let connection = state.daemon.connection_guard();
                connections.spawn(async move {
                    let _connection = connection;
                    let stream = WriteIdle::new(stream, HTTP_WRITE_IDLE_TIMEOUT);
                    let result = match tls {
                        Some(acceptor) => match timeout(TLS_HANDSHAKE_TIMEOUT, acceptor.accept(stream)).await {
                            Ok(Ok(stream)) => serve_connection(stream, state).await,
                            Ok(Err(_)) | Err(_) => Ok(()),
                        },
                        None => serve_connection(stream, state).await,
                    };
                    if let Err(error) = result {
                        let record = serde_json::json!({
                            "level": "warning",
                            "event": "a13n-envd.http.connection_failed",
                            "message": error.to_string(),
                        });
                        eprintln!("{record}");
                    }
                });
            }
        }
    };
    // Fence this transport before closing any Session; supervise all shutdown
    // work under one absolute deadline, even if a Session spends its full budget.
    let deadline = Instant::now() + SESSION_DRAIN_TIMEOUT;
    state.carrier.close();
    drop(listener);
    maintenance.abort();
    dispatcher.abort();
    connections.abort_all();
    let drained = timeout_at(deadline, async {
        let (drained, _, _, ()) = tokio::join!(
            daemon.drain(deadline.saturating_duration_since(Instant::now())),
            maintenance,
            dispatcher,
            async { while connections.join_next().await.is_some() {} },
        );
        drained
    })
    .await;
    outcome?;
    if !matches!(drained, Ok(true)) {
        return Err(io::Error::new(
            io::ErrorKind::TimedOut,
            "HTTP generation drain exceeded its deadline",
        ));
    }
    Ok(())
}

/// Bounds outbound socket backpressure independently of response-body polling.
struct WriteIdle<I> {
    stream: I,
    budget: Duration,
    pending: Option<Pin<Box<Sleep>>>,
}

impl<I> WriteIdle<I> {
    fn new(stream: I, budget: Duration) -> Self {
        Self {
            stream,
            budget,
            pending: None,
        }
    }

    fn progress<T>(
        &mut self,
        cx: &mut Context<'_>,
        result: Poll<io::Result<T>>,
    ) -> Poll<io::Result<T>> {
        if result.is_ready() {
            self.pending = None;
            return result;
        }
        let deadline = self
            .pending
            .get_or_insert_with(|| Box::pin(tokio::time::sleep(self.budget)));
        if deadline.as_mut().poll(cx).is_ready() {
            Poll::Ready(Err(io::Error::new(
                io::ErrorKind::TimedOut,
                "HTTP write made no progress",
            )))
        } else {
            Poll::Pending
        }
    }
}

impl<I: AsyncRead + Unpin> AsyncRead for WriteIdle<I> {
    fn poll_read(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        Pin::new(&mut self.stream).poll_read(cx, buf)
    }
}

impl<I: AsyncWrite + Unpin> AsyncWrite for WriteIdle<I> {
    fn poll_write(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &[u8],
    ) -> Poll<io::Result<usize>> {
        let result = Pin::new(&mut self.stream).poll_write(cx, buf);
        self.progress(cx, result)
    }

    fn poll_write_vectored(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        bufs: &[IoSlice<'_>],
    ) -> Poll<io::Result<usize>> {
        let result = Pin::new(&mut self.stream).poll_write_vectored(cx, bufs);
        self.progress(cx, result)
    }

    fn is_write_vectored(&self) -> bool {
        self.stream.is_write_vectored()
    }

    fn poll_flush(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let result = Pin::new(&mut self.stream).poll_flush(cx);
        self.progress(cx, result)
    }

    fn poll_shutdown(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let result = Pin::new(&mut self.stream).poll_shutdown(cx);
        self.progress(cx, result)
    }
}

async fn serve_connection<I>(stream: I, state: Arc<HttpState>) -> io::Result<()>
where
    I: AsyncRead + AsyncWrite + Unpin + Send + 'static,
{
    http1::Builder::new()
        .timer(TokioTimer::new())
        .header_read_timeout(HTTP_HEADER_TIMEOUT)
        .serve_connection(
            TokioIo::new(stream),
            service_fn(move |request| {
                let state = Arc::clone(&state);
                async move { Ok::<_, Infallible>(route(request, state).await) }
            }),
        )
        .await
        .map_err(|error| io::Error::other(format!("HTTP connection failed: {error}")))
}

async fn route(request: Request<Incoming>, state: Arc<HttpState>) -> HttpResponse {
    let metrics_request = request.uri().path() == METRICS_PATH;
    if (metrics_request && request.method() != Method::GET)
        || (!metrics_request
            && request.method() != Method::POST
            && !(matches!(*request.method(), Method::GET | Method::DELETE)
                && request.uri().path() == TRANSFER_PATH))
    {
        return empty_response(StatusCode::METHOD_NOT_ALLOWED);
    }
    if request.uri().query().is_some() {
        return empty_response(StatusCode::BAD_REQUEST);
    }
    if !authorized(request.headers(), &state.credential) {
        return empty_response(StatusCode::UNAUTHORIZED);
    }
    if request.headers().contains_key(header::COOKIE)
        || request.headers().contains_key(header::CONTENT_ENCODING)
    {
        return empty_response(StatusCode::BAD_REQUEST);
    }
    match request.uri().path() {
        METRICS_PATH => metrics(&state.daemon),
        CONTROL_PATH => control(request, state).await,
        TRANSFER_PATH => transfer(request, state).await,
        _ => empty_response(StatusCode::NOT_FOUND),
    }
}

async fn control(request: Request<Incoming>, state: Arc<HttpState>) -> HttpResponse {
    let Ok(body_permit) = Arc::clone(&state.control_admission).try_acquire_owned() else {
        return empty_response(StatusCode::TOO_MANY_REQUESTS);
    };
    if !content_type_is(request.headers(), JSON_CONTENT_TYPE)
        || request.headers().contains_key(&TRANSFER_HANDLE_HEADER)
        || request.headers().contains_key(&TRANSFER_DIRECTION_HEADER)
    {
        return empty_response(StatusCode::UNSUPPORTED_MEDIA_TYPE);
    }
    if request.headers().contains_key(&SESSION_HEADER) {
        return empty_response(StatusCode::BAD_REQUEST);
    }
    let body = match read_body_before(
        request.into_body(),
        state.max_request_bytes,
        Instant::now() + HTTP_BODY_TIMEOUT,
    )
    .await
    {
        Ok(body) => body,
        Err(status) => return empty_response(status),
    };
    let payload = match String::from_utf8(body) {
        Ok(payload) => payload,
        Err(_) => return empty_response(StatusCode::BAD_REQUEST),
    };

    drop(body_permit);
    let Some(_permit) = state.daemon.admit_payload(&payload) else {
        return empty_response(StatusCode::TOO_MANY_REQUESTS);
    };
    let response = state
        .daemon
        .handle_payload_for_carrier(&state.carrier, &payload)
        .await;
    let (payload, handoff) = response.into_parts();
    if payload.len() > state.max_response_bytes {
        return empty_response(StatusCode::INTERNAL_SERVER_ERROR);
    }
    control_response(payload, handoff)
}

async fn transfer(request: Request<Incoming>, state: Arc<HttpState>) -> HttpResponse {
    let resetting = request.method() == Method::DELETE;
    // Cleanup must remain admissible when all streaming slots are occupied.
    let admission = if resetting {
        &state.control_admission
    } else {
        &state.transfer_admission
    };
    let Ok(permit) = Arc::clone(admission).try_acquire_owned() else {
        return empty_response(StatusCode::TOO_MANY_REQUESTS);
    };
    if !content_type_is(request.headers(), BINARY_CONTENT_TYPE) {
        return empty_response(StatusCode::UNSUPPORTED_MEDIA_TYPE);
    }
    let Some(selector) = header_text(request.headers(), &SESSION_HEADER) else {
        return empty_response(StatusCode::CONFLICT);
    };
    let Some(handle) = header_text(request.headers(), &TRANSFER_HANDLE_HEADER).map(str::to_owned)
    else {
        return empty_response(StatusCode::BAD_REQUEST);
    };
    let Some(direction) = header_text(request.headers(), &TRANSFER_DIRECTION_HEADER) else {
        return empty_response(StatusCode::BAD_REQUEST);
    };
    if request.method() == Method::GET && direction != "read" {
        return empty_response(StatusCode::METHOD_NOT_ALLOWED);
    }
    if !matches!(direction, "read" | "write") {
        return empty_response(StatusCode::BAD_REQUEST);
    }
    let selector = selector.to_owned();
    let reading = direction == "read";
    if handle.is_empty() || handle.len() > 512 {
        return empty_response(StatusCode::BAD_REQUEST);
    }

    if resetting {
        let deadline = Instant::now() + TRANSFER_WAIT_TIMEOUT;
        if let Err(status) = require_empty_body(request.into_body(), HTTP_BODY_TIMEOUT).await {
            return empty_response(status);
        }
        // Native cleanup retains admission even if the HTTP waiter disconnects.
        let cleanup = tokio::spawn(async move {
            let _permit = permit;
            state
                .daemon
                .delete_transfer(&state.carrier, selector, handle)
                .await
        });
        return empty_response(match timeout_at(deadline, cleanup).await {
            Ok(Ok(Ok(()))) => StatusCode::NO_CONTENT,
            Ok(Ok(Err(_))) => StatusCode::CONFLICT,
            Ok(Err(_)) => StatusCode::INTERNAL_SERVER_ERROR,
            Err(_) => StatusCode::GATEWAY_TIMEOUT,
        });
    }
    let body = request.into_body();
    // Validate a read's empty request body before owning its transfer key.
    // An invalid body must not reset another attachment.
    if reading {
        if let Err(status) = require_empty_body(body, HTTP_BODY_TIMEOUT).await {
            return empty_response(status);
        }
        let Some((route, rx)) = TransferRoute::register(state, (selector, handle), permit) else {
            return empty_response(StatusCode::CONFLICT);
        };
        reader_transfer(route, rx).await
    } else {
        let Some((route, rx)) = TransferRoute::register(state, (selector, handle), permit) else {
            return empty_response(StatusCode::CONFLICT);
        };
        writer_transfer(body, route, rx).await
    }
}

async fn reader_transfer(route: TransferRoute, mut rx: mpsc::Receiver<DataFrame>) -> HttpResponse {
    let state = &route.state;
    let (session_id, handle) = route.key.as_ref().expect("registered transfer");
    let Ok(route_changed) = state
        .daemon
        .subscribe_transfer_route(&state.carrier, session_id)
    else {
        return empty_response(StatusCode::CONFLICT);
    };
    let attached = state
        .daemon
        .handle_data_frame(
            &state.carrier,
            DataFrame {
                session_id: session_id.clone(),
                kind: DataFrameKind::Attach,
                handle: handle.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            },
        )
        .await;
    if attached.is_err() {
        return empty_response(StatusCode::CONFLICT);
    }
    match timeout(TRANSFER_WAIT_TIMEOUT, rx.recv()).await {
        Ok(Some(frame)) if frame.kind == DataFrameKind::Attached => {}
        _ => {
            return empty_response(StatusCode::CONFLICT);
        }
    }
    let chunks = stream::unfold(
        ReaderBodyState {
            receiver: rx,
            route,
            route_changed,
        },
        |mut transfer| async move {
            let Some((session_id, handle)) = &transfer.route.key else {
                return None;
            };
            let state = &transfer.route.state;
            if transfer.route.offset > 0
                && state
                    .daemon
                    .handle_data_frame(
                        &state.carrier,
                        DataFrame {
                            session_id: session_id.clone(),
                            kind: DataFrameKind::Credit,
                            handle: handle.clone(),
                            offset: transfer.route.offset,
                            payload: Vec::new(),
                            reset_status: None,
                        },
                    )
                    .await
                    .is_err()
            {
                return Some((Err(io::Error::other("EIP reader credit failed")), transfer));
            }
            let message = tokio::select! {
                biased;
                _ = transfer.route_changed.changed() => Ok(None),
                result = timeout(state.transfer_timeout, transfer.receiver.recv()) => result,
            };
            match message {
                Ok(Some(frame)) if frame.kind == DataFrameKind::Chunk => {
                    transfer.route.offset = frame.offset.saturating_add(frame.payload.len() as u64);
                    Some((
                        Ok::<_, io::Error>(Frame::data(Bytes::from(frame.payload))),
                        transfer,
                    ))
                }
                Ok(Some(frame)) if frame.kind == DataFrameKind::End => {
                    transfer.route.finish();
                    None
                }
                Ok(Some(_)) | Ok(None) | Err(_) => Some((
                    Err(io::Error::new(
                        io::ErrorKind::InvalidData,
                        "EIP reader transfer reset",
                    )),
                    transfer,
                )),
            }
        },
    );
    let body = BodyExt::boxed(StreamBody::new(chunks));
    response_with_body(StatusCode::OK, BINARY_CONTENT_TYPE, body)
}

async fn writer_transfer(
    mut body: Incoming,
    mut route: TransferRoute,
    mut rx: mpsc::Receiver<DataFrame>,
) -> HttpResponse {
    let state = &route.state;
    let (session_id, handle) = route.key.as_ref().expect("registered transfer");
    if state
        .daemon
        .handle_data_frame(
            &state.carrier,
            DataFrame {
                session_id: session_id.clone(),
                kind: DataFrameKind::Attach,
                handle: handle.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            },
        )
        .await
        .is_err()
    {
        return empty_response(StatusCode::CONFLICT);
    }
    match timeout(TRANSFER_WAIT_TIMEOUT, rx.recv()).await {
        Ok(Some(frame)) if frame.kind == DataFrameKind::Attached => {}
        _ => {
            return empty_response(StatusCode::CONFLICT);
        }
    }
    let mut offset = 0_u64;
    loop {
        let next_frame = match timeout(state.transfer_timeout, body.frame()).await {
            Ok(next_frame) => next_frame,
            Err(_) => {
                return empty_response(StatusCode::REQUEST_TIMEOUT);
            }
        };
        let Some(frame) = next_frame else {
            break;
        };
        let frame = match frame {
            Ok(frame) => frame,
            Err(_) => {
                return empty_response(StatusCode::BAD_REQUEST);
            }
        };
        let Ok(data) = frame.into_data() else {
            continue;
        };
        let next = offset.saturating_add(data.len() as u64);
        if next > state.max_transfer_bytes {
            return empty_response(StatusCode::PAYLOAD_TOO_LARGE);
        }
        for chunk in data.chunks(state.max_transfer_chunk_bytes) {
            if let Err(error) = state
                .daemon
                .handle_data_frame(
                    &state.carrier,
                    DataFrame {
                        session_id: session_id.clone(),
                        kind: DataFrameKind::Chunk,
                        handle: handle.clone(),
                        offset,
                        payload: chunk.to_vec(),
                        reset_status: None,
                    },
                )
                .await
            {
                return empty_response(match error {
                    crate::transfer::TransferError::Source => {
                        // Finish bounded HTTP framing before replying. Dropping an
                        // unread upload can reset a reused connection and race the
                        // requester's subsequent file.abort_writer control request.
                        match timeout(
                            state.transfer_timeout,
                            discard_body_bounded(body, state.max_transfer_bytes - next),
                        )
                        .await
                        {
                            Ok(Ok(())) => StatusCode::INTERNAL_SERVER_ERROR,
                            Ok(Err(status)) => status,
                            Err(_) => StatusCode::REQUEST_TIMEOUT,
                        }
                    }
                    _ => StatusCode::CONFLICT,
                });
            }
            offset += chunk.len() as u64;
            route.offset = offset;
            match timeout(state.transfer_timeout, rx.recv()).await {
                Ok(Some(frame))
                    if frame.kind == DataFrameKind::Credit && frame.offset == offset => {}
                _ => {
                    return empty_response(StatusCode::CONFLICT);
                }
            }
        }
    }
    if state
        .daemon
        .handle_data_frame(
            &state.carrier,
            DataFrame {
                session_id: session_id.clone(),
                kind: DataFrameKind::End,
                handle: handle.clone(),
                offset,
                payload: Vec::new(),
                reset_status: None,
            },
        )
        .await
        .is_err()
    {
        return empty_response(StatusCode::CONFLICT);
    }
    let status = match timeout(TRANSFER_WAIT_TIMEOUT, rx.recv()).await {
        Ok(Some(frame)) if frame.kind == DataFrameKind::EndAck && frame.offset == offset => {
            route.finish();
            StatusCode::NO_CONTENT
        }
        _ => StatusCode::CONFLICT,
    };

    empty_response(status)
}

async fn reset_http_transfer(
    daemon: &Daemon,
    carrier: &Carrier,
    session_id: &str,
    handle: &str,
    offset: u64,
) {
    let _ = daemon
        .handle_data_frame(
            carrier,
            DataFrame {
                session_id: session_id.to_owned(),
                kind: DataFrameKind::Reset,
                handle: handle.to_owned(),
                offset,
                payload: Vec::new(),
                reset_status: Some(DataResetStatus::Cancelled),
            },
        )
        .await;
}

async fn discard_body_bounded(mut body: Incoming, mut remaining: u64) -> Result<(), StatusCode> {
    while let Some(frame) = body.frame().await {
        let frame = frame.map_err(|_| StatusCode::BAD_REQUEST)?;
        if let Ok(data) = frame.into_data() {
            remaining = remaining
                .checked_sub(data.len() as u64)
                .ok_or(StatusCode::PAYLOAD_TOO_LARGE)?;
        }
    }
    Ok(())
}

async fn require_empty_body(body: Incoming, budget: Duration) -> Result<(), StatusCode> {
    match read_body_before(body, 0, Instant::now() + budget).await {
        Ok(_) => Ok(()),
        Err(StatusCode::REQUEST_TIMEOUT) => Err(StatusCode::REQUEST_TIMEOUT),
        Err(_) => Err(StatusCode::BAD_REQUEST),
    }
}

async fn read_body_before(
    body: Incoming,
    maximum: usize,
    deadline: Instant,
) -> Result<Vec<u8>, StatusCode> {
    timeout_at(deadline, read_body_bounded(body, maximum))
        .await
        .map_err(|_| StatusCode::REQUEST_TIMEOUT)?
}

async fn read_body_bounded(mut body: Incoming, maximum: usize) -> Result<Vec<u8>, StatusCode> {
    let mut output = Vec::new();
    while let Some(frame) = body.frame().await {
        let frame = frame.map_err(|_| StatusCode::BAD_REQUEST)?;
        let Ok(data) = frame.into_data() else {
            continue;
        };
        if output.len().saturating_add(data.len()) > maximum {
            return Err(StatusCode::PAYLOAD_TOO_LARGE);
        }
        output.extend_from_slice(&data);
    }
    Ok(output)
}

pub(crate) fn authorized(headers: &hyper::HeaderMap, credential: &[u8]) -> bool {
    let Some(value) = headers.get(header::AUTHORIZATION) else {
        return false;
    };
    let Ok(value) = value.to_str() else {
        return false;
    };
    let Some(token) = value.strip_prefix("Bearer ") else {
        return false;
    };
    secure_equal(token.as_bytes(), credential)
}

fn secure_equal(left: &[u8], right: &[u8]) -> bool {
    let mut difference = left.len() ^ right.len();
    for index in 0..left.len().max(right.len()) {
        difference |= usize::from(
            left.get(index).copied().unwrap_or(0) ^ right.get(index).copied().unwrap_or(0),
        );
    }
    difference == 0
}

fn content_type_is(headers: &hyper::HeaderMap, expected: &str) -> bool {
    headers
        .get(header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .is_some_and(|value| value.eq_ignore_ascii_case(expected))
}

fn header_text<'a>(headers: &'a hyper::HeaderMap, name: &HeaderName) -> Option<&'a str> {
    headers.get(name)?.to_str().ok()
}

fn metrics(daemon: &Daemon) -> HttpResponse {
    let Some(report) = daemon.metrics_report() else {
        return empty_response(StatusCode::NOT_FOUND);
    };
    response_with_body(
        StatusCode::OK,
        "text/plain; version=0.0.4; charset=utf-8",
        Full::new(Bytes::from(crate::monitoring::prometheus::encode(&report)))
            .map_err(infallible_to_io)
            .boxed(),
    )
}

fn empty_response(status: StatusCode) -> HttpResponse {
    response_with_body(
        status,
        BINARY_CONTENT_TYPE,
        Full::new(Bytes::new()).map_err(infallible_to_io).boxed(),
    )
}

fn control_response(payload: Vec<u8>, handoff: Option<ResponseHandoff>) -> HttpResponse {
    response_with_body(
        StatusCode::OK,
        JSON_CONTENT_TYPE,
        ControlResponseBody {
            payload: Some(Bytes::from(payload)),
            handoff,
        }
        .boxed(),
    )
}

fn response_with_body(status: StatusCode, content_type: &str, body: HttpBody) -> HttpResponse {
    let mut response = Response::new(body);
    *response.status_mut() = status;
    response.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_str(content_type).expect("static content type is valid"),
    );
    response
        .headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    response
}

fn infallible_to_io(error: Infallible) -> io::Error {
    match error {}
}

pub(crate) fn build_tls_acceptor(http: &HttpConfig) -> io::Result<Option<TlsAcceptor>> {
    let (Some(certificate), Some(private_key)) =
        (&http.tls_certificate_file, &http.tls_private_key_file)
    else {
        return Ok(None);
    };
    let mut certificate_reader = BufReader::new(std::fs::File::open(certificate)?);
    let certificates = rustls_pemfile::certs(&mut certificate_reader)
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| invalid_data("invalid HTTP TLS certificate file"))?;
    let mut key_reader = BufReader::new(std::fs::File::open(private_key)?);
    let key = rustls_pemfile::private_key(&mut key_reader)
        .map_err(|_| invalid_data("invalid HTTP TLS private key file"))?
        .ok_or_else(|| invalid_data("HTTP TLS private key file contains no key"))?;
    let server = rustls::ServerConfig::builder_with_provider(Arc::new(
        rustls::crypto::ring::default_provider(),
    ))
    .with_safe_default_protocol_versions()
    .map_err(io::Error::other)?
    .with_no_client_auth()
    .with_single_cert(certificates, key)
    .map_err(|_| invalid_data("HTTP TLS certificate and private key do not match"))?;
    Ok(Some(TlsAcceptor::from(Arc::new(server))))
}

fn invalid_data(message: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message)
}

pub(crate) async fn read_credential(path: &std::path::Path) -> io::Result<Vec<u8>> {
    let mut bytes = tokio::fs::read(path).await?;
    if bytes.ends_with(b"\r\n") {
        bytes.truncate(bytes.len() - 2);
    } else if bytes.ends_with(b"\n") {
        bytes.truncate(bytes.len() - 1);
    }
    if bytes.is_empty()
        || bytes.len() > 8 * 1024
        || bytes
            .iter()
            .any(|byte| byte.is_ascii_whitespace() || byte.is_ascii_control())
    {
        return Err(invalid_data("invalid HTTP attachment credential"));
    }
    Ok(bytes)
}

#[cfg(test)]
mod tests {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    use super::*;

    #[tokio::test]
    async fn unfinished_empty_body_is_timed_out_without_accepting_nonempty_bodies() {
        for (body, status) in [("", "408"), ("x", "400")] {
            let (mut client, server) = tokio::io::duplex(1024);
            let server = tokio::spawn(async move {
                let connection = http1::Builder::new().serve_connection(
                    TokioIo::new(server),
                    service_fn(|request: Request<Incoming>| async {
                        let status =
                            require_empty_body(request.into_body(), Duration::from_millis(25))
                                .await
                                .err()
                                .unwrap_or(StatusCode::NO_CONTENT);
                        Ok::<_, Infallible>(empty_response(status))
                    }),
                );
                let _ = connection.await;
            });
            client.write_all(format!("DELETE /eip/transfer HTTP/1.1\r\nHost: example\r\nContent-Length: 1\r\nConnection: close\r\n\r\n{body}").as_bytes()).await.unwrap();
            let mut status_line = [0; 13];
            timeout(Duration::from_secs(2), client.read_exact(&mut status_line))
                .await
                .unwrap()
                .unwrap();
            assert_eq!(&status_line[..12], format!("HTTP/1.1 {status}").as_bytes());
            drop(client);
            server.await.unwrap();
        }
    }

    fn test_route_state() -> Arc<HttpState> {
        let daemon = Arc::new(Daemon::new(&Config::for_test("http-route")).unwrap());
        let (tx, _carrier_rx) = mpsc::channel(4);
        let carrier = daemon.http_carrier(tx);
        let admission = Arc::new(Semaphore::new(1));
        Arc::new(HttpState {
            daemon,
            carrier,
            credential: Vec::new(),
            max_request_bytes: 0,
            max_response_bytes: 0,
            max_transfer_bytes: 0,
            max_transfer_chunk_bytes: 0,
            transfer_timeout: Duration::from_secs(1),
            control_admission: admission.clone(),
            transfer_admission: admission,
            routes: Arc::default(),
        })
    }

    #[tokio::test(start_paused = true)]
    async fn write_idle_budget_renews_with_progress() {
        let budget = Duration::from_secs(2);
        let (server, mut client) = tokio::io::duplex(1);
        let mut stream = WriteIdle::new(server, budget);
        let writer = tokio::spawn(async move { stream.write_all(b"abcd").await });
        let started = Instant::now();
        for expected in b"abcd" {
            tokio::time::sleep(budget / 2).await;
            assert_eq!(client.read_u8().await.unwrap(), *expected);
        }
        assert!(started.elapsed() > budget);
        writer.await.unwrap().unwrap();
    }

    #[tokio::test]
    async fn stalled_download_drops_route_and_releases_streaming_slot() {
        let state = test_route_state();
        let admission = state.transfer_admission.clone();
        let key = ("missing-selector".to_owned(), "missing-handle".to_owned());
        let permit = admission.clone().try_acquire_owned().unwrap();
        let (route, _rx) = TransferRoute::register(state.clone(), key.clone(), permit).unwrap();
        let route = Mutex::new(Some(route));
        let (mut client, server) = tokio::io::duplex(64);
        let server = tokio::spawn(async move {
            http1::Builder::new()
                .serve_connection(
                    TokioIo::new(WriteIdle::new(server, Duration::from_millis(25))),
                    service_fn(move |_: Request<Incoming>| {
                        let route = route.lock().unwrap().take().expect("one HTTP request");
                        async move {
                            let stream = stream::unfold(route, |route| async {
                                let chunk = Frame::data(Bytes::from_static(&[b'x'; 4096]));
                                Some((Ok::<_, io::Error>(chunk), route))
                            });
                            Ok::<_, Infallible>(response_with_body(
                                StatusCode::OK,
                                BINARY_CONTENT_TYPE,
                                StreamBody::new(stream).boxed(),
                            ))
                        }
                    }),
                )
                .await
        });
        client
            .write_all(b"GET /eip/transfer HTTP/1.1\r\nHost: example\r\n\r\n")
            .await
            .unwrap();
        // Keep the peer connected without reading. Hyper cannot advance its body.
        let _released = timeout(Duration::from_secs(2), admission.acquire())
            .await
            .expect("stalled client must not hold streaming admission")
            .unwrap();
        assert!(!state.routes.lock().unwrap().contains_key(&key));
        assert!(server.await.unwrap().is_err());
        drop(client);
    }

    #[tokio::test]
    async fn dropped_transfer_route_releases_key_and_admission() {
        let state = test_route_state();
        let admission = state.transfer_admission.clone();
        let key = ("missing-selector".to_owned(), "missing-handle".to_owned());
        let permit = admission.clone().try_acquire_owned().unwrap();
        let (route, _rx) = TransferRoute::register(state.clone(), key.clone(), permit).unwrap();
        assert!(state.routes.lock().unwrap().contains_key(&key));
        drop(route);
        let _permit = timeout(Duration::from_secs(1), admission.acquire())
            .await
            .unwrap()
            .unwrap();
        assert!(!state.routes.lock().unwrap().contains_key(&key));
    }
}
