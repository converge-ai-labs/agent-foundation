use std::{
    fs,
    io::{BufRead, BufReader, ErrorKind, Write},
    net::{SocketAddr, TcpListener, TcpStream},
    process::{Child, Command, Stdio},
    thread::sleep,
    time::{Duration, Instant},
};

struct Fixture {
    root: tempfile::TempDir,
    client: reqwest::blocking::Client,
}

impl Fixture {
    fn new() -> Self {
        let _ = rustls::crypto::ring::default_provider().install_default();
        Self {
            root: tempfile::tempdir().unwrap(),
            client: reqwest::blocking::Client::builder()
                .no_proxy()
                .timeout(Duration::from_secs(1))
                .build()
                .unwrap(),
        }
    }

    fn command(&self) -> Command {
        let mut command = Command::new(env!("CARGO_BIN_EXE_a13n-envd"));
        for (name, _) in std::env::vars_os() {
            if name.to_string_lossy().starts_with("A13N_ENVD_") {
                command.env_remove(name);
            }
        }
        command
            .arg("daemon")
            .current_dir(self.root.path())
            .env("TOKIO_WORKER_THREADS", "2")
            .env("A13N_ENVD_RUNTIME_DIR", self.root.path().join("runtime"))
            .env("A13N_ENVD_STATE_DIR", self.root.path().join("installation"))
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(fs::File::create(self.root.path().join("stderr")).unwrap());
        command
    }

    fn start(
        &self,
        with_http: bool,
        command: impl Fn(SocketAddr, Option<SocketAddr>) -> Command,
    ) -> (Running, SocketAddr, Option<SocketAddr>) {
        for _ in 0..5 {
            let probe = TcpListener::bind("127.0.0.1:0").unwrap();
            let http = with_http.then(|| TcpListener::bind("127.0.0.1:0").unwrap());
            let probe_addr = probe.local_addr().unwrap();
            let http_addr = http.as_ref().map(|listener| listener.local_addr().unwrap());
            let mut command = command(probe_addr, http_addr);
            // The CLI accepts addresses, not inherited listeners. Hold both ports
            // until launch so they cannot be allocated to one another.
            drop((probe, http));
            let mut child = Running(command.spawn().unwrap());
            match self.wait(&mut child.0, probe_addr, http_addr) {
                Ok(()) => return (child, probe_addr, http_addr),
                Err(log) if address_in_use(&log) => continue,
                Err(log) => panic!("a13n-envd failed: {log}"),
            }
        }
        panic!(
            "a13n-envd could not reserve probe or HTTP ports after five attempts: {}",
            self.log()
        );
    }

    fn wait(
        &self,
        child: &mut Child,
        probe: SocketAddr,
        http: Option<SocketAddr>,
    ) -> Result<(), String> {
        let ready = |address, expected| {
            self.client
                .get(format!("http://{address}/healthz"))
                .send()
                .is_ok_and(|response| response.status() == expected)
        };
        let deadline = Instant::now() + Duration::from_secs(10);
        loop {
            if child.try_wait().unwrap().is_some() {
                return Err(self.log());
            }
            if ready(probe, 200) && http.is_none_or(|address| ready(address, 405)) {
                return Ok(());
            }
            assert!(Instant::now() < deadline, "{}", self.log());
            sleep(Duration::from_millis(20));
        }
    }

    fn log(&self) -> String {
        fs::read_to_string(self.root.path().join("stderr")).unwrap()
    }
}

fn address_in_use(log: &str) -> bool {
    #[cfg(unix)]
    let errno = libc::EADDRINUSE;
    #[cfg(windows)]
    let errno = 10048; // WSAEADDRINUSE
    let error = std::io::Error::from_raw_os_error(errno).to_string();
    log.contains(&error)
}

