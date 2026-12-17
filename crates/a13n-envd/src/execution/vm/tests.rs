use super::*;

#[tokio::test(start_paused = true)]
async fn startup_deadline_abandons_admission_without_cancelling_owned_phase() {
    let (ready, receive) = tokio::sync::oneshot::channel::<()>();
    let (finish, blocked) = tokio::sync::oneshot::channel();
    let deadline = tokio::time::Instant::now() + Duration::from_millis(10);
    let owner = tokio::spawn(async move {
        blocked.await.unwrap();
        // The SDK phase settled; do not advance to the next phase after timeout.
        assert_eq!(
            check_startup(deadline, ready.is_closed())
                .unwrap_err()
                .kind(),
            io::ErrorKind::TimedOut
        );
    });
    assert!(tokio::time::timeout_at(deadline, receive).await.is_err());
    assert!(!owner.is_finished());
    finish.send(()).unwrap();
    owner.await.unwrap();
    assert!(check_startup(tokio::time::Instant::now() + Duration::from_secs(60), true).is_err());
}

#[tokio::test(start_paused = true)]
async fn worker_connect_uses_the_remaining_startup_budget() {
    let directory = tempfile::tempdir().unwrap();
    let executable = directory.path().join("source");
    fs::write(&executable, b"worker").unwrap();
    let mut plan = Plan::prepare(
        &isolation(eip::VmBackend::Boxlite),
        worker(),
        directory.path(),
        Some(&executable),
        &Sandbox::Disabled {},
        &[],
        &[],
    )
    .await
    .unwrap();
    // The forwarding port is open, but no guest sends a readiness frame.
    let listener = tokio::net::TcpListener::bind(("127.0.0.1", 0))
        .await
        .unwrap();
    plan.port = listener.local_addr().unwrap().port();
    let deadline = Instant::now() + Duration::from_millis(10);
    let error = tokio::time::timeout(Duration::from_millis(100), plan.connect(deadline))
        .await
        .expect("connect should finish before the test timeout")
        .err()
        .expect("connect should time out without a readiness frame");
    assert_eq!(error.kind(), io::ErrorKind::TimedOut);
    assert!(Instant::now() >= deadline);
    assert!(!plan.control.join("bootstrap.json").exists());
}

#[test]
fn recovery_record_is_complete_and_cannot_be_overwritten() {
    let directory = tempfile::tempdir().unwrap();
    persist_backend(directory.path(), eip::VmBackend::Boxlite).unwrap();
    let path = directory.path().join("backend.json");
    let original = fs::read(&path).unwrap();
    assert_eq!(
        serde_json::from_slice::<eip::VmBackend>(&original).unwrap(),
        eip::VmBackend::Boxlite
    );
    assert_eq!(
        persist_backend(directory.path(), eip::VmBackend::Microsandbox)
            .unwrap_err()
            .kind(),
        io::ErrorKind::AlreadyExists
    );
    assert_eq!(fs::read(path).unwrap(), original);
    assert_eq!(fs::read_dir(directory.path()).unwrap().count(), 1);
}

#[test]
fn generation_recovery_reports_failure_after_parsing_the_backend() {
    let generation = tempfile::tempdir().unwrap();
    let session = generation.path().join("vms/session-test");
    fs::create_dir_all(&session).unwrap();
    persist_backend(&session, eip::VmBackend::Microsandbox).unwrap();
    // Both SDKs require a runtime directory; fail before starting either SDK.
    fs::write(session.join("runtime"), b"not a directory").unwrap();
    assert!(reclaim_generation(generation.path()).is_err());
    assert!(session.join("backend.json").is_file());
}

#[test]
fn generation_recovery_preserves_invalid_records_and_ignores_unstarted_preparation() {
    let generation = tempfile::tempdir().unwrap();
    let session = generation.path().join("vms/session-test");
    fs::create_dir_all(&session).unwrap();
    fs::write(session.join("incomplete-temporary"), b"partial").unwrap();
    reclaim_generation(generation.path()).unwrap();
    fs::write(session.join("backend.json"), b"partial").unwrap();
    assert!(reclaim_generation(generation.path()).is_err());
    assert_eq!(fs::read(session.join("backend.json")).unwrap(), b"partial");
}

