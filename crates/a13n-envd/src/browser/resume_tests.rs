//! Exercise the owner against physical loopback sockets with a controllable clock.
use super::*;
use futures_util::SinkExt;
use serde_json::{Value, json};
use tokio::net::{TcpListener, TcpStream};
use tokio_tungstenite::{
    Connector, accept_async, accept_hdr_async,
    tungstenite::{
        handshake::server::{ErrorResponse, Request, Response},
        http::StatusCode,
    },
};

struct Peers {
    browser: Arc<Supervisor>,
    target: Arc<Target>,
    chrome: local::Socket,
    host: TcpListener,
    time: Arc<Mutex<Sample>>,
}

impl Peers {
    async fn prepared() -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let host = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let config = BrowserConfig {
            mode: Policy::Attach,
            cdp_url: Some(format!(
                "ws://{}/devtools/browser",
                listener.local_addr().unwrap()
            )),
            ..BrowserConfig::default()
        };
        let time = Arc::new(Mutex::new(Sample::default()));
        let clock = time.clone();
        let mut browser = Supervisor::new(
            config,
            crate::keep_awake::Activity::new(crate::config::KeepAwakeMode::Active),
            "device".into(),
            1,
        )
        .unwrap();
        browser.clock = Box::new(move || Ok(*clock.lock().unwrap()));
        let browser = Arc::new(browser);
        let target = Arc::new(Target {
            endpoint: format!("ws://{}/connect", host.local_addr().unwrap()),
            connector: Connector::Plain,
            authorization: HeaderValue::from_static("test"),
        });
        let owner = Owner {
            carrier: 1,
            target: &target,
            closed: &AtomicBool::new(false),
        };
        browser
            .prepare(owner, &browser.describe().slot, None)
            .unwrap();
        let socket = listener.accept().await.unwrap().0;
        assert_eq!(browser.activity.snapshot().0, 1);
        let chrome = accept_async(socket).await.unwrap();
        // Drop the listener: no further local approval or dial is possible.
        let peers = Self {
            browser,
            target,
            chrome,
            host,
            time,
        };
        peers.phase(Phase::Prepared).await;
        assert_eq!(peers.browser.activity.snapshot().0, 0);
        peers
    }

    fn owner(&self, carrier: u64) -> Owner<'_> {
        static CLOSED: AtomicBool = AtomicBool::new(false);
        Owner {
            carrier,
            target: &self.target,
            closed: &CLOSED,
        }
    }

    async fn phase(&self, phase: Phase) -> BrowserState {
        loop {
            let state = self.browser.describe();
            if state.phase == phase {
                return state;
            }
            assert_ne!(state.phase, Phase::Failed, "{state:?}");
            tokio::task::yield_now().await;
        }
    }

    async fn request(&mut self) -> Value {
        let text = self
            .chrome
            .next()
            .await
            .unwrap()
            .unwrap()
            .into_text()
            .unwrap();
        serde_json::from_str(&text).unwrap()
    }

    async fn reply(&mut self, value: Value) {
        self.chrome
            .send(Message::text(value.to_string()))
            .await
            .unwrap();
    }

    async fn begin_open(&mut self, carrier: u64, root: Option<&str>) -> TcpStream {
        let state = self.browser.describe();
        let opening = self
            .browser
            .open_cdp(
                self.owner(carrier),
                &state.slot,
                "ticket",
                Some("continuity"),
            )
            .unwrap();
        assert_eq!(opening.slot, state.slot);
        assert_eq!(opening.retained_slot, state.retained_slot);
        let attach = self.request().await;
        assert_eq!(self.browser.activity.snapshot().0, 1);
        assert_eq!(attach["method"], "Target.attachToBrowserTarget");
        assert!(attach["id"].as_i64().unwrap() < 0);
        let response = match root {
            Some(root) => json!({"id":attach["id"],"result":{"sessionId":root}}),
            None => json!({"id":attach["id"],"error":{"code":-32601}}),
        };
        self.reply(response).await;
        self.host.accept().await.unwrap().0
    }

    async fn open(&mut self, carrier: u64, root: Option<&str>) -> local::Socket {
        let socket = self.begin_open(carrier, root).await;
        #[allow(
            clippy::result_large_err,
            reason = "tungstenite handshake callback signature"
        )]
        let host = accept_hdr_async(socket, |_: &Request, mut response: Response| {
            response.headers_mut().insert(
                "sec-websocket-protocol",
                HeaderValue::from_static("a13n.cdp.v1"),
            );
            Ok(response)
        })
        .await
        .unwrap();
        self.phase(Phase::Connected).await;
        assert_eq!(self.browser.activity.snapshot().0, 0);
        host
    }

    async fn reject_upgrade(&mut self, root: &str, status: StatusCode) {
        let socket = self.begin_open(1, Some(root)).await;
        #[allow(
            clippy::result_large_err,
            reason = "tungstenite handshake callback signature"
        )]
        let result = accept_hdr_async(socket, |_: &Request, _: Response| {
            let mut rejection = ErrorResponse::new(None);
            *rejection.status_mut() = status;
            Err(rejection)
        })
        .await;
        assert!(result.is_err());
    }

    async fn hold(&mut self) -> BrowserState {
        let mut host = self.open(1, Some("B1")).await;
        host.close(None).await.unwrap();
        self.detach("B1").await
    }

    async fn assert_failed(&mut self, reason: Reason) {
        assert!(self.chrome.next().await.unwrap().unwrap().is_close());
        let failed = self.phase(Phase::Failed).await;
        assert_eq!(failed.reason, Some(reason));
        assert!(failed.retained_slot.is_none());
    }

    async fn detach(&mut self, root: &str) -> BrowserState {
        let request = self.request().await;
        assert_eq!(request["method"], "Target.detachFromTarget");
        assert_eq!(request["params"]["sessionId"], root);
        let stopping = self.browser.describe();
        assert_eq!(stopping.phase, Phase::Stopping);
        assert!(stopping.retained_slot.is_none());
        self.reply(json!({"id":request["id"],"result":{}})).await;
        self.phase(Phase::Disconnected).await
    }
}

