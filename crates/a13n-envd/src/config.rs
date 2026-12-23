use std::{
    collections::{BTreeMap, BTreeSet},
    env,
    error::Error,
    fmt, fs,
    path::{Path, PathBuf},
    time::Duration,
};

use serde::{Deserialize, Serialize};

use crate::{
    eip::{BrowserChannel, BrowserPolicy, EIPLimits},
    retention::minimum_response_bytes,
    runtime::RuntimeState,
};

const DEFAULT_MAX_REQUEST_BYTES: u64 = 16 * 1024 * 1024;
const DEFAULT_MAX_RESPONSE_BYTES: u64 = 16 * 1024 * 1024;
const DEFAULT_MAX_CONCURRENT_OPERATIONS: u64 = 128;
const DEFAULT_MAX_TRANSFER_FRAME_BYTES: u64 = 4 * 1024 * 1024;
const DEFAULT_MAX_CONCURRENT_FILE_TRANSFERS: u64 = 32;
const DEFAULT_SESSION_IDLE_TTL_MS: u64 = 60 * 60 * 1000;
const INITIALIZATION_TIMEOUT: Duration = Duration::from_secs(30);
const DEFAULT_VM_STARTUP_TIMEOUT_MS: u64 = 120_000;
const DEFAULT_MAX_COMMAND_ARGUMENTS: usize = 1024;
const DEFAULT_MAX_COMMAND_ARGUMENT_BYTES: usize = 1024 * 1024;
const DEFAULT_MAX_COMMAND_ENVIRONMENT_ENTRIES: usize = 1024;
const DEFAULT_MAX_COMMAND_ENVIRONMENT_BYTES: usize = 2 * 1024 * 1024;

pub(crate) const MACOS_EVENT_USER_DATA_ENV: &str = "A13N_ENVD_MACOS_EVENT_USER_DATA";

const KNOWN_ENVIRONMENT_VARIABLES: &[&str] = &[
    "A13N_ENVD_CONFIG_JSON",
    "A13N_ENVD_ALLOW_SUDO",
    "A13N_ENVD_EXECUTION_UID",
    "A13N_ENVD_EXECUTION_GID",
    "A13N_ENVD_EGRESS_MODE",
    "A13N_ENVD_NAME",
    "A13N_ENVD_KEEP_AWAKE",
    "A13N_ENVD_DESCRIPTION",
    "A13N_ENVD_IDLE_TIMEOUT_MS",
    "A13N_ENVD_MAX_LIFETIME_MS",
    "A13N_ENVD_VM_STARTUP_TIMEOUT_MS",
    "A13N_ENVD_TRANSPORT",
    "A13N_ENVD_HEALTH_ENABLED",
    "A13N_ENVD_HEALTH_BIND",
    "A13N_ENVD_HTTP_BIND",
    "A13N_ENVD_HTTP_CREDENTIAL_FILE",
    "A13N_ENVD_HTTP_TLS_CERT_FILE",
    "A13N_ENVD_HTTP_TLS_KEY_FILE",
    "A13N_ENVD_HTTP_PLAINTEXT_SCOPE",
    "A13N_ENVD_REVERSE_WS_URL",
    "A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE",
    "A13N_ENVD_REVERSE_WS_CA_FILE",
    "A13N_ENVD_DEVICE_ID",
    "A13N_ENVD_RUNTIME_DIR",
    "A13N_ENVD_STATE_DIR",
    "A13N_ENVD_DEFAULT_WORKING_DIRECTORY",
    "A13N_ENVD_DIRECTORY_DISCOVERY",
    "A13N_ENVD_FULL_CONTROL",
    "A13N_ENVD_COMPUTER_USE",
    "A13N_ENVD_COMPUTER_USE_PERMISSION_TIMEOUT_MS",
    "A13N_ENVD_BROWSER_MODE",
    "A13N_ENVD_BROWSER_CHANNEL",
    "A13N_ENVD_BROWSER_EXECUTABLE",
    "A13N_ENVD_BROWSER_PROFILE_DIR",
    "A13N_ENVD_BROWSER_CDP_URL",
    MACOS_EVENT_USER_DATA_ENV,
];

const HTTP_VARIABLES: &[&str] = &[
    "A13N_ENVD_HTTP_BIND",
    "A13N_ENVD_HTTP_CREDENTIAL_FILE",
    "A13N_ENVD_HTTP_TLS_CERT_FILE",
    "A13N_ENVD_HTTP_TLS_KEY_FILE",
    "A13N_ENVD_HTTP_PLAINTEXT_SCOPE",
];
const REVERSE_WEBSOCKET_VARIABLES: &[&str] = &[
    "A13N_ENVD_REVERSE_WS_URL",
    "A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE",
    "A13N_ENVD_REVERSE_WS_CA_FILE",
];

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct TrustedShellProfileConfig {
    pub(crate) profile_id: String,
    pub(crate) display_name: String,
    pub(crate) native_executable: PathBuf,
    #[serde(default)]
    pub(crate) fixed_arguments: Vec<String>,
    #[serde(default)]
    pub(crate) safe_base_environment: BTreeMap<String, String>,
    pub(crate) executable_search_roots: Vec<PathBuf>,
    pub(crate) max_script_bytes: u64,
    #[serde(default)]
    pub(crate) allow_login_mode: bool,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub(crate) struct CommandConfig {
    // Set only after envd retains CAP_KILL for a root-to-user transition.
    #[serde(skip)]
    pub(crate) drop_supervisor_capabilities: bool,
    pub(crate) full_control: bool,
    pub(crate) base_environment: BTreeMap<String, String>,
    pub(crate) trusted_executable_roots: Vec<PathBuf>,
    pub(crate) shell_profiles: Vec<TrustedShellProfileConfig>,
    pub(crate) max_arguments: usize,
    pub(crate) max_argument_bytes: usize,
    pub(crate) max_environment_entries: usize,
    pub(crate) max_environment_bytes: usize,
}

use crate::execution::boundary::{Egress, Sandbox};

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub(crate) enum KeepAwakeMode {
    #[default]
    Off,
    Active,
}

fn deserialize_keep_awake<'de, D: serde::Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<KeepAwakeMode>, D::Error> {
    use serde::de::IntoDeserializer;
    let mode = String::deserialize(deserializer)?;
    KeepAwakeMode::deserialize(mode.into_deserializer()).map(Some)
}

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields)]
struct FileConfig {
    #[serde(default)]
    health: crate::health::Options,
    monitoring: Option<crate::monitoring::Options>,
    #[serde(default, deserialize_with = "deserialize_keep_awake")]
    keep_awake: Option<KeepAwakeMode>,
    #[serde(default)]
    browser: BrowserConfig,
    #[serde(default)]
    execution: crate::execution::Options,
    #[serde(default)]
    egress: Egress,
    #[serde(default)]
    sandbox: Sandbox,
    device_id: Option<String>,
    name: Option<String>,
    description: Option<String>,
    default_working_directory: Option<PathBuf>,
    installation_state_directory: Option<PathBuf>,
    directory_discovery: Option<bool>,
    full_control: Option<bool>,
    computer_use: Option<bool>,
    computer_use_permission_timeout_ms: Option<u64>,
    idle_timeout_ms: Option<u64>,
    max_lifetime_ms: Option<u64>,
    vm_startup_timeout_ms: Option<u64>,
    #[serde(default)]
    limits: DaemonLimits,
    #[serde(default)]
    trusted_executable_roots: Vec<PathBuf>,
    #[serde(default)]
    shell_profiles: Vec<TrustedShellProfileConfig>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub(crate) struct DaemonLimits {
    pub(crate) max_device_spool_bytes: u64,
    pub(crate) max_device_spool_objects: u64,
    pub(crate) max_device_staged_file_bytes: u64,
    pub(crate) max_device_staged_file_objects: u64,
    pub(crate) max_device_concurrent_operations: u64,
    pub(crate) max_device_processes: u64,
    pub(crate) max_device_operation_records: u64,
    pub(crate) max_device_process_records: u64,
    pub(crate) max_device_file_transfers: u64,
    pub(crate) max_device_file_transfer_records: u64,
    pub(crate) max_sessions: usize,
    pub(crate) max_file_bytes: u64,
    pub(crate) max_request_bytes: u64,
    pub(crate) max_response_bytes: u64,
    pub(crate) max_concurrent_operations: u64,
    pub(crate) max_processes: u64,
    pub(crate) max_operation_duration_ms: u64,
    pub(crate) max_output_preview_bytes: u64,
    pub(crate) max_output_bytes_per_stream: u64,
    pub(crate) max_spool_bytes: u64,
    pub(crate) max_spool_objects: u64,
    pub(crate) max_operation_records: u64,
    pub(crate) operation_record_ttl_ms: u64,
    pub(crate) max_process_records: u64,
    pub(crate) max_transfer_frame_bytes: u64,
    pub(crate) max_concurrent_file_transfers: u64,
    pub(crate) max_file_transfer_records: u64,
    pub(crate) file_transfer_record_ttl_ms: u64,
    pub(crate) max_staged_file_bytes: u64,
    pub(crate) max_staged_file_objects: u64,
    pub(crate) file_transfer_idle_ttl_ms: u64,
    pub(crate) max_file_transfer_duration_ms: u64,
}

impl Default for DaemonLimits {
    fn default() -> Self {
        default_limits()
    }
}

impl DaemonLimits {
    pub(crate) fn descriptor(&self) -> EIPLimits {
        EIPLimits {
            max_file_bytes: self.max_file_bytes,
            max_request_bytes: self.max_request_bytes,
            max_response_bytes: self.max_response_bytes,
            max_concurrent_operations: self.max_concurrent_operations,
            max_processes: self.max_processes,
            max_operation_duration_ms: self.max_operation_duration_ms,
            max_output_preview_bytes: self.max_output_preview_bytes,
            max_output_bytes_per_stream: self.max_output_bytes_per_stream,
            max_transfer_frame_bytes: self.max_transfer_frame_bytes,
            max_concurrent_file_transfers: self.max_concurrent_file_transfers,
            max_file_transfer_bytes: self.max_staged_file_bytes,
        }
    }
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub(crate) struct BrowserConfig {
    pub(crate) mode: BrowserPolicy,
    pub(crate) channel: BrowserChannel,
    pub(crate) executable: Option<PathBuf>,
    pub(crate) profile_dir: Option<PathBuf>,
    pub(crate) cdp_url: Option<String>,
}

impl Default for BrowserConfig {
    fn default() -> Self {
        Self {
            mode: BrowserPolicy::Off,
            channel: BrowserChannel::Chrome,
            executable: None,
            profile_dir: None,
            cdp_url: None,
        }
    }
}

impl BrowserConfig {
    #[cfg(target_os = "linux")]
    fn validate_execution(&self, sandbox: &Sandbox, egress: Egress) -> Result<(), ConfigError> {
        if self.mode != BrowserPolicy::Off && crate::execution::boundary::managed(sandbox, egress) {
            return Err(ConfigError::new(
                "browser must be off with the Linux managed broker (controlled egress or deny egress without a restricted sandbox)",
            ));
        }
        Ok(())
    }

