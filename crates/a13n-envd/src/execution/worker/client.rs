//! Bounded private RPC relay. Public response delivery acknowledges the worker's ledger.
use super::wire::{Command, ENVELOPE_BYTES, Reply};
use crate::{
    config::DaemonLimits,
    eip::DataFrame,
    stdio::{self, ControlResponse, InboundFrame},
};
use std::{
    collections::{BTreeMap, HashMap, HashSet, VecDeque},
    io,
    sync::{
        Arc, Mutex,
        atomic::{AtomicU64, Ordering},
    },
};
use tokio::{
    sync::{OwnedSemaphorePermit, Semaphore, mpsc, oneshot, watch},
    task::JoinSet,
};

struct PendingReply {
    sender: oneshot::Sender<Response>,
    finish: Option<OwnedSemaphorePermit>,
}

type Pending = BTreeMap<u64, PendingReply>;

struct OutboundControl {
    command: Command,
    deadline: Option<std::time::Instant>,
    _slot: OwnedSemaphorePermit,
}

impl OutboundControl {
    fn into_frame(self) -> ControlResponse {
        self.into_frame_at(std::time::Instant::now())
    }

    fn into_frame_at(mut self, now: std::time::Instant) -> ControlResponse {
        if let Command::Request { remaining, .. } = &mut self.command {
            *remaining = self
                .deadline
                .map(|deadline| deadline.saturating_duration_since(now));
        }
        ControlResponse {
            payload: serde_json::to_vec(&self.command)
                .expect("private protocol consists of JSON values"),
            handoff: None,
        }
    }
}

struct Shared {
    // Both lanes enter this FIFO so Finish never overtakes its request, and
    // route transitions are sent in order. Each entry owns its lane's permit.
    controls: mpsc::UnboundedSender<OutboundControl>,
    command_slots: Arc<Semaphore>,
    finish_slots: Arc<Semaphore>,
    pending: Mutex<Pending>,
    closed: watch::Sender<bool>,
}

impl Shared {
    fn fail(&self) {
        self.closed.send_replace(true);
        if let Ok(mut pending) = self.pending.lock() {
            pending.clear();
        }
    }

    fn finish(&self, ticket: u64, delivered: bool, slot: OwnedSemaphorePermit) {
        // Capacity was reserved before the corresponding command was sent.
        // A closed writer already owns connection failure and cleanup.
        let _ = self.controls.send(OutboundControl {
            command: Command::Finish { ticket, delivered },
            deadline: None,
            _slot: slot,
        });
    }
}

type TransferRoute = (mpsc::Sender<DataFrame>, crate::keep_awake::Activity);

pub(crate) struct Client {
    pub ready: super::WorkerReady,
    shared: Arc<Shared>,
    next_ticket: AtomicU64,
    data: mpsc::Sender<DataFrame>,
    route: watch::Sender<Option<TransferRoute>>,
    tasks: JoinSet<()>,
}

pub(crate) struct Response {
    pub payload: Vec<u8>,
    pub handoff: Handoff,
}

pub(crate) struct Handoff {
    shared: Arc<Shared>,
    ticket: u64,
    delivered: bool,
    finish: Option<OwnedSemaphorePermit>,
}

impl Handoff {
    pub(crate) fn complete(mut self) {
        self.delivered = true;
    }
}
impl Drop for Handoff {
    fn drop(&mut self) {
        if let Some(slot) = self.finish.take() {
            self.shared.finish(self.ticket, self.delivered, slot);
        }
    }
}

struct PendingCall<'a> {
    shared: &'a Shared,
    ticket: u64,
}
impl Drop for PendingCall<'_> {
    fn drop(&mut self) {
        let removed = self
            .shared
            .pending
            .lock()
            .ok()
            .and_then(|mut pending| pending.remove(&self.ticket));
        if let Some(slot) = removed.and_then(|entry| entry.finish) {
            self.shared.finish(self.ticket, false, slot);
        }
    }
}

