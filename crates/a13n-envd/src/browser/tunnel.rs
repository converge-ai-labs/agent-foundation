//! The browser data plane: one local CDP message per bounded binary chunk sequence.
use std::{
    sync::{
        Arc,
        atomic::{AtomicU64, Ordering},
    },
    time::Duration,
};

use futures_util::{Sink, SinkExt, StreamExt, future::BoxFuture};
use tokio::{
    net::TcpStream,
    sync::{Mutex, watch},
    time::{Instant, timeout, timeout_at},
};
use tokio_tungstenite::{
    Connector, MaybeTlsStream, WebSocketStream, connect_async_tls_with_config,
    tungstenite::{
        Error, Message, Utf8Bytes,
        http::{HeaderValue, header},
        protocol::{CloseFrame, WebSocketConfig, frame::coding::CloseCode},
    },
};

use super::{
    clock::{Clock, Sample},
    epoch::Epoch,
    local,
};
use crate::{
    config::ReverseWebSocketConfig,
    eip::BrowserReason as Reason,
    websocket::{PING_INTERVAL, PONG_TIMEOUT, TransportDiagnostic, websocket_error_kind},
};

pub(super) const SUBPROTOCOL: &str = "a13n.cdp.v1";
const TOKEN_HEADER: &str = "x-a13n-tunnel-token";
const END: u8 = 1;
const FRAME_LIMIT: usize = 256 * 1024;
const PAYLOAD_LIMIT: usize = FRAME_LIMIT - 1;
pub(super) const MESSAGE_LIMIT: usize = 32 * 1024 * 1024;
const UPGRADE_TIMEOUT: Duration = Duration::from_secs(10);
const WRITE_TIMEOUT: Duration = Duration::from_secs(10);
const ASSEMBLY_TIMEOUT: Duration = Duration::from_secs(30);

#[derive(Debug, PartialEq, Eq)]
struct End {
    code: CloseCode,
    reason: Reason,
    initiator: &'static str,
    peer_code: Option<u16>,
    timeout_kind: Option<&'static str>,
    exception_type: Option<&'static str>,
}

impl End {
    fn epoch_error(reason: Reason) -> Self {
        match reason {
            Reason::LocalClosed => Self::LOCAL_CLOSED,
            Reason::MessageTooLarge => Self::SIZE,
            _ => Self::PROTOCOL,
        }
    }

    const FAILED: Self = Self {
        code: CloseCode::Error,
        reason: Reason::TunnelFailed,
        initiator: "envd",
        peer_code: None,
        timeout_kind: None,
        exception_type: None,
    };
    const CARRIER_LOST: Self = Self {
        code: CloseCode::Normal,
        reason: Reason::CarrierLost,
        initiator: "carrier",
        ..Self::FAILED
    };
    const PROTOCOL: Self = Self {
        code: CloseCode::Protocol,
        reason: Reason::ProtocolError,
        ..Self::FAILED
    };
    const UTF8: Self = Self {
        code: CloseCode::Invalid,
        reason: Reason::InvalidUtf8,
        ..Self::FAILED
    };
    const SIZE: Self = Self {
        code: CloseCode::Size,
        reason: Reason::MessageTooLarge,
        ..Self::FAILED
    };
    const LOCAL_CLOSED: Self = Self {
        code: CloseCode::Normal,
        reason: Reason::LocalClosed,
        initiator: "chrome",
        ..Self::FAILED
    };
    const TUNNEL_CLOSED: Self = Self {
        code: CloseCode::Normal,
        reason: Reason::TunnelClosed,
        initiator: "transport",
        ..Self::FAILED
    };
    const UNAUTHORIZED: Self = Self {
        code: CloseCode::Policy,
        reason: Reason::Unauthorized,
        ..Self::FAILED
    };

    const fn timeout(kind: &'static str) -> Self {
        Self {
            reason: Reason::Timeout,
            timeout_kind: Some(kind),
            ..Self::FAILED
        }
    }

