use std::{
    fs,
    net::{SocketAddr, TcpListener},
    process::{Child, Command, ExitStatus, Stdio},
    thread::sleep,
    time::{Duration, Instant},
};

use serde_json::{Value, json};

struct Fixture {
    root: tempfile::TempDir,
    address: SocketAddr,
    client: reqwest::blocking::Client,
}

impl Fixture {
    fn new() -> Self {
        let _ = rustls::crypto::ring::default_provider().install_default();
        #[cfg(windows)]
        ensure_console();
        let root = tempfile::tempdir().unwrap();
        let credential = root.path().join("credential");
        fs::write(&credential, "native-supervision-test-credential").unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(credential, fs::Permissions::from_mode(0o600)).unwrap();
        }
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        Self {
            root,
            address,
            client: reqwest::blocking::Client::builder()
                .no_proxy()
                .timeout(Duration::from_secs(2))
                .build()
                .unwrap(),
        }
    }

    fn command(&self, mode: &str) -> Command {
        let mut command = Command::new(env!("CARGO_BIN_EXE_a13n-envd"));
        for (name, _) in std::env::vars_os() {
            if name.to_string_lossy().starts_with("A13N_ENVD_") {
                command.env_remove(name);
            }
        }
        command
            .arg(mode)
            .current_dir(self.root.path())
            .env("TOKIO_WORKER_THREADS", "2")
            .env("A13N_ENVD_TRANSPORT", "http")
            .env("A13N_ENVD_RUNTIME_DIR", self.root.path().join("runtime"))
            .env("A13N_ENVD_STATE_DIR", self.root.path().join("installation"))
            .env("A13N_ENVD_FULL_CONTROL", "1")
            .env("A13N_ENVD_HTTP_BIND", self.address.to_string())
            .env("A13N_ENVD_HTTP_PLAINTEXT_SCOPE", "loopback")
            .env(
                "A13N_ENVD_HTTP_CREDENTIAL_FILE",
                self.root.path().join("credential"),
            )
            .env("A13N_TEST_SUPERVISE_DELAYS_MS", "40,80,160")
            .env("A13N_TEST_SUPERVISE_STOP_GRACE_MS", "150")
            .env("A13N_TEST_RUNTIME_SHUTDOWN_MS", "100")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(
                fs::OpenOptions::new()
                    .create(true)
                    .append(true)
                    .open(self.root.path().join("stderr"))
                    .unwrap(),
            );
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            use windows_sys::Win32::System::Threading::CREATE_NEW_PROCESS_GROUP;
            command.creation_flags(CREATE_NEW_PROCESS_GROUP);
        }
        command
    }

    fn start(&self, mode: &str) -> Running {
        Running(self.command(mode).spawn().unwrap())
    }

    #[cfg(unix)]
    fn start_installed(&self) -> (Running, std::path::PathBuf) {
        let installation = self.root.path().join("a13n-envd");
        let binary = env!("CARGO_BIN_EXE_a13n-envd");
        if fs::hard_link(binary, &installation).is_err() {
            fs::copy(binary, &installation).unwrap();
        }
        let template = self.command("supervise");
        let mut command = Command::new(&installation);
        command
            .args(template.get_args())
            .envs(template.get_envs().filter_map(|(k, v)| v.map(|v| (k, v))))
            .current_dir(self.root.path())
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(fs::File::create(self.root.path().join("stderr")).unwrap());
        // The copy fallback can leave a writable descriptor in a sibling fork.
        for attempt in 0..10 {
            match command.spawn() {
                Err(error)
                    if error.kind() == std::io::ErrorKind::ExecutableFileBusy && attempt < 9 =>
                {
                    sleep(Duration::from_millis(10));
                }
                result => return (Running(result.unwrap()), installation),
            }
        }
        unreachable!()
    }

    fn log(&self) -> String {
        fs::read_to_string(self.root.path().join("stderr")).unwrap_or_default()
    }

    fn daemon_pids(&self) -> Vec<u32> {
        self.log()
            .lines()
            .filter_map(|line| {
                line.strip_prefix("a13n-envd supervise: started daemon pid=")?
                    .parse()
                    .ok()
            })
            .collect()
    }

    fn request(&self, session: Option<&str>, method: &str, params: Value) -> Option<Value> {
        let mut request = json!({"jsonrpc":"2.0", "id":1, "method":method, "params":params});
        if let Some(session) = session {
            request["eip_session"] = json!(session);
            request["eip_owner_epoch"] = json!(1);
        }
        let response = self
            .client
            .post(format!("http://{}/eip/control", self.address))
            .bearer_auth("native-supervision-test-credential")
            .header("Content-Type", "application/json")
            .body(request.to_string())
            .send()
            .ok()?;
        assert!(response.status().is_success(), "HTTP {}", response.status());
        serde_json::from_slice(&response.bytes().unwrap()).ok()
    }

    fn descriptor(&self, previous: Option<&Value>) -> Value {
        let deadline = Instant::now() + Duration::from_secs(15);
        loop {
            if let Some(response) = self.request(
                None,
                "initialize",
                json!({"client":{"name":"supervision-test","version":"1"}}),
            ) {
                let descriptor = &response["result"]["descriptor"];
                if !descriptor.is_null() && previous != Some(&descriptor["generation"]) {
                    return descriptor.clone();
                }
            }
            assert!(
                Instant::now() < deadline,
                "daemon not ready: {}",
                self.log()
            );
            sleep(Duration::from_millis(5));
        }
    }

    fn open(&self, descriptor: &Value) -> String {
        let response = self
            .request(
                None,
                "session.open",
                json!({
                    "expected_device_id":descriptor["device_id"],
                    "expected_generation":descriptor["generation"],
                    "configuration":{}, "required_methods":[]
                }),
            )
            .unwrap();
        assert!(response.get("error").is_none(), "{response}");
        let session = response["result"]["descriptor"]["session_id"]
            .as_str()
            .unwrap()
            .to_owned();
        let ready = self
            .request(
                Some(&session),
                "environment.readiness",
                json!({
                    "context":{"operation_id":"ready", "timeout_ms":5000}
                }),
            )
            .unwrap();
        assert!(ready.get("error").is_none(), "{ready}");
        session
    }

    fn start_payload(&self, session: &str) -> u32 {
        // Publish readiness only after the effect that crash tests assert has been written.
        #[cfg(unix)]
        let script = "printf once >> effects; echo $$ > payload; exec sleep 300";
        #[cfg(windows)]
        let script =
            "Add-Content effects once; $PID | Set-Content payload; Start-Sleep -Seconds 300";
        let response = self
            .request(
                Some(session),
                "process.start",
                json!({
                    "context":{"operation_id":"payload", "timeout_ms":5000},
                    "request":{"command":{"kind":"shell", "profile_id":"default", "script":script}}
                }),
            )
            .unwrap();
        assert!(response.get("error").is_none(), "{response}");
        let deadline = Instant::now() + Duration::from_secs(10);
        loop {
            if let Some(pid) = fs::read_to_string(self.root.path().join("payload"))
                .ok()
                .and_then(|value| value.trim().parse().ok())
            {
                return pid;
            }
            assert!(
                Instant::now() < deadline,
                "payload did not start: {response}"
            );
            sleep(Duration::from_millis(5));
        }
    }

    fn wait_for_log(&self, text: &str) {
        let deadline = Instant::now() + Duration::from_secs(15);
        while !self.log().contains(text) {
            assert!(Instant::now() < deadline, "missing {text}: {}", self.log());
            sleep(Duration::from_millis(10));
        }
    }
}