struct Running(Child);
impl Drop for Running {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

#[test]
fn health_is_opt_in_and_does_not_bind_when_disabled() {
    let fixture = Fixture::new();
    let held = TcpListener::bind("127.0.0.1:0").unwrap();
    for config in ["{}", r#"{"health":{"enabled":false}}"#] {
        let mut command = fixture.command();
        command
            .env("A13N_ENVD_CONFIG_JSON", config)
            .env(
                "A13N_ENVD_HEALTH_BIND",
                held.local_addr().unwrap().to_string(),
            )
            .stdin(Stdio::null());
        assert!(command.status().unwrap().success(), "{}", fixture.log());
    }
}

#[test]
fn probe_routes_are_public_and_expose_no_eip_or_device_details() {
    let fixture = Fixture::new();
    let (mut child, probe, _) = fixture.start(false, |probe, _| {
        let mut command = fixture.command();
        command
            .env("A13N_ENVD_HEALTH_ENABLED", "true")
            .env("A13N_ENVD_HEALTH_BIND", probe.to_string());
        command
    });
    for path in ["/healthz", "/ping"] {
        let response = fixture
            .client
            .get(format!("http://{probe}{path}"))
            .send()
            .unwrap();
        assert_eq!(response.status(), 200);
        assert_eq!(response.headers()["cache-control"], "no-store");
        assert_eq!(response.text().unwrap(), "ok\n");
        let response = fixture
            .client
            .head(format!("http://{probe}{path}"))
            .send()
            .unwrap();
        assert_eq!(response.status(), 200);
        assert!(response.bytes().unwrap().is_empty());
        let response = fixture
            .client
            .post(format!("http://{probe}{path}"))
            .send()
            .unwrap();
        assert_eq!(response.status(), 405);
        assert_eq!(response.headers()["allow"], "GET, HEAD");
    }
    for path in ["/", "/metrics", "/eip/control", "/eip/transfer"] {
        assert_eq!(
            fixture
                .client
                .get(format!("http://{probe}{path}"))
                .send()
                .unwrap()
                .status(),
            404
        );
    }
    // Stdio EOF shuts down the daemon and releases its probe socket.
    drop(child.0.stdin.take());
    let deadline = Instant::now() + Duration::from_secs(5);
    while child.0.try_wait().unwrap().is_none() {
        assert!(Instant::now() < deadline);
        sleep(Duration::from_millis(20));
    }
    assert!(TcpStream::connect(probe).is_err());
}

#[test]
fn health_remains_live_while_outbound_host_is_unavailable() {
    let fixture = Fixture::new();
    let credential = fixture.root.path().join("credential");
    fs::write(&credential, "health-test-credential").unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&credential, fs::Permissions::from_mode(0o600)).unwrap();
    }
    let upstream = TcpListener::bind("127.0.0.1:0").unwrap();
    upstream.set_nonblocking(true).unwrap();
    let unavailable = upstream.local_addr().unwrap();
    let (mut child, probe, _) = fixture.start(false, |probe, _| {
        let mut command = fixture.command();
        command
            .env("A13N_ENVD_TRANSPORT", "reverse_websocket")
            .env(
                "A13N_ENVD_REVERSE_WS_URL",
                format!("ws://{unavailable}/eip"),
            )
            .env("A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE", &credential)
            .env(
                "A13N_ENVD_CONFIG_JSON",
                serde_json::json!({"health":{"enabled":true,"bind":probe}}).to_string(),
            );
        command
    });
    drop(child.0.stdin.take());
    // Reconnecting after an observed 503 proves the outbound carrier stays
    // alive after stdin EOF, independent of the probe listener.
    let deadline = Instant::now() + Duration::from_secs(5);
    for _ in 0..2 {
        let mut stream = loop {
            match upstream.accept() {
                Ok((stream, _)) => break stream,
                Err(error) if error.kind() == ErrorKind::WouldBlock => {
                    assert!(child.0.try_wait().unwrap().is_none(), "{}", fixture.log());
                    assert!(
                        Instant::now() < deadline,
                        "no outbound connection: {}",
                        fixture.log()
                    );
                    sleep(Duration::from_millis(20));
                }
                Err(error) => panic!("accepting outbound connection: {error}"),
            }
        };
        stream
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        stream
            .set_write_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        let mut request = BufReader::new(&mut stream);
        loop {
            let mut line = String::new();
            assert_ne!(request.read_line(&mut line).unwrap(), 0);
            if line == "\r\n" {
                break;
            }
        }
        stream.write_all(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").unwrap();
    }
    assert_eq!(
        fixture
            .client
            .get(format!("http://{probe}/ping"))
            .send()
            .unwrap()
            .status(),
        200
    );
    assert!(child.0.try_wait().unwrap().is_none());
}

