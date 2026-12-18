//! One outer broker supervises one disposable Session worker and its network sockets.
#[cfg(target_os = "linux")]
use super::namespace::{self, Mounts};
use super::worker::{WorkerConfig, client::Client};
#[cfg(target_os = "linux")]
use crate::egress::{dns::Routes, policy::Policy, proxy::Proxy, tls::Authority};
use std::{io, sync::Arc, time::Duration};
#[cfg(target_os = "linux")]
use std::{
    io::Write,
    os::unix::process::CommandExt,
    process::{Child, Command},
};
#[cfg(unix)]
use std::{
    os::{fd::OwnedFd, unix::net::UnixStream},
    process::Stdio,
};
use tokio::sync::{oneshot, watch};
#[cfg(target_os = "linux")]
use tokio::{io::unix::AsyncFd, task::JoinSet};

pub(crate) struct Runtime {
    pub client: Client,
    #[cfg(target_os = "linux")]
    policy: Option<Arc<Policy>>,
    clean: Arc<std::sync::atomic::AtomicBool>,
    stop: Option<oneshot::Sender<()>>,
    dead: watch::Receiver<Option<bool>>,
}

// Own the process across every bootstrap error and cancelled startup waiter.
#[cfg(target_os = "linux")]
struct ChildGuard {
    child: Child,
    state: Option<crate::execution::StateDirectory>,
}
#[cfg(target_os = "linux")]
impl Drop for ChildGuard {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Runtime {
    #[cfg(all(
        target_os = "linux",
        any(feature = "vm-boxlite", feature = "vm-microsandbox")
    ))]
    pub async fn start_vm(
        vm: crate::eip::VmIsolation,
        worker: WorkerConfig,
        config: crate::config::Config,
        mut protected: Vec<std::path::PathBuf>,
        mut reservation: crate::daemon::execution::Reservation,
    ) -> io::Result<Self> {
        use super::vm::{Backend, Plan};
        let state = config
            .runtime
            .clone()
            .ok_or_else(|| io::Error::other("VM workers require a runtime directory"))?;
        let parent = state.generation().join("vms");
        std::fs::create_dir_all(&parent)?;
        std::fs::File::open(state.generation())?.sync_all()?;
        let directory = tempfile::Builder::new()
            .prefix("session-")
            .tempdir_in(parent)?;
        protected.push(state.generation().to_path_buf());
        super::vm::persist_backend(directory.path(), vm.backend)?;
        let directory = directory.keep();
        // Guest close acknowledgements do not authorize host storage release.
        let clean = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let physically_clean = clean.clone();
        reservation.started = true;
        let (ready, receive_ready) = oneshot::channel();
        let startup_timeout = config.vm_startup_timeout;
        let deadline = tokio::time::Instant::now() + startup_timeout;
        let (stage, observed_stage) = watch::channel("prepare");
        let (stop, stopped) = oneshot::channel();
        let (dead_sender, dead) = watch::channel(None);
        // The task owns creation before the first SDK await. Cancelling session.open
        // drops the receiver, never a partially completed SDK create/start future.
        tokio::spawn(async move {
            let mut backend = None;
            let check = |next| {
                super::vm::check_startup(deadline, ready.is_closed())?;
                stage.send_replace(next);
                Ok(())
            };
            let connected = async {
                check("prepare")?;
                let mut plan = Plan::prepare(
                    &vm,
                    worker,
                    &directory,
                    None,
                    &config.sandbox,
                    &config.grant_sources,
                    &protected,
                )
                .await?;
                check("runtime_create")?;
                backend = Some(
                    Backend::new(plan.backend, state.generation(), &plan.home)
                        .await
                        .map_err(|error| {
                            if error.kind() == io::ErrorKind::Unsupported {
                                error
                            } else {
                                plan.failure("runtime_create", error)
                            }
                        })?,
                );
                check("vm_start")?;
                backend.as_mut().unwrap().start(&plan, &check).await?;
                check("worker_connect")?;
                plan.connect(deadline).await
            }
            .await;
            match connected {
                Ok(client) => {
                    let mut closed = client.closed();
                    if ready.send(Ok(client)).is_ok() {
                        tokio::select! { _ = stopped => {}, _ = closed.changed() => {} }
                    }
                }
                Err(error) => {
                    let _ = ready.send(Err(error));
                }
            }
            // Capacity stays owned until VM removal and registered staging cleanup.
            if let Some(backend) = &mut backend {
                let mut retry = super::vm::CleanupRetry::new(&directory, "vm_remove");
                while let Err(error) = backend.remove().await {
                    retry.failed(&error).await;
                }
            }
            drop(backend);
            let mut retry = super::vm::CleanupRetry::new(&directory, "storage_reclaim");
            loop {
                let path = directory.clone();
                let reclaimed = tokio::task::spawn_blocking(move || {
                    super::vm::staging::reclaim(&path)?;
                    match std::fs::remove_dir_all(&path) {
                        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
                        result => result,
                    }
                })
                .await
                .map_err(io::Error::other)
                .and_then(|result| result);
                match reclaimed {
                    Ok(()) => break,
                    Err(error) => retry.failed(&error).await,
                }
            }
            reservation
                .clean
                .store(true, std::sync::atomic::Ordering::Release);
            physically_clean.store(true, std::sync::atomic::Ordering::Release);
            drop(state);
            drop(reservation);
            dead_sender.send_replace(Some(true));
        });
        let client = tokio::time::timeout_at(deadline, receive_ready)
            .await
            .map_err(|_| {
                io::Error::new(io::ErrorKind::TimedOut, format!(
                    "VM {} timed out after {} ms; increase vm_startup_timeout_ms (A13N_ENVD_VM_STARTUP_TIMEOUT_MS) for slow image pulls; cleanup remains owned until the in-flight SDK phase settles",
                    *observed_stage.borrow(), startup_timeout.as_millis(),
                ))
            })?
            .map_err(io::Error::other)??;
        Ok(Self {
            client,
            policy: None,
            clean,
            stop: Some(stop),
            dead,
        })
    }

    #[cfg(windows)]
    pub async fn start(
        mut config: WorkerConfig,
        protected: &[std::path::PathBuf],
        runtime: Option<&crate::runtime::RuntimeState>,
        reservation: crate::daemon::execution::Reservation,
    ) -> io::Result<Self> {
        use crate::windows_path::ordinary_path;
        use tokio::io::AsyncWriteExt;
        let state = super::StateDirectory::new(runtime, None)?;
        config.runtime_directory = state.path.join("state");
        let home = state.path.join("home");
        let temporary = state.path.join("tmp");
        std::fs::create_dir(&home)?;
        std::fs::create_dir(&temporary)?;
        if let Some(command) = &mut config.command {
            sanitize_environment(command);
            for (name, path) in [
                ("HOME", &home),
                ("USERPROFILE", &home),
                ("APPDATA", &home),
                ("LOCALAPPDATA", &home),
                ("TEMP", &temporary),
                ("TMP", &temporary),
            ] {
                command.base_environment.insert(
                    name.into(),
                    ordinary_path(path).to_string_lossy().into_owned(),
                );
            }
        }
        let clean = reservation.clean.clone();
        let mut worker = super::windows::spawn(
            &config.sandbox,
            &config.grant_sources,
            protected,
            config.egress,
            state,
            super::windows::Target::Session,
            Some(reservation),
        )
        .await?;
        let bytes = serde_json::to_vec(&config).map_err(io::Error::other)?;
        let mut input = worker
            .child
            .stdin
            .take()
            .ok_or_else(|| io::Error::other("missing worker input"))?;
        let output = worker
            .child
            .stdout
            .take()
            .ok_or_else(|| io::Error::other("missing worker output"))?;
        let connected = tokio::time::timeout(Duration::from_secs(15), async {
            input.write_all(&(bytes.len() as u32).to_be_bytes()).await?;
            input.write_all(&bytes).await?;
            Client::connect(output, input, &config.limits).await
        })
        .await
        .map_err(io::Error::other)
        .and_then(|result| result);
        let client = match connected {
            Ok(client) => client,
            Err(error) => {
                if worker.shutdown().await.is_ok() {
                    clean.store(true, std::sync::atomic::Ordering::Release);
                }
                return Err(error);
            }
        };
        let mut closed = client.closed();
        let (stop, stopped) = oneshot::channel();
        let (dead_sender, dead) = watch::channel(None);
        let observed_clean = clean.clone();
        tokio::spawn(async move {
            tokio::select! {
                _ = stopped => {},
                _ = closed.changed() => {},
                _ = worker.child.wait() => {},
            }
            // Outer Job includes the launcher, MXC worker and all command trees.
            // Never equate launcher exit with termination of the owned target.
            let removed = worker.shutdown().await.is_ok();
            if !removed {
                observed_clean.store(false, std::sync::atomic::Ordering::Release);
            }
            drop(worker);
            dead_sender.send_replace(Some(removed));
        });
        Ok(Self {
            client,
            clean,
            stop: Some(stop),
            dead,
        })
    }

    #[cfg(target_os = "linux")]
    pub async fn start(
        mut config: WorkerConfig,
        input: Option<Policy>,
        hide: Vec<std::path::PathBuf>,
        runtime: Option<crate::runtime::RuntimeState>,
        mut reservation: crate::daemon::execution::Reservation,
    ) -> io::Result<Self> {
        if config.sandbox.filesystem() && !config.managed {
            super::landlock::validate_protected(&hide)?;
        }
        if (input.is_some() || config.sandbox.confined())
            && let Some(command) = &mut config.command
        {
            sanitize_environment(command);
            command
                .base_environment
                .insert("HOME".into(), config.working_directory.clone());
            command
                .base_environment
                .insert("TMPDIR".into(), "/tmp".into());
        }
        namespace::protect_process()?;
        let policy = input.map(Arc::new);
        let authority = policy.as_ref().map(|_| Authority::new()).transpose()?;
        let plan = config.managed.then(|| Mounts {
            workspace: config.working_directory.clone().into(),
            state: None,
            hide,
            network: authority.is_some(),
            ca_pem: authority.as_ref().map(Authority::pem).unwrap_or_default(),
        });
        if policy.is_some() && plan.is_none() {
            return Err(io::Error::other(
                "controlled Session requires a managed broker",
            ));
        }
        let limits = config.limits.clone();
        let (stop_child, stopped_child) = std::sync::mpsc::channel::<()>();
        let (booted, boot) = oneshot::channel();
        // Linux PDEATHSIG follows the spawning thread, not merely its process.
        // Keep that thread alive for the complete child lifetime.
        let opening_slot = reservation.opening_slot.clone();
        let (reaped, child) = oneshot::channel();
        std::thread::Builder::new()
            .name("a13n-envd-worker-parent".into())
            .spawn(move || {
                let _opening_slot = opening_slot;
                let state = match bootstrap(plan, config, runtime.as_ref()) {
                    Ok((mut child, socket, network, death)) => {
                        if booted.send(Ok((socket, network, death))).is_ok() {
                            let _ = stopped_child.recv();
                        }
                        let state = child.state.take();
                        drop(child);
                        Ok(state)
                    }
                    Err(error) => {
                        let _ = booted.send(Err(error));
                        Err(io::Error::other("worker bootstrap failed"))
                    }
                };
                let _ = reaped.send(state);
            })?;
        let (socket, network, death) = boot.await.map_err(io::Error::other)??;
        socket.set_nonblocking(true)?;
        // SAFETY: AsyncFd owns this pidfd; its descriptor stays open and unchanged.
        let death = unsafe { AsyncFd::register(death) }.map_err(io::Error::from)?;
        let socket = tokio::net::UnixStream::from_std(socket)?;
        let (reader, writer) = socket.into_split();
        let client = tokio::time::timeout(
            Duration::from_secs(15),
            Client::connect(reader, writer, &limits),
        )
        .await
        .map_err(io::Error::other)??;
        let mut closed = client.closed();
        let mut tasks = JoinSet::new();
        if let Some([tcp, udp, dns]) = network {
            let policy = policy.as_ref().expect("network policy");
            let authority = authority.expect("network authority");
            let tcp = std::net::TcpListener::from(tcp);
            let dns = std::net::UdpSocket::from(dns);
            tcp.set_nonblocking(true)?;
            dns.set_nonblocking(true)?;
            let tcp = tokio::net::TcpListener::from_std(tcp)?;
            let dns = tokio::net::UdpSocket::from_std(dns)?;
            let routes = Arc::new(Routes::default());
            let proxy = Proxy::new(policy.clone(), authority);
            tasks.spawn(crate::egress::namespace::tcp::serve(
                tcp,
                routes.clone(),
                proxy,
            ));
            tasks.spawn(crate::egress::namespace::udp::serve(
                udp,
                routes.clone(),
                policy.clone(),
            ));
            tasks.spawn(routes.serve(dns, policy.clone()));
        }
        let (stop, stopped) = oneshot::channel();
        let (dead_sender, dead) = watch::channel(None);
        let owned_policy = policy.clone();
        let observed_clean = reservation.clean.clone();
        let clean = reservation.clean.clone();
        reservation.started = true;
        tokio::spawn(async move {
            tokio::select! {
                _ = stopped => {},
                _ = closed.changed() => {},
                _ = death.readable() => {},
                _ = tasks.join_next(), if !tasks.is_empty() => {},
            }
            if let Some(policy) = owned_policy {
                policy.close();
            }
            tasks.abort_all();
            // unshare --kill-child kills namespace PID 1 when its supervisor dies.
            // The pidfd is the definitive worker-death fence, not the wrapper's exit.
            let _ = tokio::time::timeout(Duration::from_secs(4), death.readable()).await;
            drop(stop_child);
            let state = child.await;
            let fenced = death.readable().await.is_ok();
            let removed = match state {
                Ok(Ok(Some(state))) if fenced => remove_state(state).await,
                Ok(Ok(Some(state))) => {
                    state.retain();
                    false
                }
                Ok(Ok(None)) => fenced,
                _ => false,
            };
            if !removed {
                observed_clean.store(false, std::sync::atomic::Ordering::Release);
            }
            drop(reservation);
            dead_sender.send_replace(Some(removed));
        });
        Ok(Self {
            clean,
            client,
            policy,
            stop: Some(stop),
            dead,
        })
    }

    #[cfg(target_os = "macos")]
    pub async fn start(
        mut config: WorkerConfig,
        runtime: Option<&crate::runtime::RuntimeState>,
        mut reservation: crate::daemon::execution::Reservation,
    ) -> io::Result<Self> {
        use tokio::io::AsyncWriteExt;
        let state = super::StateDirectory::new(runtime, None)?;
        config.runtime_directory = state.path.join("state");
        let home = state.path.join("home");
        let temporary = state.path.join("tmp");
        std::fs::create_dir(&home)?;
        std::fs::create_dir(&temporary)?;
        if let Some(command) = &mut config.command {
            sanitize_environment(command);
            command
                .base_environment
                .insert("HOME".into(), home.to_string_lossy().into_owned());
            command
                .base_environment
                .insert("TMPDIR".into(), temporary.to_string_lossy().into_owned());
        }
        let (socket, input) = UnixStream::pair()?;
        socket.set_nonblocking(true)?;
        let mut socket = tokio::net::UnixStream::from_std(socket)?;
        let mut command = tokio::process::Command::from(super::macos::command(
            &config.sandbox,
            &config.grant_sources,
            config.egress,
            &state.path,
        )?);
        command.env_clear();
        #[cfg(feature = "desktop")]
        if config.computer_use
            && let Some(tag) = std::env::var_os(crate::config::MACOS_EVENT_USER_DATA_ENV)
        {
            command.env(crate::config::MACOS_EVENT_USER_DATA_ENV, tag);
        }
        let mut child = command
            .arg("--internal-session-worker")
            .stdin(Stdio::from(OwnedFd::from(input)))
            .stdout(Stdio::null())
            .stderr(Stdio::inherit())
            .kill_on_drop(true)
            .spawn()?;
        let bytes = serde_json::to_vec(&config).map_err(io::Error::other)?;
        let connected = tokio::time::timeout(Duration::from_secs(15), async {
            socket
                .write_all(&(bytes.len() as u32).to_be_bytes())
                .await?;
            socket.write_all(&bytes).await?;
            let (reader, writer) = socket.into_split();
            Client::connect(reader, writer, &config.limits).await
        })
        .await
        .map_err(io::Error::other)
        .and_then(|result| result);
        let client = match connected {
            Ok(client) => client,
            Err(error) => {
                let _ = child.kill().await;
                return Err(error);
            }
        };
        let mut closed = client.closed();
        let (stop, stopped) = oneshot::channel();
        let (dead_sender, dead) = watch::channel(None);
        let clean = reservation.clean.clone();
        reservation.started = true;
        let observed_clean = clean.clone();
        tokio::spawn(async move {
            tokio::select! {
                _ = stopped => {},
                _ = closed.changed() => {},
                _ = child.wait() => {},
            }
            // EOF lets the worker drain its supervisors first. Unlike a Linux PID
            // namespace, child exit alone is not evidence of command-tree cleanup.
            let reaped = match tokio::time::timeout(Duration::from_secs(4), child.wait()).await {
                Ok(result) => result.is_ok(),
                Err(_) => child.kill().await.is_ok(),
            };
            let removed = if reaped {
                remove_state(state).await
            } else {
                state.retain();
                false
            };
            if !removed {
                observed_clean.store(false, std::sync::atomic::Ordering::Release);
            }
            drop(reservation);
            dead_sender.send_replace(Some(removed));
        });
        Ok(Self {
            client,
            clean,
            stop: Some(stop),
            dead,
        })
    }

    #[cfg(target_os = "linux")]
    pub fn status(&self) -> io::Result<crate::eip::EgressStatus> {
        self.policy
            .as_ref()
            .ok_or_else(|| io::Error::other("Session has no egress policy"))?
            .snapshot()
            .map(|snapshot| snapshot.status())
            .map_err(|_| io::Error::other("closed policy"))
    }
    #[cfg(target_os = "linux")]
    pub fn update(
        &self,
        params: crate::eip::EgressUpdateParams,
    ) -> Result<crate::eip::EgressStatus, crate::egress::policy::PolicyError> {
        self.policy
            .as_ref()
            .ok_or(crate::egress::policy::PolicyError::Closed)?
            .update(params.into())
            .map(|snapshot| snapshot.status())
    }
    #[cfg(any(target_os = "macos", target_os = "windows"))]
    pub fn environment(&self) -> io::Result<std::collections::BTreeMap<String, String>> {
        Ok(Default::default())
    }

    #[cfg(target_os = "linux")]
    pub fn environment(&self) -> io::Result<std::collections::BTreeMap<String, String>> {
        let Some(policy) = &self.policy else {
            return Ok(Default::default());
        };
        let mut env = policy
            .snapshot()
            .map_err(|_| io::Error::other("closed policy"))?
            .environment();
        for name in [
            "SSL_CERT_FILE",
            "REQUESTS_CA_BUNDLE",
            "CURL_CA_BUNDLE",
            "NODE_EXTRA_CA_CERTS",
        ] {
            env.insert(name.into(), format!("{}/ca.pem", namespace::RUNTIME));
        }
        Ok(env)
    }
    pub async fn close(&self, cause: crate::daemon::CloseCause) -> bool {
        #[cfg(target_os = "linux")]
        if let Some(policy) = &self.policy {
            policy.close();
        }
        if let Ok(Ok(true)) =
            tokio::time::timeout(Duration::from_secs(4), self.client.close_worker(cause)).await
        {
            self.clean.store(true, std::sync::atomic::Ordering::Release);
        }

        self.client.shutdown();
        let mut dead = self.dead.clone();
        loop {
            if let Some(removed) = *dead.borrow_and_update() {
                return removed && self.clean.load(std::sync::atomic::Ordering::Acquire);
            }
            if dead.changed().await.is_err() {
                return false;
            }
        }
    }
}
impl Drop for Runtime {
    fn drop(&mut self) {
        #[cfg(target_os = "linux")]
        if let Some(policy) = &self.policy {
            policy.close();
        }
        self.stop.take();
    }
}

