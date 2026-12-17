use serde_json::{Value, json};
use std::{
    path::{Path, PathBuf},
    process::Stdio,
    time::Duration,
};
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
    process::{Child, ChildStdin, ChildStdout},
};

struct Device {
    root: PathBuf,
    child: Child,
    input: Option<ChildStdin>,
    output: BufReader<ChildStdout>,
    descriptor: Value,
    next: u64,
}

fn device_path(path: &Path) -> String {
    let path = path.to_str().unwrap().replace('\\', "/");
    if cfg!(windows) {
        format!("/{}", path.strip_prefix("//?/").unwrap_or(&path))
    } else {
        path
    }
}

impl Device {
    async fn start(extra: Value) -> Self {
        let mut random = [0_u8; 8];
        getrandom::fill(&mut random).unwrap();
        let root =
            std::env::temp_dir().join(format!("a13n-device-{:016x}", u64::from_le_bytes(random)));
        std::fs::create_dir_all(root.join("alpha")).unwrap();
        std::fs::create_dir(root.join("beta")).unwrap();
        let mut config =
            json!({"device_id":"device-test", "default_working_directory":root.join("alpha")});
        config
            .as_object_mut()
            .unwrap()
            .extend(extra.as_object().unwrap().clone());
        std::fs::write(root.join("envd.json"), serde_json::to_vec(&config).unwrap()).unwrap();
        let mut command = tokio::process::Command::new(env!("CARGO_BIN_EXE_a13n-envd"));
        command
            .env_clear()
            .env("A13N_ENVD_RUNTIME_DIR", root.join("runtime"))
            .args(["--config", root.join("envd.json").to_str().unwrap()])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .kill_on_drop(true);
        #[cfg(windows)]
        if let Some(system_root) = std::env::var_os("SystemRoot") {
            command.env("SystemRoot", system_root);
        }
        let mut child = command.spawn().unwrap();
        let input = child.stdin.take();
        let output = BufReader::new(child.stdout.take().unwrap());
        let mut device = Self {
            root,
            child,
            input,
            output,
            descriptor: Value::Null,
            next: 1,
        };
        let result = device
            .call(
                None,
                "initialize",
                json!({
                    "expected_device_id":"device-test",
                    "client":{"name":"integration-test", "version":"0"}
                }),
            )
            .await;
        device.descriptor = result["descriptor"].clone();
        device
    }

    async fn send(&mut self, session: Option<&str>, method: &str, params: Value) -> u64 {
        let id = self.next;
        self.next += 1;
        let mut message = json!({"jsonrpc":"2.0", "id":id, "method":method, "params":params});
        if let Some(session) = session {
            message["eip_session"] = json!(session);
            message["eip_owner_epoch"] = json!(1);
        }
        let bytes = serde_json::to_vec(&message).unwrap();
        let input = self.input.as_mut().unwrap();
        input
            .write_all(
                format!(
                    "Content-Length: {}\r\nContent-Type: application/json\r\n\r\n",
                    bytes.len()
                )
                .as_bytes(),
            )
            .await
            .unwrap();
        input.write_all(&bytes).await.unwrap();
        input.flush().await.unwrap();
        id
    }

    async fn receive(&mut self) -> Value {
        self.receive_with_timeout(Duration::from_secs(15)).await
    }

    async fn receive_with_timeout(&mut self, timeout: Duration) -> Value {
        serde_json::from_slice(&self.receive_payload(timeout).await).unwrap()
    }

    async fn receive_payload(&mut self, timeout: Duration) -> Vec<u8> {
        tokio::time::timeout(timeout, async {
            let mut length = None;
            loop {
                let mut line = String::new();
                assert!(
                    self.output.read_line(&mut line).await.unwrap() != 0,
                    "daemon unexpectedly closed stdout"
                );
                if line == "\r\n" {
                    break;
                }
                if let Some(value) = line.strip_prefix("Content-Length: ") {
                    length = Some(value.trim().parse::<usize>().unwrap());
                }
            }
            let mut bytes = vec![0; length.unwrap()];
            self.output.read_exact(&mut bytes).await.unwrap();
            bytes
        })
        .await
        .expect("bounded protocol response")
    }

    async fn response(&mut self, session: Option<&str>, method: &str, params: Value) -> Value {
        let id = self.send(session, method, params).await;
        let response = self.receive().await;
        assert_eq!(response["id"], id);
        assert_eq!(response.get("eip_session").and_then(Value::as_str), session);
        response
    }