    fn peer_close(mut self, frame: Option<CloseFrame>) -> Self {
        self.initiator = "host";
        if let Some(frame) = frame {
            self.peer_code = Some(frame.code.into());
            if frame.code == CloseCode::Error && frame.reason == "keepalive ping timeout" {
                self.timeout_kind = Some("pong");
            }
        }
        self
    }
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
            return Err(End::timeout("assembly"));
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
    if !(1..=256).contains(&value.len()) || !value.bytes().all(|byte| byte.is_ascii_graphic()) {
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
        // Tungstenite validates the selected subprotocol before returning the response.
        Ok(Err(error @ Error::Protocol(_))) => return Err(read_error(error, End::FAILED).reason),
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

pub(super) struct Relay<'a> {
    pub activity: &'a crate::keep_awake::Activity,
    pub epoch: Option<&'a mut Epoch>,
    pub clock: &'a Clock,
    pub last_remote: &'a mut Sample,
    pub lost: watch::Receiver<bool>,
}

impl Relay<'_> {
    fn verified(&mut self) -> Result<(), End> {
        if *self.lost.borrow() {
            return Err(End::CARRIER_LOST);
        }
        if self.epoch.is_some() {
            let now = (self.clock)().map_err(|_| End::LOCAL_CLOSED)?;
            if now.suspended_since(*self.last_remote) {
                return Err(End::timeout("suspend"));
            }
            *self.last_remote = now;
        }
        Ok(())
    }

    fn local_frame(
        &mut self,
        frame: Option<Result<Message, Error>>,
    ) -> Result<Option<Utf8Bytes>, End> {
        match frame {
            Some(Ok(Message::Text(text))) => match &mut self.epoch {
                Some(epoch) => epoch
                    .incoming(&text)
                    .map(|text| text.map(Into::into))
                    .map_err(End::epoch_error),
                None => Ok(Some(text)),
            },
            // Tungstenite flushes automatic Pong on the next read or write.
            Some(Ok(Message::Ping(_) | Message::Pong(_))) => Ok(None),
            Some(Ok(Message::Close(frame))) => Err(End {
                peer_code: frame.map(|frame| frame.code.into()),
                ..End::LOCAL_CLOSED
            }),
            None => Err(End::LOCAL_CLOSED),
            Some(Err(error)) => Err(read_error(error, End::LOCAL_CLOSED)),
            Some(Ok(_)) => Err(End::PROTOCOL),
        }
    }

    fn host_frame(
        &mut self,
        frame: Option<Result<Message, Error>>,
        assembly: &mut Assembly,
        expected: u64,
        pong: &watch::Sender<u64>,
    ) -> Result<Option<Message>, End> {
        match frame {
            Some(Ok(Message::Binary(frame))) => {
                let Some(text) = assembly.chunk(&frame)? else {
                    return Ok(None);
                };
                let (text, command) = match &mut self.epoch {
                    Some(epoch) => epoch.command(&text).map_err(End::epoch_error)?,
                    None => {
                        let command = self.activity.enabled() && super::epoch::is_command(&text);
                        (text, command)
                    }
                };
                self.verified()?;
                if command {
                    self.activity.pulse();
                }
                Ok(Some(Message::text(text)))
            }
            Some(Ok(Message::Pong(bytes))) => {
                if expected != 0 && bytes.as_ref() == expected.to_be_bytes() {
                    self.verified()?;
                    pong.send_replace(expected);
                }
                Ok(None)
            }
            Some(Ok(Message::Ping(_))) => Ok(None),
            Some(Ok(Message::Close(frame))) => Err(match frame.as_ref().map(|f| f.code) {
                Some(CloseCode::Policy) => End::UNAUTHORIZED,
                Some(CloseCode::Normal | CloseCode::Away) | None => End::TUNNEL_CLOSED,
                Some(CloseCode::Protocol) => End::PROTOCOL,
                Some(CloseCode::Size) => End::SIZE,
                Some(CloseCode::Invalid) => End::UTF8,
                _ => End::FAILED,
            }
            .peer_close(frame)),
            None => Err(End::TUNNEL_CLOSED),
            Some(Err(error)) => Err(read_error(error, End::FAILED)),
            Some(Ok(_)) => Err(End::PROTOCOL),
        }
    }