struct Running(Child);

impl Running {
    fn wait(&mut self, limit: Duration) -> ExitStatus {
        let deadline = Instant::now() + limit;
        loop {
            if let Some(status) = self.0.try_wait().unwrap() {
                return status;
            }
            assert!(Instant::now() < deadline, "process did not exit");
            sleep(Duration::from_millis(10));
        }
    }
}

impl Drop for Running {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

#[cfg(unix)]
fn kill(pid: u32) {
    assert_eq!(unsafe { libc::kill(pid as i32, libc::SIGKILL) }, 0);
}

#[cfg(windows)]
fn kill(pid: u32) {
    use windows_sys::Win32::{
        Foundation::CloseHandle,
        System::Threading::{OpenProcess, PROCESS_TERMINATE, TerminateProcess},
    };
    unsafe {
        let handle = OpenProcess(PROCESS_TERMINATE, 0, pid);
        assert!(!handle.is_null());
        assert_ne!(TerminateProcess(handle, 1), 0);
        CloseHandle(handle);
    }
}

#[cfg(unix)]
fn stop(pid: u32) {
    assert_eq!(unsafe { libc::kill(pid as i32, libc::SIGTERM) }, 0);
}

#[cfg(windows)]
fn stop(pid: u32) {
    use windows_sys::Win32::System::Console::{CTRL_BREAK_EVENT, GenerateConsoleCtrlEvent};
    assert_ne!(
        unsafe { GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, pid) },
        0
    );
}