    async fn call(&mut self, session: Option<&str>, method: &str, params: Value) -> Value {
        let response = self.response(session, method, params).await;
        assert!(response.get("error").is_none(), "{method}: {response}");
        response["result"].clone()
    }

    async fn open(&mut self, folder: &str) -> String {
        let result = self.call(None, "session.open", json!({
            "expected_device_id":"device-test", "expected_generation":self.descriptor["generation"],
            "configuration":{"working_directory":device_path(&self.root.join(folder))}, "required_methods":["file.read_text"]
        })).await;
        let session = result["descriptor"]["session_id"]
            .as_str()
            .unwrap()
            .to_owned();
        assert_eq!(
            result["descriptor"]["working_directory"],
            device_path(&std::fs::canonicalize(self.root.join(folder)).unwrap())
        );
        let ready = self
            .call(Some(&session), "environment.readiness", context("ready"))
            .await;
        assert_eq!(ready["session_id"], session);
        assert_eq!(ready["device_id"], "device-test");
        session
    }

    async fn stop(mut self) {
        self.input.take();
        let status = tokio::time::timeout(Duration::from_secs(15), self.child.wait())
            .await
            .unwrap()
            .unwrap();
        assert!(status.success(), "daemon drain failed: {status}");
        std::fs::remove_dir_all(&self.root).unwrap();
    }
}

fn context(operation: &str) -> Value {
    json!({"context":{"operation_id":operation, "timeout_ms":5000}})
}

fn read_params(operation: &str, path: &Path) -> Value {
    let mut params = context(operation);
    params["path"] = json!({"path":device_path(path)});
    params["line_limit"] = json!(10);
    params["max_line_length"] = json!(1024);
    params
}

#[tokio::test]
async fn discovery_and_independent_sessions_use_device_absolute_paths() {
    let mut device = Device::start(json!({})).await;
    let directories = device.call(None, "directory.list", json!({
        "expected_device_id":"device-test", "expected_generation":device.descriptor["generation"],
        "path":device_path(&device.root), "offset":0, "limit":1
    })).await;
    assert_eq!(directories["entries"][0]["name"], "alpha");
    assert_eq!(directories["next_offset"], 1);
    let alpha = device.open("alpha").await;
    let beta = device.open("beta").await;
    assert_ne!(alpha, beta);
    let outside = device.root.join("outside.txt");
    let mut write = context("same-operation");
    write["path"] = json!({"path":device_path(&outside)});
    write["text"] = json!("outside both working directories\n");
    write["mode"] = json!("create");
    let written = device.call(Some(&alpha), "file.write_text", write).await;
    assert_eq!(written["receipt"]["session_id"], alpha);
    let read = device
        .call(
            Some(&beta),
            "file.read_text",
            read_params("same-operation", &outside),
        )
        .await;
    assert_eq!(read["text"], "outside both working directories\n");
    device.call(Some(&alpha), "session.close", json!({})).await;
    let stale = device
        .response(Some(&alpha), "session.keepalive", json!({}))
        .await;
    assert_eq!(stale["error"]["data"]["error_type"], "session_not_found");
    device
        .call(Some(&beta), "session.keepalive", json!({}))
        .await;
    let read = device
        .call(
            Some(&beta),
            "file.read_text",
            read_params("after-sibling-close", &outside),
        )
        .await;
    assert_eq!(read["text"], "outside both working directories\n");
    device.call(Some(&beta), "session.close", json!({})).await;
    assert!(
        outside.exists(),
        "Session cleanup must not delete working files"
    );
    device.stop().await;
}

#[tokio::test]
async fn failed_open_and_disabled_discovery_do_not_poison_device() {
    let mut device = Device::start(json!({"directory_discovery":false})).await;
    let result = device.response(None, "directory.list", json!({
        "expected_device_id":"device-test", "expected_generation":device.descriptor["generation"],
        "path":device_path(&device.root), "limit":10
    })).await;
    assert_eq!(result["error"]["data"]["error_type"], "unsupported");
    let failed = device.response(None, "session.open", json!({
        "expected_device_id":"device-test", "expected_generation":device.descriptor["generation"],
        "configuration":{"working_directory":device_path(&device.root.join("missing"))}, "required_methods":[]
    })).await;
    assert_eq!(failed["error"]["data"]["error_type"], "not_found_or_denied");
    let session = device.open("beta").await;
    let wrong_scope = device
        .response(Some(&session), "device.describe", json!({}))
        .await;
    assert_eq!(
        wrong_scope["error"]["data"]["error_type"],
        "invalid_request"
    );
    device
        .call(Some(&session), "session.close", json!({}))
        .await;
    device.stop().await;
}