impl Client {
    pub async fn connect<R, W>(reader: R, writer: W, limits: &DaemonLimits) -> io::Result<Self>
    where
        R: tokio::io::AsyncRead + Unpin + Send + 'static,
        W: tokio::io::AsyncWrite + Unpin + Send + 'static,
    {
        let capacity = limits.max_concurrent_operations as usize;
        let queue_capacity = capacity * 4 + 16;
        let (controls, responses) = mpsc::unbounded_channel();
        let (data, frames) = mpsc::channel(limits.max_concurrent_file_transfers as usize * 2);
        let (route, routes) = watch::channel(None);
        let (closed, _) = watch::channel(false);
        let (ready, booted) = oneshot::channel();
        let shared = Arc::new(Shared {
            controls,
            command_slots: Arc::new(Semaphore::new(queue_capacity)),
            finish_slots: Arc::new(Semaphore::new(queue_capacity)),
            closed,
            pending: Mutex::new(BTreeMap::from([(
                0,
                PendingReply {
                    sender: ready,
                    finish: None,
                },
            )])),
        });
        let max_request = limits.max_request_bytes as usize + ENVELOPE_BYTES;
        let max_response = limits.max_response_bytes as usize + ENVELOPE_BYTES;
        let max_data = limits.max_transfer_frame_bytes as usize;
        let output_state = shared.clone();
        let mut output_closed = shared.closed.subscribe();
        // JoinSet owns startup tasks even if readiness fails or connect is cancelled.
        let mut tasks = JoinSet::new();
        tasks.spawn(async move {
            let controls = futures_util::stream::unfold(responses, |mut receiver| async move {
                receiver
                    .recv()
                    .await
                    .map(|control| (control.into_frame(), receiver))
            });
            let controls = std::pin::pin!(controls);
            tokio::select! {
                _ = stdio::write_stream(writer, controls, frames, max_request, max_data) => {},
                _ = output_closed.changed() => {},
            }
            output_state.fail();
        });
        let input_state = shared.clone();
        let mut input_closed = shared.closed.subscribe();
        let forwarding = FileForwarder::new(data.clone(), limits);
        tasks.spawn(async move {
            tokio::select! {
                _ = read_replies(reader, input_state.clone(), routes, forwarding, max_response, max_data) => {},
                _ = input_closed.changed() => {},
            }
            input_state.fail();
        });
        let response = booted.await.map_err(|_| broken())?;
        let ready = serde_json::from_slice(&response.payload).map_err(|_| broken())?;
        response.handoff.complete();
        Ok(Self {
            ready,
            shared,
            next_ticket: AtomicU64::new(1),
            data,
            route,
            tasks,
        })
    }

    pub fn shutdown(&self) {
        self.shared.fail();
    }

    pub fn closed(&self) -> watch::Receiver<bool> {
        self.shared.closed.subscribe()
    }
    pub fn attach(&self, route: mpsc::Sender<DataFrame>, activity: crate::keep_awake::Activity) {
        self.route.send_replace(Some((route, activity)));
    }

    #[cfg(test)]
    pub async fn request(
        &self,
        payload: serde_json::Value,
        environment: std::collections::BTreeMap<String, String>,
    ) -> io::Result<Response> {
        self.request_with_budget(payload, environment, None).await
    }

    pub async fn request_with_budget(
        &self,
        payload: serde_json::Value,
        environment: std::collections::BTreeMap<String, String>,
        deadline: Option<std::time::Instant>,
    ) -> io::Result<Response> {
        // Credential-bearing control never crosses the isolation boundary.
        if payload.get("method").and_then(serde_json::Value::as_str) == Some("egress.update") {
            return Err(io::Error::other("egress control belongs to the broker"));
        }
        let ticket = self.ticket()?;
        self.call_until(
            ticket,
            Command::Request {
                ticket,
                payload,
                environment,
                remaining: None,
            },
            deadline,
        )
        .await
    }

    pub(crate) async fn resources(&self) -> io::Result<Option<crate::daemon::SessionResources>> {
        let ticket = self.ticket()?;
        let response = self.call(ticket, Command::Resources { ticket }).await?;
        let resources = serde_json::from_slice(&response.payload).map_err(|_| broken())?;
        response.handoff.complete();
        Ok(resources)
    }

    pub async fn close_worker(&self, cause: crate::daemon::CloseCause) -> io::Result<bool> {
        let ticket = self.ticket()?;
        let response = self.call(ticket, Command::Close { ticket, cause }).await?;
        let payload: serde_json::Value =
            serde_json::from_slice(&response.payload).map_err(|_| broken())?;
        payload
            .get("closed")
            .and_then(serde_json::Value::as_bool)
            .ok_or_else(broken)
    }