    fn prepare_profile(&mut self, runtime: &Path) -> Result<(), ConfigError> {
        if matches!(self.mode, BrowserPolicy::Auto | BrowserPolicy::Managed)
            && let Some(configured) = &self.profile_dir
        {
            let mut resolved = validate_browser_profile_path(runtime, configured)?;
            if !runtime.exists() {
                // Resolve again once the OS can identify case or normalization aliases
                // of this directory. Generation cleanup has not started yet.
                RuntimeState::ensure_parent(runtime).map_err(ConfigError::new)?;
                resolved = validate_browser_profile_path(runtime, configured)?;
            }
            self.profile_dir = Some(resolved);
        }
        Ok(())
    }

    fn validate(&self, transport: &TransportConfig, service: bool) -> Result<(), ConfigError> {
        if self.mode != BrowserPolicy::Off
            && (service || !matches!(transport, TransportConfig::ReverseWebSocket(_)))
        {
            return Err(ConfigError::new(
                "browser must be off unless using outbound reverse WebSocket (connect or reverse_websocket); connect-service does not support browser control",
            ));
        }
        if let Some(url) = &self.cdp_url {
            if !matches!(self.mode, BrowserPolicy::Attach | BrowserPolicy::Auto) {
                return Err(ConfigError::new(
                    "browser.cdp_url requires browser mode attach or auto",
                ));
            }
            if crate::browser::CdpUrl::parse(url).is_none() {
                return Err(ConfigError::new(
                    "browser.cdp_url must be a loopback http discovery or browser-level ws URL with an explicit nonzero port",
                ));
            }
        }
        for (path, label) in [
            (&self.executable, "browser.executable"),
            (&self.profile_dir, "browser.profile_dir"),
        ] {
            if path.as_ref().is_some_and(|path| !path.is_absolute()) {
                return Err(ConfigError::new(format!(
                    "{label} must be an absolute native path"
                )));
            }
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub(crate) enum TransportConfig {
    Stdio,
    Http(HttpConfig),
    ReverseWebSocket(ReverseWebSocketConfig),
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub(crate) struct HttpConfig {
    pub(crate) bind: std::net::SocketAddr,
    pub(crate) credential_file: PathBuf,
    pub(crate) tls_certificate_file: Option<PathBuf>,
    pub(crate) tls_private_key_file: Option<PathBuf>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub(crate) struct ReverseWebSocketConfig {
    pub(crate) endpoint: String,
    pub(crate) credential_file: PathBuf,
    pub(crate) tls_ca_file: Option<PathBuf>,
}

pub(crate) struct ConnectionBootstrap {
    pub(crate) service: bool,
    pub(crate) device_id: String,
    pub(crate) name: Option<String>,
    pub(crate) runtime_directory: PathBuf,
    pub(crate) transport: ReverseWebSocketConfig,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub(crate) struct Config {
    /// Private supervisor lifetime pipe; preserved across managed-broker reexec.
    #[serde(default)]
    pub(crate) supervised: bool,
    /// Local launcher mode; preserved across managed-broker reexec.
    #[serde(default)]
    pub(crate) launcher: bool,
    #[serde(default)]
    pub(crate) health: crate::health::Options,
    #[serde(default)]
    pub(crate) monitoring: Option<crate::monitoring::Options>,
    // The re-executed Linux management broker has no desktop power authority.
    #[serde(skip)]
    pub(crate) keep_awake: KeepAwakeMode,
    #[serde(default)]
    pub(crate) computer_use: bool,
    #[serde(default)]
    pub(crate) browser: BrowserConfig,
    pub(crate) computer_use_permission_timeout: Duration,
    #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
    #[serde(skip)]
    pub(crate) managed: bool,
    pub(crate) execution: Option<crate::execution::Identity>,
    pub(crate) allow_sudo: bool,
    pub(crate) egress: Egress,
    pub(crate) sandbox: Sandbox,
    pub(crate) grant_sources: Vec<crate::execution::boundary::GrantSource>,
    #[cfg_attr(
        not(target_os = "linux"),
        allow(
            dead_code,
            reason = "only Linux Session isolation masks bootstrap files"
        )
    )]
    pub(crate) bootstrap_files: Vec<PathBuf>,
    pub(crate) device_id: String,
    pub(crate) default_working_directory: String,
    pub(crate) directory_discovery: bool,
    pub(crate) display_name: Option<String>,
    pub(crate) description: Option<String>,
    pub(crate) transport: TransportConfig,
    pub(crate) limits: DaemonLimits,
    pub(crate) initialization_timeout: Duration,
    pub(crate) vm_startup_timeout: Duration,
    pub(crate) session_idle_timeout: Duration,
    pub(crate) session_max_lifetime: Option<Duration>,
    pub(crate) command: Option<CommandConfig>,
    #[serde(skip)]
    pub(crate) runtime: Option<RuntimeState>,
}

fn resolve_default_working_directory(path: PathBuf) -> Result<String, ConfigError> {
    let invalid = || ConfigError::new("default_working_directory must be an absolute native path");
    if !path.is_absolute() {
        return Err(invalid());
    }
    let path = fs::canonicalize(&path).unwrap_or(path);
    crate::device_path::from_native(&path).map_err(|_| invalid())
}

impl Config {
    pub(crate) fn from_environment(
        arguments: Vec<std::ffi::OsString>,
    ) -> Result<Self, ConfigError> {
        reject_unknown_environment_variables()?;
        Self::from_arguments(StartupArguments::parse(arguments)?, None)
    }

    pub(crate) fn for_connection(
        arguments: Vec<std::ffi::OsString>,
        connection: ConnectionBootstrap,
    ) -> Result<Self, ConfigError> {
        reject_unknown_environment_variables()?;
        let mut arguments = StartupArguments::parse(arguments)?;
        arguments.device_id = Some(connection.device_id.clone());
        if connection.name.is_some() {
            arguments.name = connection.name.clone();
        }
        Self::from_arguments(arguments, Some(connection))
    }

    fn from_arguments(
        arguments: StartupArguments,
        connection: Option<ConnectionBootstrap>,
    ) -> Result<Self, ConfigError> {
        let mut bootstrap_files = arguments
            .config
            .iter()
            .map(fs::canonicalize)
            .collect::<Result<Vec<_>, _>>()
            .map_err(|_| ConfigError::new("cannot resolve configuration file"))?;
        let mut value = load_file_config(arguments.config.clone())?;
        if let Some(json) = optional_unicode("A13N_ENVD_CONFIG_JSON")? {
            let overlay = parse_config_json(json.as_bytes(), "A13N_ENVD_CONFIG_JSON")?;
            merge_config(&mut value, overlay);
        }
        apply_environment(&mut value)?;
        let native_export = crate::monitoring::otlp::enabled()?;
        if (connection.is_some() || native_export) && value.get("monitoring").is_none() {
            value["monitoring"] = serde_json::json!({});
        }
        let mut file: FileConfig = serde_json::from_value(value)
            .map_err(|error| ConfigError::new(format!("invalid merged configuration: {error}")))?;
        arguments.apply(&mut file)?;

        let transport_name =
            optional_unicode("A13N_ENVD_TRANSPORT")?.unwrap_or_else(|| "stdio".to_owned());
        let transport = if let Some(connection) = &connection {
            TransportConfig::ReverseWebSocket(connection.transport.clone())
        } else {
            match transport_name.as_str() {
                "stdio" => {
                    reject_transport_variables(HTTP_VARIABLES, "stdio")?;
                    reject_transport_variables(REVERSE_WEBSOCKET_VARIABLES, "stdio")?;
                    TransportConfig::Stdio
                }
                "http" => {
                    reject_transport_variables(REVERSE_WEBSOCKET_VARIABLES, "http")?;
                    TransportConfig::Http(parse_http_config()?)
                }
                "reverse_websocket" => {
                    reject_transport_variables(HTTP_VARIABLES, "reverse_websocket")?;
                    TransportConfig::ReverseWebSocket(parse_reverse_websocket_config(
                        required_unicode("A13N_ENVD_REVERSE_WS_URL")?,
                        PathBuf::from(required_unicode("A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE")?),
                        optional_unicode("A13N_ENVD_REVERSE_WS_CA_FILE")?.map(PathBuf::from),
                    )?)
                }
                _ => {
                    return Err(ConfigError::new(
                        "A13N_ENVD_TRANSPORT must be stdio, http, or reverse_websocket",
                    ));
                }
            }
        };

        file.browser.validate(
            &transport,
            connection
                .as_ref()
                .is_some_and(|connection| connection.service),
        )?;
        #[cfg(target_os = "linux")]
        file.browser
            .validate_execution(&file.sandbox, file.egress)?;

        if let Some(monitoring) = &mut file.monitoring {
            monitoring.validate()?;
        }

        let paired = connection.is_some();
        let runtime_dir = match connection {
            Some(connection) => connection.runtime_directory,
            None => PathBuf::from(required_unicode("A13N_ENVD_RUNTIME_DIR")?),
        };
        if !runtime_dir.is_absolute() {
            return Err(ConfigError::new(
                "A13N_ENVD_RUNTIME_DIR must be an absolute path",
            ));
        }

        let device_id = match file.device_id {
            Some(identity) => identity,
            None => {
                let state_dir = installation_state_path(
                    &runtime_dir,
                    file.installation_state_directory.as_deref(),
                )?;
                crate::runtime::installation_identity(&state_dir).map_err(ConfigError::new)?
            }
        };
        validate_identity(&device_id, "device_id")?;
        if matches!(
            file.browser.mode,
            BrowserPolicy::Auto | BrowserPolicy::Managed
        ) && file.browser.profile_dir.is_none()
        {
            let host = if paired {
                runtime_dir
                    .parent()
                    .expect("paired runtime has a Host directory")
                    .to_path_buf()
            } else {
                let TransportConfig::ReverseWebSocket(websocket) = &transport else {
                    unreachable!("managed browser requires reverse WebSocket");
                };
                installation_state_path(&runtime_dir, file.installation_state_directory.as_deref())?
                    .join("hosts")
                    .join(crate::connect::default_host_alias(&websocket.endpoint))
            };
            file.browser.profile_dir = Some(
                host.join("browser")
                    .join(crate::browser::channel_name(file.browser.channel)),
            );
        }

        let default_native = file
            .default_working_directory
            .map(Ok)
            .unwrap_or_else(env::current_dir)
            .map_err(|error| ConfigError::new(format!("cannot resolve startup cwd: {error}")))?;
        let default_working_directory = resolve_default_working_directory(default_native)?;
        let directory_discovery = file.directory_discovery.unwrap_or(true);
        validate_presentation(file.name.as_deref(), "name", 256)?;
        validate_presentation(file.description.as_deref(), "description", 4096)?;

        let idle_timeout_ms = file.idle_timeout_ms.unwrap_or(DEFAULT_SESSION_IDLE_TTL_MS);
        if idle_timeout_ms == 0 || file.max_lifetime_ms == Some(0) {
            return Err(ConfigError::new(
                "Session lifecycle durations must be positive",
            ));
        }
        let vm_startup_timeout_ms = file
            .vm_startup_timeout_ms
            .unwrap_or(DEFAULT_VM_STARTUP_TIMEOUT_MS);
        if vm_startup_timeout_ms == 0 {
            return Err(ConfigError::new("vm_startup_timeout_ms must be positive"));
        }
        let execution =
            crate::execution::resolve(file.execution.identity().map_err(ConfigError::new)?)
                .map_err(ConfigError::new)?;
        let allow_sudo = file.execution.allow_sudo().map_err(ConfigError::new)?;
        let limits = file.limits;
        validate_limits(&limits)?;
        file.browser.prepare_profile(&runtime_dir)?;
        let runtime = Some(RuntimeState::prepare(&runtime_dir).map_err(ConfigError::new)?);
        bootstrap_files.push(runtime_dir.clone());
        match &transport {
            TransportConfig::Http(http) => {
                bootstrap_files.push(http.credential_file.clone());
                bootstrap_files.extend(http.tls_private_key_file.iter().cloned());
            }
            TransportConfig::ReverseWebSocket(ws) => {
                bootstrap_files.push(ws.credential_file.clone())
            }
            TransportConfig::Stdio => {}
        }
        for path in &mut bootstrap_files {
            *path = fs::canonicalize(&*path)
                .map_err(|_| ConfigError::new("cannot resolve protected bootstrap path"))?;
        }
        file.sandbox
            .validate(&bootstrap_files)
            .map_err(|error| ConfigError::new(error.to_string()))?;
        if !cfg!(target_os = "linux")
            && ((file.sandbox.restricted()
                && !cfg!(any(target_os = "macos", target_os = "windows")))
                || file.egress.controlled()
                || (!file.sandbox.restricted() && file.egress != Egress::Inherit {}))
        {
            return Err(ConfigError::new(
                "execution boundary is unavailable on this platform",
            ));
        }
        #[cfg(windows)]
        if file.sandbox.restricted() {
            crate::execution::windows::probe(file.egress)
                .map_err(|error| ConfigError::new(error.to_string()))?;
        }
        #[cfg(target_os = "linux")]
        if file.sandbox.filesystem() {
            crate::execution::landlock::validate_protected(&bootstrap_files)
                .map_err(|error| ConfigError::new(error.to_string()))?;
        }
        let grant_sources = file
            .sandbox
            .sources()
            .map_err(|error| ConfigError::new(error.to_string()))?;
        let computer_use = file.computer_use.unwrap_or(false);
        let permission_timeout_ms = file.computer_use_permission_timeout_ms.unwrap_or(120_000);
        if permission_timeout_ms == 0 {
            return Err(ConfigError::new(
                "computer_use_permission_timeout_ms must be positive",
            ));
        }
        if computer_use && !cfg!(feature = "desktop") {
            return Err(ConfigError::new(
                "computer_use is unavailable in the slim build; install the default or VM variant",
            ));
        }
        if computer_use
            && (!cfg!(any(
                target_os = "macos",
                target_os = "linux",
                target_os = "windows"
            )) || file.sandbox.confined()
                || file.egress != Egress::Inherit {})
        {
            return Err(ConfigError::new(
                "computer_use requires macOS, Linux X11 or Windows with sandbox disabled and inherited egress",
            ));
        }
        let full_control = file.full_control.unwrap_or(false);
        let command = if full_control {
            if !file.trusted_executable_roots.is_empty() || !file.shell_profiles.is_empty() {
                return Err(ConfigError::new(
                    "full_control cannot be combined with executable roots or shell profiles",
                ));
            }
            Some(full_control_commands()?)
        } else {
            prepare_command_config(file.trusted_executable_roots, file.shell_profiles)?
        };
        Ok(Self {
            supervised: false,
            launcher: false,
            health: file.health,
            monitoring: file.monitoring,
            keep_awake: file.keep_awake.unwrap_or(if paired {
                KeepAwakeMode::Active
            } else {
                KeepAwakeMode::Off
            }),
            computer_use,
            browser: file.browser,
            computer_use_permission_timeout: Duration::from_millis(permission_timeout_ms),
            #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
            managed: false,
            execution,
            allow_sudo,
            egress: file.egress,
            sandbox: file.sandbox,
            grant_sources,
            bootstrap_files,
            device_id,
            default_working_directory,
            directory_discovery,
            display_name: file.name,
            description: file.description,
            transport,
            initialization_timeout: INITIALIZATION_TIMEOUT,
            vm_startup_timeout: Duration::from_millis(vm_startup_timeout_ms),
            session_idle_timeout: Duration::from_millis(idle_timeout_ms),
            session_max_lifetime: file.max_lifetime_ms.map(Duration::from_millis),
            command,
            runtime,
            limits,
        })
    }

    #[cfg(test)]
    pub(crate) fn for_test(device_id: &str) -> Self {
        Self {
            supervised: false,
            launcher: false,
            health: crate::health::Options::default(),
            monitoring: None,
            keep_awake: KeepAwakeMode::Off,
            computer_use: false,
            browser: BrowserConfig::default(),
            computer_use_permission_timeout: Duration::from_secs(120),
            #[cfg(any(target_os = "linux", target_os = "macos", windows))]
            managed: false,
            execution: None,
            allow_sudo: true,
            egress: Egress::default(),
            sandbox: Sandbox::default(),
            grant_sources: Vec::new(),
            bootstrap_files: Vec::new(),
            device_id: device_id.to_owned(),
            default_working_directory: crate::device_path::from_native(
                &env::current_dir().unwrap(),
            )
            .unwrap(),
            directory_discovery: true,
            display_name: None,
            description: None,
            transport: TransportConfig::Stdio,
            limits: default_limits(),
            initialization_timeout: Duration::from_millis(20),
            vm_startup_timeout: Duration::from_millis(DEFAULT_VM_STARTUP_TIMEOUT_MS),
            session_idle_timeout: Duration::from_secs(1),
            session_max_lifetime: None,
            command: None,
            runtime: None,
        }
    }
}

fn reject_transport_variables(names: &[&str], transport: &str) -> Result<(), ConfigError> {
    for name in names {
        if env::var_os(name).is_some() {
            return Err(ConfigError::new(format!(
                "{name} is not valid with {transport} transport"
            )));
        }
    }
    Ok(())
}

fn parse_http_config() -> Result<HttpConfig, ConfigError> {
    let bind_text = required_unicode("A13N_ENVD_HTTP_BIND")?;
    let bind = bind_text.parse::<std::net::SocketAddr>().map_err(|_| {
        ConfigError::new("A13N_ENVD_HTTP_BIND must be a numeric IP address and port")
    })?;
    let credential_file = PathBuf::from(required_unicode("A13N_ENVD_HTTP_CREDENTIAL_FILE")?);
    validate_bootstrap_file(&credential_file, "A13N_ENVD_HTTP_CREDENTIAL_FILE")?;
    let credential_file = fs::canonicalize(&credential_file).map_err(|error| {
        ConfigError::new(format!(
            "cannot canonicalize A13N_ENVD_HTTP_CREDENTIAL_FILE: {error}"
        ))
    })?;
    let certificate = optional_unicode("A13N_ENVD_HTTP_TLS_CERT_FILE")?.map(PathBuf::from);
    let private_key = optional_unicode("A13N_ENVD_HTTP_TLS_KEY_FILE")?.map(PathBuf::from);
    if certificate.is_some() != private_key.is_some() {
        return Err(ConfigError::new(
            "A13N_ENVD_HTTP_TLS_CERT_FILE and A13N_ENVD_HTTP_TLS_KEY_FILE must be configured together",
        ));
    }
    let (tls_certificate_file, tls_private_key_file) = match (certificate, private_key) {
        (Some(certificate), Some(private_key)) => {
            validate_bootstrap_file(&certificate, "A13N_ENVD_HTTP_TLS_CERT_FILE")?;
            validate_bootstrap_file(&private_key, "A13N_ENVD_HTTP_TLS_KEY_FILE")?;
            (
                Some(fs::canonicalize(certificate).map_err(|error| {
                    ConfigError::new(format!(
                        "cannot canonicalize A13N_ENVD_HTTP_TLS_CERT_FILE: {error}"
                    ))
                })?),
                Some(fs::canonicalize(private_key).map_err(|error| {
                    ConfigError::new(format!(
                        "cannot canonicalize A13N_ENVD_HTTP_TLS_KEY_FILE: {error}"
                    ))
                })?),
            )
        }
        (None, None) => {
            let scope = required_unicode("A13N_ENVD_HTTP_PLAINTEXT_SCOPE")?;
            if !matches!(scope.as_str(), "loopback" | "provider_private_link") {
                return Err(ConfigError::new(
                    "A13N_ENVD_HTTP_PLAINTEXT_SCOPE must be loopback or provider_private_link",
                ));
            }
            if scope == "loopback" && !bind.ip().is_loopback() {
                return Err(ConfigError::new(
                    "loopback HTTP plaintext scope requires a loopback bind address",
                ));
            }
            (None, None)
        }
        _ => unreachable!("paired TLS configuration checked above"),
    };
    if tls_certificate_file.is_some() && env::var_os("A13N_ENVD_HTTP_PLAINTEXT_SCOPE").is_some() {
        return Err(ConfigError::new(
            "A13N_ENVD_HTTP_PLAINTEXT_SCOPE is not valid with native HTTP TLS",
        ));
    }
    Ok(HttpConfig {
        bind,
        credential_file,
        tls_certificate_file,
        tls_private_key_file,
    })
}

fn parse_reverse_websocket_config(
    endpoint: String,
    credential_file: PathBuf,
    tls_ca_file: Option<PathBuf>,
) -> Result<ReverseWebSocketConfig, ConfigError> {
    let endpoint = url::Url::parse(&endpoint)
        .map_err(|_| ConfigError::new("A13N_ENVD_REVERSE_WS_URL must be a valid ws or wss URL"))?;
    if !matches!(endpoint.scheme(), "ws" | "wss")
        || endpoint.host_str().is_none()
        || !endpoint.username().is_empty()
        || endpoint.password().is_some()
        || endpoint.query().is_some()
        || endpoint.fragment().is_some()
    {
        return Err(ConfigError::new(
            "A13N_ENVD_REVERSE_WS_URL must be ws or wss with a host and without user info, query, or fragment",
        ));
    }
    validate_bootstrap_file(&credential_file, "A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE")?;
    let credential_file = fs::canonicalize(&credential_file).map_err(|error| {
        ConfigError::new(format!(
            "cannot canonicalize A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE: {error}"
        ))
    })?;
    let tls_ca_file = tls_ca_file
        .map(|path| {
            validate_bootstrap_file(&path, "A13N_ENVD_REVERSE_WS_CA_FILE")?;
            fs::canonicalize(&path).map_err(|error| {
                ConfigError::new(format!(
                    "cannot canonicalize A13N_ENVD_REVERSE_WS_CA_FILE: {error}"
                ))
            })
        })
        .transpose()?;
    Ok(ReverseWebSocketConfig {
        endpoint: endpoint.to_string(),
        credential_file,
        tls_ca_file,
    })
}

pub(crate) fn validate_bootstrap_file(path: &Path, name: &str) -> Result<(), ConfigError> {
    if !path.is_absolute() {
        return Err(ConfigError::new(format!("{name} must be an absolute path")));
    }
    let metadata = fs::symlink_metadata(path)
        .map_err(|error| ConfigError::new(format!("cannot inspect {name}: {error}")))?;
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        return Err(ConfigError::new(format!(
            "{name} must identify a regular file, not a symlink"
        )));
    }
    Ok(())
}

fn validate_limits(limits: &DaemonLimits) -> Result<(), ConfigError> {
    let values = [
        limits.max_sessions as u64,
        limits.max_file_bytes,
        limits.max_request_bytes,
        limits.max_response_bytes,
        limits.max_concurrent_operations,
        limits.max_processes,
        limits.max_operation_duration_ms,
        limits.max_output_preview_bytes,
        limits.max_output_bytes_per_stream,
        limits.max_spool_bytes,
        limits.max_spool_objects,
        limits.max_operation_records,
        limits.operation_record_ttl_ms,
        limits.max_process_records,
        limits.max_transfer_frame_bytes,
        limits.max_concurrent_file_transfers,
        limits.max_file_transfer_records,
        limits.file_transfer_record_ttl_ms,
        limits.max_staged_file_bytes,
        limits.max_staged_file_objects,
        limits.file_transfer_idle_ttl_ms,
        limits.max_file_transfer_duration_ms,
        limits.max_device_spool_bytes,
        limits.max_device_spool_objects,
        limits.max_device_staged_file_bytes,
        limits.max_device_staged_file_objects,
        limits.max_device_concurrent_operations,
        limits.max_device_processes,
        limits.max_device_operation_records,
        limits.max_device_process_records,
        limits.max_device_file_transfers,
        limits.max_device_file_transfer_records,
    ];
    if values
        .iter()
        .any(|value| *value == 0 || *value > (usize::MAX >> 3) as u64)
    {
        return Err(ConfigError::new(
            "resource limits must be positive and fit this platform",
        ));
    }
    if limits.max_transfer_frame_bytes < 128 * 1024 {
        return Err(ConfigError::new(
            "max_transfer_frame_bytes must be at least 128 KiB for EIP data frames",
        ));
    }
    for (session, device) in [
        (limits.max_spool_bytes, limits.max_device_spool_bytes),
        (limits.max_spool_objects, limits.max_device_spool_objects),
        (
            limits.max_staged_file_bytes,
            limits.max_device_staged_file_bytes,
        ),
        (
            limits.max_staged_file_objects,
            limits.max_device_staged_file_objects,
        ),
        (
            limits.max_concurrent_operations,
            limits.max_device_concurrent_operations,
        ),
        (limits.max_processes, limits.max_device_processes),
        (
            limits.max_operation_records,
            limits.max_device_operation_records,
        ),
        (
            limits.max_process_records,
            limits.max_device_process_records,
        ),
        (
            limits.max_concurrent_file_transfers,
            limits.max_device_file_transfers,
        ),
        (
            limits.max_file_transfer_records,
            limits.max_device_file_transfer_records,
        ),
    ] {
        if session > device {
            return Err(ConfigError::new(
                "Session capacity must not exceed Device capacity",
            ));
        }
    }
    if limits.max_process_records < limits.max_processes
        || limits.max_file_transfer_records < limits.max_concurrent_file_transfers
    {
        return Err(ConfigError::new(
            "record capacity must cover active resource capacity",
        ));
    }
    if limits.max_output_preview_bytes > limits.max_output_bytes_per_stream {
        return Err(ConfigError::new(
            "max_output_preview_bytes must not exceed max_output_bytes_per_stream",
        ));
    }
    if limits.max_response_bytes < minimum_response_bytes() {
        return Err(ConfigError::new(
            "max_response_bytes must be at least 4096 bytes for EIP responses",
        ));
    }
    let required_spool = limits
        .max_output_bytes_per_stream
        .checked_mul(2)
        .ok_or_else(|| ConfigError::new("max_output_bytes_per_stream is too large"))?;
    if limits.max_spool_bytes < required_spool {
        return Err(ConfigError::new(
            "max_spool_bytes must be at least twice max_output_bytes_per_stream",
        ));
    }
    Ok(())
}

fn prepare_command_config(
    trusted_roots: Vec<PathBuf>,
    shell_profiles: Vec<TrustedShellProfileConfig>,
) -> Result<Option<CommandConfig>, ConfigError> {
    if trusted_roots.is_empty() && shell_profiles.is_empty() {
        return Ok(None);
    }
    let mut canonical_roots = Vec::with_capacity(trusted_roots.len());
    for root in trusted_roots {
        canonical_roots.push(canonical_directory(&root, "trusted executable root")?);
    }
    let mut seen = BTreeSet::new();
    canonical_roots.retain(|root| seen.insert(root.clone()));

    let mut profile_ids = BTreeSet::new();
    let mut prepared_profiles = Vec::with_capacity(shell_profiles.len());
    for mut profile in shell_profiles {
        if !valid_policy_id(&profile.profile_id) || !profile_ids.insert(profile.profile_id.clone())
        {
            return Err(ConfigError::new(
                "shell profile IDs must be unique and use 1..=128 ASCII letters, digits, dot, dash, or underscore",
            ));
        }
        if profile.display_name.trim() != profile.display_name
            || profile.display_name.is_empty()
            || profile.display_name.len() > 256
            || profile.display_name.chars().any(char::is_control)
        {
            return Err(ConfigError::new("shell profile display_name is invalid"));
        }
        if profile.max_script_bytes == 0 {
            return Err(ConfigError::new(
                "shell profile max_script_bytes must be positive",
            ));
        }
        validate_string_vector(&profile.fixed_arguments, "shell fixed arguments")?;
        validate_safe_environment(&profile.safe_base_environment)?;
        profile.native_executable =
            canonical_regular_file(&profile.native_executable, "shell native_executable")?;
        let mut roots = Vec::with_capacity(profile.executable_search_roots.len());
        for root in profile.executable_search_roots {
            roots.push(canonical_directory(&root, "shell executable search root")?);
        }
        let mut seen = BTreeSet::new();
        roots.retain(|root| seen.insert(root.clone()));
        if roots.is_empty() {
            return Err(ConfigError::new(
                "shell profiles require at least one executable search root",
            ));
        }
        profile.executable_search_roots = roots;
        prepared_profiles.push(profile);
    }
    prepared_profiles.sort_by(|left, right| left.profile_id.cmp(&right.profile_id));

    Ok(Some(CommandConfig {
        drop_supervisor_capabilities: false,
        full_control: false,
        base_environment: inherited_command_environment(),
        trusted_executable_roots: canonical_roots,
        shell_profiles: prepared_profiles,
        max_arguments: DEFAULT_MAX_COMMAND_ARGUMENTS,
        max_argument_bytes: DEFAULT_MAX_COMMAND_ARGUMENT_BYTES,
        max_environment_entries: DEFAULT_MAX_COMMAND_ENVIRONMENT_ENTRIES,
        max_environment_bytes: DEFAULT_MAX_COMMAND_ENVIRONMENT_BYTES,
    }))
}

fn full_control_commands() -> Result<CommandConfig, ConfigError> {
    let base_environment = inherited_command_environment();
    let cwd = env::current_dir().map_err(|error| ConfigError::new(error.to_string()))?;
    // PATH order is meaningful. Missing entries are normal and do not prevent startup.
    let roots: Vec<PathBuf> = env::split_paths(&env::var_os("PATH").unwrap_or_default())
        .map(|path| {
            if path.is_absolute() {
                path
            } else {
                cwd.join(path)
            }
        })
        .filter(|path| path.is_dir())
        .collect();
    #[cfg(unix)]
    let (executable, arguments, display_name) = (
        PathBuf::from("/bin/sh"),
        vec!["-c".to_owned()],
        "POSIX shell",
    );
    #[cfg(windows)]
    let (executable, arguments, display_name) = {
        let powershell = ["pwsh.exe", "powershell.exe"]
            .into_iter()
            .find_map(|name| {
                roots
                    .iter()
                    .map(|root| root.join(name))
                    .find(|path| path.is_file())
            })
            .or_else(|| {
                env::var_os("SystemRoot").map(|root| {
                    PathBuf::from(root).join("System32/WindowsPowerShell/v1.0/powershell.exe")
                })
            })
            .ok_or_else(|| ConfigError::new("Full Control requires PowerShell"))?;
        (
            powershell,
            vec!["-NoLogo", "-NoProfile", "-NonInteractive", "-Command"]
                .into_iter()
                .map(str::to_owned)
                .collect(),
            "PowerShell",
        )
    };
    let executable = canonical_regular_file(&executable, "Full Control shell")?;
    Ok(CommandConfig {
        drop_supervisor_capabilities: false,
        full_control: true,
        base_environment,
        trusted_executable_roots: roots.clone(),
        shell_profiles: vec![TrustedShellProfileConfig {
            profile_id: "default".to_owned(),
            display_name: display_name.to_owned(),
            native_executable: executable,
            fixed_arguments: arguments,
            safe_base_environment: BTreeMap::new(),
            executable_search_roots: roots,
            max_script_bytes: DEFAULT_MAX_COMMAND_ARGUMENT_BYTES as u64,
            allow_login_mode: false,
        }],
        max_arguments: DEFAULT_MAX_COMMAND_ARGUMENTS,
        max_argument_bytes: DEFAULT_MAX_COMMAND_ARGUMENT_BYTES,
        max_environment_entries: DEFAULT_MAX_COMMAND_ENVIRONMENT_ENTRIES,
        max_environment_bytes: DEFAULT_MAX_COMMAND_ENVIRONMENT_BYTES,
    })
}

fn installation_state_path(runtime: &Path, state: Option<&Path>) -> Result<PathBuf, ConfigError> {
    let runtime = canonical_prospective_path(runtime)?;
    let candidate = if let Some(state) = state {
        state.to_owned()
    } else {
        let mut name = runtime
            .file_name()
            .ok_or_else(|| ConfigError::new("runtime directory must have a sibling"))?
            .to_os_string();
        name.push(".state");
        let sibling = runtime.with_file_name(name);
        let legacy = runtime.with_extension("state");
        if !sibling.join("device-id").exists()
            && legacy != runtime
            && legacy != sibling
            && legacy.join("device-id").exists()
        {
            return Err(ConfigError::new(
                "legacy installation state is ambiguous; set installation_state_directory explicitly",
            ));
        }
        sibling
    };
    let state = canonical_prospective_path(&candidate)?;
    if runtime.starts_with(&state) || state.starts_with(&runtime) {
        return Err(ConfigError::new(
            "runtime and installation state directories must not overlap",
        ));
    }
    Ok(state)
}

fn validate_browser_profile_path(
    runtime: &Path,
    configured: &Path,
) -> Result<PathBuf, ConfigError> {
    let runtime = canonical_prospective_path(runtime)?;
    let profile = canonical_prospective_path(configured)?;
    // Check the configured route too: cleanup can remove a stale generation
    // on the route even when a nested symlink points to a profile outside it.
    if runtime.starts_with(&profile)
        || profile.starts_with(&runtime)
        || configured
            .ancestors()
            .skip(1)
            .filter_map(|path| fs::canonicalize(path).ok())
            .any(|path| path.starts_with(&runtime))
    {
        return Err(ConfigError::new(
            "browser.profile_dir and the Envd runtime directory must not overlap",
        ));
    }
    if fs::symlink_metadata(configured).is_ok_and(|meta| !meta.is_dir()) {
        return Err(ConfigError::new(
            "browser.profile_dir must be a real directory",
        ));
    }
    Ok(profile)
}

// Resolve existing parents (including symlink aliases) without creating a
// directory inside a runtime root we are about to reject.
pub(crate) fn canonical_prospective_path(path: &Path) -> Result<PathBuf, ConfigError> {
    if !path.is_absolute() {
        return Err(ConfigError::new(
            "runtime and installation state directories must be absolute",
        ));
    }
    match fs::canonicalize(path) {
        Ok(path) => Ok(path),
        Err(error)
            if error.kind() == std::io::ErrorKind::NotFound
                && fs::symlink_metadata(path)
                    .is_err_and(|error| error.kind() == std::io::ErrorKind::NotFound) =>
        {
            let parent = path
                .parent()
                .zip(path.file_name())
                .ok_or_else(|| ConfigError::new("cannot resolve directory parent"))?;
            Ok(canonical_prospective_path(parent.0)?.join(parent.1))
        }
        Err(error) => Err(ConfigError::new(format!(
            "cannot resolve runtime or installation state directory: {error}"
        ))),
    }
}

fn canonical_directory(path: &Path, label: &str) -> Result<PathBuf, ConfigError> {
    if !path.is_absolute() {
        return Err(ConfigError::new(format!("{label} must be absolute")));
    }
    let canonical = fs::canonicalize(path)
        .map_err(|error| ConfigError::new(format!("cannot canonicalize {label}: {error}")))?;
    if !fs::metadata(&canonical)
        .map_err(|error| ConfigError::new(format!("cannot inspect {label}: {error}")))?
        .is_dir()
    {
        return Err(ConfigError::new(format!("{label} must be a directory")));
    }
    Ok(canonical)
}

fn canonical_regular_file(path: &Path, label: &str) -> Result<PathBuf, ConfigError> {
    if !path.is_absolute() {
        return Err(ConfigError::new(format!("{label} must be absolute")));
    }
    let canonical = fs::canonicalize(path)
        .map_err(|error| ConfigError::new(format!("cannot canonicalize {label}: {error}")))?;
    if !fs::metadata(&canonical)
        .map_err(|error| ConfigError::new(format!("cannot inspect {label}: {error}")))?
        .is_file()
    {
        return Err(ConfigError::new(format!("{label} must be a regular file")));
    }
    Ok(canonical)
}

fn valid_policy_id(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 128
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'-' | b'_'))
}

fn validate_string_vector(values: &[String], label: &str) -> Result<(), ConfigError> {
    if values.len() > DEFAULT_MAX_COMMAND_ARGUMENTS
        || values.iter().map(String::len).sum::<usize>() > DEFAULT_MAX_COMMAND_ARGUMENT_BYTES
        || values.iter().any(|value| value.contains('\0'))
    {
        return Err(ConfigError::new(format!(
            "{label} exceeds command safety limits"
        )));
    }
    Ok(())
}

fn validate_safe_environment(values: &BTreeMap<String, String>) -> Result<(), ConfigError> {
    if values.len() > DEFAULT_MAX_COMMAND_ENVIRONMENT_ENTRIES
        || values
            .iter()
            .map(|(name, value)| name.len().saturating_add(value.len()))
            .sum::<usize>()
            > DEFAULT_MAX_COMMAND_ENVIRONMENT_BYTES
    {
        return Err(ConfigError::new(
            "shell safe_base_environment exceeds command safety limits",
        ));
    }
    for (name, value) in values {
        if !valid_environment_name(name) || value.contains('\0') || reserved_environment_name(name)
        {
            return Err(ConfigError::new(
                "shell safe_base_environment contains an unsafe name or value",
            ));
        }
    }
    Ok(())
}

pub(crate) fn valid_environment_name(name: &str) -> bool {
    let mut bytes = name.bytes();
    matches!(bytes.next(), Some(b'A'..=b'Z' | b'a'..=b'z' | b'_'))
        && bytes.all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
}

pub(crate) fn reserved_environment_name(name: &str) -> bool {
    let upper = name.to_ascii_uppercase();
    upper.starts_with("A13N_ENVD_") || upper.starts_with("EIP_")
}

fn valid_inherited_environment_name(name: &str) -> bool {
    #[cfg(windows)]
    {
        !name.is_empty() && !name.contains(['=', '\0'])
    }
    #[cfg(not(windows))]
    {
        valid_environment_name(name)
    }
}

fn inherited_command_environment() -> BTreeMap<String, String> {
    env::vars_os()
        .filter_map(|(name, value)| Some((name.into_string().ok()?, value.into_string().ok()?)))
        .filter(|(name, value)| {
            valid_inherited_environment_name(name)
                && !reserved_environment_name(name)
                && !crate::monitoring::otlp::environment_name(name)
                && !value.contains('\0')
        })
        .collect()
}

#[derive(Debug, Default)]
struct StartupArguments {
    config: Option<PathBuf>,
    default_working_directory: Option<PathBuf>,
    device_id: Option<String>,
    name: Option<String>,
    description: Option<String>,
    allow_sudo: Option<bool>,
    execution_uid: Option<u32>,
    execution_gid: Option<u32>,
    egress_mode: Option<Egress>,
    computer_use: Option<bool>,
    keep_awake: Option<KeepAwakeMode>,
    browser_mode: Option<BrowserPolicy>,
    browser_channel: Option<BrowserChannel>,
    browser_executable: Option<PathBuf>,
    browser_profile_dir: Option<PathBuf>,
    browser_cdp_url: Option<String>,
}

impl StartupArguments {
    fn parse(arguments: impl IntoIterator<Item = std::ffi::OsString>) -> Result<Self, ConfigError> {
        let mut result = Self::default();
        let mut arguments = arguments.into_iter();
        let mut seen = BTreeSet::new();
        while let Some(flag) = arguments.next() {
            let flag = flag
                .into_string()
                .map_err(|_| ConfigError::new("argument must be UTF-8"))?;
            if !matches!(
                flag.as_str(),
                "--config"
                    | "--default-working-directory"
                    | "--device-id"
                    | "--name"
                    | "--description"
                    | "--allow-sudo"
                    | "--execution-uid"
                    | "--execution-gid"
                    | "--egress-mode"
                    | "--computer-use"
                    | "--keep-awake"
                    | "--browser"
                    | "--browser-channel"
                    | "--browser-executable"
                    | "--browser-profile-dir"
                    | "--browser-cdp-url"
            ) {
                let name = flag.split_once('=').map_or(flag.as_str(), |(name, _)| name);
                return Err(ConfigError::new(format!("unknown argument: {name}")));
            }
            if !seen.insert(flag.clone()) {
                return Err(ConfigError::new(format!("duplicate argument: {flag}")));
            }
            let value = arguments
                .next()
                .ok_or_else(|| ConfigError::new(format!("{flag} requires a value")))?;
            if matches!(
                flag.as_str(),
                "--config"
                    | "--default-working-directory"
                    | "--browser-executable"
                    | "--browser-profile-dir"
            ) {
                let path = PathBuf::from(value);
                if !path.is_absolute() {
                    return Err(ConfigError::new(format!("{flag} path must be absolute")));
                }
                match flag.as_str() {
                    "--config" => result.config = Some(path),
                    "--browser-executable" => result.browser_executable = Some(path),
                    "--browser-profile-dir" => result.browser_profile_dir = Some(path),
                    _ => result.default_working_directory = Some(path),
                }
                continue;
            }
            let value = value
                .into_string()
                .map_err(|_| ConfigError::new(format!("{flag} must be UTF-8")))?;
            match flag.as_str() {
                "--device-id" => result.device_id = Some(value),
                "--name" => result.name = Some(value),
                "--description" => result.description = Some(value),
                "--allow-sudo" => result.allow_sudo = Some(parse_bool(&value, &flag)?),
                "--computer-use" => result.computer_use = Some(parse_bool(&value, &flag)?),
                "--keep-awake" => {
                    result.keep_awake = Some(
                        serde_json::from_value(value.into())
                            .map_err(|_| ConfigError::new("--keep-awake must be off or active"))?,
                    );
                }
                "--browser" => {
                    result.browser_mode =
                        Some(serde_json::from_value(value.into()).map_err(|_| {
                            ConfigError::new("--browser must be off, auto, attach, or managed")
                        })?)
                }
                "--browser-channel" => {
                    result.browser_channel = Some(
                        serde_json::from_value(value.into())
                            .map_err(|_| ConfigError::new("invalid --browser-channel"))?,
                    )
                }
                "--browser-cdp-url" => result.browser_cdp_url = Some(value),
                "--egress-mode" => result.egress_mode = Some(parse_egress(&value)?),
                "--execution-uid" | "--execution-gid" => {
                    let value = value.parse().map_err(|_| {
                        ConfigError::new(format!("{flag} must be an unsigned 32-bit integer"))
                    })?;
                    if flag == "--execution-uid" {
                        result.execution_uid = Some(value);
                    } else {
                        result.execution_gid = Some(value);
                    }
                }
                _ => unreachable!(),
            }
        }
        Ok(result)
    }