#[cfg(unix)]
#[tokio::test]
async fn symlink_outside_cwd_is_readable_and_session_processes_have_unique_outputs() {
    let mut device = Device::start(json!({
        "trusted_executable_roots":["/bin", "/usr/bin"],
        "shell_profiles":[{"profile_id":"sh", "display_name":"Shell", "native_executable":"/bin/sh",
            "fixed_arguments":["-c"], "executable_search_roots":["/bin", "/usr/bin"], "max_script_bytes":4096}]
    })).await;
    let outside = device.root.join("outside.txt");
    std::fs::write(&outside, "native target\n").unwrap();
    std::os::unix::fs::symlink(&outside, device.root.join("alpha/link")).unwrap();
    let alpha = device.open("alpha").await;
    let beta = device.open("beta").await;
    let read = device
        .call(
            Some(&alpha),
            "file.read_text",
            read_params("link", &device.root.join("alpha/link")),
        )
        .await;
    assert_eq!(read["text"], "native target\n");
    let mut command = context("command");
    command["request"] = json!({"command":{"kind":"shell", "profile_id":"sh", "script":"pwd"}});
    let first = device
        .send(Some(&alpha), "shell.exec", command.clone())
        .await;
    let second = device.send(Some(&beta), "shell.exec", command).await;
    let one = device.receive().await;
    let two = device.receive().await;
    assert!(one.get("error").is_none(), "{one}");
    assert!(two.get("error").is_none(), "{two}");
    assert!([first, second].contains(&one["id"].as_u64().unwrap()));
    assert_ne!(one["id"], two["id"]);
    assert_ne!(
        one["result"]["output"]["stdout"]["reference"],
        two["result"]["output"]["stdout"]["reference"]
    );
    assert_eq!(one["result"]["status"]["exit_code"], 0);
    assert_eq!(two["result"]["status"]["exit_code"], 0);
    device.call(Some(&alpha), "session.close", json!({})).await;
    device.call(Some(&beta), "session.close", json!({})).await;
    device.stop().await;
}

#[tokio::test]
async fn keepalive_renews_only_its_owner_and_device_reads_do_not_keep_abandoned_sessions() {
    let mut device = Device::start(json!({"idle_timeout_ms":300})).await;
    let alpha = device.open("alpha").await;
    let beta = device.open("beta").await;
    for _ in 0..6 {
        tokio::time::sleep(Duration::from_millis(80)).await;
        device
            .call(Some(&beta), "session.keepalive", json!({}))
            .await;
        device.call(None, "device.describe", json!({})).await;
    }
    let expired = device
        .response(Some(&alpha), "session.keepalive", json!({}))
        .await;
    assert!(matches!(
        expired["error"]["data"]["error_type"].as_str(),
        Some("session_expired" | "session_not_found" | "not_ready")
    ));
    device
        .call(Some(&beta), "session.keepalive", json!({}))
        .await;
    device.call(Some(&beta), "session.close", json!({})).await;
    device.stop().await;
}

#[cfg(unix)]
fn shell_config(limits: Value) -> Value {
    json!({
        "trusted_executable_roots":["/bin", "/usr/bin"],
        "shell_profiles":[{"profile_id":"sh", "display_name":"Shell", "native_executable":"/bin/sh",
            "fixed_arguments":["-c"], "executable_search_roots":["/bin", "/usr/bin"], "max_script_bytes":4096}],
        "limits": limits
    })
}

#[cfg(unix)]
fn shell_params(operation: &str, script: &str) -> Value {
    let mut params = context(operation);
    params["request"] = json!({"command":{"kind":"shell", "profile_id":"sh", "script":script}});
    params
}