    pub async fn run(
        &mut self,
        host: HostSocket,
        local: &mut local::Socket,
        diagnostic: &TransportDiagnostic<'_>,
    ) -> Reason {
        let (host_out, mut host_in) = host.split();
        let host_out = Mutex::new(host_out);
        let expected = AtomicU64::new(0);
        let (pong, observed) = watch::channel(0);
        let mut assembly = Assembly::default();
        let end = {
            let pulse = heartbeat(&host_out, &expected, observed);
            tokio::pin!(pulse);
            // One response may be in flight. Keep reading host traffic during large
            // sends, but apply backpressure to Chrome until the response completes.
            let mut sending: Option<BoxFuture<'_, Result<(), End>>> = None;
            loop {
                tokio::select! {
                    _ = super::wait_for_stop(&mut self.lost) => break End::CARRIER_LOST,
                    end = &mut pulse => break end,
                    _ = async { tokio::time::sleep_until(assembly.deadline.unwrap()).await }, if assembly.deadline.is_some() => break End::timeout("assembly"),
                    result = async { sending.as_mut().unwrap().await }, if sending.is_some() => {
                        if let Err(end) = result { break end; }
                        sending = None;
                    }
                    frame = local.next(), if sending.is_none() => match self.local_frame(frame) {
                        Ok(Some(text)) => {
                            let sink = &host_out;
                            sending = Some(Box::pin(async move { send_cdp(sink, &text).await }));
                        }
                        Ok(None) => (),
                        Err(end) => break end,
                    },
                    frame = host_in.next() => match self.host_frame(frame, &mut assembly, expected.load(Ordering::Relaxed), &pong) {
                        Ok(Some(message)) => {
                            // Never abandon a partial local write and reuse the sink.
                            if let Err(end) = write_local(local, message).await { break end; }
                        }
                        Ok(None) => (),
                        Err(end) => break end,
                    },
                }
            }
        };
        diagnostic.record(
            "browser_tunnel_ended",
            serde_json::json!({
                "reason": end.reason, "close_initiator": end.initiator,
                "close_code": end.peer_code.unwrap_or_else(|| end.code.into()),
                "timeout_kind": end.timeout_kind, "exception_type": end.exception_type,
            }),
        );
        let _ = timeout(
            super::STOP_SOCKET_GRACE,
            close(&mut host_out.into_inner(), end.code),
        )
        .await;
        end.reason
    }
}

async fn write_local(
    sink: &mut (impl Sink<Message, Error = Error> + Unpin),
    message: Message,
) -> Result<(), End> {
    match timeout(WRITE_TIMEOUT, sink.send(message)).await {
        Ok(Ok(())) => Ok(()),
        Ok(Err(error)) => Err(End {
            code: CloseCode::Error,
            exception_type: Some(websocket_error_kind(&error)),
            ..End::LOCAL_CLOSED
        }),
        Err(_) => Err(End {
            code: CloseCode::Error,
            timeout_kind: Some("write"),
            ..End::LOCAL_CLOSED
        }),
    }
}

fn read_error(error: Error, failure: End) -> End {
    use tokio_tungstenite::tungstenite::error::ProtocolError;
    let exception_type = Some(websocket_error_kind(&error));
    let initiator = if failure.reason == Reason::LocalClosed {
        "chrome"
    } else {
        "transport"
    };
    let end = match error {
        Error::Protocol(ProtocolError::ResetWithoutClosingHandshake) => failure,
        Error::Protocol(_) => End::PROTOCOL,
        Error::Utf8(_) => End::UTF8,
        Error::Capacity(_) => End::SIZE,
        _ => failure,
    };
    End {
        exception_type,
        initiator,
        ..end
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
            return End::timeout("pong");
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
        let (deadline, kind) = match message_deadline {
            Some(deadline) if deadline <= write_deadline => (deadline, "assembly"),
            _ => (write_deadline, "write"),
        };
        if now >= deadline {
            return Err(End::timeout(kind));
        }
        send_before(sink, frame, deadline, kind).await?;
    }
    Ok(())
}

async fn send(
    sink: &Mutex<impl Sink<Message, Error = Error> + Unpin>,
    message: Message,
) -> Result<(), End> {
    send_before(sink, message, Instant::now() + WRITE_TIMEOUT, "write").await
}