#[cfg(windows)]
fn ensure_console() {
    use windows_sys::Win32::System::Console::{AllocConsole, GetConsoleProcessList};
    static INIT: std::sync::Once = std::sync::Once::new();
    INIT.call_once(|| unsafe {
        let mut pid = 0;
        if GetConsoleProcessList(&mut pid, 1) == 0 {
            assert_ne!(AllocConsole(), 0);
        }
    });
}

fn assert_exited(pid: u32) {
    let deadline = Instant::now() + Duration::from_secs(10);
    loop {
        #[cfg(unix)]
        let alive = unsafe { libc::kill(pid as i32, 0) } == 0;
        #[cfg(windows)]
        let alive = unsafe {
            use windows_sys::Win32::{
                Foundation::{CloseHandle, WAIT_TIMEOUT},
                System::Threading::{OpenProcess, PROCESS_SYNCHRONIZE, WaitForSingleObject},
            };
            let handle = OpenProcess(PROCESS_SYNCHRONIZE, 0, pid);
            let alive = !handle.is_null() && WaitForSingleObject(handle, 0) == WAIT_TIMEOUT;
            if !handle.is_null() {
                CloseHandle(handle);
            }
            alive
        };
        if !alive {
            return;
        }
        assert!(Instant::now() < deadline, "process {pid} survived");
        sleep(Duration::from_millis(5));
    }
}

#[test]
fn foreground_daemon_ignores_stdin_eof_and_does_not_restart() {
    let fixture = Fixture::new();
    let mut daemon = fixture.start("daemon");
    fixture.descriptor(None);
    kill(daemon.0.id());
    assert!(!daemon.wait(Duration::from_secs(5)).success());
    assert!(fixture.daemon_pids().is_empty());
    assert!(std::net::TcpStream::connect(fixture.address).is_err());
}

#[test]
fn crashed_daemon_replacement_changes_generation_and_preserves_identity_and_credentials() {
    let fixture = Fixture::new();
    let mut supervisor = fixture.start("supervise");
    let first = fixture.descriptor(None);
    let session = fixture.open(&first);
    let payload = fixture.start_payload(&session);
    let credential = fs::read(fixture.root.path().join("credential")).unwrap();
    let pid = fixture.daemon_pids()[0];
    assert_ne!(supervisor.0.id(), pid);
    kill(pid);
    let second = fixture.descriptor(Some(&first["generation"]));
    assert_eq!(first["device_id"], second["device_id"]);
    assert_eq!(
        credential,
        fs::read(fixture.root.path().join("credential")).unwrap()
    );
    assert_eq!(fixture.daemon_pids().len(), 2);
    assert_exited(payload);
    let stale = fixture
        .request(Some(&session), "session.describe", json!({}))
        .unwrap();
    assert!(stale.get("error").is_some(), "{stale}");
    let effects = fs::read_to_string(fixture.root.path().join("effects")).unwrap();
    assert_eq!(effects.matches("once").count(), 1);
    stop(supervisor.0.id());
    assert!(
        supervisor.wait(Duration::from_secs(5)).success(),
        "{}",
        fixture.log()
    );
    assert_exited(fixture.daemon_pids()[1]);
}

