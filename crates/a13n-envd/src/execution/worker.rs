//! A Session worker has no real secrets and owns the complete filesystem/execution engine.
#[cfg(target_os = "linux")]
use super::namespace::{self, Mounts, RUNTIME};
use crate::{
    config::{CommandConfig, Config, DaemonLimits, TransportConfig},
    runtime::RuntimeState,
};
use serde::{Deserialize, Serialize};
use std::{
    io::{self, Read},
    time::Duration,
};
#[cfg(target_os = "linux")]
use std::{
    os::{fd::AsRawFd, unix::process::CommandExt},
    process::Command,
};

#[cfg(unix)]
use std::os::{fd::FromRawFd, unix::net::UnixStream};

pub(crate) mod client;
#[cfg(target_os = "linux")]
pub(crate) mod guest;
mod server;
mod wire;

const MAX_BOOTSTRAP_BYTES: usize = 16 * 1024 * 1024;

/// Facts observed inside the execution target; Host policy stays in the broker.
#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct WorkerReady {
    pub working_directory: String,
    pub system_info: crate::eip::SystemInfo,
    pub path_style: crate::eip::PathStyle,
    pub shell_profiles: Vec<crate::eip::ShellProfileDescriptor>,
    pub execution_features: crate::eip::ExecutionFeatures,
    pub landlock_abi: Option<u32>,
    pub available_methods: Vec<String>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct WorkerConfig {
    pub computer_use: bool,
    pub managed: bool,
    pub sandbox: super::boundary::Sandbox,
    pub grant_sources: Vec<super::boundary::GrantSource>,
    pub egress: super::boundary::Egress,
    pub execution: Option<crate::execution::Identity>,
    pub groups: Option<Vec<u32>>,
    pub allow_sudo: bool,
    pub runtime_directory: std::path::PathBuf,
    pub device_id: String,
    pub generation: u64,
    pub session_id: String,
    pub working_directory: String,
    pub limits: DaemonLimits,
    pub command: Option<CommandConfig>,
    pub lifecycle: crate::eip::SessionLifecyclePolicy,
}

impl WorkerConfig {
    fn config(&self) -> io::Result<Config> {
        Ok(Config {
            supervised: false,
            launcher: false,
            health: crate::health::Options::default(),
            monitoring: None,
            keep_awake: crate::config::KeepAwakeMode::Off,
            browser: crate::config::BrowserConfig::default(),
            computer_use: self.computer_use,
            // Permission readiness belongs to daemon startup, not Session workers.
            computer_use_permission_timeout: Duration::ZERO,
            // Session workers never admit nested VMs.
            vm_startup_timeout: Duration::ZERO,
            managed: false,
            execution: None,
            allow_sudo: self.allow_sudo,
            egress: Default::default(),
            sandbox: Default::default(),
            grant_sources: Vec::new(),
            bootstrap_files: Vec::new(),
            device_id: self.device_id.clone(),
            default_working_directory: self.working_directory.clone(),
            directory_discovery: false,
            display_name: None,
            description: None,
            transport: TransportConfig::Stdio,
            limits: self.limits.clone(),
            initialization_timeout: Duration::from_secs(30),
            session_idle_timeout: Duration::from_millis(self.lifecycle.idle_timeout_ms),
            session_max_lifetime: self.lifecycle.max_lifetime_ms.map(Duration::from_millis),
            command: self.command.clone(),
            runtime: Some(
                RuntimeState::prepare_worker(&self.runtime_directory).map_err(io::Error::other)?,
            ),
        })
    }
}