#[cfg(feature = "vm-microsandbox")]
#[test]
fn generation_recovery_reclaims_sessions_before_deleting_shared_assets() {
    let parent = private_test_dir();
    let generation = parent
        .path()
        .join("generation-0123456789abcdef0123456789abcdef");
    let session = generation.join("vms/session-stale");
    fs::create_dir_all(&session).unwrap();
    persist_backend(&session, eip::VmBackend::Microsandbox).unwrap();

    let workspace = tempfile::tempdir().unwrap();
    let mount = Mount {
        source: workspace.path().to_path_buf(),
        target: "/workspace".into(),
        read_only: false,
        directory: fs::File::open(workspace.path()).unwrap(),
    };
    let stage = staging::register(&mount, &session, 0).unwrap();
    let stage = workspace.path().join(stage.directory.file_name().unwrap());
    fs::write(stage.join("incomplete"), b"staged data").unwrap();
    fs::write(workspace.path().join("published"), b"kept").unwrap();

    // Simulate interrupted asset staging in an old generation. Only vms/ is scanned.
    let assets = generation.join("vm-assets/incomplete-install");
    fs::create_dir_all(&assets).unwrap();
    fs::write(assets.join("backend.json"), b"not a VM journal").unwrap();
    let home = session.join("runtime");
    fs::create_dir(&home).unwrap();
    let config = br#"{"paths":{"msb":"/missing/msb","libkrunfw":"/missing/libkrunfw"}}"#;
    fs::write(home.join("config.json"), config).unwrap();

    reclaim_generation(&generation).unwrap();
    assert!(!stage.exists());
    assert!(assets.exists());
    assert!(home.join("db/msb.db").is_file());
    // The SDK catalog must finish removing its sidecars before directory reclamation.
    assert!(!home.join("db/msb.db-wal").exists());
    assert!(!home.join("db/msb.db-shm").exists());
    assert_eq!(fs::read(home.join("config.json")).unwrap(), config);
    assert!(!generation.join("vm-assets/microsandbox").exists());
    let cache = generation.join("vm-assets/microsandbox-images");
    assert!(!cache.exists()); // Reopening a Session does not create the cache.
    fs::create_dir(&cache).unwrap();
    fs::write(cache.join("backend.json"), b"not a VM journal").unwrap();
    reclaim_generation(&generation).unwrap();
    assert_eq!(
        fs::read(cache.join("backend.json")).unwrap(),
        b"not a VM journal"
    );

    let stage = staging::register(&mount, &session, 0).unwrap();
    let stage = workspace.path().join(stage.directory.file_name().unwrap());
    fs::write(stage.join("incomplete"), b"staged data").unwrap();
    let state = crate::runtime::RuntimeState::prepare(parent.path()).unwrap();
    assert!(!stage.exists());
    assert!(!cache.exists());
    assert!(!generation.exists());
    assert!(state.generation().exists());
    assert_eq!(
        fs::read(workspace.path().join("published")).unwrap(),
        b"kept"
    );
}

fn worker() -> WorkerConfig {
    WorkerConfig {
        computer_use: false,
        managed: false,
        sandbox: Sandbox::Disabled {},
        grant_sources: Vec::new(),
        egress: super::super::boundary::Egress::Inherit {},
        execution: Some(crate::execution::Identity { uid: 0, gid: 0 }),
        groups: Some(Vec::new()),
        allow_sudo: false,
        runtime_directory: "/tmp/a13n-state".into(),
        device_id: "vm-test".into(),
        generation: 1,
        session_id: "ses_vmtest".into(),
        working_directory: "/tmp".into(),
        limits: Default::default(),
        command: Some(crate::config::CommandConfig {
            drop_supervisor_capabilities: false,
            full_control: true,
            base_environment: [
                ("PATH".into(), "/usr/bin:/bin".into()),
                ("HOME".into(), "/tmp".into()),
            ]
            .into(),
            trusted_executable_roots: vec!["/usr/bin".into(), "/bin".into()],
            shell_profiles: vec![crate::config::TrustedShellProfileConfig {
                profile_id: "default".into(),
                display_name: "Shell".into(),
                native_executable: "/usr/bin/dash".into(),
                fixed_arguments: vec!["-c".into()],
                safe_base_environment: Default::default(),
                executable_search_roots: vec!["/usr/bin".into(), "/bin".into()],
                max_script_bytes: 65536,
                allow_login_mode: false,
            }],
            max_arguments: 1024,
            max_argument_bytes: 65536,
            max_environment_entries: 256,
            max_environment_bytes: 65536,
        }),
        lifecycle: eip::SessionLifecyclePolicy {
            idle_timeout_ms: 60_000,
            max_lifetime_ms: None,
        },
    }
}