#[cfg(unix)]
#[tokio::test]
async fn saturated_session_preserves_sibling_progress_keepalive_and_close() {
    let mut device = Device::start(shell_config(json!({
        "max_concurrent_operations":1, "max_device_concurrent_operations":2
    })))
    .await;
    let alpha = device.open("alpha").await;
    let beta = device.open("beta").await;
    let running = device
        .send(
            Some(&alpha),
            "shell.exec",
            shell_params("long", "printf started > started; sleep 30"),
        )
        .await;
    tokio::time::timeout(Duration::from_secs(5), async {
        while !device.root.join("alpha/started").exists() {
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap();
    let busy = device
        .response(Some(&alpha), "environment.describe", context("busy"))
        .await;
    assert_eq!(busy["error"]["data"]["error_type"], "busy");
    device
        .call(Some(&beta), "environment.describe", context("sibling"))
        .await;
    device
        .call(Some(&alpha), "session.keepalive", json!({}))
        .await;
    let close = device.send(Some(&alpha), "session.close", json!({})).await;
    let first = device.receive().await;
    let second = device.receive().await;
    let responses = [first, second];
    let stopped = responses
        .iter()
        .find(|response| response["id"] == running)
        .unwrap();
    let status = &stopped["result"]["status"];
    assert_eq!(status["phase"], "cancelled", "{stopped}");
    assert_eq!(status["termination_reason"], "session_closed");
    assert!(status["exit_code"].is_null());
    assert!(
        responses
            .iter()
            .any(|response| response["id"] == close && response.get("error").is_none()),
        "{responses:?}"
    );
    device
        .call(Some(&beta), "session.keepalive", json!({}))
        .await;
    device.call(Some(&beta), "session.close", json!({})).await;
    device.stop().await;
}

#[cfg(unix)]
#[tokio::test]
async fn default_output_budget_supports_sixteen_quiet_commands_in_one_session() {
    let mut device = Device::start(shell_config(json!({}))).await;
    let session = device.open("alpha").await;
    // Keep stdin open so each quiet command is still active at the next admission.
    for index in 0..16 {
        let mut params = shell_params(&format!("quiet-{index}"), "read -r line");
        params["request"]["keep_stdin_open"] = json!(true);
        let started = device.call(Some(&session), "process.start", params).await;
        assert!(started["process"]["handle"].is_string());
        assert_eq!(
            started["process"]["output"]["stdout"]["producer_complete"],
            false
        );
    }
    let excess = device
        .response(
            Some(&session),
            "process.start",
            shell_params("excess", "true"),
        )
        .await;
    assert_eq!(excess["error"]["data"]["error_type"], "busy", "{excess}");
    device
        .call(Some(&session), "session.close", json!({}))
        .await;
    device.stop().await;
}

#[cfg(unix)]
#[tokio::test]
async fn retained_eight_mib_pages_have_linear_wire_cost() {
    use base64::{Engine as _, engine::general_purpose::STANDARD_NO_PAD};

    const OUTPUT_BYTES: u64 = 8 * 1024 * 1024;
    const PREVIEW_BYTES: usize = 4 * 1024;
    const RESPONSE_BYTES: usize = 96 * 1024;

    let mut device = Device::start(shell_config(json!({}))).await;
    let session = device.open("alpha").await;
    let mut params = shell_params(
        "large",
        "head -c 8388608 /dev/zero; head -c 8388608 /dev/zero >&2",
    );
    params["context"]["timeout_ms"] = json!(30_000);
    let id = device.send(Some(&session), "shell.exec", params).await;
    let response = device.receive_with_timeout(Duration::from_secs(35)).await;
    assert_eq!(response["id"], id);
    assert_eq!(response["eip_session"], session);
    assert!(
        response.get("error").is_none(),
        "{}",
        response["error"]["message"]
    );
    let result = &response["result"];
    assert_eq!(result["status"]["exit_code"], 0);

    for stream in ["stdout", "stderr"] {
        let info = &result["output"][stream];
        let reference = &info["reference"];
        assert_eq!(info["retained_bytes"], OUTPUT_BYTES);
        let mut offset = 0;
        let mut pages = 0;
        let mut wire_bytes = 0;
        assert_eq!(
            info["preview"]["data"].as_str().unwrap().len(),
            (PREVIEW_BYTES * 4).div_ceil(3)
        );
        while offset < OUTPUT_BYTES {
            let mut params = context(&format!("{stream}-{offset}"));
            params["context"]["timeout_ms"] = json!(30_000);
            params["reference"] = reference.clone();
            params["start_offset"] = json!(offset);
            params["max_bytes"] = json!(65536);
            let id = device.send(Some(&session), "output.read", params).await;
            let bytes = device.receive_payload(Duration::from_secs(35)).await;
            assert!(bytes.len() <= RESPONSE_BYTES);
            wire_bytes += bytes.len();
            let response: Value = serde_json::from_slice(&bytes).unwrap();
            drop(bytes);
            assert_eq!(response["id"], id);
            assert_eq!(response["eip_session"], session);
            assert!(
                response.get("error").is_none(),
                "{}",
                response["error"]["message"]
            );
            let page = &response["result"];
            assert_eq!(page["start_offset"], offset);
            assert!(page["output"].get("preview").is_none());
            assert_eq!(page["output"]["producer_complete"], true);
            assert_eq!(page["output"]["content_complete"], true);
            let data = STANDARD_NO_PAD
                .decode(page["data"]["data"].as_str().unwrap())
                .unwrap();
            assert!(!data.is_empty() && data.iter().all(|&byte| byte == 0));
            let next = page["next_offset"].as_u64().unwrap();
            assert!(next <= OUTPUT_BYTES);
            assert_eq!(next, offset + data.len() as u64);
            offset = next;
            pages += 1;
        }
        assert_eq!(pages, 128);
        assert!(wire_bytes < 11 * 1024 * 1024);
        eprintln!("{stream}: {pages} pages, {wire_bytes} encoded JSON bytes");
        assert_eq!(offset, OUTPUT_BYTES);
    }
    device
        .call(Some(&session), "session.close", json!({}))
        .await;
    device.stop().await;
}

#[cfg(unix)]
#[tokio::test]
async fn resolve_start_returns_original_process_and_current_status_without_replay() {
    let mut device = Device::start(shell_config(json!({}))).await;
    let session = device.open("alpha").await;
    let sibling = device.open("beta").await;
    let started = device
        .call(
            Some(&session),
            "process.start",
            shell_params("once", "printf once >> effects; exit 7"),
        )
        .await;
    let mut wait = context("wait");
    wait["handle"] = started["process"]["handle"].clone();
    wait["condition"] = json!("tree_cleaned");
    let completed = device.call(Some(&session), "process.wait", wait).await;
    for index in 0..2 {
        let mut query = context(&format!("resolve-{index}"));
        query["target_operation_id"] = json!("once");
        let resolved = device
            .call(Some(&session), "process.resolve_start", query)
            .await;
        assert_eq!(resolved["process"]["handle"], started["process"]["handle"]);
        assert_eq!(resolved["receipt"], started["receipt"]);
        assert_eq!(
            resolved["process"]["status"],
            completed["process"]["status"]
        );
        assert_eq!(resolved["process"]["status"]["exit_code"], 7);
    }
    assert_eq!(
        std::fs::read_to_string(device.root.join("alpha/effects")).unwrap(),
        "once"
    );
    let mut query = context("sibling-resolve");
    query["target_operation_id"] = json!("once");
    let missing = device
        .response(Some(&sibling), "process.resolve_start", query)
        .await;
    assert_eq!(missing["error"]["data"]["error_type"], "unknown_outcome");
    device
        .call(Some(&session), "session.close", json!({}))
        .await;
    device
        .call(Some(&sibling), "session.close", json!({}))
        .await;
    device.stop().await;
}

#[cfg(unix)]
#[tokio::test]
async fn pinned_start_leaves_capacity_for_reconciliation_and_control() {
    let mut device = Device::start(shell_config(json!({
        "max_concurrent_operations": 1, "max_device_concurrent_operations": 1,
        "max_operation_records": 1, "max_device_operation_records": 1
    })))
    .await;
    let session = device.open("alpha").await;
    let mut params = shell_params("pinned", "printf ready; read -r line");
    params["request"]["keep_stdin_open"] = json!(true);
    let started = device.call(Some(&session), "process.start", params).await;
    let handle = &started["process"]["handle"];
    assert!(
        started["process"]["output"]["stdout"]
            .get("preview")
            .is_none()
    );
    let ready = device
        .call(Some(&session), "environment.readiness", context("recover"))
        .await;
    assert_eq!(ready["ready"], true);
    let resolved = device
        .call(
            Some(&session),
            "process.resolve_start",
            json!({
                "context": {"operation_id": "resolve"}, "target_operation_id": "pinned"
            }),
        )
        .await;
    assert_eq!(resolved["process"]["handle"], *handle);
    let inspected = device
        .call(
            Some(&session),
            "process.inspect",
            json!({
                "context": {"operation_id": "inspect"}, "handle": handle,
            }),
        )
        .await;
    assert_eq!(inspected["process"]["status"]["phase"], "running");
    let cancelled = device
        .call(
            Some(&session),
            "operation.cancel",
            json!({
                "context": {"operation_id": "cancel"}, "target_operation_id": "pinned"
            }),
        )
        .await;
    assert_eq!(cancelled["status"], "already_terminal");
    device
        .call(
            Some(&session),
            "process.kill",
            json!({
                "context": {"operation_id": "kill"}, "handle": handle,
            }),
        )
        .await;
    device
        .call(
            Some(&session),
            "process.release",
            json!({
                "context": {"operation_id": "release"}, "handle": handle,
            }),
        )
        .await;
    device
        .call(Some(&session), "session.close", json!({}))
        .await;
    device.stop().await;
}

#[cfg(unix)]
#[tokio::test]
async fn process_record_pressure_reclaims_completed_output_groups() {
    let mut device = Device::start(shell_config(json!({
        "max_processes":1, "max_process_records":1, "max_operation_records":1,
        "max_device_processes":2, "max_device_process_records":2
    })))
    .await;
    let session = device.open("alpha").await;
    let first = device
        .call(
            Some(&session),
            "process.start",
            shell_params(
                "first",
                "printf one; while [ ! -f finish ]; do sleep .01; done",
            ),
        )
        .await;
    let handle = first["process"]["handle"].clone();
    let saturated = device
        .response(
            Some(&session),
            "process.start",
            shell_params("while-live", "printf wrong"),
        )
        .await;
    assert_eq!(
        saturated["error"]["data"]["error_type"], "busy",
        "{saturated}"
    );
    std::fs::write(device.root.join("alpha/finish"), b"").unwrap();
    // Wait for native cleanup via admission; process.wait itself needs the only
    // Ordinary ledger slot. Retry only explicit capacity rejections.
    tokio::time::timeout(Duration::from_secs(5), async {
        for attempt in 0_u64.. {
            let second = device
                .response(
                    Some(&session),
                    "process.start",
                    shell_params(&format!("second-{attempt}"), "printf two"),
                )
                .await;
            if second.get("error").is_none() {
                break;
            }
            assert_eq!(second["error"]["data"]["error_type"], "busy", "{second}");
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("completed process record was not reclaimed");
    let mut inspect = context("collected");
    inspect["handle"] = handle;
    let old = device
        .response(Some(&session), "process.inspect", inspect)
        .await;
    assert!(old.get("error").is_some(), "{old}");
    device
        .call(Some(&session), "session.close", json!({}))
        .await;
    device.stop().await;
}

#[tokio::test]
async fn sessions_select_independent_execution_configuration_on_one_device() {
    let mut device = Device::start(json!({"full_control": true})).await;
    let generation = device.descriptor["generation"].clone();
    let first = device.call(None, "session.open", json!({
        "expected_device_id": "device-test", "expected_generation": generation,
        "configuration": {"commands": false, "working_directory": device_path(&device.root.join("alpha")),
            "lifecycle": {"idle_timeout_ms": 60000}},
        "required_methods": ["file.read_text"]
    })).await["descriptor"].clone();
    let second = device.call(None, "session.open", json!({
        "expected_device_id": "device-test", "expected_generation": generation,
        "configuration": {"commands": true, "working_directory": device_path(&device.root.join("beta")),
            "lifecycle": {"idle_timeout_ms": 120000}},
        "required_methods": ["shell.exec"]
    })).await["descriptor"].clone();
    for descriptor in [&first, &second] {
        device
            .call(
                Some(descriptor["session_id"].as_str().unwrap()),
                "environment.readiness",
                context("ready-configured"),
            )
            .await;
    }
    assert_ne!(first["session_id"], second["session_id"]);
    assert_eq!(first["generation"], second["generation"]);
    // Empty repeated fields are omitted by the EIP JSON encoder.
    assert!(first.get("shell_profiles").is_none());
    assert!(
        !first["available_methods"]
            .as_array()
            .unwrap()
            .contains(&json!("shell.exec"))
    );
    assert!(!second["shell_profiles"].as_array().unwrap().is_empty());
    assert_eq!(first["lifecycle"]["idle_timeout_ms"], 60000);
    assert_eq!(second["lifecycle"]["idle_timeout_ms"], 120000);
    assert_eq!(first["path_style"], device.descriptor["path_style"]);
    assert!(first["system_info"].is_object());
    let denied = device
        .response(
            None,
            "session.open",
            json!({
                "expected_device_id": "device-test", "expected_generation": generation,
                "configuration": {"commands": false}, "required_methods": ["shell.exec"]
            }),
        )
        .await;
    assert_eq!(denied["error"]["data"]["error_type"], "unsupported");
    device
        .call(
            Some(first["session_id"].as_str().unwrap()),
            "session.close",
            json!({}),
        )
        .await;
    let observed = device
        .call(
            Some(second["session_id"].as_str().unwrap()),
            "environment.describe",
            context("describe-second"),
        )
        .await;
    assert_eq!(observed["descriptor"], second);
    device.stop().await;
}

#[cfg(unix)]
#[tokio::test]
async fn active_transfer_exhaustion_does_not_evict_sibling_output_or_receipts() {
    use base64::{Engine, engine::general_purpose::STANDARD_NO_PAD};
    let mut device = Device::start(shell_config(json!({
        "max_concurrent_file_transfers":1, "max_device_file_transfers":1,
    })))
    .await;
    let alpha = device.open("alpha").await;
    let beta = device.open("beta").await;
    let command = shell_params("kept-command", "printf kept");
    let kept = device
        .call(Some(&beta), "shell.exec", command.clone())
        .await;
    let file = device.root.join("alpha/input");
    std::fs::write(&file, b"source").unwrap();
    let transfer = |id| json!({"context":{"operation_id":id}, "path":{"path":device_path(&file)}});
    let opened = device
        .call(Some(&alpha), "file.open_reader", transfer("open"))
        .await;
    assert!(opened["reader"].is_string(), "{opened}");
    let busy = device
        .response(Some(&alpha), "file.open_reader", transfer("capacity"))
        .await;
    assert_eq!(busy["error"]["data"]["error_type"], "busy");
    let replay = device.call(Some(&beta), "shell.exec", command).await;
    assert_eq!(
        replay, kept,
        "the original receipt and output must survive unrelated saturation"
    );
    let page = device.call(Some(&beta), "output.read", json!({
        "context":{"operation_id":"read-kept"}, "reference":kept["output"]["stdout"]["reference"],
        "start_offset":0, "max_bytes":4,
    })).await;
    assert_eq!(
        STANDARD_NO_PAD
            .decode(page["data"]["data"].as_str().unwrap())
            .unwrap(),
        b"kept"
    );
    device.stop().await;
}

#[cfg(unix)]
#[tokio::test]
async fn only_admissible_typed_requests_can_reclaim_sibling_operation_records() {
    let mut device = Device::start(shell_config(json!({
        "max_operation_records": 1, "max_device_operation_records": 2,
    })))
    .await;
    let alpha = device.open("alpha").await;
    let beta = device.open("beta").await;
    let gamma = device.open("alpha").await;
    let mut command = shell_params("running", "read -r line");
    command["request"]["keep_stdin_open"] = json!(true);
    device.call(Some(&alpha), "process.start", command).await;
    let path = json!({"path":device_path(&device.root.join("beta/kept"))});
    let kept = device
        .call(
            Some(&beta),
            "file.write_text",
            json!({
                "context":{"operation_id":"kept"}, "path":path, "mode":"create", "text":"kept",
            }),
        )
        .await;
    let malformed = device
        .response(Some(&gamma), "file.stat", context("malformed"))
        .await;
    assert_eq!(malformed["error"]["data"]["error_type"], "invalid_params");
    let stat = |id| json!({ "context":{"operation_id":id}, "path":path });
    let saturated = device
        .response(Some(&alpha), "file.stat", stat("saturated"))
        .await;
    assert_eq!(saturated["error"]["data"]["error_type"], "busy");
    let query = json!({"context":{"operation_id":"receipt"}, "operation_id":"kept"});
    let before = device.call(Some(&beta), "receipt.get", query.clone()).await;
    assert_eq!(before["receipt"], kept["receipt"]);

    device
        .call(Some(&gamma), "file.stat", stat("admissible"))
        .await;
    let after = device.response(Some(&beta), "receipt.get", query).await;
    assert_eq!(after["error"]["data"]["error_type"], "not_found_or_denied");
    device.stop().await;
}

#[cfg(unix)]
#[tokio::test]
async fn timed_out_stdin_keeps_its_ack_fence_and_kill_bypasses_it() {
    use base64::{Engine, engine::general_purpose::STANDARD_NO_PAD};
    const BYTES: usize = 300_000;
    let mut device = Device::start(shell_config(json!({}))).await;
    let session = device.open("alpha").await;
    let mut command = shell_params(
        "blocked-first",
        "while [ ! -f read-now ]; do sleep .01; done; wc -c; while [ ! -f exit-now ]; do sleep .01; done",
    );
    command["request"]["keep_stdin_open"] = json!(true);
    let initial = device
        .call(Some(&session), "process.start", command.clone())
        .await;
    let handle = &initial["process"]["handle"];
    let blocked = json!({
        "context":{"operation_id":"blocked-write", "timeout_ms":200}, "handle":handle,
        "data":{"encoding":"base64", "data":STANDARD_NO_PAD.encode(vec![b'x'; BYTES])},
    });
    let timed_out = device
        .response(Some(&session), "process.write_stdin", blocked.clone())
        .await;
    assert_eq!(
        timed_out["error"]["data"]["error_type"], "unknown_outcome",
        "{timed_out}"
    );
    let second_id = device
        .send(
            Some(&session),
            "process.write_stdin",
            json!({
                "context":{"operation_id":"second-write", "timeout_ms":5000}, "handle":handle,
                "data":{"encoding":"base64", "data":"YWJj"},
            }),
        )
        .await;
    let inspect = device
        .send(
            Some(&session),
            "process.inspect",
            json!({
                "context":{"operation_id":"inspect-with-outstanding-stdin"}, "handle":handle,
            }),
        )
        .await;
    let observed = device.receive().await;
    assert_eq!(
        observed["id"], inspect,
        "the second write cannot settle before stdin is read: {observed}"
    );
    assert_eq!(observed["result"]["process"]["status"]["phase"], "running");
    std::fs::write(device.root.join("alpha/read-now"), b"").unwrap();
    let second = device.receive().await;
    assert_eq!(second["id"], second_id);
    assert_eq!(second["result"]["accepted_bytes"], 3, "{second}");
    let recovered = device
        .call(Some(&session), "process.write_stdin", blocked.clone())
        .await;
    assert_eq!(recovered["accepted_bytes"], BYTES);
    let closed = device
        .call(
            Some(&session),
            "process.close_stdin",
            json!({
                "context":{"operation_id":"after-late-ack"}, "handle":handle,
            }),
        )
        .await;
    assert_eq!(closed["stdin_open"], false);
    std::fs::write(device.root.join("alpha/exit-now"), b"").unwrap();
    let finished = device.call(Some(&session), "process.wait", json!({
        "context":{"operation_id":"finished-late-ack"},"handle":handle,"condition":"tree_cleaned",
    })).await;
    let page = device.call(Some(&session), "output.read", json!({
        "context":{"operation_id":"count-input"},
        "reference":finished["process"]["output"]["stdout"]["reference"], "start_offset":0, "max_bytes":32,
    })).await;
    let count = STANDARD_NO_PAD
        .decode(page["data"]["data"].as_str().unwrap())
        .unwrap();
    assert_eq!(
        std::str::from_utf8(&count)
            .unwrap()
            .trim()
            .parse::<usize>()
            .unwrap(),
        BYTES + 3
    );

    command["context"]["operation_id"] = json!("blocked-kill");
    command["request"]["command"]["script"] = json!("sleep 30");
    let stopped = device.call(Some(&session), "process.start", command).await;
    let handle = &stopped["process"]["handle"];
    let mut blocked = blocked;
    blocked["context"]["operation_id"] = json!("outstanding-on-kill");
    blocked["handle"] = handle.clone();
    let deadline = device
        .response(Some(&session), "process.write_stdin", blocked.clone())
        .await;
    assert_eq!(
        deadline["error"]["data"]["error_type"], "unknown_outcome",
        "{deadline}"
    );
    let killed = device.call(Some(&session), "process.kill", json!({
        "context":{"operation_id":"kill-bypasses-stdin", "timeout_ms":2500}, "handle":handle,
    })).await;
    assert_eq!(killed["process"]["status"]["cleanup"], "complete");
    // A killed payload cannot ACK the outstanding write. That exact operation
    // must settle as unknown, not remain in progress or get the next ACK.
    tokio::time::timeout(Duration::from_secs(2), async {
        loop {
            let evidence = device
                .response(Some(&session), "process.write_stdin", blocked.clone())
                .await;
            match evidence["error"]["data"]["error_type"].as_str() {
                Some("unknown_outcome") => break,
                Some("operation_in_progress" | "conflict") => tokio::task::yield_now().await,
                _ => panic!("unexpected stdin evidence: {evidence}"),
            }
        }
    })
    .await
    .unwrap();
    device.stop().await;
}
