//! The browser data plane: one local CDP message per bounded binary chunk sequence.
use std::{
    sync::{
        Arc,
        atomic::{AtomicU64, Ordering},
    },
    time::Duration,
};

use futures_util::{Sink, SinkExt, Stream, StreamExt};
use tokio::{
    net::TcpStream,
    sync::{Mutex, watch},
    time::{Instant, timeout, timeout_at},
};
use tokio_tungstenite::{
    Connector, MaybeTlsStream, WebSocketStream, connect_async_tls_with_config,
    tungstenite::{
        Error, Message,
        http::{HeaderValue, header},
        protocol::{CloseFrame, WebSocketConfig, frame::coding::CloseCode},
    },
};

use super::local;
use crate::{config::ReverseWebSocketConfig, eip::BrowserReason as Reason};

const SUBPROTOCOL: &str = "a13n.cdp.v1";
const TOKEN_HEADER: &str = "x-a13n-tunnel-token";
const END: u8 = 1;
const FRAME_LIMIT: usize = 256 * 1024;
const PAYLOAD_LIMIT: usize = FRAME_LIMIT - 1;
pub(super) const MESSAGE_LIMIT: usize = 32 * 1024 * 1024;
const UPGRADE_TIMEOUT: Duration = Duration::from_secs(10);
const WRITE_TIMEOUT: Duration = Duration::from_secs(10);
const ASSEMBLY_TIMEOUT: Duration = Duration::from_secs(30);
const PING_INTERVAL: Duration = Duration::from_secs(20);
const PONG_TIMEOUT: Duration = Duration::from_secs(10);

#[derive(Debug, PartialEq, Eq)]
struct End {
    code: CloseCode,
    reason: Reason,
}

impl End {
    const PROTOCOL: Self = Self {
        code: CloseCode::Protocol,
        reason: Reason::ProtocolError,
    };
    const UTF8: Self = Self {
        code: CloseCode::Invalid,
        reason: Reason::InvalidUtf8,
    };
    const SIZE: Self = Self {
        code: CloseCode::Size,
        reason: Reason::MessageTooLarge,
    };
    const TIMEOUT: Self = Self {
        code: CloseCode::Error,
        reason: Reason::Timeout,
    };
    const FAILED: Self = Self {
        code: CloseCode::Error,
        reason: Reason::TunnelFailed,
    };
    const LOCAL_CLOSED: Self = Self {
        code: CloseCode::Normal,
        reason: Reason::LocalClosed,
    };
    const TUNNEL_CLOSED: Self = Self {
        code: CloseCode::Normal,
        reason: Reason::TunnelClosed,
    };
    const UNAUTHORIZED: Self = Self {
        code: CloseCode::Policy,
        reason: Reason::Unauthorized,
    };
}

#[derive(Default)]
struct Assembly {
    bytes: Vec<u8>,
    deadline: Option<Instant>,
}

impl Assembly {
    fn chunk(&mut self, frame: &[u8]) -> Result<Option<String>, End> {
        if self
            .deadline
            .is_some_and(|deadline| Instant::now() >= deadline)
        {
            return Err(End::TIMEOUT);
        }
        let Some((&flags, payload)) = frame.split_first() else {
            return Err(End::PROTOCOL);
        };
        if flags & !END != 0
            || payload.is_empty()
            || payload.len() > PAYLOAD_LIMIT
            || (flags == 0 && payload.len() != PAYLOAD_LIMIT)
        {
            return Err(End::PROTOCOL);
        }
        if self.bytes.len() + payload.len() > MESSAGE_LIMIT {
            return Err(End::SIZE);
        }
        self.bytes.extend_from_slice(payload);
        if flags == END {
            self.deadline = None;
            return String::from_utf8(std::mem::take(&mut self.bytes))
                .map(Some)
                .map_err(|_| End::UTF8);
        }
        self.deadline
            .get_or_insert_with(|| Instant::now() + ASSEMBLY_TIMEOUT);
        Ok(None)
    }
}