#[test]
fn startup_failures_exhaust_three_lifetime_replacements_with_backoff() {
    let fixture = Fixture::new();
    fs::remove_file(fixture.root.path().join("credential")).unwrap();
    let started = Instant::now();
    let mut supervisor = fixture.start("supervise");
    assert!(!supervisor.wait(Duration::from_secs(15)).success());
    assert!(started.elapsed() >= Duration::from_millis(280));
    assert_eq!(fixture.daemon_pids().len(), 4, "{}", fixture.log());
    assert!(fixture.log().contains("replacement budget exhausted"));
    assert!(!fixture.log().contains("native-supervision-test-credential"));
}

#[test]
fn operator_stop_during_backoff_does_not_restart() {
    let fixture = Fixture::new();
    fs::remove_file(fixture.root.path().join("credential")).unwrap();
    let mut command = fixture.command("supervise");
    command.env("A13N_TEST_SUPERVISE_DELAYS_MS", "5000,5000,5000");
    let mut supervisor = Running(command.spawn().unwrap());
    fixture.wait_for_log("replacement 1/3");
    stop(supervisor.0.id());
    assert!(
        supervisor.wait(Duration::from_secs(2)).success(),
        "{}",
        fixture.log()
    );
    assert_eq!(fixture.daemon_pids().len(), 1);
}

#[test]
fn operator_stop_drains_daemon_and_running_command_without_restart() {
    let fixture = Fixture::new();
    let mut supervisor = fixture.start("supervise");
    let descriptor = fixture.descriptor(None);
    let session = fixture.open(&descriptor);
    let payload = fixture.start_payload(&session);
    stop(supervisor.0.id());
    assert!(
        supervisor.wait(Duration::from_secs(5)).success(),
        "{}",
        fixture.log()
    );
    assert_exited(payload);
    assert_eq!(fixture.daemon_pids().len(), 1);
    assert_exited(fixture.daemon_pids()[0]);
    assert!(
        !fs::read_dir(fixture.root.path().join("runtime"))
            .unwrap()
            .any(|entry| {
                entry
                    .unwrap()
                    .file_name()
                    .to_string_lossy()
                    .starts_with("generation-")
            })
    );
}

#[test]
fn abrupt_supervisor_exit_does_not_leave_a_daemon_or_command() {
    let fixture = Fixture::new();
    let mut supervisor = fixture.start("supervise");
    let descriptor = fixture.descriptor(None);
    let session = fixture.open(&descriptor);
    let payload = fixture.start_payload(&session);
    kill(supervisor.0.id());
    assert!(!supervisor.wait(Duration::from_secs(5)).success());
    assert_exited(fixture.daemon_pids()[0]);
    assert_exited(payload);
}

#[cfg(unix)]
#[test]
fn operator_stop_escalates_within_the_desktop_launchers_deadline() {
    let fixture = Fixture::new();
    let mut supervisor = fixture.start("supervise");
    let descriptor = fixture.descriptor(None);
    let session = fixture.open(&descriptor);
    let payload = fixture.start_payload(&session);
    let pid = fixture.daemon_pids()[0];
    assert_eq!(unsafe { libc::kill(pid as i32, libc::SIGSTOP) }, 0);
    let started = Instant::now();
    stop(supervisor.0.id());
    assert!(
        supervisor.wait(Duration::from_secs(5)).success(),
        "{}",
        fixture.log()
    );
    assert!(started.elapsed() >= Duration::from_millis(140));
    assert_exited(payload);
    assert_exited(pid);
    assert_eq!(fixture.daemon_pids().len(), 1);
}