/// Called by main before any runtime or thread exists. Stage one re-execs the
/// private immutable copy so every later supervisor inherits a stable executable.
#[cfg(target_os = "linux")]
pub(crate) fn run_internal(ready: bool) -> io::Result<()> {
    let mut socket = unsafe { UnixStream::from_raw_fd(libc::STDIN_FILENO) };
    if !ready {
        let mounts: Mounts = read_bootstrap(&mut socket)?;
        let mut bootstrap: WorkerConfig = read_bootstrap(&mut socket)?;
        if bootstrap.sandbox.restricted() {
            return launch_restricted(&socket, &mounts, &bootstrap);
        }
        let listeners = namespace::prepare(&mounts, &bootstrap.sandbox, &bootstrap.grant_sources)?;
        let identity = bootstrap
            .execution
            .ok_or_else(|| io::Error::other("missing execution identity"))?;
        std::fs::create_dir(&bootstrap.runtime_directory)?;
        let directory = std::fs::File::open(&bootstrap.runtime_directory)?;
        if unsafe { libc::fchown(directory.as_raw_fd(), identity.uid, identity.gid) } != 0 {
            return Err(io::Error::last_os_error());
        }
        drop(directory);
        let death = unsafe { libc::syscall(libc::SYS_pidfd_open, libc::getpid(), 0) };
        if death < 0 {
            return Err(io::Error::last_os_error());
        }
        let death = unsafe { std::os::fd::OwnedFd::from_raw_fd(death as _) };
        if let Some(listeners) = &listeners {
            namespace::fds::send(
                &socket,
                &[
                    listeners.tcp.as_raw_fd(),
                    listeners.udp.as_raw_fd(),
                    listeners.dns.as_raw_fd(),
                    death.as_raw_fd(),
                ],
            )?;
        } else {
            namespace::fds::send(&socket, &[death.as_raw_fd()])?;
        }
        drop(listeners);
        drop(death);
        // The parent must own genuine kernel handles before native NSS can
        // load code from the intentionally mutable original system tree.
        enter(&mut bootstrap)?;
        return Err(Command::new(format!("{RUNTIME}/envd"))
            .arg("--internal-egress-ready")
            .env_clear()
            .envs(desktop_environment(
                bootstrap.computer_use,
                bootstrap.command.as_ref(),
            ))
            .exec());
    }
    // Executing resets dumpability; restore it before any payload can start.
    namespace::protect_process()?;
    let mut bootstrap: WorkerConfig = read_bootstrap(&mut socket)?;
    bootstrap.groups = None; // Numeric transition completed before re-exec.
    if bootstrap.sandbox.filesystem() {
        super::landlock::close_inherited_descriptors()?;
    }
    enter(&mut bootstrap)?;
    // Managed workers already switched from their required root launcher before
    // re-exec. The fresh bootstrap must retain that supervisor-only provenance.
    if !bootstrap.sandbox.restricted()
        && bootstrap
            .execution
            .is_some_and(|identity| identity.uid != 0)
        && let Some(command) = &mut bootstrap.command
    {
        command.drop_supervisor_capabilities = true;
    }
    serve(socket, bootstrap)
}

/// X11 workers need the host-selected display after identity changes. Do not
/// inherit unrelated daemon variables, credentials or dynamic-loader settings.
#[cfg(target_os = "linux")]
pub(super) fn desktop_environment(
    enabled: bool,
    command: Option<&CommandConfig>,
) -> impl Iterator<Item = (&str, &str)> {
    command
        .into_iter()
        .flat_map(|command| &command.base_environment)
        .filter(move |(name, _)| {
            enabled
                && matches!(
                    name.as_str(),
                    "DISPLAY" | "XAUTHORITY" | "WAYLAND_DISPLAY" | "XDG_SESSION_TYPE"
                )
        })
        .map(|(name, value)| (name.as_str(), value.as_str()))
}

/// The managed restricted helper prepares networking only. Bubblewrap owns the
/// single final mount/PID view and inherits this already prepared network.
#[cfg(target_os = "linux")]
fn launch_restricted(
    socket: &UnixStream,
    mounts: &Mounts,
    bootstrap: &WorkerConfig,
) -> io::Result<()> {
    if mounts.network {
        let listeners = crate::egress::namespace::network()?;
        namespace::fds::send(
            socket,
            &[
                listeners.tcp.as_raw_fd(),
                listeners.udp.as_raw_fd(),
                listeners.dns.as_raw_fd(),
            ],
        )?;
    }
    let identity = bootstrap
        .execution
        .ok_or_else(|| io::Error::other("missing execution identity"))?;
    let mut command = super::sandbox::command(
        &bootstrap.sandbox,
        &bootstrap.grant_sources,
        super::boundary::Egress::Inherit {},
        mounts.state.as_deref(),
        identity,
        true,
        mounts.network.then_some(mounts.ca_pem.as_str()),
    )?;
    Err(command
        .arg("--internal-restricted-worker")
        .env_clear()
        .exec())
}