fn frames(message: &str) -> Result<impl Iterator<Item = Message> + '_, End> {
    if message.is_empty() {
        return Err(End::PROTOCOL);
    }
    if message.len() > MESSAGE_LIMIT {
        return Err(End::SIZE);
    }
    let count = message.len().div_ceil(PAYLOAD_LIMIT);
    Ok(message
        .as_bytes()
        .chunks(PAYLOAD_LIMIT)
        .enumerate()
        .map(move |(index, payload)| {
            let mut frame = Vec::with_capacity(1 + payload.len());
            frame.push(if index + 1 == count { END } else { 0 });
            frame.extend_from_slice(payload);
            Message::binary(frame)
        }))
}

pub(crate) struct Target {
    pub(crate) endpoint: String,
    pub(crate) connector: Connector,
    pub(crate) authorization: HeaderValue,
}

impl Target {
    pub(crate) fn new(
        config: &ReverseWebSocketConfig,
        connector: Connector,
        credential: &str,
    ) -> Result<Arc<Self>, ()> {
        let mut authorization =
            HeaderValue::from_str(&format!("Bearer {credential}")).map_err(|_| ())?;
        authorization.set_sensitive(true);
        Ok(Arc::new(Self {
            endpoint: config.endpoint.clone(),
            connector,
            authorization,
        }))
    }
}

pub(super) fn token(value: &str) -> Option<HeaderValue> {
    // HeaderValue alone accepts whitespace and obsolete non-ASCII bytes.
    if value.is_empty() || !value.bytes().all(|byte| byte.is_ascii_graphic()) {
        return None;
    }
    let mut header = HeaderValue::from_str(value).ok()?;
    header.set_sensitive(true);
    Some(header)
}

type HostSocket = WebSocketStream<MaybeTlsStream<TcpStream>>;

pub(super) async fn open(target: &Target, token: HeaderValue) -> Result<HostSocket, Reason> {
    let request = crate::websocket::outbound_request(
        &target.endpoint,
        target.authorization.clone(),
        SUBPROTOCOL,
    )
    .map_err(|_| Reason::TunnelFailed)?;
    let mut request = request;
    request.headers_mut().insert(TOKEN_HEADER, token);
    let config = WebSocketConfig::default()
        .max_message_size(Some(FRAME_LIMIT))
        .max_frame_size(Some(FRAME_LIMIT))
        .max_write_buffer_size(FRAME_LIMIT * 2);
    let (socket, response) = match timeout(
        UPGRADE_TIMEOUT,
        connect_async_tls_with_config(request, Some(config), false, Some(target.connector.clone())),
    )
    .await
    {
        Ok(Ok(connected)) => connected,
        Ok(Err(Error::Http(response))) if matches!(response.status().as_u16(), 401 | 403) => {
            return Err(Reason::Unauthorized);
        }
        Ok(Err(_)) => return Err(Reason::TunnelFailed),
        Err(_) => return Err(Reason::Timeout),
    };
    if response
        .headers()
        .get(header::SEC_WEBSOCKET_PROTOCOL)
        .and_then(|value| value.to_str().ok())
        != Some(SUBPROTOCOL)
        || response
            .headers()
            .contains_key(header::SEC_WEBSOCKET_EXTENSIONS)
    {
        return Err(Reason::ProtocolError);
    }
    Ok(socket)
}

pub(super) async fn relay(
    host: HostSocket,
    local: local::Socket,
    mut stop: watch::Receiver<bool>,
) -> Reason {
    let (host_out, host_in) = host.split();
    let (local_out, local_in) = local.split();
    let host_out = Mutex::new(host_out);
    let local_out = Mutex::new(local_out);
    let expected = AtomicU64::new(0);
    let (pong, observed) = watch::channel(0);
    let end = tokio::select! {
        end = host_to_local(host_in, &host_out, &local_out, &expected, pong) => end,
        end = local_to_host(local_in, &local_out, &host_out) => end,
        end = heartbeat(&host_out, &expected, observed) => end,
        _ = stop.wait_for(|stopped| *stopped) => End::TUNNEL_CLOSED,
    };
    // Both forwarding futures have stopped. Close each plane independently.
    let (mut host_out, mut local_out) = (host_out.into_inner(), local_out.into_inner());
    tokio::join!(
        close(&mut host_out, end.code),
        close(&mut local_out, CloseCode::Normal)
    );
    end.reason
}