    pub async fn detach(&self) -> io::Result<()> {
        self.route.send_replace(None);
        let ticket = self.ticket()?;
        self.call(ticket, Command::Detach { ticket }).await?;
        Ok(())
    }

    pub async fn reset_transfer(&self, handle: String) -> io::Result<bool> {
        let ticket = self.ticket()?;
        let response = self
            .call(ticket, Command::ResetTransfer { ticket, handle })
            .await?;
        serde_json::from_slice(&response.payload).map_err(io::Error::other)
    }

    pub async fn data(&self, frame: DataFrame) -> io::Result<()> {
        self.data.send(frame).await.map_err(|_| broken())
    }

    fn ticket(&self) -> io::Result<u64> {
        if *self.shared.closed.borrow() {
            return Err(broken());
        }
        self.next_ticket
            .try_update(Ordering::Relaxed, Ordering::Relaxed, |value| {
                value.checked_add(1)
            })
            .map_err(|_| broken())
    }

    async fn call(&self, ticket: u64, command: Command) -> io::Result<Response> {
        self.call_until(ticket, command, None).await
    }

    async fn call_until(
        &self,
        ticket: u64,
        command: Command,
        deadline: Option<std::time::Instant>,
    ) -> io::Result<Response> {
        let mut closed = self.shared.closed.subscribe();
        if *closed.borrow() {
            return Err(broken());
        }
        tokio::select! {
            result = call_queued(&self.shared, ticket, command, deadline) => result,
            _ = closed.changed() => Err(broken()),
        }
    }
}

async fn call_queued(
    shared: &Shared,
    ticket: u64,
    command: Command,
    deadline: Option<std::time::Instant>,
) -> io::Result<Response> {
    let finish = if matches!(
        command,
        Command::Request { .. } | Command::Close { .. } | Command::Detach { .. }
    ) {
        Some(
            shared
                .finish_slots
                .clone()
                .acquire_owned()
                .await
                .map_err(|_| broken())?,
        )
    } else {
        None
    };
    let slot = shared
        .command_slots
        .clone()
        .acquire_owned()
        .await
        .map_err(|_| broken())?;
    let (sender, receiver) = oneshot::channel();
    {
        let mut pending = shared.pending.lock().map_err(|_| broken())?;
        if *shared.closed.borrow() {
            return Err(broken());
        }
        // The reply reader takes this same lock before claiming settlement.
        // There is no armed PendingCall until the command has been enqueued.
        shared
            .controls
            .send(OutboundControl {
                command,
                deadline,
                _slot: slot,
            })
            .map_err(|_| broken())?;
        pending.insert(ticket, PendingReply { sender, finish });
    }
    let _pending = PendingCall { shared, ticket };
    receiver.await.map_err(|_| broken())
}

impl Drop for Client {
    fn drop(&mut self) {
        self.shared.fail();
        self.tasks.abort_all();
    }
}

// Keep public delivery in a separately polled future. Waiting for a public slot
// must never suspend the only reader of private control replies.
struct FileForwarder {
    frames: VecDeque<DataFrame>,
    queued_per_handle: HashMap<String, usize>,
    resetting: HashSet<String>,
    cancellations: VecDeque<DataFrame>,
    to_worker: mpsc::Sender<DataFrame>,
    transfer_limit: usize,
    record_limit: usize,
}

impl FileForwarder {
    fn new(to_worker: mpsc::Sender<DataFrame>, limits: &DaemonLimits) -> Self {
        Self {
            frames: VecDeque::new(),
            queued_per_handle: HashMap::new(),
            resetting: HashSet::new(),
            cancellations: VecDeque::new(),
            to_worker,
            transfer_limit: limits.max_concurrent_file_transfers as usize,
            record_limit: limits.max_file_transfer_records as usize,
        }
    }

    fn clear(&mut self) {
        self.frames.clear();
        self.queued_per_handle.clear();
        self.resetting.clear();
        self.cancellations.clear();
    }

    fn pop(&mut self) -> DataFrame {
        let frame = self.frames.pop_front().expect("queued file frame");
        if frame.kind != crate::eip::DataFrameKind::Reset {
            let count = self
                .queued_per_handle
                .get_mut(&frame.handle)
                .expect("queued transfer");
            *count -= 1;
            if *count == 0 {
                self.queued_per_handle.remove(&frame.handle);
            }
        }
        frame
    }