/// Apply numeric identity using only immutable bootstrap code, then discard the
/// temporary capabilities before re-executing through the payload system loader.
#[cfg(target_os = "linux")]
pub(crate) fn run_restricted() -> io::Result<()> {
    let mut socket = unsafe { UnixStream::from_raw_fd(libc::STDIN_FILENO) };
    let bootstrap: WorkerConfig = read_bootstrap(&mut socket)?;
    let identity = bootstrap
        .execution
        .ok_or_else(|| io::Error::other("missing execution identity"))?;
    super::enter_restricted(identity, bootstrap.groups.as_deref())?;
    namespace::protect_process()?;
    let fd = unsafe { libc::syscall(libc::SYS_pidfd_open, libc::getpid(), 0) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    let death = unsafe { std::os::fd::OwnedFd::from_raw_fd(fd as _) };
    namespace::fds::send(&socket, &[death.as_raw_fd()])?;
    drop(death);
    Err(Command::new(super::sandbox::WORKER)
        .arg("--internal-egress-ready")
        .env_clear()
        .exec())
}

/// Ordinary identity workers use the same filesystem and command engine, without
/// silently opting into a network policy or changing the native system tree.
#[cfg(unix)]
pub(crate) fn run_session() -> io::Result<()> {
    let mut socket = unsafe { UnixStream::from_raw_fd(libc::STDIN_FILENO) };
    let mut bootstrap: WorkerConfig = read_bootstrap(&mut socket)?;
    #[cfg(target_os = "linux")]
    if bootstrap.sandbox.filesystem() {
        super::landlock::close_inherited_descriptors()?;
    }
    enter(&mut bootstrap)?;
    #[cfg(target_os = "linux")]
    {
        let death = unsafe { libc::syscall(libc::SYS_pidfd_open, libc::getpid(), 0) };
        if death < 0 {
            return Err(io::Error::last_os_error());
        }
        let death = unsafe { std::os::fd::OwnedFd::from_raw_fd(death as _) };
        namespace::fds::send(&socket, &[death.as_raw_fd()])?;
    }
    serve(socket, bootstrap)
}

fn enter(bootstrap: &mut WorkerConfig) -> io::Result<()> {
    #[cfg(target_os = "linux")]
    enter_linux(bootstrap)?;
    let cwd =
        crate::device_path::resolve_directory(&bootstrap.working_directory).map_err(|_| {
            io::Error::new(
                io::ErrorKind::PermissionDenied,
                "working directory is unavailable",
            )
        })?;
    std::env::set_current_dir(&cwd)?;
    bootstrap.working_directory = crate::device_path::from_native(&cwd)
        .map_err(|_| io::Error::other("invalid working directory"))?;
    Ok(())
}

#[cfg(target_os = "linux")]
fn enter_linux(bootstrap: &mut WorkerConfig) -> io::Result<()> {
    let parent = unsafe { libc::getppid() };
    let identity = bootstrap
        .execution
        .ok_or_else(|| io::Error::other("missing execution identity"))?;
    if bootstrap.sandbox.restricted() {
        crate::execution::enter_restricted(identity, bootstrap.groups.take().as_deref())?;
    }
    crate::execution::enter(identity, &mut bootstrap.command)?;
    if bootstrap.sandbox.restricted() {
        crate::execution::clear_payload_capabilities()?;
        std::fs::create_dir_all("/tmp/home")?;
        if let Some(command) = &mut bootstrap.command {
            command
                .base_environment
                .insert("HOME".into(), "/tmp/home".into());
            command
                .base_environment
                .insert("TMPDIR".into(), "/tmp".into());
        }
    }
    if !bootstrap.allow_sudo || bootstrap.sandbox.confined() {
        crate::execution::disable_privilege_gain()?;
    }
    // setuid clears PDEATHSIG. Restore it while the dedicated parent thread is
    // still alive, then verify that the broker did not exit during the change.
    if unsafe { libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL) } != 0
        || unsafe { libc::getppid() } != parent
    {
        return Err(io::Error::other("Session parent exited"));
    }
    namespace::protect_process()
}

