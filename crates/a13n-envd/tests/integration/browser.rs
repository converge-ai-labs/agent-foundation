use super::{DeviceProcess, accept, initialize, request, result, ws_control};
use serde_json::{Value, json};
use std::{net::SocketAddr, time::Duration};
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
    net::{TcpListener, TcpSocket, TcpStream},
    time::{sleep, timeout},
};
use tokio_tungstenite::{WebSocketStream, accept_hdr_async};

const BROWSER_PATH: &str = "/devtools/browser/49d7b7a3-58a7-420f-ae71-aedf53bad5ad";
const STALLED_VERSION: &[u8] = b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{";

async fn begin_preparation(eip: &mut WebSocketStream<TcpStream>) -> (Value, Value) {
    let descriptor = result(ws_control(eip, request(None, "initialize", initialize())).await);
    let mut params = json!({
        "expected_device_id": "device-test",
        "expected_generation": descriptor["descriptor"]["generation"],
    });
    let describe = request(None, "browser.describe", params.clone());
    let state = result(ws_control(eip, describe.clone()).await);
    params["expected_slot"] = state["slot"].clone();
    let preparing = result(ws_control(eip, request(None, "browser.prepare", params)).await);
    assert_eq!(preparing["phase"], "preparing");
    (preparing, describe)
}

async fn prepare_browser(eip: &mut WebSocketStream<TcpStream>) -> Value {
    let (preparing, describe) = begin_preparation(eip).await;
    timeout(Duration::from_secs(8), async {
        loop {
            let state = result(ws_control(eip, describe.clone()).await);
            assert_eq!(state["slot"], preparing["slot"]);
            if matches!(
                state["phase"].as_str(),
                Some("prepared" | "failed" | "disconnected")
            ) {
                return state;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("browser preparation should settle")
}

async fn version_request(listener: &TcpListener) -> TcpStream {
    let (tcp, _) = listener.accept().await.unwrap();
    let mut lines = BufReader::new(tcp).lines();
    assert_eq!(
        lines.next_line().await.unwrap().unwrap(),
        "GET /json/version HTTP/1.1"
    );
    let mut headers = Vec::new();
    loop {
        let header = lines
            .next_line()
            .await
            .unwrap()
            .unwrap()
            .to_ascii_lowercase();
        if header.is_empty() {
            break;
        }
        headers.push(header);
    }
    assert!(headers.contains(&format!("host: {}", listener.local_addr().unwrap())));
    assert!(
        headers
            .iter()
            .any(|header| header == "accept-encoding: identity")
    );
    assert!(
        !headers
            .iter()
            .any(|header| header.starts_with("authorization:"))
    );
    lines.into_inner().into_inner()
}

async fn send_version(
    tcp: &mut TcpStream,
    status: &str,
    headers: &str,
    body: &str,
) -> std::io::Result<()> {
    tcp.write_all(
        format!(
            "HTTP/1.1 {status}\r\nContent-Length: {}\r\n{headers}Connection: close\r\n\r\n{body}",
            body.len(),
        )
        .as_bytes(),
    )
    .await
}

#[allow(
    clippy::result_large_err,
    reason = "tungstenite's handshake callback uses a response error"
)]
async fn accept_browser(listener: &TcpListener) -> WebSocketStream<TcpStream> {
    let (tcp, _) = listener.accept().await.unwrap();
    accept_hdr_async(
        tcp,
        |request: &tokio_tungstenite::tungstenite::handshake::server::Request, response| {
            assert_eq!(request.uri().path(), BROWSER_PATH);
            assert_eq!(
                request.headers()["host"],
                listener.local_addr().unwrap().to_string()
            );
            assert!(!request.headers().contains_key("authorization"));
            Ok(response)
        },
    )
    .await
    .unwrap()
}

#[tokio::test]
async fn operator_cdp_url_http_discovery_and_direct_websocket_prepare_the_browser() {
    for discover in [true, false] {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let websocket_url = format!("ws://{address}{BROWSER_PATH}");
        let host = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let device = DeviceProcess::start_with(
            "daemon",
            "reverse_websocket",
            host.local_addr().unwrap(),
            json!({"browser":{"mode":"auto","cdp_url":"http://invalid.example:9222"}}),
            |command, _| {
                if discover {
                    command
                        .env("A13N_ENVD_BROWSER_CDP_URL", "http://invalid.example:9222")
                        .arg("--browser-cdp-url")
                        .arg(format!("http://localhost:{}", address.port()));
                } else {
                    command.env("A13N_ENVD_BROWSER_CDP_URL", &websocket_url);
                }
            },
        );
        let local = tokio::spawn(async move {
            if discover {
                let mut tcp = version_request(&listener).await;
                send_version(
                    &mut tcp,
                    "200 OK",
                    "",
                    &json!({"webSocketDebuggerUrl":websocket_url}).to_string(),
                )
                .await
                .unwrap();
            }
            accept_browser(&listener).await
        });
        let mut eip = accept(&host).await;
        let state = prepare_browser(&mut eip).await;
        assert_eq!(state["phase"], "prepared", "{state}");
        assert_eq!(state["mode"], "attach");
        assert!(!state.to_string().contains(&address.to_string()));
        drop(local.await.unwrap());
        // A prepared socket can disconnect before the Host claims it. That
        // outcome ends the attach slot and cannot start a managed browser.
        let after_close = timeout(Duration::from_secs(3), async {
            loop {
                let state = result(ws_control(&mut eip, request(None, "browser.describe", json!({
                    "expected_device_id": state["device_id"], "expected_generation": state["generation"],
                }))).await);
                if state["phase"] != "prepared" { break state; }
                sleep(Duration::from_millis(10)).await;
            }
        }).await.unwrap();
        assert_eq!(after_close["phase"], "disconnected", "{after_close}");
        assert_eq!(after_close["mode"], "attach");
        device.stop().await;
    }
}

#[tokio::test]
async fn cdp_discovery_errors_do_not_trigger_auto_fallback() {
    for case in [
        "wrong_port",
        "page",
        "malformed",
        "refused_upgrade",
        "oversize",
        "redirect",
        "denied",
        "timeout",
    ] {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let other = if address.port() == 9222 { 9223 } else { 9222 };
        let (status, headers, body, reason) = match case {
            "wrong_port" => (
                "200 OK",
                "",
                json!({"webSocketDebuggerUrl":format!("ws://127.0.0.1:{other}{BROWSER_PATH}")})
                    .to_string(),
                "endpoint_invalid",
            ),
            "page" => (
                "200 OK",
                "",
                json!({"webSocketDebuggerUrl":format!("ws://{address}/devtools/page/some-target")})
                    .to_string(),
                "endpoint_invalid",
            ),
            "malformed" => ("200 OK", "", "{invalid".into(), "endpoint_invalid"),
            "refused_upgrade" => (
                "200 OK",
                "",
                json!({"webSocketDebuggerUrl":format!("ws://{address}{BROWSER_PATH}")}).to_string(),
                "local_connection_failed",
            ),
            "oversize" => (
                "200 OK",
                "",
                format!(
                    "{}{}",
                    json!({"webSocketDebuggerUrl":format!("ws://{address}{BROWSER_PATH}")}),
                    " ".repeat(64 * 1024)
                ),
                "endpoint_invalid",
            ),
            "redirect" => (
                "302 Found",
                "Location: /redirected\r\n",
                String::new(),
                "endpoint_invalid",
            ),
            "denied" => ("403 Forbidden", "", String::new(), "approval_rejected"),
            "timeout" => ("", "", String::new(), "timeout"),
            _ => unreachable!(),
        };
        let host = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let device = DeviceProcess::start(
            "reverse_websocket",
            host.local_addr().unwrap(),
            json!({
                "browser": {"mode":"auto", "cdp_url":format!("http://{address}/json/version")},
            }),
        );
        let mut eip = accept(&host).await;
        let terminal = prepare_browser(&mut eip);
        let responding = async move {
            let mut tcp = version_request(&listener).await;
            if case == "refused_upgrade" {
                drop(listener);
            }
            if case == "timeout" {
                tcp.write_all(STALLED_VERSION).await.unwrap();
            } else {
                let response = send_version(&mut tcp, status, headers, &body).await;
                if case != "oversize" {
                    response.unwrap();
                }
            }
            tcp
        };
        let (state, mut tcp) = timeout(Duration::from_secs(9), async {
            tokio::join!(terminal, responding)
        })
        .await
        .unwrap();
        assert_eq!(state["phase"], "failed", "{case}: {state}");
        assert_eq!(state["mode"], "attach", "{case}: {state}");
        assert_eq!(state["reason"], reason, "{case}: {state}");
        if case == "timeout" {
            let read = timeout(Duration::from_secs(1), tcp.read(&mut [0]))
                .await
                .unwrap();
            assert_eq!(read.unwrap(), 0, "discovery timeout must close the socket");
        }
        device.stop().await;
    }
}

#[tokio::test]
async fn stopping_browser_preparation_closes_a_pending_discovery_request() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let host = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let device = DeviceProcess::start(
        "reverse_websocket",
        host.local_addr().unwrap(),
        json!({"browser":{"mode":"attach", "cdp_url":format!("http://{address}")}}),
    );
    let mut eip = accept(&host).await;
    let (state, _) = begin_preparation(&mut eip).await;
    let mut tcp = timeout(Duration::from_secs(2), version_request(&listener))
        .await
        .unwrap();
    tcp.write_all(STALLED_VERSION).await.unwrap();
    let stopping = result(
        ws_control(
            &mut eip,
            request(
                None,
                "browser.stop",
                json!({
                    "expected_device_id":state["device_id"],
                    "expected_generation":state["generation"],
                    "expected_slot":state["slot"],
                    "action":"stop",
                }),
            ),
        )
        .await,
    );
    assert_eq!(stopping["phase"], "stopping", "{stopping}");
    let read = timeout(Duration::from_secs(1), tcp.read(&mut [0]))
        .await
        .unwrap();
    assert_eq!(read.unwrap(), 0, "stopping must close the discovery socket");
    device.stop().await;
}

fn refused_socket() -> (TcpSocket, SocketAddr) {
    // Reserve the port for the test without listening on it.
    let socket = TcpSocket::new_v4().unwrap();
    socket.bind("127.0.0.1:0".parse().unwrap()).unwrap();
    let address = socket.local_addr().unwrap();
    (socket, address)
}

#[tokio::test]
async fn configured_cdp_refusal_falls_back_only_in_auto() {
    let (_refused, address) = refused_socket();
    for (policy, mode, reason) in [
        ("auto", "managed", "executable_not_found"),
        ("attach", "attach", "no_listener"),
    ] {
        let host = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let device = DeviceProcess::start_with(
            "daemon",
            "reverse_websocket",
            host.local_addr().unwrap(),
            json!({"browser": {"mode": policy, "cdp_url":format!("http://{address}")}}),
            |command, root| {
                if policy == "auto" {
                    command.env("A13N_ENVD_BROWSER_EXECUTABLE", root.join("missing-browser"));
                }
            },
        );
        let mut eip = accept(&host).await;
        let state = prepare_browser(&mut eip).await;
        assert_eq!(state["phase"], "failed", "{state}");
        assert_eq!(state["mode"], mode, "{state}");
        assert_eq!(state["reason"], reason, "{state}");
        device.stop().await;
    }
}

#[cfg(target_os = "linux")]
#[tokio::test]
async fn linux_attach_discovery_tries_package_roots_until_a_listener_or_hard_error() {
    use std::fs;
    let (_refused, stale) = refused_socket();
    for (primary, package, reason) in [
        (None, "snap/chromium/common/chromium", None),
        (
            Some(format!("{}\n{BROWSER_PATH}\n", stale.port())),
            ".var/app/org.chromium.Chromium/config/chromium",
            None,
        ),
        (
            Some("invalid file contents".into()),
            "snap/chromium/common/chromium",
            Some("endpoint_invalid"),
        ),
        (None, "snap/chromium/common/chromium", Some("no_endpoint")),
        (
            None,
            "snap/chromium/common/chromium",
            Some("endpoint_unreadable"),
        ),
    ] {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        let host = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let device = DeviceProcess::start_with(
            "daemon",
            "reverse_websocket",
            host.local_addr().unwrap(),
            json!({"browser": {"mode":"attach", "channel":"chromium"}}),
            |command, root| {
                let home = root.join("home");
                command.env("HOME", &home);
                let packaged = home.join(package);
                fs::create_dir_all(&packaged).unwrap();
                fs::write(
                    packaged.join("DevToolsActivePort"),
                    format!("{port}\n{BROWSER_PATH}\n"),
                )
                .unwrap();
                if let Some(primary) = primary {
                    let config = home.join(".config/chromium");
                    fs::create_dir_all(&config).unwrap();
                    fs::write(config.join("DevToolsActivePort"), primary).unwrap();
                }
                match reason {
                    Some("no_endpoint") => {
                        command.env("CHROME_USER_DATA_DIR", root.join("custom"));
                    }
                    Some("endpoint_unreadable") => {
                        command.env("CHROME_USER_DATA_DIR", "");
                    }
                    _ => (),
                }
            },
        );
        let mut eip = accept(&host).await;
        if let Some(reason) = reason {
            let state = prepare_browser(&mut eip).await;
            assert_eq!(state["phase"], "failed", "{state}");
            assert_eq!(state["reason"], reason, "{state}");
        } else {
            let (state, _socket) = timeout(Duration::from_secs(9), async {
                tokio::join!(prepare_browser(&mut eip), accept_browser(&listener))
            })
            .await
            .unwrap();
            assert_eq!(state["phase"], "prepared", "{state}");
        }
        device.stop().await;
    }
}

#[cfg(target_os = "linux")]
#[tokio::test]
async fn managed_launch_rejects_prospective_profiles_in_linux_package_roots() {
    for path in [
        "snap/chromium/common/chromium/profile",
        ".var/app/com.google.Chrome/config",
    ] {
        let host = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let device = DeviceProcess::start_with(
            "daemon",
            "reverse_websocket",
            host.local_addr().unwrap(),
            json!({"browser": {"mode":"managed", "executable":"/bin/true"}}),
            |command, root| {
                command
                    .env("HOME", root.join("home"))
                    .env("CHROME_USER_DATA_DIR", root.join("custom"))
                    .env(
                        "A13N_ENVD_BROWSER_PROFILE_DIR",
                        root.join("home").join(path),
                    );
            },
        );
        let mut eip = accept(&host).await;
        let state = prepare_browser(&mut eip).await;
        assert_eq!(state["phase"], "failed", "{state}");
        assert_eq!(state["reason"], "profile_unavailable", "{state}");
        assert!(!device.root.join("home").exists());
        device.stop().await;
    }
}