fn isolation(backend: eip::VmBackend) -> eip::VmIsolation {
    serde_json::from_value(serde_json::json!({
        "mode": "vm", "backend": backend, "image": "mirror.gcr.io/library/ubuntu:24.04",
        "cpus": 1, "memory_mib": 512, "mounts": []
    }))
    .unwrap()
}

#[tokio::test]
async fn default_guest_worker_stages_exact_bytes_and_is_read_only() {
    use io::Read;

    let directory = tempfile::tempdir().unwrap();
    let plan = Plan::prepare(
        &isolation(eip::VmBackend::Boxlite),
        worker(),
        directory.path(),
        None,
        &Sandbox::Disabled {},
        &[],
        &[],
    )
    .await
    .unwrap();
    let executable = plan.control.join("envd");
    let mut staged = fs::File::open(executable).unwrap();
    let metadata = staged.metadata().unwrap();
    assert_eq!(metadata.len(), plan.worker_bytes);
    assert_eq!(metadata.permissions().mode() & 0o7777, 0o555);

    #[cfg(a13n_embedded_guest_worker)]
    {
        let mut expected = Vec::new();
        flate2::read::GzDecoder::new(EMBEDDED_GUEST_WORKER_GZ)
            .read_to_end(&mut expected)
            .unwrap();
        assert_eq!(plan.worker_bytes, expected.len() as u64);
        let mut actual = Vec::new();
        staged.read_to_end(&mut actual).unwrap();
        assert!(actual == expected);
    }
    #[cfg(not(a13n_embedded_guest_worker))]
    {
        let mut current = fs::File::open(std::env::current_exe().unwrap()).unwrap();
        assert_eq!(plan.worker_bytes, current.metadata().unwrap().len());
        // The test ELF can be hundreds of MiB; compare the first page only.
        let (mut actual, mut expected) = ([0; 4096], [0; 4096]);
        staged.read_exact(&mut actual).unwrap();
        current.read_exact(&mut expected).unwrap();
        assert_eq!(actual, expected);
    }
}

async fn shell(client: &Client, script: &str) -> io::Result<serde_json::Value> {
    let readiness = client.request(serde_json::json!({
        "jsonrpc": "2.0", "id": 0, "eip_session": "ses_vmtest", "eip_owner_epoch": 1,
        "method": "environment.readiness", "params": {"context": {"operation_id": "op_ready", "timeout_ms": 10000}}
    }), Default::default()).await?;
    let value: serde_json::Value =
        serde_json::from_slice(&readiness.payload).map_err(io::Error::other)?;
    readiness.handoff.complete();
    if value["result"]["ready"] != true {
        return Err(io::Error::other(format!("guest readiness failed: {value}")));
    }
    let response = client.request(serde_json::json!({
        "jsonrpc": "2.0", "id": 1, "eip_session": "ses_vmtest", "eip_owner_epoch": 1,
        "method": "shell.exec", "params": {
            "context": {"operation_id": "op_vmtest", "timeout_ms": 10000},
            "request": {"command": {"kind": "shell", "profile_id": "default", "script": script}}
        }
    }), Default::default()).await?;
    let value: serde_json::Value =
        serde_json::from_slice(&response.payload).map_err(io::Error::other)?;
    response.handoff.complete();
    if let Some(error) = value.get("error") {
        return Err(io::Error::other(error.to_string()));
    }
    Ok(value["result"].clone())
}