#[test]
fn supervise_rejects_stdio_before_launching_a_peer() {
    let fixture = Fixture::new();
    let status = fixture
        .command("supervise")
        .env("A13N_ENVD_TRANSPORT", "stdio")
        .status()
        .unwrap();
    assert!(!status.success());
    assert!(fixture.daemon_pids().is_empty());
    assert!(fixture.log().contains("stdio is caller-owned"));
}

#[cfg(unix)]
#[test]
fn child_exit_zero_is_replaced_until_the_same_budget_is_exhausted() {
    let fixture = Fixture::new();
    let mut supervisor = fixture.start("supervise");
    let mut generation = fixture.descriptor(None)["generation"].clone();
    for index in 0..4 {
        stop(fixture.daemon_pids()[index]);
        if index < 3 {
            generation = fixture.descriptor(Some(&generation))["generation"].clone();
        }
    }
    assert!(!supervisor.wait(Duration::from_secs(5)).success());
    assert_eq!(fixture.daemon_pids().len(), 4);
    assert_eq!(
        fixture
            .log()
            .matches("daemon exited: exit status: 0")
            .count(),
        4
    );
}

#[test]
fn explicit_restart_retires_the_old_session_and_payload_without_consuming_crash_budget() {
    let fixture = Fixture::new();
    let mut supervisor = fixture.start("supervise");
    let original = fixture.descriptor(None);
    let session = fixture.open(&original);
    let payload = fixture.start_payload(&session);
    let mut previous = original.clone();
    for _ in 0..4 {
        let output = fixture.command("restart").output().unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        let next = fixture.descriptor(Some(&previous["generation"]));
        assert_eq!(original["device_id"], next["device_id"]);
        previous = next;
    }
    assert_exited(payload);
    assert!(supervisor.0.try_wait().unwrap().is_none());
    assert_eq!(
        fs::read_to_string(fixture.root.path().join("effects"))
            .unwrap()
            .lines()
            .count(),
        1
    );
    let stale = fixture
        .request(Some(&session), "environment.describe", json!({}))
        .unwrap();
    assert!(stale.get("error").is_some(), "{stale}");
    stop(supervisor.0.id());
    assert!(supervisor.wait(Duration::from_secs(5)).success());
}

#[test]
fn version_selected_restart_is_idempotent_and_refuses_an_uninstalled_version() {
    let fixture = Fixture::new();
    let mut supervisor = fixture.start("supervise");
    let descriptor = fixture.descriptor(None);
    assert!(
        fixture
            .command("restart")
            .args(["--version", env!("CARGO_PKG_VERSION")])
            .status()
            .unwrap()
            .success()
    );
    let refused = fixture
        .command("restart")
        .args(["--version", "9999.0.0"])
        .stderr(Stdio::piped())
        .output()
        .unwrap();
    assert!(!refused.status.success());
    assert!(
        String::from_utf8_lossy(&refused.stderr)
            .contains("installed executable does not match requested version")
    );
    assert_eq!(
        fixture.descriptor(None)["generation"],
        descriptor["generation"]
    );
    assert_eq!(fixture.daemon_pids().len(), 1);
    stop(supervisor.0.id());
    assert!(supervisor.wait(Duration::from_secs(5)).success());
}