fn sanitize_environment(command: &mut crate::config::CommandConfig) {
    let safe = |name: &String, _: &mut String| {
        (cfg!(windows)
            && matches!(
                name.to_ascii_uppercase().as_str(),
                "SYSTEMROOT" | "WINDIR" | "COMSPEC" | "PATHEXT" | "PATH"
            ))
            || matches!(
                name.as_str(),
                "PATH" | "LANG" | "LC_ALL" | "LC_CTYPE" | "TERM" | "COLORTERM"
            )
    };
    command.base_environment.retain(safe);
    for profile in &mut command.shell_profiles {
        profile.safe_base_environment.retain(safe);
    }
}

#[cfg(target_os = "linux")]
fn bootstrap(
    mut plan: Option<Mounts>,
    mut config: WorkerConfig,
    runtime: Option<&crate::runtime::RuntimeState>,
) -> io::Result<(ChildGuard, UnixStream, Option<[OwnedFd; 3]>, OwnedFd)> {
    let identity = config
        .execution
        .ok_or_else(|| io::Error::other("missing execution identity"))?;
    if config.sandbox.restricted() {
        config.groups = super::restricted_groups(identity)?;
    }
    let state = if plan.is_none() || config.sandbox.restricted() {
        let identity = config
            .execution
            .ok_or_else(|| io::Error::other("missing execution identity"))?;
        let state = crate::execution::StateDirectory::new(runtime, Some(identity))?;
        config.runtime_directory = if config.sandbox.restricted() {
            super::sandbox::STATE.into()
        } else {
            state.path.clone()
        };
        if let Some(plan) = &mut plan {
            plan.state = Some(state.path.clone());
        }
        Some(state)
    } else {
        None
    };
    let (mut socket, input) = UnixStream::pair()?;
    socket.set_read_timeout(Some(Duration::from_secs(20)))?;
    socket.set_write_timeout(Some(Duration::from_secs(20)))?;
    let parent = unsafe { libc::getpid() };
    let mut command = if config.sandbox.restricted() && plan.is_none() {
        super::sandbox::command(
            &config.sandbox,
            &config.grant_sources,
            config.egress,
            state.as_ref().map(|state| state.path.as_path()),
            identity,
            false,
            None,
        )?
    } else if plan.is_some() {
        Command::new("/usr/bin/unshare")
    } else {
        Command::new(std::env::current_exe()?)
    };
    if plan.is_some() {
        if !config.sandbox.restricted() {
            command.args([
                "--mount",
                "--pid",
                "--ipc",
                "--fork",
                "--kill-child",
                "--mount-proc",
            ]);
        }
        if config.egress != (super::boundary::Egress::Inherit {}) {
            command.arg("--net");
        }
        command
            .arg(std::env::current_exe()?)
            .arg("--internal-egress-worker");
    } else {
        command.arg("--internal-session-worker");
    }
    command
        .stdin(Stdio::from(OwnedFd::from(input)))
        .stdout(Stdio::null())
        .stderr(Stdio::inherit())
        .env_clear()
        .envs(super::worker::desktop_environment(
            config.computer_use,
            config.command.as_ref(),
        ))
        .env("PATH", "/usr/sbin:/usr/bin:/sbin:/bin");
    unsafe {
        command.pre_exec(move || {
            if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL) != 0 || libc::getppid() != parent
            {
                return Err(io::Error::other("broker exited"));
            }
            Ok(())
        });
    }
    let child = ChildGuard {
        child: command.spawn()?,
        state,
    };
    let (network, death) = if let Some(plan) = plan {
        write(&mut socket, &plan)?;
        write(&mut socket, &config)?;
        let result = if config.sandbox.restricted() {
            let network = if plan.network {
                Some(namespace::fds::receive(&socket)?)
            } else {
                None
            };
            write(&mut socket, &config)?;
            let [death] = namespace::fds::receive(&socket)?;
            (network, death)
        } else if plan.network {
            let [tcp, udp, dns, death] = namespace::fds::receive(&socket)?;
            (Some([tcp, udp, dns]), death)
        } else {
            let [death] = namespace::fds::receive(&socket)?;
            (None, death)
        };
        write(&mut socket, &config)?;
        result
    } else {
        write(&mut socket, &config)?;
        let [death] = namespace::fds::receive(&socket)?;
        (None, death)
    };
    socket.set_read_timeout(None)?;
    socket.set_write_timeout(None)?;
    Ok((child, socket, network, death))
}
#[cfg(target_os = "linux")]
fn write(socket: &mut UnixStream, value: &impl serde::Serialize) -> io::Result<()> {
    let bytes = serde_json::to_vec(value).map_err(io::Error::other)?;
    socket.write_all(&(bytes.len() as u32).to_be_bytes())?;
    socket.write_all(&bytes)
}

pub(super) async fn remove_state(state: super::StateDirectory) -> bool {
    match tokio::task::spawn_blocking(move || state.remove()).await {
        Ok(Ok(())) => true,
        failure => {
            eprintln!("native worker state cleanup incomplete: {failure:?}");
            false
        }
    }
}