async fn smoke(kind: eip::VmBackend, image: Option<&str>) {
    let executable = PathBuf::from(
        std::env::var_os("A13N_ENVD_TEST_BINARY")
            .expect("build Envd and set A13N_ENVD_TEST_BINARY"),
    );
    let generation = private_test_dir();
    let directory = generation.path().join("vms/session-smoke");
    fs::create_dir_all(&directory).unwrap();
    let mut isolation = isolation(kind);
    isolation.memory_mib = 1024;
    if let Some(image) = image {
        isolation.image = image.into();
    }
    let mut plan = Plan::prepare(
        &isolation,
        worker(),
        &directory,
        Some(&executable),
        &Sandbox::Disabled {},
        &[],
        &[],
    )
    .await
    .unwrap();
    let mut backend = Backend::new(kind, generation.path(), &plan.home)
        .await
        .unwrap();
    // Always remove the VM before propagating a failed assertion or RPC error.
    let result: io::Result<(super::super::worker::WorkerReady, bool)> = async {
        backend.start(&plan, &|_| Ok(())).await?;
        let client = plan.connect(Instant::now() + Duration::from_secs(30)).await?;
        let ready = client.ready.clone();
        let result = shell(
            &client,
            "test $(id -u) = 0 || exit 10; test $(id -g) = 0 || exit 11; if cat /opt/a13n-worker/bootstrap.json >/dev/null 2>&1; then exit 12; fi; printf vm-worker",
        )
        .await?;
        if result["status"]["exit_code"] != 0 {
            return Err(io::Error::other(format!("guest command failed: {result}")));
        }
        let closed = client.close_worker(crate::daemon::CloseCause::Closed).await?;
        client.shutdown();
        Ok((ready, closed))
    }
    .await;
    backend.remove().await.expect("remove test VM");
    // Removal is idempotent and does not restart a stopped worker.
    backend.remove().await.expect("remove absent test VM");
    let (ready, closed) = result.unwrap();
    assert_eq!(ready.working_directory, "/tmp");
    assert_eq!(ready.path_style, eip::PathStyle::Posix);
    assert!(
        ready
            .available_methods
            .iter()
            .any(|method| method == "file.stat")
    );
    assert!(!plan.control.join("bootstrap.json").exists());
    assert!(closed);
}

#[cfg(feature = "vm-boxlite")]
#[tokio::test]
#[ignore = "requires KVM, image registry access and A13N_ENVD_TEST_BINARY"]
async fn boxlite_real_worker_ready_and_close() {
    smoke(eip::VmBackend::Boxlite, None).await;
}

#[cfg(feature = "vm-microsandbox")]
#[tokio::test]
#[ignore = "requires KVM, image registry access and A13N_ENVD_TEST_BINARY"]
async fn microsandbox_real_worker_ready_and_close() {
    smoke(eip::VmBackend::Microsandbox, None).await;
}

#[cfg(feature = "vm-microsandbox")]
#[tokio::test]
#[ignore = "requires KVM, image registry access and A13N_ENVD_TEST_BINARY"]
async fn microsandbox_nonroot_image_starts_root_worker() {
    // This image declares USER 101; the private root-only bootstrap must still work.
    smoke(
        eip::VmBackend::Microsandbox,
        Some("mirror.gcr.io/nginxinc/nginx-unprivileged:stable-trixie"),
    )
    .await;
}