    fn enqueue(
        &mut self,
        destination: &mpsc::Sender<DataFrame>,
        frame: DataFrame,
    ) -> io::Result<()> {
        use crate::eip::{DataFrameKind, DataResetStatus};
        let per_transfer = crate::transfer::TRANSFER_ROUTE_FRAMES
            .max(crate::eip::EIP_TRANSFER_WINDOW_CHUNKS + 2)
            .max(destination.max_capacity().div_ceil(self.transfer_limit));
        let limit = self.transfer_limit.saturating_mul(per_transfer);
        // RESET has a reserved terminal slot. Preserve its ordering and the
        // worker's cleanup acknowledgement even when data slots are exhausted.
        if frame.kind == DataFrameKind::Reset {
            if self.resetting.remove(&frame.handle) {
                self.cancellations
                    .retain(|reset| reset.handle != frame.handle);
            }
            if self.frames.len() >= limit.saturating_add(self.record_limit) {
                return Err(broken());
            }
        } else if self.resetting.contains(&frame.handle) {
            return Ok(());
        } else if self.frames.len() >= limit
            || self
                .queued_per_handle
                .get(&frame.handle)
                .copied()
                .unwrap_or(0)
                >= per_transfer
        {
            if self.resetting.len() >= self.record_limit {
                return Err(broken());
            }
            self.frames.retain(|queued| {
                queued.handle != frame.handle || queued.kind == DataFrameKind::Reset
            });
            self.queued_per_handle.remove(&frame.handle);
            self.resetting.insert(frame.handle.clone());
            let mut reset = DataFrame::cancel_transfer(frame.session_id, frame.handle);
            reset.reset_status = Some(DataResetStatus::Limit);
            self.cancellations.push_back(reset);
            return Ok(());
        } else {
            *self
                .queued_per_handle
                .entry(frame.handle.clone())
                .or_default() += 1;
        }
        self.frames.push_back(frame);
        Ok(())
    }
}

async fn read_replies(
    reader: impl tokio::io::AsyncRead + Unpin,
    shared: Arc<Shared>,
    mut route: watch::Receiver<Option<TransferRoute>>,
    mut forwarding: FileForwarder,
    max_control: usize,
    max_data: usize,
) -> io::Result<()> {
    // Buffer bytewise header reads and retain prefetched bytes across frames.
    use futures_util::StreamExt;
    let reader = tokio::io::BufReader::new(reader);
    let frames = futures_util::stream::unfold(reader, |mut reader| async move {
        let frame = stdio::read_frame(&mut reader, max_control, max_data).await;
        Some((frame, reader))
    });
    tokio::pin!(frames);
    let mut destination = route.borrow_and_update().clone();
    loop {
        // Polling a pinned stream retains any partially read private frame
        // when delivery or attachment changes win the select.
        let frame = tokio::select! {
            biased;
            changed = route.changed() => {
                changed.map_err(|_| broken())?;
                forwarding.clear();
                destination = route.borrow_and_update().clone();
                continue;
            }
            permit = forwarding.to_worker.clone().reserve_owned(), if !forwarding.cancellations.is_empty() => {
                permit.map_err(|_| broken())?.send(forwarding.cancellations.pop_front().unwrap());
                continue;
            }
            permit = async { destination.as_ref().unwrap().0.clone().reserve_owned().await },
                if destination.is_some() && !forwarding.frames.is_empty() => {
                match permit {
                    Ok(permit) => { permit.send(forwarding.pop()); }
                    Err(_) => { forwarding.clear(); destination = None; }
                }
                continue;
            }
            frame = frames.next() => frame.ok_or_else(broken)??,
        };
        match frame {
            None => return Err(broken()),
            Some(InboundFrame::Control(bytes)) => {
                let reply: Reply = serde_json::from_slice(&bytes).map_err(|_| broken())?;
                let pending = shared
                    .pending
                    .lock()
                    .map_err(|_| broken())?
                    .remove(&reply.ticket);
                if let Some(pending) = pending {
                    let response = Response {
                        payload: serde_json::to_vec(&reply.payload).map_err(io::Error::other)?,
                        handoff: Handoff {
                            shared: shared.clone(),
                            ticket: reply.ticket,
                            delivered: false,
                            finish: if reply.requires_finish {
                                pending.finish
                            } else {
                                None
                            },
                        },
                    };
                    let _ = pending.sender.send(response);
                }
                // If its waiter vanished, PendingCall already ordered Finish.
            }
            Some(InboundFrame::Data(frame)) => {
                if let Some((destination, activity)) = &destination {
                    if frame.kind == crate::eip::DataFrameKind::Attached {
                        activity.attached();
                    }
                    forwarding.enqueue(destination, frame)?;
                }
            }
        }
    }
}

