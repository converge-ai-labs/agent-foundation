use super::wire::{Command, ENVELOPE_BYTES, Reply};
use crate::{
    config::Config,
    daemon::{CarrierResponse, Daemon, ResponseHandoff},
    data_dispatch::DataDispatcher,
    eip::{DataFrame, DataFrameKind},
    stdio::{self, ControlResponse, InboundFrame},
    transfer::reset_status,
};
use std::{collections::BTreeMap, io, time::Duration};
use tokio::{
    io::{AsyncRead, AsyncWrite},
    sync::{mpsc, oneshot},
    task::JoinSet,
};

enum Delivery {
    Running {
        discarded: bool,
        abandon_wait: Option<oneshot::Sender<()>>,
    },
    Pending(Option<ResponseHandoff>),
}

/// Reuse the canonical Session engine and framing, including response handoffs.
/// A private socket write is not evidence that the public caller received a result.
pub(super) async fn serve<R, W>(
    reader: R,
    writer: W,
    config: Config,
    generation: u64,
    session_id: String,
    staging: &[crate::filesystem::StagingDirectory],
) -> io::Result<()>
where
    R: AsyncRead + Unpin,
    W: AsyncWrite + Unpin + Send + 'static,
{
    let capacity = config.limits.max_concurrent_operations as usize;
    let max_control = config.limits.max_request_bytes as usize + ENVELOPE_BYTES;
    let max_response = config.limits.max_response_bytes as usize + ENVELOPE_BYTES;
    let max_data = config.limits.max_transfer_frame_bytes as usize;
    let (controls, responses) = mpsc::channel(capacity);
    let (data, frames) = mpsc::channel(config.limits.max_concurrent_file_transfers as usize * 2);
    let (daemon, carrier) = Daemon::isolated_session(
        &config,
        generation,
        session_id.clone(),
        data.clone(),
        staging,
    )
    .map_err(io::Error::other)?;
    let mut incoming = DataDispatcher::new(daemon.clone(), carrier.clone(), data.clone(), &config);
    let mut output = tokio::spawn(stdio::writer_loop(
        writer,
        responses,
        frames,
        max_response,
        max_data,
    ));
    let mut requests = JoinSet::<(u64, Option<CarrierResponse>)>::new();
    let mut deliveries = BTreeMap::new();
    let mut resets = JoinSet::new();
    reply(
        &controls,
        0,
        serde_json::to_value(
            daemon
                .worker_ready(&session_id)
                .map_err(|_| io::Error::other("worker Session is unavailable"))?,
        )
        .map_err(io::Error::other)?,
    )
    .await?;
    // Move this same buffer through read_next so prefetched frames survive dispatch.
    let reader = tokio::io::BufReader::new(reader);
    let mut next = Box::pin(read_next(reader, max_control, max_data));
    let outcome = async {
        loop {
            tokio::select! {
                finished = resets.join_next(), if !resets.is_empty() => {
                    let (ticket, settled) = finished.expect("nonempty reset tasks").map_err(io::Error::other)?;
                    send_reply(&controls, ticket, serde_json::Value::Bool(settled), false).await?;
                }
                finished = requests.join_next(), if !requests.is_empty() => {
                    let (ticket, response) = finished.ok_or_else(|| io::Error::other("worker request disappeared"))?.map_err(io::Error::other)?;
                    request_finished(&controls, &mut deliveries, ticket, response).await?;
                }
                (reader, frame) = &mut next => {
                    next = Box::pin(read_next(reader, max_control, max_data));
                    match frame? {
                    None => return Ok(()),
                    Some(InboundFrame::Data(frame)) => {
                        if let Err(error) = incoming.enqueue(frame.clone()) {
                            data.send(DataFrame {kind: DataFrameKind::Reset, session_id: frame.session_id, handle: frame.handle, offset: frame.offset, payload: vec![], reset_status: Some(reset_status(error))}).await.map_err(io::Error::other)?;
                        }
                    }
                    Some(InboundFrame::Control(bytes)) => {
                        match serde_json::from_slice::<Command>(&bytes).map_err(io::Error::other)? {
                            Command::Request {ticket, payload, environment, remaining} => {
                                let deadline = remaining.map(|remaining| super::wire::local_deadline(remaining, std::time::Instant::now()));
                                if deliveries.contains_key(&ticket) { return Err(io::Error::other("duplicate worker ticket")); }
                                let method = payload.get("method").and_then(serde_json::Value::as_str);
                                let attaching = method == Some("session.attach");
                                let abandonable = matches!(method, Some("process.wait" | "port.wait"));
                                let payload = serde_json::to_string(&payload).map_err(io::Error::other)?;
                                if payload.len() > config.limits.max_request_bytes as usize { return Err(io::Error::other("worker request exceeds limit")); }
                                let permit = daemon.admit_payload(&payload);
                                if permit.is_none() || deliveries.len() >= capacity * 3 + 16 {
                                    reply(&controls, ticket, serde_json::from_slice(&daemon.busy_response(&payload)).map_err(io::Error::other)?).await?;
                                    continue;
                                }
                                // These handlers own only an observation. Resource creation and
                                // mutation handlers keep their independent native ownership.
                                let (abandon_wait, abandoned) = if abandonable {
                                    let (send, receive) = oneshot::channel();
                                    (Some(send), Some(receive))
                                } else {
                                    (None, None)
                                };
                                deliveries.insert(ticket, Delivery::Running {discarded: false, abandon_wait});
                                let pending = daemon.track_pending_payload(&payload);
                                let daemon = daemon.clone();
                                let carrier = carrier.clone();
                                let dispatch = async move {
                                    let (_permit, _pending) = (permit, pending);
                                    let request = super::ENVIRONMENT.scope(environment, async {
                                        let request = daemon.handle_payload_for_carrier(&carrier, &payload);
                                        if let Some(deadline) = deadline {
                                            crate::daemon::RELAY_DEADLINE.scope(deadline, request).await
                                        } else {
                                            request.await
                                        }
                                    });
                                    let response = match abandoned {
                                        Some(abandoned) => tokio::select! {
                                            biased;
                                            _ = abandoned => None,
                                            response = request => Some(response),
                                        },
                                        None => Some(request.await),
                                    };
                                    (ticket, response)
                                };
                                if attaching {
                                    // Route transitions follow the private command stream order.
                                    // Detach below cannot overtake a previously dequeued attach.
                                    let (ticket, response) = dispatch.await;
                                    request_finished(&controls, &mut deliveries, ticket, response).await?;
                                } else {
                                    requests.spawn(dispatch);
                                }
                            }
                            Command::ResetTransfer {ticket, handle} => {
                                if resets.len() >= config.limits.max_device_concurrent_operations as usize {
                                    send_reply(&controls, ticket, serde_json::Value::Bool(false), false).await?;
                                    continue;
                                }
                                let daemon = daemon.clone();
                                let carrier = carrier.clone();
                                let frame = DataFrame::cancel_transfer(session_id.clone(), handle);
                                resets.spawn(async move {
                                    (ticket, daemon.handle_data_frame(&carrier, frame).await.is_ok())
                                });
                            }
                            Command::Resources {ticket} => {
                                send_reply(&controls, ticket, serde_json::to_value(daemon.local_resources()).map_err(io::Error::other)?, false).await?;
                            }
                            Command::Close {ticket, cause} => {
                                let closed = daemon.close_isolated_session(&session_id, cause).await;
                                reply(&controls, ticket, serde_json::json!({"closed":closed})).await?;
                            }
                            Command::Detach {ticket} => {
                                daemon.detach_isolated_session(&session_id).await.map_err(|_| io::Error::other("worker detach failed"))?;
                                reply(&controls, ticket, serde_json::Value::Null).await?;
                            }
                            Command::Finish {ticket, delivered} => {
                                match deliveries.get_mut(&ticket) {
                                    Some(Delivery::Running {discarded, abandon_wait}) if !delivered => {
                                        *discarded = true;
                                        if let Some(abandon_wait) = abandon_wait.take() {
                                            let _ = abandon_wait.send(());
                                            // Retire this waiter and any response that won the race
                                            // before a following detach or retry can reach dispatch.
                                            while deliveries.contains_key(&ticket) {
                                                let (finished, response) = requests.join_next().await
                                                    .ok_or_else(|| io::Error::other("abandoned worker wait disappeared"))?
                                                    .map_err(io::Error::other)?;
                                                request_finished(&controls, &mut deliveries, finished, response).await?;
                                            }
                                        }
                                    }
                                    Some(Delivery::Pending(_)) => {
                                        if let Some(Delivery::Pending(Some(handoff))) = deliveries.remove(&ticket)
                                            && delivered
                                        {
                                            handoff.complete();
                                        }
                                    }
                                    _ => {}
                                }
                            }
                        }
                    }
                    }
                }
            }
        }
    };
    // Resource TTLs belong to this engine; Session idle/grace expiry stays in the broker.
    // Keep this future scoped to serve so shutdown cannot leave a detached sweep task.
    let maintenance = async {
        let mut interval = tokio::time::interval(Duration::from_millis(100));
        interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        loop {
            interval.tick().await;
            daemon.maintenance().await;
        }
    };
    let (result, output_finished) = tokio::select! {
        result = outcome => (result, false),
        result = &mut output => (result.map_err(io::Error::other).and_then(|result| result), true),
        () = maintenance => unreachable!("maintenance runs until the worker stops"),
    };
    carrier.close();
    drop(incoming);
    requests.abort_all();
    while requests.join_next().await.is_some() {}
    drop(deliveries);
    daemon.drain(Duration::from_secs(3)).await;
    if !output_finished {
        output.abort();
        let _ = output.await;
    }
    result
}