async fn mounts_read_only_and_read_write(kind: eip::VmBackend) {
    let executable = PathBuf::from(
        std::env::var_os("A13N_ENVD_TEST_BINARY")
            .expect("build Envd and set A13N_ENVD_TEST_BINARY"),
    );
    let generation = private_test_dir();
    let directory = generation.path().join("vms/session-mounts");
    fs::create_dir_all(&directory).unwrap();
    let workspace = tempfile::tempdir().unwrap();
    let mut isolation = isolation(kind);
    for (name, access) in [
        ("ro", eip::GrantAccess::ReadOnly),
        ("rw", eip::GrantAccess::ReadWrite),
    ] {
        let source = workspace.path().join(name);
        fs::create_dir(&source).unwrap();
        fs::set_permissions(&source, fs::Permissions::from_mode(0o777)).unwrap();
        fs::write(source.join("identity"), b"original").unwrap();
        fs::set_permissions(source.join("identity"), fs::Permissions::from_mode(0o666)).unwrap();
        isolation.mounts.push(eip::VmMount {
            source: source.to_str().unwrap().into(),
            target: format!("/mnt/{name}"),
            access,
        });
    }
    let mut plan = Plan::prepare(
        &isolation,
        worker(),
        &directory,
        Some(&executable),
        &Sandbox::Disabled {},
        &[],
        &[],
    )
    .await
    .unwrap();
    let mut backend = Backend::new(isolation.backend, generation.path(), &plan.home)
        .await
        .unwrap();
    let result: io::Result<Client> = async {
        backend.start(&plan, &|_| Ok(())).await?;
        let client = plan.connect(Instant::now() + Duration::from_secs(30)).await?;
        let result = shell(&client, r#"set -eu
 test "$(cat /mnt/ro/identity)" = original
 test "$(cat /mnt/rw/identity)" = original
 if (printf forbidden > /mnt/ro/identity) 2>/dev/null; then exit 10; fi
 if (touch /mnt/ro/forbidden) 2>/dev/null; then exit 11; fi
 printf published > /mnt/rw/candidate
 sync /mnt/rw/candidate
 mv /mnt/rw/candidate /mnt/rw/published
 sync /mnt/rw
 "#).await?;
        if result["status"]["exit_code"] != 0 {
            return Err(io::Error::other(format!("mount command failed: {result}")));
        }
        for (method, params) in [
            ("file.write_text", serde_json::json!({"context":{"operation_id":"op_write"}, "path":{"path":"/mnt/rw/api-published"}, "mode":"create", "text":"engine-publication"})),
            ("file.open_writer", serde_json::json!({"context":{"operation_id":"op_upload"}, "path":{"path":"/mnt/rw/incomplete"}, "mode":"create"})),
        ] {
            let response = client.request(serde_json::json!({"jsonrpc":"2.0", "id":2, "eip_session":"ses_vmtest", "eip_owner_epoch":1, "method":method, "params":params}), Default::default()).await?;
            let value: serde_json::Value = serde_json::from_slice(&response.payload).map_err(io::Error::other)?;
            response.handoff.complete();
            if value.get("error").is_some() { return Err(io::Error::other(value.to_string())); }
        }
        let stage = fs::read_dir(workspace.path().join("rw"))?.filter_map(Result::ok)
            .find(|entry| entry.file_name().to_string_lossy().starts_with(".eip-stage-vm-"))
            .ok_or_else(|| io::Error::other("missing registered staging directory"))?;
        if fs::read_dir(stage.path())?.count() != 1 { return Err(io::Error::other("upload did not use registered staging")); }
        Ok(client)
    }.await;
    backend.remove().await.expect("remove test VM");
    staging::reclaim(&directory).unwrap();
    result.unwrap().shutdown();
    assert_eq!(
        fs::read(workspace.path().join("rw/api-published")).unwrap(),
        b"engine-publication"
    );
    assert!(!workspace.path().join("rw/incomplete").exists());
    assert!(
        !fs::read_dir(workspace.path().join("rw"))
            .unwrap()
            .any(|entry| entry
                .unwrap()
                .file_name()
                .to_string_lossy()
                .starts_with(".eip-stage-vm-"))
    );
    assert_eq!(
        fs::read(workspace.path().join("rw/published")).unwrap(),
        b"published"
    );
    assert_eq!(
        fs::read(workspace.path().join("ro/identity")).unwrap(),
        b"original"
    );
    assert!(!workspace.path().join("ro/forbidden").exists());
}

#[cfg(feature = "vm-boxlite")]
#[tokio::test]
#[ignore = "requires KVM, image registry access and A13N_ENVD_TEST_BINARY"]
async fn boxlite_mount_access() {
    mounts_read_only_and_read_write(eip::VmBackend::Boxlite).await;
}

#[cfg(feature = "vm-microsandbox")]
#[tokio::test]
#[ignore = "requires KVM, image registry access and A13N_ENVD_TEST_BINARY"]
async fn microsandbox_mount_access() {
    mounts_read_only_and_read_write(eip::VmBackend::Microsandbox).await;
}

#[tokio::test]
async fn protected_transport_credentials_cannot_be_exported_to_a_vm() {
    let directory = tempfile::tempdir().unwrap();
    let source = tempfile::tempdir().unwrap();
    let credential = source.path().join("credential");
    fs::write(&credential, b"private").unwrap();
    let mut vm = isolation(eip::VmBackend::Boxlite);
    vm.mounts.push(eip::VmMount {
        source: source.path().to_str().unwrap().into(),
        target: "/mnt/data".into(),
        access: eip::GrantAccess::ReadOnly,
    });
    let result = Plan::prepare(
        &vm,
        worker(),
        directory.path(),
        Some(Path::new("unused")),
        &Sandbox::Disabled {},
        &[],
        &[credential],
    )
    .await;
    let error = result
        .err()
        .expect("credential-containing mount must be rejected");
    assert_eq!(error.kind(), io::ErrorKind::InvalidInput);
    assert!(error.to_string().contains("protected path"));
    assert!(!directory.path().join("control").exists());
}

#[tokio::test]
async fn startup_failure_reports_stage_resources_and_remedy_without_echoing_sdk_details() {
    let directory = tempfile::tempdir().unwrap();
    let executable = directory.path().join("source");
    fs::write(&executable, b"worker").unwrap();
    let plan = Plan::prepare(
        &isolation(eip::VmBackend::Boxlite),
        worker(),
        directory.path(),
        Some(&executable),
        &Sandbox::Disabled {},
        &[],
        &[],
    )
    .await
    .unwrap();
    assert_eq!(fs::read(plan.control.join("envd")).unwrap(), b"worker");
    let error = plan.failure(
        "bootstrap_copy",
        "failed to unpack file: No space left on device (os error 28)",
    );
    assert_eq!(error.kind(), io::ErrorKind::Other);
    let message = error.to_string();
    for expected in [
        "Boxlite",
        "bootstrap_copy",
        "memory_mib=512",
        "worker_bytes=6",
        "use a smaller worker executable",
    ] {
        assert!(message.contains(expected), "{message}");
    }
    assert!(
        !plan
            .failure("image_create", "private registry detail")
            .to_string()
            .contains("private registry")
    );
    for (stage, remedy) in [
        ("vm_start", "guest image with /bin/sleep"),
        ("worker_exec", "guest image that can run the Envd worker"),
    ] {
        let error = plan.failure(stage, "private SDK path: No such file or directory");
        let message = error.to_string();
        assert!(message.contains(remedy), "{message}");
        assert!(!message.contains("private SDK path"), "{message}");
    }
    let bootstrap = plan.control.join("bootstrap.json");
    assert!(bootstrap.exists());
    drop(plan);
    assert!(!bootstrap.exists());
}

#[tokio::test]
async fn invalid_vm_resources_fail_before_bootstrap_copy() {
    for (cpus, memory_mib) in [(0, 512), (256, 512), (1, 127)] {
        let directory = tempfile::tempdir().unwrap();
        let mut vm = isolation(eip::VmBackend::Boxlite);
        vm.cpus = cpus;
        vm.memory_mib = memory_mib;
        let result = Plan::prepare(
            &vm,
            worker(),
            directory.path(),
            Some(Path::new("unused")),
            &Sandbox::Disabled {},
            &[],
            &[],
        )
        .await;
        assert_eq!(result.err().unwrap().kind(), io::ErrorKind::InvalidInput);
        assert!(!directory.path().join("control").exists());
    }
}