#[cfg(unix)]
fn serve(socket: UnixStream, bootstrap: WorkerConfig) -> io::Result<()> {
    let config = bootstrap.config()?;
    #[cfg(target_os = "linux")]
    let mut config = config;
    #[cfg(target_os = "linux")]
    if bootstrap.sandbox.filesystem() {
        let state = config.runtime.as_ref().expect("worker runtime");
        let home = state.generation().join("home");
        let temporary = state.generation().join("tmp");
        std::fs::create_dir(&home)?;
        std::fs::create_dir(&temporary)?;
        if let Some(command) = &mut config.command {
            command
                .base_environment
                .insert("HOME".into(), home.to_string_lossy().into_owned());
            command
                .base_environment
                .insert("TMPDIR".into(), temporary.to_string_lossy().into_owned());
        }
        let abi = super::landlock::install(
            &bootstrap.sandbox,
            &bootstrap.grant_sources,
            Some(&bootstrap.runtime_directory),
        )?;
        // Readiness must not succeed with an inaccessible working directory.
        drop(std::fs::read_dir(&bootstrap.working_directory)?);
        eprintln!(
            "{}",
            serde_json::json!({
                "level": "info", "event": "a13n-envd.landlock_installed",
                "session_id": bootstrap.session_id, "abi": abi,
            })
        );
    }
    socket.set_nonblocking(true)?;
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()?;
    let result = runtime.block_on(async {
        let socket = tokio::net::UnixStream::from_std(socket)?;
        let (reader, writer) = socket.into_split();
        server::serve(
            reader,
            writer,
            config,
            bootstrap.generation,
            bootstrap.session_id,
            &[],
        )
        .await
    });
    runtime.shutdown_timeout(Duration::from_secs(1));
    result
}

#[cfg(windows)]
pub(crate) fn run_session() -> io::Result<()> {
    let mut bootstrap: WorkerConfig = read_bootstrap(&mut io::stdin())?;
    enter(&mut bootstrap)?;
    let config = bootstrap.config()?;
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()?;
    let result = runtime.block_on(server::serve(
        tokio::io::stdin(),
        tokio::io::stdout(),
        config,
        bootstrap.generation,
        bootstrap.session_id,
        &[],
    ));
    runtime.shutdown_timeout(Duration::from_secs(1));
    result
}

pub(super) fn read_bootstrap<T: serde::de::DeserializeOwned>(
    reader: &mut impl Read,
) -> io::Result<T> {
    let mut length = [0; 4];
    reader.read_exact(&mut length)?;
    let length = u32::from_be_bytes(length) as usize;
    if length > MAX_BOOTSTRAP_BYTES {
        return Err(io::Error::other("worker bootstrap exceeds limit"));
    }
    let mut bytes = vec![0; length];
    reader.read_exact(&mut bytes)?;
    serde_json::from_slice(&bytes).map_err(|_| io::Error::other("invalid worker bootstrap"))
}

// Request-local broker metadata is applied after ledger admission, so retries retain
// the caller's original fingerprint even when secrets have been added or removed.
tokio::task_local! { static ENVIRONMENT: std::collections::BTreeMap<String, String>; }
pub(crate) fn request_environment(
    request: &crate::eip::CommandRequest,
) -> Result<std::borrow::Cow<'_, crate::eip::CommandRequest>, ()> {
    ENVIRONMENT
        .try_with(|environment| {
            if request
                .environment
                .set
                .keys()
                .chain(&request.environment.unset)
                .any(|name| environment.contains_key(name))
            {
                return Err(());
            }
            let mut request = request.clone();
            request.environment.set.extend(environment.clone());
            Ok(std::borrow::Cow::Owned(request))
        })
        .unwrap_or(Ok(std::borrow::Cow::Borrowed(request)))
}