async fn request_finished(
    controls: &mpsc::Sender<ControlResponse>,
    deliveries: &mut BTreeMap<u64, Delivery>,
    ticket: u64,
    response: Option<CarrierResponse>,
) -> io::Result<()> {
    if matches!(
        deliveries.remove(&ticket),
        Some(Delivery::Running {
            discarded: false,
            ..
        })
    ) && let Some(response) = response
    {
        let (payload, handoff) = response.into_parts();
        deliveries.insert(ticket, Delivery::Pending(handoff));
        reply(
            controls,
            ticket,
            serde_json::from_slice(&payload).map_err(io::Error::other)?,
        )
        .await?;
    }
    Ok(())
}

async fn reply(
    channel: &mpsc::Sender<ControlResponse>,
    ticket: u64,
    payload: serde_json::Value,
) -> io::Result<()> {
    send_reply(channel, ticket, payload, true).await
}

async fn send_reply(
    channel: &mpsc::Sender<ControlResponse>,
    ticket: u64,
    payload: serde_json::Value,
    requires_finish: bool,
) -> io::Result<()> {
    channel
        .send(ControlResponse {
            payload: serde_json::to_vec(&Reply {
                ticket,
                payload,
                requires_finish,
            })
            .map_err(io::Error::other)?,
            handoff: None,
        })
        .await
        .map_err(io::Error::other)
}