async fn send_before(
    sink: &Mutex<impl Sink<Message, Error = Error> + Unpin>,
    message: Message,
    deadline: Instant,
    timeout_kind: &'static str,
) -> Result<(), End> {
    timeout_at(deadline, async { sink.lock().await.send(message).await })
        .await
        .map_err(|_| End::timeout(timeout_kind))?
        .map_err(|error| End {
            exception_type: Some(websocket_error_kind(&error)),
            ..End::FAILED
        })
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

    #[tokio::test(start_paused = true)]
    async fn only_complete_verified_host_commands_extend_activity() {
        let activity = crate::keep_awake::Activity::new(crate::config::KeepAwakeMode::Active);
        let (carrier, lost) = watch::channel(false);
        let (pong, _) = watch::channel(0);
        let mut assembly = Assembly::default();
        let mut relay = Relay {
            activity: &activity,
            epoch: None,
            clock: &super::super::clock::now,
            last_remote: &mut Sample::default(),
            lost,
        };
        relay
            .local_frame(Some(Ok(Message::text(
                r#"{"method":"Page.loadEventFired"}"#,
            ))))
            .unwrap();
        relay
            .host_frame(
                Some(Ok(Message::Pong(9u64.to_be_bytes().to_vec().into()))),
                &mut assembly,
                9,
                &pong,
            )
            .unwrap();
        assert_eq!(*pong.borrow(), 9);
        for text in [
            "not-json",
            r#"[1,"Page.enable"]"#,
            r#"{"method":"Page.enable"}"#,
            r#"{"id":1}"#,
            r#"{"id":0,"method":"Page.enable"}"#,
            r#"{"id":1,"method":""}"#,
            r#"{"id":1,"method":42}"#,
        ] {
            let frame = frames(text).unwrap().next().unwrap();
            let forwarded = relay
                .host_frame(Some(Ok(frame)), &mut assembly, 9, &pong)
                .unwrap();
            assert_eq!(forwarded, Some(Message::text(text)));
            assert_eq!(activity.snapshot(), (0, None));
        }
        let command = format!(
            r#"{{"id":1,"method":"Page.enable","params":{{"value":"{}"}}}}"#,
            "x".repeat(PAYLOAD_LIMIT)
        );
        let mut chunks = frames(&command).unwrap();
        let partial = chunks.next().unwrap();
        assert!(
            relay
                .host_frame(Some(Ok(partial)), &mut assembly, 9, &pong)
                .unwrap()
                .is_none()
        );
        assert_eq!(activity.snapshot(), (0, None));
        let end = chunks.next().unwrap();
        assert!(
            relay
                .host_frame(Some(Ok(end)), &mut assembly, 9, &pong)
                .unwrap()
                .is_some()
        );
        let deadline = activity.snapshot().1.unwrap();
        tokio::time::advance(Duration::from_secs(1)).await;
        carrier.send_replace(true);
        let frame = frames(r#"{"id":2,"method":"Page.enable"}"#)
            .unwrap()
            .next()
            .unwrap();
        assert!(
            relay
                .host_frame(Some(Ok(frame)), &mut assembly, 9, &pong)
                .is_err()
        );
        assert_eq!(activity.snapshot(), (0, Some(deadline)));
    }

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
    async fn heartbeat_accepts_a_late_pong_and_expires_a_missing_one() {
        let (sent, mut pings) = tokio::sync::mpsc::unbounded_channel();
        let (pong, observed) = watch::channel(0);
        let pulse = tokio::spawn(async move {
            let sink = Mutex::new(futures_util::sink::unfold(sent, |sent, message| {
                Box::pin(async move {
                    sent.send(message).unwrap();
                    Ok(sent)
                })
            }));
            heartbeat(&sink, &AtomicU64::new(0), observed).await
        });
        let started = Instant::now();
        assert_eq!(
            pings.recv().await,
            Some(Message::Ping(1u64.to_be_bytes().to_vec().into()))
        );
        assert_eq!(started.elapsed(), Duration::from_secs(20));
        tokio::time::advance(Duration::from_secs(45)).await;
        assert!(!pulse.is_finished());
        pong.send_replace(1);
        assert_eq!(
            pings.recv().await,
            Some(Message::Ping(2u64.to_be_bytes().to_vec().into()))
        );
        let second = Instant::now();
        assert_eq!(pulse.await.unwrap(), End::timeout("pong"));
        assert_eq!(second.elapsed(), Duration::from_secs(60));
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
        assert_eq!(result, Err(End::timeout("assembly")));
        assert_eq!(Instant::now() - started, ASSEMBLY_TIMEOUT);
        assert_eq!(delivered.get(), 3);
    }

    #[tokio::test(start_paused = true)]
    async fn failed_local_writes_and_remote_resets_have_distinct_outcomes() {
        use tokio_tungstenite::tungstenite::error::ProtocolError;
        let reset = || Error::Protocol(ProtocolError::ResetWithoutClosingHandshake);
        assert_eq!(
            read_error(reset(), End::FAILED).reason,
            Reason::TunnelFailed
        );
        assert_eq!(
            read_error(reset(), End::LOCAL_CLOSED).reason,
            Reason::LocalClosed
        );
        let mut sink = futures_util::sink::unfold((), |(), _: Message| {
            Box::pin(std::future::pending::<Result<(), Error>>())
        });
        let error = write_local(&mut sink, Message::text("{}"))
            .await
            .unwrap_err();
        assert_eq!(error.reason, Reason::LocalClosed);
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