    fn apply(self, file: &mut FileConfig) -> Result<(), ConfigError> {
        file.keep_awake = self.keep_awake.or(file.keep_awake);
        file.computer_use = self.computer_use.or(file.computer_use);
        file.browser.mode = self.browser_mode.unwrap_or(file.browser.mode);
        file.browser.channel = self.browser_channel.unwrap_or(file.browser.channel);
        file.browser.executable = self.browser_executable.or(file.browser.executable.take());
        file.browser.profile_dir = self.browser_profile_dir.or(file.browser.profile_dir.take());
        file.browser.cdp_url = self.browser_cdp_url.or(file.browser.cdp_url.take());
        file.execution.allow_sudo = self.allow_sudo.or(file.execution.allow_sudo);
        file.execution.uid = self.execution_uid.or(file.execution.uid);
        file.execution.gid = self.execution_gid.or(file.execution.gid);
        if let Some(mode) = self.egress_mode {
            file.egress = mode;
        }
        file.device_id = self.device_id.or(file.device_id.take());
        file.name = self.name.or(file.name.take());
        file.description = self.description.or(file.description.take());
        file.default_working_directory = self
            .default_working_directory
            .or(file.default_working_directory.take());
        Ok(())
    }
}

pub(crate) fn validate_identity(value: &str, field: &str) -> Result<(), ConfigError> {
    if value.trim() != value
        || value.is_empty()
        || value.len() > 256
        || value.chars().any(char::is_control)
    {
        return Err(ConfigError::new(format!(
            "{field} must be 1..=256 non-control bytes without surrounding whitespace"
        )));
    }
    Ok(())
}

fn validate_presentation(
    value: Option<&str>,
    field: &str,
    max_chars: usize,
) -> Result<(), ConfigError> {
    if let Some(value) = value
        && (value.chars().count() > max_chars || value.chars().any(char::is_control))
    {
        return Err(ConfigError::new(format!(
            "{field} must contain at most {max_chars} non-control characters"
        )));
    }
    Ok(())
}

fn load_file_config(path: Option<PathBuf>) -> Result<serde_json::Value, ConfigError> {
    let Some(path) = path else {
        return Ok(serde_json::json!({}));
    };
    let metadata = fs::symlink_metadata(&path)
        .map_err(|error| ConfigError::new(format!("cannot inspect config file: {error}")))?;
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        return Err(ConfigError::new(
            "--config must identify a regular file, not a symlink",
        ));
    }
    let bytes = fs::read(&path)
        .map_err(|error| ConfigError::new(format!("cannot read config file: {error}")))?;
    parse_config_json(&bytes, "config file")
}

fn parse_config_json(bytes: &[u8], source: &str) -> Result<serde_json::Value, ConfigError> {
    let value: serde_json::Value = serde_json::from_slice(bytes)
        .map_err(|error| ConfigError::new(format!("invalid {source} JSON: {error}")))?;
    // Validate each source before overlaying it; an override must not hide typos.
    serde_json::from_value::<FileConfig>(value.clone())
        .map_err(|error| ConfigError::new(format!("invalid {source} JSON: {error}")))?;
    Ok(value)
}

/// Objects merge recursively; arrays and scalar values replace the lower layer.
fn merge_config(base: &mut serde_json::Value, overlay: serde_json::Value) {
    match (base, overlay) {
        (serde_json::Value::Object(base), serde_json::Value::Object(overlay)) => {
            for (key, value) in overlay {
                merge_config(base.entry(key).or_insert(serde_json::Value::Null), value);
            }
        }
        (base, overlay) => *base = overlay,
    }
}

fn parse_bool(value: &str, name: &str) -> Result<bool, ConfigError> {
    match value {
        "true" | "1" => Ok(true),
        "false" | "0" => Ok(false),
        _ => Err(ConfigError::new(format!(
            "{name} must be true, false, 1, or 0"
        ))),
    }
}

fn parse_egress(value: &str) -> Result<Egress, ConfigError> {
    serde_json::from_value(serde_json::json!({"mode": value}))
        .map_err(|_| ConfigError::new("egress mode must be inherit, deny, or controlled"))
}

fn apply_environment(value: &mut serde_json::Value) -> Result<(), ConfigError> {
    if let Some(mode) = optional_unicode("A13N_ENVD_EGRESS_MODE")? {
        value["egress"] = serde_json::to_value(parse_egress(&mode)?).expect("egress serialization");
    }
    for (name, field) in [
        ("A13N_ENVD_DEVICE_ID", "device_id"),
        ("A13N_ENVD_NAME", "name"),
        ("A13N_ENVD_KEEP_AWAKE", "keep_awake"),
        ("A13N_ENVD_DESCRIPTION", "description"),
        ("A13N_ENVD_STATE_DIR", "installation_state_directory"),
        (
            "A13N_ENVD_DEFAULT_WORKING_DIRECTORY",
            "default_working_directory",
        ),
    ] {
        if let Some(text) = optional_unicode(name)? {
            value[field] = text.into();
        }
    }
    for (name, field) in [
        ("A13N_ENVD_BROWSER_MODE", "mode"),
        ("A13N_ENVD_BROWSER_CHANNEL", "channel"),
        ("A13N_ENVD_BROWSER_EXECUTABLE", "executable"),
        ("A13N_ENVD_BROWSER_PROFILE_DIR", "profile_dir"),
        ("A13N_ENVD_BROWSER_CDP_URL", "cdp_url"),
    ] {
        if let Some(text) = optional_unicode(name)? {
            set_config_field(value, &["browser", field], text.into());
        }
    }
    if let Some(bind) = optional_unicode("A13N_ENVD_HEALTH_BIND")? {
        set_config_field(value, &["health", "bind"], bind.into());
    }
    for (name, path) in [
        ("A13N_ENVD_HEALTH_ENABLED", &["health", "enabled"][..]),
        ("A13N_ENVD_ALLOW_SUDO", &["execution", "allow_sudo"][..]),
        (
            "A13N_ENVD_DIRECTORY_DISCOVERY",
            &["directory_discovery"][..],
        ),
        ("A13N_ENVD_FULL_CONTROL", &["full_control"][..]),
        ("A13N_ENVD_COMPUTER_USE", &["computer_use"][..]),
    ] {
        if let Some(text) = optional_unicode(name)? {
            set_config_field(value, path, parse_bool(&text, name)?.into());
        }
    }
    for (name, path) in [
        ("A13N_ENVD_EXECUTION_UID", &["execution", "uid"][..]),
        ("A13N_ENVD_EXECUTION_GID", &["execution", "gid"][..]),
        ("A13N_ENVD_IDLE_TIMEOUT_MS", &["idle_timeout_ms"][..]),
        (
            "A13N_ENVD_VM_STARTUP_TIMEOUT_MS",
            &["vm_startup_timeout_ms"][..],
        ),
        (
            "A13N_ENVD_COMPUTER_USE_PERMISSION_TIMEOUT_MS",
            &["computer_use_permission_timeout_ms"][..],
        ),
        ("A13N_ENVD_MAX_LIFETIME_MS", &["max_lifetime_ms"][..]),
    ] {
        if let Some(text) = optional_unicode(name)? {
            let number: u64 = text
                .parse()
                .map_err(|_| ConfigError::new(format!("{name} must be an unsigned integer")))?;
            set_config_field(value, path, number.into());
        }
    }
    Ok(())
}

fn set_config_field(value: &mut serde_json::Value, path: &[&str], field: serde_json::Value) {
    let mut target = value;
    for key in path {
        target = &mut target[*key];
    }
    *target = field;
}

fn default_limits() -> DaemonLimits {
    DaemonLimits {
        max_device_spool_bytes: 16 * 1024 * 1024 * 1024,
        max_device_spool_objects: 65_536,
        max_device_staged_file_bytes: 32 * 1024 * 1024 * 1024,
        max_device_staged_file_objects: 2048,
        max_device_concurrent_operations: 512,
        max_device_processes: 512,
        max_device_operation_records: 65_536,
        max_device_process_records: 4096,
        max_device_file_transfers: 128,
        max_device_file_transfer_records: 2048,
        max_sessions: 128,
        max_file_bytes: 8 * 1024 * 1024 * 1024,
        max_request_bytes: DEFAULT_MAX_REQUEST_BYTES,
        max_response_bytes: DEFAULT_MAX_RESPONSE_BYTES,
        max_concurrent_operations: DEFAULT_MAX_CONCURRENT_OPERATIONS,
        max_processes: 128,
        max_operation_duration_ms: 24 * 60 * 60 * 1000,
        max_output_preview_bytes: 2 * 1024 * 1024,
        max_output_bytes_per_stream: 128 * 1024 * 1024,
        max_spool_bytes: 4 * 1024 * 1024 * 1024,
        max_spool_objects: 16_384,
        max_operation_records: 16_384,
        operation_record_ttl_ms: 24 * 60 * 60 * 1000,
        max_process_records: 1024,
        max_transfer_frame_bytes: DEFAULT_MAX_TRANSFER_FRAME_BYTES,
        max_concurrent_file_transfers: DEFAULT_MAX_CONCURRENT_FILE_TRANSFERS,
        max_file_transfer_records: 512,
        file_transfer_record_ttl_ms: 24 * 60 * 60 * 1000,
        max_staged_file_bytes: 8 * 1024 * 1024 * 1024,
        max_staged_file_objects: 512,
        file_transfer_idle_ttl_ms: 10 * 60 * 1000,
        max_file_transfer_duration_ms: 2 * 60 * 60 * 1000,
    }
}

fn reject_unknown_environment_variables() -> Result<(), ConfigError> {
    for (name, _) in env::vars_os() {
        let Some(name) = name.to_str() else {
            continue;
        };
        if unknown_environment_variable(name) {
            return Err(ConfigError::new(format!(
                "unknown a13n-envd environment variable: {name}"
            )));
        }
    }
    Ok(())
}

fn unknown_environment_variable(name: &str) -> bool {
    #[cfg(windows)]
    let normalized = name.to_ascii_uppercase();
    #[cfg(windows)]
    let name = normalized.as_str();
    name.starts_with("A13N_ENVD_") && !KNOWN_ENVIRONMENT_VARIABLES.contains(&name)
}

fn required_unicode(name: &str) -> Result<String, ConfigError> {
    optional_unicode(name)?.ok_or_else(|| ConfigError::new(format!("{name} is required")))
}

fn optional_unicode(name: &str) -> Result<Option<String>, ConfigError> {
    env::var_os(name)
        .map(|value| {
            value
                .into_string()
                .map_err(|_| ConfigError::new(format!("{name} must be valid UTF-8")))
        })
        .transpose()
}

#[derive(Debug)]
pub(crate) struct ConfigError {
    message: String,
}

impl ConfigError {
    pub(crate) fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
        }
    }
}