// Own the reader so a sibling completion never discards partial frame bytes.
async fn read_next<R: AsyncRead + Unpin>(
    mut reader: R,
    control: usize,
    data: usize,
) -> (R, io::Result<Option<InboundFrame>>) {
    let frame = stdio::read_frame(&mut reader, control, data).await;
    (reader, frame)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use tokio::io::AsyncWriteExt;

    fn frame(command: Command) -> Vec<u8> {
        let body = serde_json::to_vec(&command).unwrap();
        let mut bytes = format!("Content-Length: {}\r\n\r\n", body.len()).into_bytes();
        bytes.extend(body);
        bytes
    }
    fn request(ticket: u64, method: &str, params: serde_json::Value) -> Vec<u8> {
        frame(Command::Request {
            ticket,
            environment: Default::default(),
            remaining: None,
            payload: json!({"jsonrpc":"2.0", "id":ticket, "eip_session":"session-framing-1", "eip_owner_epoch":1, "method":method, "params":params}),
        })
    }
    async fn received(reader: &mut (impl AsyncRead + Unpin)) -> Reply {
        let Some(InboundFrame::Control(bytes)) = tokio::time::timeout(
            Duration::from_secs(3),
            stdio::read_frame(reader, 1 << 20, 1 << 20),
        )
        .await
        .unwrap()
        .unwrap() else {
            panic!("expected control reply");
        };
        serde_json::from_slice(&bytes).unwrap()
    }

    #[tokio::test]
    async fn private_resource_snapshot_uses_the_worker_engine() {
        let workspace = tempfile::tempdir().unwrap();
        let mut config = Config::for_test("device-resources");
        config.default_working_directory =
            crate::device_path::from_native(workspace.path()).unwrap();
        let cwd = config.default_working_directory.clone();
        let system_info = crate::monitoring::system_info(&config);
        let limits = config.limits.clone();
        let (client, server) = tokio::io::duplex(65536);
        let (reader, writer) = tokio::io::split(server);
        let task = tokio::spawn(serve(
            reader,
            writer,
            config,
            1,
            "session-resources-1".into(),
            &[],
        ));
        let (reader, writer) = tokio::io::split(client);
        let client = super::super::client::Client::connect(reader, writer, &limits)
            .await
            .unwrap();
        assert_eq!(client.ready.working_directory, cwd);
        assert_eq!(client.ready.path_style, crate::device_path::path_style());
        assert_eq!(client.ready.system_info, system_info);
        assert!(client.ready.shell_profiles.is_empty());
        assert!(
            client
                .ready
                .available_methods
                .iter()
                .any(|method| method == "environment.readiness")
        );
        assert!(!client.ready.execution_features.signal_terminate);
        let resources = serde_json::to_value(client.resources().await.unwrap()).unwrap();
        assert_eq!(
            resources,
            json!({"processes":0,"transfers":0,"retained_output_bytes":0,"metrics_incomplete":false,"work_active":false,"work_unknown":false})
        );
        let (send, mut frames) = mpsc::channel(8);
        client.attach(send, Default::default());
        let mut handle = None;
        for (method, params) in [
            (
                "environment.readiness",
                json!({"context":{"operation_id":"ready"}}),
            ),
            (
                "file.open_writer",
                json!({"context":{"operation_id":"open"},"path":{"path":crate::device_path::from_native(&workspace.path().join("file")).unwrap()}, "mode":"create"}),
            ),
        ] {
            let response = client.request(json!({"jsonrpc":"2.0", "id":1, "method":method, "params":params, "eip_session":"session-resources-1", "eip_owner_epoch":1}), Default::default()).await.unwrap();
            let body: serde_json::Value = serde_json::from_slice(&response.payload).unwrap();
            assert!(body.get("result").is_some(), "{body}");
            handle = body["result"]["writer"].as_str().map(str::to_owned);
            response.handoff.complete();
        }
        let snapshot = async || serde_json::to_value(client.resources().await.unwrap()).unwrap();
        assert_eq!(snapshot().await["work_active"], false);
        client
            .data(crate::eip::DataFrame {
                session_id: "session-resources-1".into(),
                kind: crate::eip::DataFrameKind::Attach,
                handle: handle.unwrap(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .unwrap();
        assert_eq!(
            tokio::time::timeout(Duration::from_secs(3), frames.recv())
                .await
                .unwrap()
                .unwrap()
                .kind,
            crate::eip::DataFrameKind::Attached
        );
        assert_eq!(snapshot().await["work_active"], true);
        client.detach().await.unwrap();
        assert_eq!(snapshot().await["work_active"], false);
        assert!(
            client
                .close_worker(crate::daemon::CloseCause::Closed)
                .await
                .unwrap()
        );
        client.shutdown();
        drop(client);
        tokio::time::timeout(Duration::from_secs(5), task)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
    }

    #[tokio::test]
    async fn idle_worker_reclaims_expired_writer() {
        let workspace = std::env::temp_dir()
            .join(crate::operation::random_selector("worker-expiry-test").unwrap());
        std::fs::create_dir(&workspace).unwrap();
        let mut config = Config::for_test("device-framing");
        config.default_working_directory = crate::device_path::from_native(&workspace).unwrap();
        let (client, server) = tokio::io::duplex(4096);
        let (reader, writer) = tokio::io::split(server);
        let task = tokio::spawn(serve(
            reader,
            writer,
            config,
            1,
            "session-framing-1".into(),
            &[],
        ));
        let (mut reader, mut writer) = tokio::io::split(client);
        assert_eq!(received(&mut reader).await.ticket, 0);
        for (ticket, method, params) in [
            (
                1,
                "environment.readiness",
                json!({"context":{"operation_id":"op-ready"}}),
            ),
            (
                2,
                "file.open_writer",
                json!({
                    "context":{"operation_id":"op-writer"},
                    "path":{"path":crate::device_path::from_native(&workspace.join("target")).unwrap()},
                    "mode":"create", "transfer_timeout_ms":100,
                }),
            ),
        ] {
            writer
                .write_all(&request(ticket, method, params))
                .await
                .unwrap();
            let response = received(&mut reader).await;
            assert!(
                response.payload.get("result").is_some(),
                "{:?}",
                response.payload
            );
            writer
                .write_all(&frame(Command::Finish {
                    ticket,
                    delivered: true,
                }))
                .await
                .unwrap();
        }
        // No new resource request should be needed to trigger expiration.
        tokio::time::timeout(Duration::from_secs(3), async {
            while std::fs::read_dir(&workspace).unwrap().any(|entry| {
                entry
                    .unwrap()
                    .file_name()
                    .to_string_lossy()
                    .starts_with(".eip-stage-")
            }) {
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
        })
        .await
        .expect("expired staging file was not reclaimed");
        writer
            .write_all(&request(3, "session.keepalive", json!({})))
            .await
            .unwrap();
        assert_eq!(
            received(&mut reader).await.payload["result"],
            json!({"alive":true})
        );
        drop(writer);
        drop(reader);
        tokio::time::timeout(Duration::from_secs(5), task)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        std::fs::remove_dir_all(workspace).unwrap();
    }

    #[tokio::test]
    async fn delegated_attach_rejects_an_epoch_older_than_the_published_route() {
        let config = Config::for_test("device-framing");
        let (client, server) = tokio::io::duplex(65536);
        let (mut reader, mut writer) = tokio::io::split(client);
        let (input, output) = tokio::io::split(server);
        let worker = tokio::spawn(serve(
            input,
            output,
            config,
            1,
            "session-framing-1".into(),
            &[],
        ));
        assert_eq!(received(&mut reader).await.ticket, 0);
        let attach = |ticket, epoch| {
            frame(Command::Request {
                ticket,
                environment: Default::default(),
                remaining: None,
                payload: json!({"jsonrpc":"2.0","id":ticket,"eip_session":"session-framing-1","eip_owner_epoch":epoch,"method":"session.attach","params":{}}),
            })
        };
        writer
            .write_all(&frame(Command::Detach { ticket: 1 }))
            .await
            .unwrap();
        assert_eq!(received(&mut reader).await.ticket, 1);
        writer.write_all(&attach(2, 3)).await.unwrap();
        let current = received(&mut reader).await;
        assert_eq!(
            current.payload["result"]["descriptor"]["owner_epoch"], 3,
            "{:?}",
            current.payload
        );
        writer
            .write_all(&frame(Command::Finish {
                ticket: 2,
                delivered: true,
            }))
            .await
            .unwrap();
        writer.write_all(&attach(3, 2)).await.unwrap();
        let stale = received(&mut reader).await;
        assert_eq!(
            stale.payload["error"]["data"]["error_type"], "conflict",
            "{:?}",
            stale.payload
        );
        writer.write_all(&attach(4, 3)).await.unwrap();
        let repeat = received(&mut reader).await;
        assert_eq!(
            repeat.payload["error"]["data"]["error_type"], "conflict",
            "{:?}",
            repeat.payload
        );
        drop(writer);
        drop(reader);
        worker.await.unwrap().unwrap();
    }

    #[tokio::test]
    async fn detached_worker_can_close_from_a_prefetched_frame() {
        let config = Config::for_test("device-framing");
        let (client, server) = tokio::io::duplex(4096);
        let (reader, writer) = tokio::io::split(server);
        let task = tokio::spawn(serve(
            reader,
            writer,
            config,
            1,
            "session-framing-1".into(),
            &[],
        ));
        let (mut reader, mut writer) = tokio::io::split(client);
        assert_eq!(received(&mut reader).await.ticket, 0);
        // Prefetching Close with Detach must not lose the second frame.
        let mut commands = frame(Command::Detach { ticket: 1 });
        commands.extend(frame(Command::Close {
            ticket: 2,
            cause: crate::daemon::CloseCause::Closed,
        }));
        writer.write_all(&commands).await.unwrap();
        assert_eq!(received(&mut reader).await.ticket, 1);
        let closed = received(&mut reader).await;
        assert_eq!(closed.ticket, 2);
        assert_eq!(closed.payload, json!({"closed": true}));
        drop(writer);
        drop(reader);
        tokio::time::timeout(Duration::from_secs(5), task)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
    }

    #[tokio::test]
    async fn takeover_during_worker_operation_uses_outer_admission_authority() {
        let config = Config::for_test("device-framing");
        let (client, server) = tokio::io::duplex(65536);
        let (reader, writer) = tokio::io::split(server);
        let task = tokio::spawn(serve(
            reader,
            writer,
            config,
            1,
            "session-framing-1".into(),
            &[],
        ));
        let (mut reader, mut writer) = tokio::io::split(client);
        assert_eq!(received(&mut reader).await.ticket, 0);
        writer
            .write_all(&request(
                1,
                "environment.readiness",
                json!({"context":{"operation_id":"ready"}}),
            ))
            .await
            .unwrap();
        assert!(received(&mut reader).await.payload.get("result").is_some());
        writer
            .write_all(&frame(Command::Finish {
                ticket: 1,
                delivered: true,
            }))
            .await
            .unwrap();
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let mut wait = json!({
            "context":{"operation_id":"waiting", "timeout_ms":10000},
            "target":{"protocol":"tcp", "address":"loopback", "port":listener.local_addr().unwrap().port()},
            "desired_status":"not_listening"
        });
        writer
            .write_all(&request(2, "port.wait", wait.clone()))
            .await
            .unwrap();
        writer
            .write_all(&request(3, "session.keepalive", json!({})))
            .await
            .unwrap();
        assert_eq!(received(&mut reader).await.ticket, 3);
        writer
            .write_all(&frame(Command::Finish {
                ticket: 2,
                delivered: false,
            }))
            .await
            .unwrap();
        writer
            .write_all(&frame(Command::Detach { ticket: 4 }))
            .await
            .unwrap();
        assert_eq!(received(&mut reader).await.ticket, 4);
        writer
            .write_all(&frame(Command::Request {
                ticket: 5,
                environment: Default::default(),
                remaining: None,
                payload: json!({"jsonrpc":"2.0", "id":5, "eip_session":"session-framing-1",
                "eip_owner_epoch":2, "method":"session.attach", "params":{}}),
            }))
            .await
            .unwrap();
        let attached = received(&mut reader).await;
        assert_eq!(attached.ticket, 5);
        assert!(
            attached.payload.get("result").is_some(),
            "{:?}",
            attached.payload
        );
        // Reuse the abandoned ID with the already-listening socket, so the retry
        // cannot depend on timing a refused connection. Its helper still uses epoch 1.
        wait["desired_status"] = json!("listening");
        writer
            .write_all(&request(6, "port.wait", wait))
            .await
            .unwrap();
        let completed = received(&mut reader).await;
        assert_eq!(completed.ticket, 6);
        assert!(
            completed.payload.get("result").is_some(),
            "{:?}",
            completed.payload
        );
        drop(writer);
        drop(reader);
        tokio::time::timeout(Duration::from_secs(5), task)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
    }

    #[tokio::test]
    async fn request_completion_preserves_a_partially_received_next_frame() {
        let config = Config::for_test("device-framing");
        let (client, server) = tokio::io::duplex(4096);
        let (reader, writer) = tokio::io::split(server);
        let task = tokio::spawn(serve(
            reader,
            writer,
            config,
            1,
            "session-framing-1".into(),
            &[],
        ));
        let (mut reader, mut writer) = tokio::io::split(client);
        assert_eq!(received(&mut reader).await.ticket, 0);
        writer
            .write_all(&request(
                1,
                "environment.readiness",
                json!({"context":{"operation_id":"op-ready"}}),
            ))
            .await
            .unwrap();
        assert_eq!(received(&mut reader).await.ticket, 1);
        writer
            .write_all(&frame(Command::Finish {
                ticket: 1,
                delivered: true,
            }))
            .await
            .unwrap();
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        writer.write_all(&request(2, "port.wait", json!({"context":{"operation_id":"op-wait", "timeout_ms":100}, "target":{"protocol":"tcp","address":"loopback","port":listener.local_addr().unwrap().port()}, "desired_status":"not_listening"}))).await.unwrap();
        let next = request(3, "session.keepalive", json!({}));
        writer.write_all(&next[..next.len() - 3]).await.unwrap();
        // A response becomes writable while the next request is missing its tail.
        assert_eq!(received(&mut reader).await.ticket, 2);
        writer.write_all(&next[next.len() - 3..]).await.unwrap();
        assert_eq!(received(&mut reader).await.ticket, 3);
        drop(writer);
        drop(reader);
        tokio::time::timeout(Duration::from_secs(5), task)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
    }
}