async fn host_to_local(
    mut incoming: impl Stream<Item = Result<Message, Error>> + Unpin,
    host: &Mutex<impl Sink<Message, Error = Error> + Unpin>,
    local: &Mutex<impl Sink<Message, Error = Error> + Unpin>,
    expected: &AtomicU64,
    pong: watch::Sender<u64>,
) -> End {
    let mut assembly = Assembly::default();
    loop {
        let incoming = match assembly.deadline {
            Some(deadline) => match timeout_at(deadline, incoming.next()).await {
                Ok(message) => message,
                Err(_) => return End::TIMEOUT,
            },
            None => incoming.next().await,
        };
        let operation = match incoming {
            Some(Ok(Message::Binary(frame))) => match assembly.chunk(&frame) {
                Ok(Some(text)) => send(local, Message::text(text)).await,
                Ok(None) => Ok(()),
                Err(end) => return end,
            },
            Some(Ok(Message::Pong(bytes))) => {
                if let Ok(value) = <[u8; 8]>::try_from(bytes.as_ref()) {
                    let value = u64::from_be_bytes(value);
                    if value != 0 && value == expected.load(Ordering::Relaxed) {
                        pong.send_replace(value);
                    }
                }
                Ok(())
            }
            Some(Ok(Message::Ping(_))) => match assembly.deadline {
                Some(deadline) => timeout_at(deadline, flush(host))
                    .await
                    .unwrap_or(Err(End::TIMEOUT)),
                None => flush(host).await,
            },
            Some(Ok(Message::Close(frame))) => {
                if let Some(frame) = frame {
                    return match frame.code {
                        CloseCode::Policy => End::UNAUTHORIZED,
                        CloseCode::Normal | CloseCode::Away => End::TUNNEL_CLOSED,
                        CloseCode::Protocol => End::PROTOCOL,
                        CloseCode::Size => End::SIZE,
                        CloseCode::Invalid => End::UTF8,
                        _ => End::FAILED,
                    };
                }
                return End::TUNNEL_CLOSED;
            }
            None => return End::TUNNEL_CLOSED,
            Some(Ok(_)) | Some(Err(Error::Protocol(_) | Error::Capacity(_) | Error::Utf8(_))) => {
                return End::PROTOCOL;
            }
            Some(Err(_)) => return End::FAILED,
        };
        if let Err(end) = operation {
            return end;
        }
    }
}

async fn local_to_host(
    mut incoming: impl Stream<Item = Result<Message, Error>> + Unpin,
    local: &Mutex<impl Sink<Message, Error = Error> + Unpin>,
    host: &Mutex<impl Sink<Message, Error = Error> + Unpin>,
) -> End {
    loop {
        match incoming.next().await {
            Some(Ok(Message::Text(message))) => {
                if let Err(end) = send_cdp(host, message.as_str()).await {
                    return end;
                }
            }
            Some(Ok(Message::Ping(_))) => {
                if let Err(end) = flush(local).await {
                    return end;
                }
            }
            Some(Ok(Message::Pong(_))) => {}
            Some(Ok(Message::Close(_))) | None => return End::LOCAL_CLOSED,
            Some(Ok(_)) | Some(Err(Error::Protocol(_))) => return End::PROTOCOL,
            Some(Err(Error::Utf8(_))) => return End::UTF8,
            Some(Err(Error::Capacity(_))) => return End::SIZE,
            Some(Err(_)) => {
                return End {
                    code: CloseCode::Error,
                    reason: Reason::LocalClosed,
                };
            }
        }
    }
}

async fn heartbeat(
    host: &Mutex<impl Sink<Message, Error = Error> + Unpin>,
    expected: &AtomicU64,
    mut observed: watch::Receiver<u64>,
) -> End {
    let mut ticks = tokio::time::interval_at(Instant::now() + PING_INTERVAL, PING_INTERVAL);
    ticks.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    for sequence in 1u64.. {
        ticks.tick().await;
        expected.store(sequence, Ordering::Relaxed);
        if let Err(end) = send(host, Message::Ping(sequence.to_be_bytes().to_vec().into())).await {
            return end;
        }
        if !matches!(
            timeout(PONG_TIMEOUT, observed.wait_for(|pong| *pong == sequence)).await,
            Ok(Ok(_))
        ) {
            return End::TIMEOUT;
        }
    }
    unreachable!("heartbeat sequence exhausted")
}