fn broken() -> io::Error {
    io::Error::new(io::ErrorKind::BrokenPipe, "isolated worker disconnected")
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::AsyncWriteExt;

    fn reply_frame(ticket: u64) -> Vec<u8> {
        let body = serde_json::to_vec(&Reply {
            ticket,
            requires_finish: true,
            payload: if ticket == 0 {
                serde_json::json!({
                    "working_directory": "/workspace",
                    "path_style": "posix",
                    "system_info": crate::monitoring::system_info(
                        &crate::config::Config::for_test("worker-test")
                    ),
                    "available_methods": ["environment.readiness"],
                    "shell_profiles": [],
                    "execution_features": {
                        "process_count_limit": false, "memory_bytes_limit": false,
                        "cpu_time_limit": false, "signal_interrupt": false,
                        "signal_terminate": false
                    }
                })
            } else {
                serde_json::json!({"ok":true})
            },
        })
        .unwrap();
        let mut frame = format!("Content-Length: {}\r\n\r\n", body.len()).into_bytes();
        frame.extend(body);
        frame
    }
    async fn reply(socket: &mut tokio::io::DuplexStream, ticket: u64) {
        socket.write_all(&reply_frame(ticket)).await.unwrap();
    }
    async fn command(socket: &mut tokio::io::DuplexStream) -> Command {
        loop {
            let Some(InboundFrame::Control(body)) =
                stdio::read_frame(socket, 1 << 20, 1 << 20).await.unwrap()
            else {
                panic!("expected command");
            };
            let command = serde_json::from_slice(&body).unwrap();
            if matches!(command, Command::Finish { ticket: 0, .. }) {
                continue;
            }
            return command;
        }
    }

    #[tokio::test]
    async fn cancelling_request_waiters_does_not_consume_the_command_queue_or_disconnect() {
        let (controls, mut outbound) = mpsc::unbounded_channel();
        let (closed, _) = watch::channel(false);
        let shared = Shared {
            controls,
            closed,
            command_slots: Arc::new(Semaphore::new(1)),
            finish_slots: Arc::new(Semaphore::new(2)),
            pending: Mutex::default(),
        };
        let request = |ticket| Command::Request {
            ticket,
            payload: serde_json::Value::Null,
            environment: BTreeMap::new(),
            remaining: None,
        };
        // First request is queued; the second cannot enter the one-slot command lane.
        let mut first = Box::pin(call_queued(&shared, 1, request(1), None));
        assert!(futures_util::poll!(&mut first).is_pending());
        let mut second = Box::pin(call_queued(&shared, 2, request(2), None));
        assert!(futures_util::poll!(&mut second).is_pending());
        drop(second);
        assert!(!shared.pending.lock().unwrap().contains_key(&2));
        assert!(!*shared.closed.borrow());
        // Cancelling an enqueued request still needs settlement even though its
        // command is occupying the only command slot.
        drop(first);
        assert!(matches!(
            outbound.try_recv().unwrap().command,
            Command::Request { ticket: 1, .. }
        ));
        assert!(matches!(
            outbound.try_recv().unwrap().command,
            Command::Finish {
                ticket: 1,
                delivered: false
            }
        ));
        assert!(outbound.try_recv().is_err());
        let mut resource = Box::pin(call_queued(
            &shared,
            3,
            Command::Resources { ticket: 3 },
            None,
        ));
        assert!(futures_util::poll!(&mut resource).is_pending());
        drop(resource);
        assert!(matches!(
            outbound.try_recv().unwrap().command,
            Command::Resources { ticket: 3 }
        ));
        assert!(outbound.try_recv().is_err());
        assert!(shared.pending.lock().unwrap().is_empty());
        assert!(!*shared.closed.borrow());
    }

    #[tokio::test]
    async fn queued_worker_request_serializes_its_budget_at_dequeue() {
        use std::time::{Duration, Instant};
        let (controls, mut outbound) = mpsc::unbounded_channel();
        let (closed, _) = watch::channel(false);
        let shared = Shared {
            controls,
            closed,
            command_slots: Arc::new(Semaphore::new(1)),
            finish_slots: Arc::new(Semaphore::new(1)),
            pending: Mutex::default(),
        };
        let admitted = Instant::now();
        let deadline = admitted + Duration::from_secs(5);
        for (dequeue_at, expected) in [
            (admitted + Duration::from_secs(4), Duration::from_secs(1)),
            (
                admitted + Duration::from_micros(4_999_100),
                Duration::from_micros(900),
            ),
            (deadline, Duration::ZERO),
            (deadline + Duration::from_micros(1), Duration::ZERO),
        ] {
            let command = Command::Request {
                ticket: 1,
                payload: serde_json::Value::Null,
                environment: BTreeMap::new(),
                remaining: None,
            };
            let mut request = Box::pin(call_queued(&shared, 1, command, Some(deadline)));
            assert!(futures_util::poll!(&mut request).is_pending());
            let frame = outbound.try_recv().unwrap().into_frame_at(dequeue_at);
            let Command::Request {
                remaining: Some(remaining),
                ..
            } = serde_json::from_slice(&frame.payload).unwrap()
            else {
                panic!("expected request with budget");
            };
            let worker_now = Instant::now();
            let worker_deadline = super::super::wire::local_deadline(remaining, worker_now);
            assert_eq!(worker_deadline - worker_now, expected);
            // Dropping the caller returns dedicated Finish capacity after dequeue.
            drop(request);
            assert!(matches!(
                outbound.try_recv().unwrap().command,
                Command::Finish {
                    ticket: 1,
                    delivered: false
                }
            ));
        }
    }

    #[test]
    fn forwarding_window_covers_http_and_the_attached_carrier() {
        use crate::eip::{DataFrameKind, DataResetStatus};
        let limits = DaemonLimits {
            max_concurrent_file_transfers: 1,
            ..DaemonLimits::default()
        };
        for carrier_capacity in [1, 32] {
            let (public, _rx) = mpsc::channel(carrier_capacity);
            let mut forwarding = FileForwarder::new(mpsc::channel(1).0, &limits);
            let frame = DataFrame {
                kind: DataFrameKind::Chunk,
                session_id: "session".into(),
                handle: "reader-a".into(),
                offset: 0,
                payload: vec![1],
                reset_status: None,
            };
            let capacity = crate::transfer::TRANSFER_ROUTE_FRAMES.max(carrier_capacity);
            for _ in 0..capacity {
                forwarding.enqueue(&public, frame.clone()).unwrap();
            }
            assert_eq!(forwarding.frames.len(), capacity);
            assert!(forwarding.cancellations.is_empty());
            forwarding.enqueue(&public, frame.clone()).unwrap();
            forwarding.enqueue(&public, frame.clone()).unwrap();
            forwarding
                .enqueue(
                    &public,
                    DataFrame {
                        handle: "reader-b".into(),
                        ..frame
                    },
                )
                .unwrap();
            assert_eq!(forwarding.cancellations.len(), 1);
            assert_eq!(
                forwarding.cancellations[0].reset_status,
                Some(DataResetStatus::Limit)
            );
            assert_eq!(forwarding.pop().handle, "reader-b");
        }
    }

    #[tokio::test]
    async fn full_public_route_does_not_delay_control_or_leak_data_on_reattach() {
        let (socket, mut peer) = tokio::io::duplex(65536);
        reply(&mut peer, 0).await;
        let (reader, writer) = tokio::io::split(socket);
        let client = Client::connect(reader, writer, &DaemonLimits::default())
            .await
            .unwrap();
        let (public, mut old) = mpsc::channel(1);
        let frame = DataFrame {
            kind: crate::eip::DataFrameKind::Chunk,
            session_id: "session".into(),
            handle: "reader".into(),
            offset: 0,
            payload: vec![1],
            reset_status: None,
        };
        public.send(frame.clone()).await.unwrap();
        client.attach(public, Default::default());
        let mut answer = Box::pin(client.request(serde_json::json!({}), Default::default()));
        let ticket = tokio::select! {
            command = command(&mut peer) => match command { Command::Request {ticket, ..} => ticket, _ => panic!("expected request") },
            _ = &mut answer => panic!("premature response"),
        };
        for handle in ["reader-alpha", "reader-beta"] {
            for offset in 0..crate::eip::EIP_TRANSFER_WINDOW_CHUNKS {
                let chunk = DataFrame {
                    handle: handle.into(),
                    offset: offset as u64,
                    ..frame.clone()
                };
                let bytes = crate::eip::encode_data_frame(&chunk, 1024).unwrap();
                let header = format!(
                    "Content-Length: {}\r\nContent-Type: application/vnd.a13n.eip-data\r\n\r\n",
                    bytes.len()
                );
                peer.write_all(header.as_bytes()).await.unwrap();
                peer.write_all(&bytes).await.unwrap();
            }
        }
        reply(&mut peer, ticket).await;
        tokio::time::timeout(std::time::Duration::from_secs(2), answer)
            .await
            .unwrap()
            .unwrap()
            .handoff
            .complete();
        let (public, mut new) = mpsc::channel(1);
        client.attach(public, Default::default());
        // A new control round trip proves the relay observed the new route.
        let (response, ()) = tokio::join!(
            client.request(serde_json::json!({}), Default::default()),
            async {
                loop {
                    if let Command::Request { ticket, .. } = command(&mut peer).await {
                        reply(&mut peer, ticket).await;
                        break;
                    }
                }
            }
        );
        response.unwrap().handoff.complete();
        assert!(new.try_recv().is_err());
        old.recv().await.unwrap();
        assert!(old.try_recv().is_err());
    }

    #[tokio::test]
    async fn coalesced_replies_preserve_prefetched_frames() {
        let (socket, mut peer) = tokio::io::duplex(65536);
        let worker = tokio::spawn(async move {
            reply(&mut peer, 0).await;
            let mut tickets = Vec::new();
            for _ in 0..2 {
                let Command::Request { ticket, .. } = command(&mut peer).await else {
                    panic!("expected request");
                };
                tickets.push(ticket);
            }
            // Both replies fit in one read; the second must survive the first dispatch.
            let frames: Vec<u8> = tickets
                .iter()
                .flat_map(|&ticket| reply_frame(ticket))
                .collect();
            peer.write_all(&frames).await.unwrap();
            for ticket in tickets {
                assert!(
                    matches!(command(&mut peer).await, Command::Finish { ticket: actual, delivered: true } if actual == ticket)
                );
            }
        });
        tokio::time::timeout(std::time::Duration::from_secs(3), async {
            let client = {
                let (reader, writer) = tokio::io::split(socket);
                Client::connect(reader, writer, &DaemonLimits::default())
                    .await
                    .unwrap()
            };
            let (first, second) = tokio::join!(
                client.request(serde_json::json!({}), Default::default()),
                client.request(serde_json::json!({}), Default::default()),
            );
            for response in [first.unwrap(), second.unwrap()] {
                assert_eq!(
                    serde_json::from_slice::<serde_json::Value>(&response.payload).unwrap(),
                    serde_json::json!({"ok":true})
                );
                response.handoff.complete();
            }
            worker.await.unwrap();
        })
        .await
        .unwrap();
    }

    #[tokio::test]
    async fn only_public_delivery_completes_a_worker_handoff() {
        let (socket, mut peer) = tokio::io::duplex(65536);
        let worker = tokio::spawn(async move {
            reply(&mut peer, 0).await;
            for (expected, delivered) in [(1, false), (2, true)] {
                assert!(
                    matches!(command(&mut peer).await, Command::Request {ticket,..} if ticket == expected)
                );
                reply(&mut peer, expected).await;
                assert!(
                    matches!(command(&mut peer).await, Command::Finish {ticket,delivered:actual} if ticket == expected && actual == delivered)
                );
            }
        });
        let client = {
            let (reader, writer) = tokio::io::split(socket);
            Client::connect(reader, writer, &DaemonLimits::default())
                .await
                .unwrap()
        };
        let response = client
            .request(serde_json::json!({}), Default::default())
            .await
            .unwrap();
        drop(response);
        client
            .request(serde_json::json!({}), Default::default())
            .await
            .unwrap()
            .handoff
            .complete();
        tokio::time::timeout(std::time::Duration::from_secs(3), worker)
            .await
            .unwrap()
            .unwrap();
        assert!(
            tokio::time::timeout(
                std::time::Duration::from_secs(1),
                client.request(serde_json::json!({}), Default::default())
            )
            .await
            .unwrap()
            .is_err()
        );
    }
}