#[test]
fn enabled_probe_bind_failure_and_invalid_configuration_fail_startup() {
    let fixture = Fixture::new();
    let held = TcpListener::bind("127.0.0.1:0").unwrap();
    let mut command = fixture.command();
    command
        .env("A13N_ENVD_HEALTH_ENABLED", "1")
        .env(
            "A13N_ENVD_HEALTH_BIND",
            held.local_addr().unwrap().to_string(),
        )
        .stdin(Stdio::null());
    assert!(!command.status().unwrap().success());
    assert!(fixture.log().contains("cannot bind health listener"));
    for (name, value) in [
        ("A13N_ENVD_HEALTH_BIND", "localhost:8080"),
        ("A13N_ENVD_HEALTH_ENABLED", "maybe"),
    ] {
        let mut command = fixture.command();
        command.env(name, value).stdin(Stdio::null());
        assert!(!command.status().unwrap().success(), "{name}");
    }
}

#[test]
fn health_listener_is_separate_from_authenticated_http_execution() {
    let fixture = Fixture::new();
    let credential = fixture.root.path().join("credential");
    fs::write(&credential, "health-test-credential").unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&credential, fs::Permissions::from_mode(0o600)).unwrap();
    }
    let (_child, probe, execution) = fixture.start(true, |probe, execution| {
        let mut command = fixture.command();
        command
            .env("A13N_ENVD_TRANSPORT", "http")
            .env("A13N_ENVD_HTTP_BIND", execution.unwrap().to_string())
            .env("A13N_ENVD_HTTP_PLAINTEXT_SCOPE", "loopback")
            .env("A13N_ENVD_HTTP_CREDENTIAL_FILE", &credential)
            .env("A13N_ENVD_HEALTH_ENABLED", "true")
            .env("A13N_ENVD_HEALTH_BIND", probe.to_string());
        command
    });
    let execution = execution.unwrap();
    assert_eq!(
        fixture
            .client
            .get(format!("http://{execution}/healthz"))
            .send()
            .unwrap()
            .status(),
        405
    );
    assert_eq!(
        fixture
            .client
            .post(format!("http://{execution}/eip/control"))
            .send()
            .unwrap()
            .status(),
        401
    );
    let response = fixture.client.post(format!("http://{execution}/eip/control"))
        .bearer_auth("health-test-credential")
        .header("Content-Type", "application/json")
        .body(serde_json::json!({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"client":{"name":"health-test","version":"1"}}}).to_string())
        .send().unwrap();
    assert_eq!(response.status(), 200);
    assert_eq!(
        fixture
            .client
            .get(format!("http://{probe}/healthz"))
            .send()
            .unwrap()
            .status(),
        200
    );
}

#[test]
fn health_environment_overrides_file_configuration() {
    let fixture = Fixture::new();
    let _running = fixture.start(false, |probe, _| {
        let mut command = fixture.command();
        command
            .env(
                "A13N_ENVD_CONFIG_JSON",
                r#"{"health":{"enabled":false,"bind":"127.0.0.1:1"}}"#,
            )
            .env("A13N_ENVD_HEALTH_ENABLED", "true")
            .env("A13N_ENVD_HEALTH_BIND", probe.to_string());
        command
    });
}

#[cfg(target_os = "linux")]
#[test]
fn accept_resource_exhaustion_does_not_stop_the_daemon() {
    let fixture = Fixture::new();
    let (mut child, probe, _) = fixture.start(false, |probe, _| {
        let mut original = fixture.command();
        original
            .env("A13N_ENVD_HEALTH_ENABLED", "true")
            .env("A13N_ENVD_HEALTH_BIND", probe.to_string());
        // Bound only the child; the test runner and other daemons retain their limits.
        let mut limited = Command::new("sh");
        limited
            .args([
                "-c",
                "ulimit -n 32; exec \"$@\"",
                "sh",
                env!("CARGO_BIN_EXE_a13n-envd"),
            ])
            .args(original.get_args())
            .envs(
                original
                    .get_envs()
                    .filter_map(|(key, value)| value.map(|value| (key, value))),
            )
            .current_dir(fixture.root.path())
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(fs::File::create(fixture.root.path().join("stderr")).unwrap());
        limited
    });
    let connections: Vec<_> = (0..40)
        .map(|_| TcpStream::connect_timeout(&probe, Duration::from_secs(1)).unwrap())
        .collect();
    let deadline = Instant::now() + Duration::from_secs(3);
    while !fixture.log().contains("health listener accept failed") {
        assert!(child.0.try_wait().unwrap().is_none(), "{}", fixture.log());
        assert!(
            Instant::now() < deadline,
            "accept error was not exercised: {}",
            fixture.log()
        );
        sleep(Duration::from_millis(20));
    }
    drop(connections);
    fixture.wait(&mut child.0, probe, None).unwrap();
}