#[tokio::test]
async fn missing_or_wrong_upgrade_subprotocol_terminates_retention() {
    timeout(Duration::from_secs(8), async {
        for protocol in [None, Some("eip.v1")] {
            let mut peers = Peers::prepared().await;
            peers.hold().await;
            let socket = peers.begin_open(1, Some("B2")).await;
            #[allow(
                clippy::result_large_err,
                reason = "tungstenite handshake callback signature"
            )]
            let _host = accept_hdr_async(socket, |_: &Request, mut response: Response| {
                if let Some(protocol) = protocol {
                    response
                        .headers_mut()
                        .insert("sec-websocket-protocol", HeaderValue::from_static(protocol));
                }
                Ok(response)
            })
            .await
            .unwrap();
            peers.assert_failed(Reason::ProtocolError).await;
        }
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn initial_upgrade_failure_and_unauthorized_resume_close_chrome() {
    timeout(Duration::from_secs(8), async {
        let mut initial = Peers::prepared().await;
        initial
            .reject_upgrade("B1", StatusCode::SERVICE_UNAVAILABLE)
            .await;
        initial.assert_failed(Reason::TunnelFailed).await;

        let mut resume = Peers::prepared().await;
        resume.hold().await;
        resume.reject_upgrade("B2", StatusCode::FORBIDDEN).await;
        resume.assert_failed(Reason::Unauthorized).await;
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn transient_resume_failure_keeps_the_original_hold_deadlines() {
    timeout(Duration::from_secs(8), async {
        for (awake, elapsed) in [(300, 3600), (240, 12 * 3600)] {
            let mut peers = Peers::prepared().await;
            let held = peers.hold().await;
            *peers.time.lock().unwrap() = Sample {
                awake: Duration::from_secs(200),
                elapsed: Duration::from_secs(3000),
            };
            peers
                .reject_upgrade("B2", StatusCode::SERVICE_UNAVAILABLE)
                .await;
            let retry = peers.detach("B2").await;
            assert_eq!(retry.reason, Some(Reason::TunnelFailed));
            assert_ne!(retry.slot, held.slot);
            assert!(retry.retained_slot.is_some());
            assert_eq!(retry.retained_slot, held.retained_slot);
            *peers.time.lock().unwrap() = Sample {
                awake: Duration::from_secs(awake),
                elapsed: Duration::from_secs(elapsed),
            };
            assert!(
                peers
                    .browser
                    .open_cdp(peers.owner(1), &retry.slot, "ticket", Some("continuity"))
                    .is_err()
            );
            peers.browser.shutdown().await;
        }
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn carrier_loss_and_suspend_fence_commands_without_reopening_chrome() {
    timeout(Duration::from_secs(8), async {
        let mut peers = Peers::prepared().await;
        let local_id = peers.browser.describe().slot;
        let mut first = peers.open(1, Some("B1")).await;
        let command =
            || Message::binary(b"\x01{\"method\":\"Target.getTargets\",\"id\":1}".to_vec());
        first.send(command()).await.unwrap();
        let request = peers.request().await;
        assert_eq!(request["id"], 1);
        assert_eq!(request["sessionId"], "B1");
        first
            .send(Message::binary(vec![0; 256 * 1024]))
            .await
            .unwrap();
        assert!(peers.browser.carrier_lost(1).is_none());
        let fenced = peers.browser.describe();
        assert_eq!(fenced.phase, Phase::Stopping);
        assert_ne!(fenced.slot, local_id);
        let held = peers.detach("B1").await;
        assert_eq!(held.slot, fenced.slot);
        assert_eq!(held.retained_slot.as_ref(), Some(&local_id));
        assert!(
            peers
                .browser
                .open_cdp(peers.owner(2), &held.slot, "ticket", None)
                .is_err()
        );
        assert!(
            peers
                .browser
                .stop(peers.owner(2), &local_id, Action::Stop)
                .is_err()
        );
        peers
            .reply(json!({"method":"Target.targetCreated", "sessionId":"B1"}))
            .await;
        let mut second = peers.open(2, Some("B2")).await;
        assert!(peers.browser.carrier_lost(1).is_none());
        second.send(command()).await.unwrap();
        let request = peers.request().await;
        assert_eq!(request["id"], 2);
        assert_eq!(request["sessionId"], "B2");
        peers.reply(json!({"id":1, "result":{}})).await;
        peers.reply(json!({"id":2, "error":{"code":-32001}})).await;
        let received = second.next().await.unwrap().unwrap().into_data();
        assert_eq!(
            serde_json::from_slice::<Value>(&received[1..]).unwrap(),
            json!({"id":1,"error":{"code":-32001}})
        );
        peers.time.lock().unwrap().elapsed = Duration::from_secs(21);
        second
            .send(Message::binary(
                b"\x01{\"method\":\"Page.reload\",\"id\":2}".to_vec(),
            ))
            .await
            .unwrap();
        // The next local message must be detach, never the stale Page.reload.
        let held = peers.detach("B2").await;
        assert_eq!(held.reason, Some(Reason::Timeout));
        assert_eq!(held.retained_slot, Some(local_id));
        peers
            .browser
            .stop(peers.owner(2), &held.slot, Action::Disconnect)
            .unwrap();
        assert!(
            peers
                .phase(Phase::Disconnected)
                .await
                .retained_slot
                .is_none()
        );
        assert!(peers.chrome.next().await.unwrap().unwrap().is_close());
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn rejection_uses_a_single_non_resumable_tunnel_and_bad_detach_fails_closed() {
    timeout(Duration::from_secs(8), async {
        for root in [None, Some("B1")] {
            let mut peers = Peers::prepared().await;
            let mut host = peers.open(1, root).await;
            assert_eq!(
                peers.browser.describe().retained_slot.is_some(),
                root.is_some()
            );
            host.close(None).await.unwrap();
            if root.is_some() {
                let request = peers.request().await;
                peers
                    .reply(json!({"id":request["id"], "error":{"code":-32001}}))
                    .await;
            }
            assert!(
                peers
                    .phase(Phase::Disconnected)
                    .await
                    .retained_slot
                    .is_none()
            );
            assert!(peers.chrome.next().await.unwrap().unwrap().is_close());
        }
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn rotated_credentials_or_expired_hold_prevent_reclaim() {
    timeout(Duration::from_secs(8), async {
        for cause in ["expiry", "rotation", "revocation"] {
            let mut peers = Peers::prepared().await;
            let held = peers.hold().await;
            if cause == "rotation" {
                peers.browser.check_target(Some(&Target {
                    endpoint: peers.target.endpoint.clone(),
                    connector: Connector::Plain,
                    authorization: HeaderValue::from_static("changed"),
                }));
                assert_eq!(peers.browser.describe().reason, Some(Reason::Unauthorized));
            } else if cause == "revocation" {
                peers.browser.check_target(None);
                assert_eq!(peers.browser.describe().reason, Some(Reason::Unauthorized));
            } else {
                peers.time.lock().unwrap().elapsed = Duration::from_secs(12 * 3600);
            }
            assert!(
                peers
                    .browser
                    .open_cdp(peers.owner(2), &held.slot, "ticket", Some("continuity"))
                    .is_err()
            );
            let closed = peers.chrome.next().await;
            assert!(!matches!(closed, Some(Ok(Message::Text(_)))));
            assert!(peers.browser.describe().retained_slot.is_none());
        }
    })
    .await
    .unwrap();
}