#[test]
fn restart_requires_a_live_supervisor_and_an_authenticated_local_request() {
    use std::io::Write;
    let fixture = Fixture::new();
    assert!(!fixture.command("restart").status().unwrap().success());
    let mut supervisor = fixture.start("supervise");
    let descriptor = fixture.descriptor(None);
    let record: Value = serde_json::from_slice(
        &fs::read(
            fixture
                .root
                .path()
                .join("runtime/.a13n-envd-supervisor.json"),
        )
        .unwrap(),
    )
    .unwrap();
    let mut stream = std::net::TcpStream::connect(record["address"].as_str().unwrap()).unwrap();
    stream
        .write_all(br#"{"token":"wrong","version":null}"#)
        .unwrap();
    stream.shutdown(std::net::Shutdown::Write).unwrap();
    // A subsequent authenticated request proves the invalid request was handled.
    assert!(
        fixture
            .command("restart")
            .args(["--version", env!("CARGO_PKG_VERSION")])
            .status()
            .unwrap()
            .success()
    );
    assert_eq!(
        fixture.descriptor(None)["generation"],
        descriptor["generation"]
    );
    stop(supervisor.0.id());
    assert!(supervisor.wait(Duration::from_secs(5)).success());
    assert!(!fixture.command("restart").status().unwrap().success());
}

#[cfg(unix)]
#[test]
fn restart_executes_the_atomically_replaced_installation_path() {
    use std::os::unix::fs::PermissionsExt;
    let fixture = Fixture::new();
    let (mut supervisor, installation) = fixture.start_installed();
    let before = fixture.descriptor(None);
    let candidate = fixture.root.path().join("candidate");
    fs::write(
        &candidate,
        format!(
            "#!/bin/sh\nprintf updated > replacement-marker\nexec '{}' \"$@\"\n",
            env!("CARGO_BIN_EXE_a13n-envd")
        ),
    )
    .unwrap();
    fs::set_permissions(&candidate, fs::Permissions::from_mode(0o755)).unwrap();
    fs::rename(&candidate, &installation).unwrap();
    assert!(fixture.command("restart").status().unwrap().success());
    fixture.descriptor(Some(&before["generation"]));
    assert_eq!(
        fs::read_to_string(fixture.root.path().join("replacement-marker")).unwrap(),
        "updated"
    );
    assert!(
        fixture
            .command("restart")
            .args(["--version", env!("CARGO_PKG_VERSION")])
            .status()
            .unwrap()
            .success()
    );
    assert_eq!(fixture.daemon_pids().len(), 2);
    stop(supervisor.0.id());
    assert!(supervisor.wait(Duration::from_secs(5)).success());
}

#[cfg(unix)]
#[test]
fn version_selected_restart_checks_the_actual_child_after_drain() {
    use std::os::unix::fs::PermissionsExt;
    std::thread::scope(|scope| {
        for replace_during_drain in [false, true] {
            scope.spawn(move || {
                let fixture = Fixture::new();
                let (mut supervisor, installation) = fixture.start_installed();
                fixture.descriptor(None);
                let daemon = fixture.daemon_pids()[0];
                let paused = PausedProcess::new(daemon as i32);
                let candidate = fixture.root.path().join("candidate");
                // A successful --version probe cannot establish the identity of the
                // later child, whether a wrapper lies or installation changes in drain.
                fs::write(&candidate, format!("#!/bin/sh\nif [ \"$1\" = --version ]; then echo 'a13n-envd 9999.0.0'; exit 0; fi\nexec '{}' \"$@\"\n", env!("CARGO_BIN_EXE_a13n-envd"))).unwrap();
                fs::set_permissions(&candidate, fs::Permissions::from_mode(0o755)).unwrap();
                fs::rename(&candidate, &installation).unwrap();
                let error_path = fixture.root.path().join("restart-error");
                let mut restart = Running(
                    fixture
                        .command("restart")
                        .args(["--version", "9999.0.0"])
                        .stderr(fs::File::create(&error_path).unwrap())
                        .spawn()
                        .unwrap(),
                );
                fixture.wait_for_log("explicit restart accepted");
                if replace_during_drain {
                    let binary = env!("CARGO_BIN_EXE_a13n-envd");
                    if fs::hard_link(binary, &candidate).is_err() {
                        fs::copy(binary, &candidate).unwrap();
                    }
                    fs::rename(&candidate, &installation).unwrap();
                }
                drop(paused);
                assert!(!restart.wait(Duration::from_secs(10)).success());
                assert!(
                    fs::read_to_string(error_path)
                        .unwrap()
                        .contains("launched daemon does not match requested version")
                );
                assert!(
                    !supervisor.wait(Duration::from_secs(5)).success(),
                    "{}",
                    fixture.log()
                );
                assert_eq!(fixture.daemon_pids().len(), 2);
                assert!(std::net::TcpStream::connect(fixture.address).is_err());
                for pid in fixture.daemon_pids() {
                    assert_exited(pid);
                }
            });
        }
    });
}

#[cfg(unix)]
#[test]
fn operator_stop_during_restart_drain_prevents_replacement() {
    let fixture = Fixture::new();
    let mut command = fixture.command("supervise");
    command.env("A13N_TEST_SUPERVISE_STOP_GRACE_MS", "600");
    let mut supervisor = Running(command.spawn().unwrap());
    fixture.descriptor(None);
    let daemon = fixture.daemon_pids()[0];
    assert_eq!(unsafe { libc::kill(daemon as i32, libc::SIGSTOP) }, 0);
    let mut restart = Running(fixture.command("restart").spawn().unwrap());
    let deadline = Instant::now() + Duration::from_secs(5);
    while !fixture.log().contains("explicit restart accepted") {
        assert!(Instant::now() < deadline, "{}", fixture.log());
        sleep(Duration::from_millis(5));
    }
    stop(supervisor.0.id());
    assert!(
        supervisor.wait(Duration::from_secs(5)).success(),
        "{}",
        fixture.log()
    );
    assert!(!restart.wait(Duration::from_secs(5)).success());
    assert_exited(daemon);
    assert_eq!(fixture.daemon_pids().len(), 1);
}

#[cfg(unix)]
#[test]
fn crash_replacement_waits_for_the_command_cleanup_owner() {
    let fixture = Fixture::new();
    let mut supervisor = fixture.start("supervise");
    let first = fixture.descriptor(None);
    let session = fixture.open(&first);
    let payload = fixture.start_payload(&session);
    let output = Command::new("ps")
        .args(["-o", "ppid=", "-p", &payload.to_string()])
        .output()
        .unwrap();
    assert!(output.status.success());
    let cleanup_owner: i32 = String::from_utf8(output.stdout)
        .unwrap()
        .trim()
        .parse()
        .unwrap();
    let paused = PausedProcess::new(cleanup_owner);
    kill(fixture.daemon_pids()[0]);
    fixture.wait_for_log("waiting for daemon descendants");
    #[cfg(target_os = "linux")]
    {
        // Linux's outer subreaper prevents the orphan-group HUP + CONT, so
        // the owner remains paused and must block replacement until resumed.
        assert_eq!(fixture.daemon_pids().len(), 1);
        assert_eq!(unsafe { libc::kill(payload as i32, 0) }, 0);
        assert_eq!(unsafe { libc::kill(cleanup_owner, libc::SIGHUP) }, 0);
    }
    drop(paused);
    fixture.descriptor(Some(&first["generation"]));
    assert_exited(payload);
    assert_exited(cleanup_owner as u32);
    stop(supervisor.0.id());
    assert!(
        supervisor.wait(Duration::from_secs(5)).success(),
        "{}",
        fixture.log()
    );
}

#[cfg(unix)]
struct PausedProcess(i32);

#[cfg(unix)]
impl PausedProcess {
    fn new(pid: i32) -> Self {
        assert_eq!(unsafe { libc::kill(pid, libc::SIGSTOP) }, 0);
        Self(pid)
    }
}

#[cfg(unix)]
impl Drop for PausedProcess {
    fn drop(&mut self) {
        unsafe {
            libc::kill(self.0, libc::SIGCONT);
        }
    }
}