async fn send_cdp(
    sink: &Mutex<impl Sink<Message, Error = Error> + Unpin>,
    message: &str,
) -> Result<(), End> {
    let frames = frames(message)?;
    let message_deadline =
        (message.len() > PAYLOAD_LIMIT).then(|| Instant::now() + ASSEMBLY_TIMEOUT);
    for frame in frames {
        let now = Instant::now();
        let write_deadline = now + WRITE_TIMEOUT;
        let deadline = message_deadline.map_or(write_deadline, |end| end.min(write_deadline));
        if now >= deadline {
            return Err(End::TIMEOUT);
        }
        send_before(sink, frame, deadline).await?;
    }
    Ok(())
}

async fn send(
    sink: &Mutex<impl Sink<Message, Error = Error> + Unpin>,
    message: Message,
) -> Result<(), End> {
    send_before(sink, message, Instant::now() + WRITE_TIMEOUT).await
}

async fn send_before(
    sink: &Mutex<impl Sink<Message, Error = Error> + Unpin>,
    message: Message,
    deadline: Instant,
) -> Result<(), End> {
    timeout_at(deadline, async { sink.lock().await.send(message).await })
        .await
        .map_err(|_| End::TIMEOUT)?
        .map_err(|_| End::FAILED)
}

async fn flush(sink: &Mutex<impl Sink<Message, Error = Error> + Unpin>) -> Result<(), End> {
    timeout(WRITE_TIMEOUT, async { sink.lock().await.flush().await })
        .await
        .map_err(|_| End::TIMEOUT)?
        .map_err(|_| End::FAILED)
}

async fn close(sink: &mut (impl Sink<Message, Error = Error> + Unpin), code: CloseCode) {
    let _ = timeout(WRITE_TIMEOUT, async {
        let _ = sink
            .send(Message::Close(Some(CloseFrame {
                code,
                reason: "".into(),
            })))
            .await;
        sink.flush().await
    })
    .await;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trips_message_larger_than_the_ws_server_limit() {
        let text = "🧭ok".repeat(200_000);
        let mut assembly = Assembly::default();
        let mut result = None;
        for frame in frames(&text).unwrap() {
            let Message::Binary(frame) = frame else {
                panic!("expected binary chunk");
            };
            assert!(frame.len() <= FRAME_LIMIT);
            result = assembly.chunk(&frame).unwrap();
        }
        assert_eq!(result.as_deref(), Some(text.as_str()));
    }

    #[tokio::test(start_paused = true)]
    async fn sender_stops_at_the_logical_deadline_even_when_each_write_is_fast_enough() {
        let delivered = std::cell::Cell::new(0);
        let sink = Mutex::new(futures_util::sink::unfold((), |(), _: Message| {
            Box::pin(async {
                tokio::time::sleep(Duration::from_secs(8)).await;
                delivered.set(delivered.get() + 1);
                Ok(())
            })
        }));
        let started = Instant::now();
        let result = send_cdp(&sink, &"x".repeat(4 * PAYLOAD_LIMIT)).await;
        assert_eq!(result, Err(End::TIMEOUT));
        assert_eq!(Instant::now() - started, ASSEMBLY_TIMEOUT);
        assert_eq!(delivered.get(), 3);
    }

    #[test]
    fn rejects_invalid_flags_length_utf8_and_logical_overflow() {
        for frame in [
            &[][..],
            &[END],
            &[2, b'x'],
            &[0, b'x'],
            &vec![END; FRAME_LIMIT + 1][..],
        ] {
            assert_eq!(
                Assembly::default().chunk(frame).unwrap_err().code,
                CloseCode::Protocol
            );
        }
        assert_eq!(
            Assembly::default().chunk(&[END, 255]).unwrap_err().code,
            CloseCode::Invalid
        );
        let mut assembly = Assembly::default();
        let frame = vec![0; FRAME_LIMIT];
        for _ in 0..MESSAGE_LIMIT / PAYLOAD_LIMIT {
            assembly.chunk(&frame).unwrap();
        }
        let mut tail = vec![b'x'; MESSAGE_LIMIT % PAYLOAD_LIMIT + 2];
        tail[0] = END;
        assert_eq!(assembly.chunk(&tail).unwrap_err().code, CloseCode::Size);
    }
}