impl fmt::Display for ConfigError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.message)
    }
}

impl Error for ConfigError {}

#[cfg(test)]
mod tests {
    #[test]
    fn keep_awake_defaults_to_active_for_both_pairing_commands_and_accepts_overrides() {
        use super::*;
        let dir = tempfile::tempdir().unwrap();
        let credential_file = dir.path().join("credential");
        fs::write(&credential_file, "test").unwrap();
        let launch = |service, flags: Vec<std::ffi::OsString>| {
            Config::for_connection(
                flags,
                ConnectionBootstrap {
                    service,
                    device_id: "device-test".into(),
                    name: None,
                    runtime_directory: dir.path().join("runtime"),
                    transport: ReverseWebSocketConfig {
                        endpoint: "wss://example.org".into(),
                        credential_file: credential_file.clone(),
                        tls_ca_file: None,
                    },
                },
            )
            .unwrap()
            .keep_awake
        };
        for service in [false, true] {
            assert_eq!(launch(service, vec![]), KeepAwakeMode::Active);
            assert_eq!(
                launch(service, vec!["--keep-awake".into(), "off".into()]),
                KeepAwakeMode::Off
            );
        }
        let mut file: FileConfig = serde_json::from_str(r#"{"keep_awake":"off"}"#).unwrap();
        StartupArguments::parse(["--keep-awake".into(), "active".into()])
            .unwrap()
            .apply(&mut file)
            .unwrap();
        assert_eq!(file.keep_awake, Some(KeepAwakeMode::Active));
        assert!(StartupArguments::parse(["--keep-awake".into(), "always".into()]).is_err());
        assert!(parse_config_json(br#"{"keep_awake":"always"}"#, "test").is_err());
    }

    #[test]
    fn installation_state_is_disjoint_and_requires_explicit_legacy_ownership() {
        use super::installation_state_path;
        let root = tempfile::tempdir().unwrap();
        let root = std::fs::canonicalize(root.path()).unwrap();
        let runtime = root.join("envd.state");
        let state = installation_state_path(&runtime, None).unwrap();
        assert_eq!(state, root.join("envd.state.state"));
        assert!(installation_state_path(&runtime, Some(&runtime)).is_err());
        assert!(installation_state_path(&runtime, Some(&runtime.join("nested"))).is_err());
        assert!(installation_state_path(&runtime, Some(&root)).is_err());
        assert!(!runtime.exists());

        let first = root.join("envd");
        let first_state = installation_state_path(&first, None).unwrap();
        let first_id = crate::runtime::installation_identity(&first_state).unwrap();
        let _first_runtime = crate::runtime::RuntimeState::prepare(&first).unwrap();
        let second = root.join("envd.blue");
        assert!(installation_state_path(&second, None).is_err());
        let second_state = root.join("envd.blue.state");
        let explicit = installation_state_path(&second, Some(&second_state)).unwrap();
        let second_id = crate::runtime::installation_identity(&explicit).unwrap();
        let _second_runtime = crate::runtime::RuntimeState::prepare(&second).unwrap();
        assert_ne!(first_id, second_id);
        assert_eq!(installation_state_path(&second, None).unwrap(), explicit);
        assert_eq!(
            crate::runtime::installation_identity(&first_state).unwrap(),
            first_id
        );
    }

    #[test]
    fn default_working_directory_checks_raw_path_before_canonicalizing() {
        use super::resolve_default_working_directory;
        assert!(std::path::Path::new(".").is_dir());
        assert!(resolve_default_working_directory(".".into()).is_err());
        let root = tempfile::tempdir().unwrap();
        let absent = root.path().join("not-created");
        assert_eq!(
            resolve_default_working_directory(absent.clone()).unwrap(),
            crate::device_path::from_native(&absent).unwrap()
        );
    }

    use std::{fs, time::SystemTime};

    use super::parse_reverse_websocket_config;

    #[cfg(windows)]
    #[test]
    fn windows_inherited_names_and_daemon_overrides_use_windows_rules() {
        for name in [
            "ProgramFiles(x86)",
            "CommonProgramFiles(x86)",
            "ProgramFiles(Arm)",
            "Path",
        ] {
            assert!(super::valid_inherited_environment_name(name));
        }
        for name in ["", "=C:", "invalid=name", "invalid\0name"] {
            assert!(!super::valid_inherited_environment_name(name));
        }
        assert!(!super::unknown_environment_variable("a13n_envd_name"));
        assert!(super::unknown_environment_variable("a13n_envd_typo"));
        assert!(crate::monitoring::otlp::environment_name(
            "otel_exporter_otlp_Headers"
        ));
        assert!(!crate::monitoring::otlp::environment_name(
            "otel_exporter_otlp_unrelated"
        ));
    }

    #[test]
    fn template_settings_share_defaults_and_validation() {
        let fixture: serde_json::Value =
            serde_json::from_str(include_str!("../tests/fixtures/template-settings.json")).unwrap();
        assert_eq!(
            serde_json::to_value(super::default_limits()).unwrap(),
            fixture["defaults"]
        );
        for case in fixture["cases"].as_array().unwrap() {
            let valid = serde_json::from_value::<super::DaemonLimits>(case["limits"].clone())
                .map(|limits| super::validate_limits(&limits).is_ok())
                .unwrap_or(false);
            assert_eq!(valid, case["valid"].as_bool().unwrap(), "{case}");
        }
    }

    #[test]
    fn startup_booleans_accept_only_explicit_values() {
        for value in ["0", "false"] {
            assert!(!super::parse_bool(value, "flag").unwrap());
        }
        for value in ["1", "true"] {
            assert!(super::parse_bool(value, "flag").unwrap());
        }
        for value in ["", "yes", "False", " true", "2"] {
            assert!(super::parse_bool(value, "flag").is_err());
        }
    }

    #[test]
    fn browser_options_validate_transport_policy_and_cli_precedence() {
        use super::{
            BrowserChannel, BrowserConfig, BrowserPolicy, FileConfig, HttpConfig,
            ReverseWebSocketConfig, StartupArguments, TransportConfig,
        };
        let root = tempfile::tempdir().unwrap();
        let profile_path = root.path().join("browser-profile");
        let websocket = TransportConfig::ReverseWebSocket(ReverseWebSocketConfig {
            endpoint: "ws://127.0.0.1/connect".to_owned(),
            credential_file: root.path().join("credential"),
            tls_ca_file: None,
        });
        let http = TransportConfig::Http(HttpConfig {
            bind: "127.0.0.1:8080".parse().unwrap(),
            credential_file: root.path().join("credential"),
            tls_certificate_file: None,
            tls_private_key_file: None,
        });
        let mut file: FileConfig = serde_json::from_value(serde_json::json!({
            "browser": { "mode": "attach", "channel": "chrome-beta", "executable": "relative" }
        }))
        .unwrap();
        assert!(file.browser.validate(&websocket, false).is_err());
        assert!(
            StartupArguments::parse(["--browser-executable".into(), "relative".into()]).is_err()
        );
        assert!(StartupArguments::parse(["--browser".into(), "enabled".into()]).is_err());
        assert!(StartupArguments::parse(["--browser-channel".into(), "firefox".into()]).is_err());
        assert!(StartupArguments::parse(["--browser-only".into()]).is_err());
        file.browser.executable = None;
        let args = StartupArguments::parse([
            "--browser".into(),
            "managed".into(),
            "--browser-profile-dir".into(),
            profile_path.clone().into_os_string(),
        ])
        .unwrap();
        args.apply(&mut file).unwrap();
        assert_eq!(file.browser.mode, BrowserPolicy::Managed);
        assert_eq!(file.browser.channel, BrowserChannel::ChromeBeta);
        assert_eq!(
            file.browser.profile_dir.as_deref(),
            Some(profile_path.as_path())
        );
        assert!(file.browser.validate(&websocket, false).is_ok());
        assert!(file.browser.validate(&websocket, true).is_err());
        assert!(file.browser.validate(&http, false).is_err());
        assert!(
            file.browser
                .validate(&TransportConfig::Stdio, false)
                .is_err()
        );
        assert!(
            BrowserConfig::default()
                .validate(&TransportConfig::Stdio, false)
                .is_ok()
        );
    }

    #[test]
    fn browser_cdp_url_requires_loopback_and_attach_policy() {
        use super::{BrowserConfig, BrowserPolicy, ReverseWebSocketConfig, TransportConfig};
        let transport = TransportConfig::ReverseWebSocket(ReverseWebSocketConfig {
            endpoint: "ws://127.0.0.1/connect".to_owned(),
            credential_file: "credential".into(),
            tls_ca_file: None,
        });
        let validate = |mode, url| {
            let config: BrowserConfig = serde_json::from_value(serde_json::json!({
                "mode": mode,
                "cdp_url": url,
            }))
            .unwrap();
            config.validate(&transport, false)
        };
        for url in [
            "http://127.0.0.1:9222",
            "http://[::1]:80/",
            "http://127.0.0.1:9222/json/version",
            "ws://localhost:9222/devtools/browser",
            "ws://127.0.0.1:9222/devtools/browser/a1b2c3d4-0000-0000-0000-123456789abc",
        ] {
            for mode in [BrowserPolicy::Attach, BrowserPolicy::Auto] {
                assert!(validate(mode, url).is_ok(), "{url}");
            }
            for mode in [BrowserPolicy::Off, BrowserPolicy::Managed] {
                assert!(validate(mode, url).is_err(), "{mode:?}: {url}");
            }
        }
        for url in [
            "https://127.0.0.1:9222",
            "wss://127.0.0.1:9222/devtools/browser",
            "http://127.0.0.2:9222",
            "http://192.0.2.1:9222",
            "http://[::ffff:127.0.0.1]:9222",
            "http://localhost.example:9222",
            "http://127.1:9222",
            "http://127.0.0.1",
            "http://127.0.0.1:0",
            "http://127.0.0.1:65536",
            "http://alice:password@127.0.0.1:9222",
            "http://@127.0.0.1:9222",
            "http://127.0.0.1:9222?",
            "http://127.0.0.1:9222/json/version?probe=1",
            "http://127.0.0.1:9222/#",
            "http://127.0.0.1:9222/json/list",
            "ws://127.0.0.1:9222/devtools/page/a1b2c3d4-0000-0000-0000-123456789abc",
            "ws://127.0.0.1:9222/devtools/browser/incomplete",
            "ws://127.0.0.1:9222/devtools/browser#",
        ] {
            assert!(validate(BrowserPolicy::Auto, url).is_err(), "{url}");
        }
    }

    #[test]
    fn browser_profile_must_not_overlap_the_runtime_directory() {
        use super::{BrowserConfig, BrowserPolicy};
        let root = tempfile::tempdir().unwrap();
        let runtime = root.path().join("runtime");
        let mut browser = BrowserConfig::default();
        for mode in [BrowserPolicy::Auto, BrowserPolicy::Managed] {
            browser.mode = mode;
            for path in [
                root.path().to_owned(),
                runtime.clone(),
                runtime.join("generation-0123456789abcdef0123456789abcdef"),
            ] {
                browser.profile_dir = Some(path);
                let error = browser.prepare_profile(&runtime).unwrap_err();
                assert!(error.to_string().contains("must not overlap"));
            }
        }
        assert!(!runtime.exists());
        browser.profile_dir = Some(root.path().join("profile"));
        browser.prepare_profile(&runtime).unwrap();
        #[cfg(unix)]
        {
            let alias = root.path().join("alias");
            std::os::unix::fs::symlink(&runtime, &alias).unwrap();
            browser.profile_dir = Some(alias.join("profile"));
            assert!(browser.prepare_profile(&runtime).is_err());

            let generation = runtime.join("generation-0123456789abcdef0123456789abcdef");
            let outside = root.path().join("outside");
            std::fs::create_dir(&generation).unwrap();
            std::fs::create_dir(&outside).unwrap();
            std::os::unix::fs::symlink(&outside, generation.join("escape")).unwrap();
            browser.profile_dir =
                Some(alias.join("generation-0123456789abcdef0123456789abcdef/escape/profile"));
            assert!(browser.prepare_profile(&runtime).is_err());
        }
    }

    #[cfg(any(target_os = "macos", windows))]
    #[test]
    fn first_start_compares_profile_paths_with_the_volumes_case_rules() {
        use super::{BrowserConfig, BrowserPolicy};
        let root = tempfile::tempdir().unwrap();
        let probe = root.path().join("Case-Probe");
        std::fs::create_dir(&probe).unwrap();
        let case_insensitive = root.path().join("case-probe").exists();
        let runtime = root.path().join("runtime");
        let mut browser = BrowserConfig {
            mode: BrowserPolicy::Managed,
            profile_dir: Some(root.path().join("Runtime/profile")),
            ..BrowserConfig::default()
        };
        assert!(!runtime.exists());
        assert_eq!(browser.prepare_profile(&runtime).is_err(), case_insensitive);
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn browser_is_incompatible_with_the_linux_managed_broker() {
        use super::{BrowserConfig, BrowserPolicy, Egress, Sandbox};
        let mut browser = BrowserConfig::default();
        let unrestricted = Sandbox::Disabled {};
        let restricted = Sandbox::Restricted {
            grants: vec![],
            full_disk_read: false,
        };
        for mode in [
            BrowserPolicy::Attach,
            BrowserPolicy::Auto,
            BrowserPolicy::Managed,
        ] {
            browser.mode = mode;
            for (sandbox, egress) in [
                (&unrestricted, Egress::Controlled {}),
                (&restricted, Egress::Controlled {}),
                (&unrestricted, Egress::Deny {}),
            ] {
                let error = browser.validate_execution(sandbox, egress).unwrap_err();
                assert!(error.to_string().contains("Linux managed broker"));
            }
            browser
                .validate_execution(&restricted, Egress::Deny {})
                .unwrap();
            browser
                .validate_execution(&unrestricted, Egress::Inherit {})
                .unwrap();
        }
        BrowserConfig::default()
            .validate_execution(&unrestricted, Egress::Controlled {})
            .unwrap();
    }

    #[test]
    fn startup_layers_merge_nested_fields_then_apply_cli() {
        use serde_json::json;
        let mut value = json!({
            "execution": {"uid":1000,"gid":1001,"allow_sudo":true},
            "limits": {"max_sessions":8, "max_processes":4},
            "trusted_executable_roots":["/bin"]
        });
        super::merge_config(
            &mut value,
            json!({
                "execution": {"allow_sudo":false},
                "limits": {"max_sessions":2},
                "trusted_executable_roots":["/usr/bin"]
            }),
        );
        super::set_config_field(&mut value, &["execution", "gid"], json!(1002));
        let mut file: super::FileConfig = serde_json::from_value(value).unwrap();
        assert_eq!(file.execution.uid, Some(1000));
        assert_eq!(file.execution.gid, Some(1002));
        assert_eq!(file.execution.allow_sudo, Some(false));
        assert_eq!(file.limits.max_sessions, 2);
        assert_eq!(file.limits.max_processes, 4);
        assert_eq!(
            file.trusted_executable_roots,
            [std::path::PathBuf::from("/usr/bin")]
        );
        super::StartupArguments::parse(
            ["--allow-sudo", "true", "--execution-gid", "1003"].map(Into::into),
        )
        .unwrap()
        .apply(&mut file)
        .unwrap();
        assert_eq!(file.execution.allow_sudo, Some(true));
        assert_eq!(file.execution.gid, Some(1003));
        assert_eq!(file.execution.uid, Some(1000));
    }

    #[test]
    fn json_environment_uses_the_strict_file_schema() {
        for text in [
            r#"[]"#,
            r#"null"#,
            r#"{"execution":{"allow_sudoo":false}}"#,
            r#"{"limits":{"max_sessions":"8"}}"#,
            r#"{"egress":{"enabled":1}}"#,
            r#"{"keep_awake":null}"#,
            r#"{"keep_awake":{"active":null}}"#,
            r#"{"keep_awake":"Active"}"#,
        ] {
            assert!(super::parse_config_json(text.as_bytes(), "environment").is_err());
        }
        let value =
            super::parse_config_json(br#"{"execution":{"allow_sudo":false}}"#, "environment")
                .unwrap();
        let file: super::FileConfig = serde_json::from_value(value).unwrap();
        assert_eq!(file.execution.allow_sudo, Some(false));
        assert!(file.execution.identity().unwrap().is_none());
        assert!(super::FileConfig::default().execution.allow_sudo().unwrap());
        assert!(!super::FileConfig::default().full_control.unwrap_or(false));
    }

    #[test]
    fn configured_search_roots_preserve_precedence_and_remove_duplicates() {
        let unique = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let directory = std::env::temp_dir().join(format!("a13n-envd-search-roots-{unique}"));
        let first = directory.join("z-first");
        let second = directory.join("a-second");
        fs::create_dir_all(&first).unwrap();
        fs::create_dir(&second).unwrap();
        let roots = vec![first.clone(), second.clone(), first.clone()];
        let mut profile = super::full_control_commands()
            .unwrap()
            .shell_profiles
            .remove(0);
        profile.executable_search_roots = roots.clone();
        let commands = super::prepare_command_config(roots, vec![profile])
            .unwrap()
            .unwrap();
        let expected = vec![
            first.canonicalize().unwrap(),
            second.canonicalize().unwrap(),
        ];
        assert_eq!(commands.trusted_executable_roots, expected);
        assert_eq!(commands.shell_profiles[0].executable_search_roots, expected);
        fs::remove_dir_all(directory).unwrap();
    }

    #[test]
    fn full_control_provides_a_native_shell_without_profile_configuration() {
        let commands = super::full_control_commands().unwrap();
        assert!(commands.full_control);
        assert_eq!(commands.shell_profiles.len(), 1);
        assert_eq!(commands.shell_profiles[0].profile_id, "default");
        assert!(commands.shell_profiles[0].native_executable.is_file());
        assert_eq!(
            commands.base_environment,
            super::inherited_command_environment()
        );
        assert!(
            commands
                .base_environment
                .keys()
                .all(|name| !super::reserved_environment_name(name))
        );
    }

    #[test]
    fn reverse_websocket_accepts_ws_and_wss_but_rejects_credential_bearing_urls() {
        let unique = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .expect("clock follows Unix epoch")
            .as_nanos();
        let directory = std::env::temp_dir().join(format!("a13n-envd-config-{unique}"));
        fs::create_dir(&directory).expect("creates fixture directory");
        let credential = directory.join("token");
        let ca = directory.join("ca.pem");
        fs::write(&credential, "token").expect("writes token fixture");
        fs::write(&ca, "certificate").expect("writes CA fixture");

        let plain = parse_reverse_websocket_config(
            "ws://127.0.0.1:8000/eip".to_owned(),
            credential.clone(),
            None,
        )
        .expect("ws endpoint is accepted");
        assert_eq!(plain.endpoint, "ws://127.0.0.1:8000/eip");
        let tls = parse_reverse_websocket_config(
            "wss://control.example/eip".to_owned(),
            credential.clone(),
            Some(ca),
        )
        .expect("wss endpoint is accepted");
        assert_eq!(tls.endpoint, "wss://control.example/eip");

        for endpoint in [
            "http://control.example/eip",
            "ws://token@control.example/eip",
            "wss://control.example/eip?token=secret",
            "wss://control.example/eip#fragment",
        ] {
            assert!(
                parse_reverse_websocket_config(endpoint.to_owned(), credential.clone(), None,)
                    .is_err(),
                "endpoint must be rejected: {endpoint}"
            );
        }
        let _ = fs::remove_dir_all(directory);
    }

    #[test]
    fn startup_arguments_reject_ambiguous_or_unbounded_configuration() {
        for args in [
            vec!["--default-working-directory"],
            vec!["--default-working-directory", "relative"],
            vec!["--name", "a", "--name", "b"],
            vec!["--unknown", "a"],
        ] {
            assert!(super::StartupArguments::parse(args.into_iter().map(Into::into)).is_err());
        }
        assert!(super::validate_identity(" device", "device_id").is_err());
        assert!(super::validate_presentation(Some("bad\nname"), "name", 256).is_err());
        assert!(super::validate_presentation(Some(&"a".repeat(257)), "name", 256).is_err());
    }
}
