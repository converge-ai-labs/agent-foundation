//! Locally selected Chromium endpoint and ownership of a managed browser child.
use std::{
    env, fs, io,
    net::{Ipv4Addr, Ipv6Addr},
    path::{Path, PathBuf},
    process::Stdio,
    time::Duration,
};

use bytes::Bytes;
use fs2::FileExt;
use futures_util::SinkExt;
use http_body_util::{BodyExt, Empty, Limited};
use hyper::{Request, StatusCode, client::conn::http1, header};
use hyper_util::rt::TokioIo;
use tokio::{
    io::AsyncReadExt,
    net::TcpStream,
    process::{Child, Command},
    time::timeout,
};
use tokio_tungstenite::{
    WebSocketStream, client_async_with_config,
    tungstenite::{Message, protocol::WebSocketConfig},
};

use super::tunnel;
use crate::eip::{BrowserChannel as Channel, BrowserReason as Reason};

const ENDPOINT_FILE: &str = "DevToolsActivePort";
const ENDPOINT_FILE_LIMIT: u64 = 256;
const VERSION_BODY_LIMIT: usize = 64 * 1024;
const TCP_TIMEOUT: Duration = Duration::from_secs(3);
pub(super) const APPROVAL_TIMEOUT: Duration = Duration::from_secs(120);
pub(super) const LAUNCH_TIMEOUT: Duration = Duration::from_secs(20);
const RECHECK_DELAY: Duration = Duration::from_millis(150);
const PROFILE_MARKER: &str = ".a13n-envd-browser";
const PROFILE_VERSION: &[u8] = b"a13n-envd managed browser profile v1\n";

pub(super) type Socket = WebSocketStream<TcpStream>;

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct Endpoint {
    port: u16,
    path: String,
}

impl Endpoint {
    fn parse(contents: &str) -> Option<Self> {
        let mut lines = contents.lines();
        let digits = lines.next()?;
        if !digits.bytes().all(|byte| byte.is_ascii_digit()) {
            return None;
        }
        let port = digits.parse().ok().filter(|port| *port != 0)?;
        let path = lines.next()?;
        if lines.next().is_some() || !browser_path(path) {
            return None;
        }
        Some(Self {
            port,
            path: path.to_owned(),
        })
    }

    pub(super) async fn read(directory: &Path) -> Result<Self, Reason> {
        let path = directory.join(ENDPOINT_FILE);
        if tokio::fs::symlink_metadata(&path)
            .await
            .is_ok_and(|meta| !meta.is_file())
        {
            return Err(Reason::EndpointInvalid);
        }
        let mut open = tokio::fs::OpenOptions::new();
        open.read(true);
        #[cfg(unix)]
        open.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
        // Read at most one small record even if the file changes after open.
        let file = open.open(&path).await.map_err(|error| {
            if error.kind() == io::ErrorKind::NotFound {
                Reason::NoEndpoint
            } else {
                Reason::EndpointUnreadable
            }
        })?;
        if !file
            .metadata()
            .await
            .map_err(|_| Reason::EndpointUnreadable)?
            .is_file()
        {
            return Err(Reason::EndpointInvalid);
        }
        let mut raw = Vec::new();
        file.take(ENDPOINT_FILE_LIMIT + 1)
            .read_to_end(&mut raw)
            .await
            .map_err(|_| Reason::EndpointUnreadable)?;
        if raw.len() as u64 > ENDPOINT_FILE_LIMIT {
            return Err(Reason::EndpointInvalid);
        }
        std::str::from_utf8(&raw)
            .ok()
            .and_then(Self::parse)
            .ok_or(Reason::EndpointInvalid)
    }

    pub(super) async fn tcp(&self, allow_ipv6: bool) -> Result<TcpStream, Reason> {
        let host = if allow_ipv6 {
            Loopback::Either
        } else {
            Loopback::V4
        };
        host.connect(self.port).await
    }

    pub(super) async fn upgrade(
        &self,
        stream: TcpStream,
        deadline: Duration,
        attachment: bool,
    ) -> Result<Socket, Reason> {
        let address = stream
            .peer_addr()
            .map_err(|_| Reason::LocalConnectionFailed)?;
        let url = format!("ws://{address}{}", self.path);
        let config = WebSocketConfig::default()
            .max_message_size(Some(tunnel::MESSAGE_LIMIT))
            .max_frame_size(Some(tunnel::MESSAGE_LIMIT))
            .max_write_buffer_size(tunnel::MESSAGE_LIMIT + 1024 * 1024);
        match timeout(
            deadline,
            client_async_with_config(url, stream, Some(config)),
        )
        .await
        {
            Ok(Ok((socket, _))) => Ok(socket),
            Ok(Err(tokio_tungstenite::tungstenite::Error::Http(response)))
                if attachment && response.status() == 403 =>
            {
                Err(Reason::ApprovalRejected)
            }
            Ok(Err(_)) => Err(Reason::LocalConnectionFailed),
            Err(_) if attachment => Err(Reason::ApprovalTimeout),
            Err(_) => Err(Reason::Timeout),
        }
    }
}

#[derive(Clone, Copy)]
enum Loopback {
    V4,
    V6,
    Either,
}

impl Loopback {
    async fn connect(self, port: u16) -> Result<TcpStream, Reason> {
        if !matches!(self, Self::V6) {
            match timeout(TCP_TIMEOUT, TcpStream::connect((Ipv4Addr::LOCALHOST, port))).await {
                Ok(Ok(tcp)) => return Ok(tcp),
                Ok(Err(error)) if error.kind() == io::ErrorKind::ConnectionRefused => {
                    if matches!(self, Self::V4) {
                        return Err(Reason::NoListener);
                    }
                }
                Ok(Err(_)) => return Err(Reason::LocalConnectionFailed),
                Err(_) => return Err(Reason::Timeout),
            }
        }
        match timeout(TCP_TIMEOUT, TcpStream::connect((Ipv6Addr::LOCALHOST, port))).await {
            Ok(Ok(tcp)) => Ok(tcp),
            Ok(Err(error)) if error.kind() == io::ErrorKind::ConnectionRefused => {
                Err(Reason::NoListener)
            }
            Ok(Err(error)) if matches!(self, Self::Either) && ipv6_unavailable(&error) => {
                Err(Reason::NoListener)
            }
            Ok(Err(_)) => Err(Reason::LocalConnectionFailed),
            Err(_) => Err(Reason::Timeout),
        }
    }
}

/// Parsed operator endpoint. Its host cannot refer to DNS or a non-loopback address.
pub(crate) struct CdpUrl {
    host: Loopback,
    port: u16,
    // An HTTP origin has no browser path until /json/version returns one.
    path: Option<String>,
}

impl CdpUrl {
    pub(crate) fn parse(value: &str) -> Option<Self> {
        let (scheme, rest) = value.split_once("://")?;
        let end = rest.find('/').unwrap_or(rest.len());
        let (authority, path) = rest.split_at(end);
        let (host, port) = authority.rsplit_once(':')?;
        let host = match host {
            "127.0.0.1" => Loopback::V4,
            "[::1]" => Loopback::V6,
            "localhost" => Loopback::Either,
            _ => return None,
        };
        if !port.bytes().all(|byte| byte.is_ascii_digit()) {
            return None;
        }
        let port = port.parse().ok().filter(|port| *port != 0)?;
        let path = match scheme {
            "http" if matches!(path, "" | "/" | "/json/version") => None,
            "ws" if browser_path(path) => Some(path.to_owned()),
            _ => return None,
        };
        Some(Self { host, port, path })
    }

    pub(super) async fn attach_tcp(self) -> Result<(Endpoint, TcpStream), Reason> {
        let stream = match self.host.connect(self.port).await {
            Err(Reason::NoListener) => {
                tokio::time::sleep(RECHECK_DELAY).await;
                self.host.connect(self.port).await?
            }
            result => result?,
        };
        if let Some(path) = self.path {
            return Ok((
                Endpoint {
                    port: self.port,
                    path,
                },
                stream,
            ));
        }

        let websocket = timeout(TCP_TIMEOUT, discover_websocket(stream))
            .await
            .map_err(|_| Reason::Timeout)??;
        let websocket = Self::parse(&websocket).ok_or(Reason::EndpointInvalid)?;
        let path = websocket
            .path
            .filter(|_| websocket.port == self.port)
            .ok_or(Reason::EndpointInvalid)?;
        // A listener already answered discovery. Refusal on a subsequent dial is a
        // connection failure, not permission to launch a managed browser.
        let stream = websocket
            .host
            .connect(websocket.port)
            .await
            .map_err(|reason| {
                if reason == Reason::NoListener {
                    Reason::LocalConnectionFailed
                } else {
                    reason
                }
            })?;
        Ok((
            Endpoint {
                port: self.port,
                path,
            },
            stream,
        ))
    }
}

async fn discover_websocket(stream: TcpStream) -> Result<String, Reason> {
    #[derive(serde::Deserialize)]
    struct Version {
        #[serde(rename = "webSocketDebuggerUrl")]
        websocket: String,
    }

    let address = stream
        .peer_addr()
        .map_err(|_| Reason::LocalConnectionFailed)?;
    let (mut sender, connection) = http1::handshake(TokioIo::new(stream))
        .await
        .map_err(|_| Reason::LocalConnectionFailed)?;
    let request = async move {
        let request = Request::get("/json/version")
            .header(header::HOST, address.to_string())
            .header(header::ACCEPT_ENCODING, "identity")
            .header(header::CONNECTION, "close")
            .body(Empty::<Bytes>::new())
            .expect("valid discovery request");
        let response = sender
            .send_request(request)
            .await
            .map_err(|_| Reason::LocalConnectionFailed)?;
        match response.status() {
            StatusCode::OK => (),
            StatusCode::FORBIDDEN => return Err(Reason::ApprovalRejected),
            _ => return Err(Reason::EndpointInvalid),
        }
        let body = Limited::new(response.into_body(), VERSION_BODY_LIMIT)
            .collect()
            .await
            .map_err(|_| Reason::EndpointInvalid)?;
        serde_json::from_slice::<Version>(&body.to_bytes())
            .map(|version| version.websocket)
            .map_err(|_| Reason::EndpointInvalid)
    };
    // Drive HTTP on this future so cancellation or timeout also closes the socket.
    // If the connection completes first, the request observes its final result.
    tokio::pin!(request);
    tokio::select! {
        biased;
        result = &mut request => result,
        _ = connection => request.await,
    }
}

fn ipv6_unavailable(error: &io::Error) -> bool {
    if matches!(
        error.kind(),
        io::ErrorKind::Unsupported | io::ErrorKind::AddrNotAvailable
    ) {
        return true;
    }
    #[cfg(unix)]
    let unsupported = Some(libc::EAFNOSUPPORT);
    #[cfg(windows)]
    let unsupported = Some(windows_sys::Win32::Networking::WinSock::WSAEAFNOSUPPORT);
    #[cfg(not(any(unix, windows)))]
    let unsupported = None;
    error.raw_os_error().is_some() && error.raw_os_error() == unsupported
}

fn browser_path(path: &str) -> bool {
    path == "/devtools/browser"
        || path
            .strip_prefix("/devtools/browser/")
            .is_some_and(valid_uuid)
}

fn valid_uuid(value: &str) -> bool {
    value.len() == 36
        && value.bytes().enumerate().all(|(index, byte)| {
            if matches!(index, 8 | 13 | 18 | 23) {
                byte == b'-'
            } else {
                byte.is_ascii_hexdigit()
            }
        })
}

pub(super) async fn attach_tcp(directories: &[PathBuf]) -> Result<(Endpoint, TcpStream), Reason> {
    let mut absent = Reason::NoEndpoint;
    for directory in directories {
        match attach_root(directory).await {
            Err(Reason::NoEndpoint) => (),
            Err(Reason::NoListener) => absent = Reason::NoListener,
            result => return result,
        }
    }
    Err(absent)
}

async fn attach_root(directory: &Path) -> Result<(Endpoint, TcpStream), Reason> {
    let first = Endpoint::read(directory).await?;
    match first.tcp(true).await {
        Ok(stream) => Ok((first, stream)),
        Err(Reason::NoListener) => {
            tokio::time::sleep(RECHECK_DELAY).await;
            // A stale record may be replaced during browser startup.
            let second = Endpoint::read(directory).await.map_err(|reason| {
                if reason == Reason::NoEndpoint {
                    Reason::NoListener
                } else {
                    reason
                }
            })?;
            second.tcp(true).await.map(|stream| (second, stream))
        }
        Err(reason) => Err(reason),
    }
}

pub(crate) const fn channel_name(channel: Channel) -> &'static str {
    match channel {
        Channel::Chrome => "chrome",
        Channel::ChromeBeta => "chrome-beta",
        Channel::ChromeDev => "chrome-dev",
        Channel::ChromeCanary => "chrome-canary",
        Channel::Chromium => "chromium",
        Channel::Edge => "edge",
        Channel::Brave => "brave",
    }
}

const CHANNELS: [Channel; 7] = [
    Channel::Chrome,
    Channel::ChromeBeta,
    Channel::ChromeDev,
    Channel::ChromeCanary,
    Channel::Chromium,
    Channel::Edge,
    Channel::Brave,
];

fn absolute_env(name: &str) -> Option<PathBuf> {
    env::var_os(name)
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
}

#[cfg(target_os = "linux")]
fn chrome_channel(channel: Channel) -> bool {
    matches!(
        channel,
        Channel::Chrome
            | Channel::ChromeBeta
            | Channel::ChromeDev
            | Channel::ChromeCanary
            | Channel::Chromium
    )
}

#[cfg(target_os = "linux")]
fn user_data_override(channel: Channel) -> Option<PathBuf> {
    chrome_channel(channel)
        .then(|| env::var_os("CHROME_USER_DATA_DIR").map(PathBuf::from))
        .flatten()
}

#[cfg(target_os = "linux")]
fn explicit_root(path: PathBuf) -> Option<PathBuf> {
    std::path::absolute(path).ok()
}

pub(super) fn user_data_roots(channel: Channel) -> Vec<PathBuf> {
    #[cfg(target_os = "linux")]
    if let Some(path) = user_data_override(channel) {
        return explicit_root(path).into_iter().collect();
    }
    standard_user_data_roots(channel)
}

#[cfg(target_os = "linux")]
fn linux_user_data_roots(
    channel: Channel,
    config: Option<PathBuf>,
    home: Option<PathBuf>,
) -> Vec<PathBuf> {
    let (directory, packages): (&str, &[&str]) = match channel {
        Channel::Chrome => (
            "google-chrome",
            &[".var/app/com.google.Chrome/config/google-chrome"],
        ),
        Channel::ChromeBeta => ("google-chrome-beta", &[]),
        Channel::ChromeDev => ("google-chrome-unstable", &[]),
        Channel::ChromeCanary => ("google-chrome-canary", &[]),
        Channel::Chromium => (
            "chromium",
            &[
                "snap/chromium/common/chromium",
                ".var/app/org.chromium.Chromium/config/chromium",
            ],
        ),
        Channel::Edge => (
            "microsoft-edge",
            &[".var/app/com.microsoft.Edge/config/microsoft-edge"],
        ),
        Channel::Brave => (
            "BraveSoftware/Brave-Browser",
            &[
                "snap/brave/current/.config/BraveSoftware/Brave-Browser",
                ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser",
            ],
        ),
    };
    let base = config.or_else(|| home.as_ref().map(|home| home.join(".config")));
    let mut roots: Vec<_> = base.into_iter().map(|base| base.join(directory)).collect();
    if let Some(home) = home {
        for relative in packages {
            let path = home.join(relative);
            if !roots.contains(&path) {
                roots.push(path);
            }
        }
    }
    roots
}

#[cfg(target_os = "linux")]
fn standard_user_data_roots(channel: Channel) -> Vec<PathBuf> {
    let config = chrome_channel(channel)
        .then(|| absolute_env("CHROME_CONFIG_HOME"))
        .flatten()
        .or_else(|| absolute_env("XDG_CONFIG_HOME"));
    linux_user_data_roots(channel, config, home())
}

#[cfg(not(target_os = "linux"))]
fn standard_user_data_roots(channel: Channel) -> Vec<PathBuf> {
    native_user_data_root(channel).into_iter().collect()
}

#[cfg(not(target_os = "linux"))]
fn native_user_data_root(channel: Channel) -> Option<PathBuf> {
    #[cfg(target_os = "macos")]
    {
        let base = home()?.join("Library/Application Support");
        Some(base.join(match channel {
            Channel::Chrome => "Google/Chrome",
            Channel::ChromeBeta => "Google/Chrome Beta",
            Channel::ChromeDev => "Google/Chrome Dev",
            Channel::ChromeCanary => "Google/Chrome Canary",
            Channel::Chromium => "Chromium",
            Channel::Edge => "Microsoft Edge",
            Channel::Brave => "BraveSoftware/Brave-Browser",
        }))
    }
    #[cfg(windows)]
    {
        Some(
            absolute_env("LOCALAPPDATA")?
                .join(match channel {
                    Channel::Chrome => "Google/Chrome",
                    Channel::ChromeBeta => "Google/Chrome Beta",
                    Channel::ChromeDev => "Google/Chrome Dev",
                    Channel::ChromeCanary => "Google/Chrome SxS",
                    Channel::Chromium => "Chromium",
                    Channel::Edge => "Microsoft/Edge",
                    Channel::Brave => "BraveSoftware/Brave-Browser",
                })
                .join("User Data"),
        )
    }
    #[cfg(not(any(target_os = "linux", target_os = "macos", windows)))]
    {
        let _ = channel;
        None
    }
}

#[cfg(any(target_os = "linux", target_os = "macos"))]
fn home() -> Option<PathBuf> {
    absolute_env("HOME").or_else(env::home_dir)
}

fn executable(channel: Channel, override_path: Option<&Path>) -> Option<PathBuf> {
    if let Some(path) = override_path {
        return path.is_file().then(|| path.to_owned());
    }
    #[cfg(target_os = "linux")]
    {
        let names: &[&str] = match channel {
            Channel::Chrome => &["google-chrome-stable", "google-chrome"],
            Channel::ChromeBeta => &["google-chrome-beta"],
            Channel::ChromeDev => &["google-chrome-unstable"],
            Channel::ChromeCanary => &["google-chrome-canary"],
            Channel::Chromium => &["chromium", "chromium-browser"],
            Channel::Edge => &["microsoft-edge-stable", "microsoft-edge"],
            Channel::Brave => &["brave-browser", "brave-browser-stable", "brave"],
        };
        let path = env::var_os("PATH").unwrap_or_default();
        env::split_paths(&path)
            .filter(|path| path.is_absolute())
            .chain([PathBuf::from("/usr/bin"), PathBuf::from("/usr/local/bin")])
            .flat_map(|dir| names.iter().map(move |name| dir.join(name)))
            .find(|path| {
                use std::os::unix::fs::PermissionsExt;
                path.metadata().is_ok_and(|metadata| {
                    metadata.is_file() && metadata.permissions().mode() & 0o111 != 0
                })
            })
    }
    #[cfg(target_os = "macos")]
    {
        let name = match channel {
            Channel::Chrome => "Google Chrome",
            Channel::ChromeBeta => "Google Chrome Beta",
            Channel::ChromeDev => "Google Chrome Dev",
            Channel::ChromeCanary => "Google Chrome Canary",
            Channel::Chromium => "Chromium",
            Channel::Edge => "Microsoft Edge",
            Channel::Brave => "Brave Browser",
        };
        std::iter::once(PathBuf::from("/Applications"))
            .chain(home().map(|home| home.join("Applications")))
            .map(|dir| dir.join(format!("{name}.app/Contents/MacOS/{name}")))
            .find(|path| path.is_file())
    }
    #[cfg(windows)]
    {
        let relative = match channel {
            Channel::Chrome => "Google/Chrome/Application/chrome.exe",
            Channel::ChromeBeta => "Google/Chrome Beta/Application/chrome.exe",
            Channel::ChromeDev => "Google/Chrome Dev/Application/chrome.exe",
            Channel::ChromeCanary => "Google/Chrome SxS/Application/chrome.exe",
            Channel::Chromium => "Chromium/Application/chrome.exe",
            Channel::Edge => "Microsoft/Edge/Application/msedge.exe",
            Channel::Brave => "BraveSoftware/Brave-Browser/Application/brave.exe",
        };
        ["ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"]
            .into_iter()
            .filter_map(absolute_env)
            .map(|dir| dir.join(relative))
            .find(|path| path.is_file())
    }
    #[cfg(not(any(target_os = "linux", target_os = "macos", windows)))]
    {
        let _ = channel;
        None
    }
}

pub(super) struct Launch {
    path: PathBuf,
    executable: PathBuf,
    // Held for the full lifetime of the owned child, including disconnects.
    owner: ProfileLock,
}

impl Launch {
    pub(super) fn prepare(
        channel: Channel,
        override_path: Option<&Path>,
        profile: &Path,
    ) -> Result<Self, Reason> {
        let executable = executable(channel, override_path).ok_or(Reason::ExecutableNotFound)?;
        let roots = CHANNELS.into_iter().flat_map(standard_user_data_roots);
        #[cfg(target_os = "linux")]
        let roots = roots.chain(user_data_override(Channel::Chrome).and_then(explicit_root));
        let roots: Vec<_> = roots.collect();
        let (path, owner) =
            lock_profile(profile, &roots).map_err(|_| Reason::ProfileUnavailable)?;
        Ok(Self {
            path,
            executable,
            owner,
        })
    }

    pub(super) async fn spawn(self, stale: Option<Endpoint>) -> Result<Managed, Reason> {
        let mut user_data_dir = std::ffi::OsString::from("--user-data-dir=");
        #[cfg(windows)]
        user_data_dir.push(crate::windows_path::ordinary_path(&self.path).as_os_str());
        #[cfg(not(windows))]
        user_data_dir.push(&self.path);
        let mut command = Command::new(self.executable);
        command
            .arg(user_data_dir)
            .args([
                "--remote-debugging-address=127.0.0.1",
                "--remote-debugging-port=0",
                "--no-first-run",
                "--no-default-browser-check",
                "about:blank",
            ])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .kill_on_drop(true);
        let (child, group) = spawn_owned(&mut command)
            .await
            .map_err(|_| Reason::LaunchFailed)?;
        Ok(Managed {
            child,
            group,
            path: self.path,
            endpoint: None,
            stale,
            _owner: self.owner,
        })
    }

    pub(super) fn path(&self) -> &Path {
        &self.path
    }
}

struct ProfileLock(fs::File);

impl Drop for ProfileLock {
    fn drop(&mut self) {
        // A concurrent subprocess fork can briefly hold a duplicate descriptor
        // until exec; explicitly release the lock once our browser owner is done.
        let _ = FileExt::unlock(&self.0);
    }
}

fn lock_profile(path: &Path, personal_roots: &[PathBuf]) -> io::Result<(PathBuf, ProfileLock)> {
    use std::io::{Read, Write};
    let invalid = || io::Error::new(io::ErrorKind::InvalidInput, "not an envd managed profile");
    let ensure_separate = |path: &Path| {
        for root in personal_roots {
            // An unresolved alias may lead into the proposed profile. Require
            // a resolved path instead of comparing the alias lexically.
            let root = crate::config::canonical_prospective_path(root).map_err(io::Error::other)?;
            if path.starts_with(&root) || root.starts_with(path) {
                return Err(invalid());
            }
        }
        Ok(())
    };
    if fs::symlink_metadata(path).is_ok_and(|meta| !meta.is_dir()) {
        return Err(invalid());
    }
    let path = crate::config::canonical_prospective_path(path).map_err(io::Error::other)?;
    ensure_separate(&path)?;
    fs::create_dir_all(&path)?;
    // Once the path exists, canonicalization can resolve aliases that depend
    // on filesystem case or normalization rules. Check before marking it owned.
    let path = fs::canonicalize(path)?;
    ensure_separate(&path)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // SAFETY: geteuid has no preconditions and does not access Rust memory.
        if path.metadata()?.uid() != unsafe { libc::geteuid() } {
            return Err(invalid());
        }
    }
    let marker = path.join(PROFILE_MARKER);
    if !marker.exists() && fs::read_dir(&path)?.next().is_some() {
        return Err(invalid());
    }
    let mut open = fs::OpenOptions::new();
    open.read(true).write(true).create(true).truncate(false);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.mode(0o600)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    if fs::symlink_metadata(&marker).is_ok_and(|meta| !meta.is_file()) {
        return Err(invalid());
    }
    let mut owner = open.open(&marker)?;
    if !owner.metadata()?.is_file() {
        return Err(invalid());
    }
    FileExt::try_lock_exclusive(&owner)?;
    let mut version = Vec::new();
    (&owner)
        .take((PROFILE_VERSION.len() + 1) as u64)
        .read_to_end(&mut version)?;
    if version.is_empty() {
        for entry in fs::read_dir(&path)? {
            if entry?.file_name() != PROFILE_MARKER {
                return Err(invalid());
            }
        }
        crate::runtime::protect_directory(&path).map_err(io::Error::other)?;
        owner.write_all(PROFILE_VERSION)?;
        owner.sync_all()?;
    } else if version != PROFILE_VERSION {
        return Err(invalid());
    }
    Ok((path, ProfileLock(owner)))
}

pub(super) struct Managed {
    // Kill the group before dropping Child (which allows its PID to be reaped).
    group: ProcessGroup,
    child: Child,
    pub(super) path: PathBuf,
    pub(super) endpoint: Option<Endpoint>,
    pub(super) stale: Option<Endpoint>,
    _owner: ProfileLock,
}

impl Managed {
    pub(super) fn running(&mut self) -> bool {
        self.group.running(&mut self.child)
    }

    pub(super) async fn stop(mut self) -> bool {
        let mut requested = false;
        // Send Browser.close only to the exact endpoint discovered for this owned child.
        // Never resolve another DevToolsActivePort during shutdown.
        if self.running()
            && let Some(endpoint) = &self.endpoint
        {
            requested = matches!(
                timeout(Duration::from_secs(1), async {
                    let stream = endpoint.tcp(false).await?;
                    let mut socket = endpoint
                        .upgrade(stream, Duration::from_secs(1), false)
                        .await?;
                    socket
                        .send(Message::text(r#"{"id":1,"method":"Browser.close"}"#))
                        .await
                        .map_err(|_| Reason::LocalConnectionFailed)
                })
                .await,
                Ok(Ok(()))
            );
        }
        #[cfg(unix)]
        if !requested {
            requested = self.group.signal(libc::SIGTERM);
        }
        if requested {
            let _ = timeout(Duration::from_secs(3), async {
                while self.running() {
                    tokio::time::sleep(Duration::from_millis(25)).await;
                }
            })
            .await;
        }
        self.group.finish(&mut self.child).await
    }
}

#[cfg(unix)]
struct ProcessGroup(Option<libc::pid_t>);

#[cfg(unix)]
impl ProcessGroup {
    fn running(&mut self, _child: &mut Child) -> bool {
        let Some(pid) = self.0 else {
            return false;
        };
        // Observe exit without reaping: the unreaped leader reserves this group ID,
        // even if an executable wrapper exits before its browser descendants.
        let mut info: libc::siginfo_t = unsafe { std::mem::zeroed() };
        // SAFETY: info points to writable siginfo_t storage and pid is our own child.
        loop {
            if unsafe {
                libc::waitid(
                    libc::P_PID,
                    pid as libc::id_t,
                    &mut info,
                    libc::WEXITED | libc::WNOHANG | libc::WNOWAIT,
                )
            } == 0
            {
                return unsafe { info.si_pid() } == 0;
            }
            if io::Error::last_os_error().kind() != io::ErrorKind::Interrupted {
                self.0 = None;
                return false;
            }
        }
    }

    fn signal(&self, signal: libc::c_int) -> bool {
        self.0.is_some_and(|pid| {
            // SAFETY: the unreaped, positive child PID pins this dedicated process group.
            (unsafe { libc::kill(-pid, signal) }) == 0
        })
    }

    async fn finish(&mut self, child: &mut Child) -> bool {
        // Retire any wrapper descendants before permitting the group ID to be reused.
        let signaled = self.signal(libc::SIGKILL);
        self.0 = None;
        if !signaled {
            let _ = child.start_kill();
        }
        matches!(
            timeout(Duration::from_secs(1), child.wait()).await,
            Ok(Ok(_))
        )
    }
}

#[cfg(unix)]
impl Drop for ProcessGroup {
    fn drop(&mut self) {
        self.signal(libc::SIGKILL);
    }
}

#[cfg(windows)]
struct ProcessGroup(crate::windows_job::WindowsJob);

#[cfg(windows)]
impl ProcessGroup {
    fn running(&mut self, _child: &mut Child) -> bool {
        self.0.active_processes().is_ok_and(|count| count != 0)
    }

    async fn finish(&mut self, child: &mut Child) -> bool {
        let terminated = self.0.active_processes().is_ok_and(|count| count == 0)
            || self
                .0
                .terminate_and_wait(Duration::from_secs(1))
                .await
                .is_ok();
        terminated
            && matches!(
                timeout(Duration::from_secs(1), child.wait()).await,
                Ok(Ok(_))
            )
    }
}

#[cfg(not(any(unix, windows)))]
struct ProcessGroup;

#[cfg(not(any(unix, windows)))]
impl ProcessGroup {
    fn running(&mut self, child: &mut Child) -> bool {
        matches!(child.try_wait(), Ok(None))
    }
    async fn finish(&mut self, child: &mut Child) -> bool {
        matches!(
            timeout(Duration::from_secs(1), child.kill()).await,
            Ok(Ok(()))
        )
    }
}

async fn spawn_owned(command: &mut Command) -> io::Result<(Child, ProcessGroup)> {
    #[cfg(windows)]
    {
        let (child, job) = crate::windows_job::WindowsJob::spawn(command).await?;
        Ok((child, ProcessGroup(job)))
    }
    #[cfg(not(windows))]
    {
        #[cfg(unix)]
        command.process_group(0);
        let child = command.spawn()?;
        #[cfg(unix)]
        let group = ProcessGroup(child.id().map(|pid| pid as libc::pid_t));
        #[cfg(not(unix))]
        let group = ProcessGroup;
        Ok((child, group))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn endpoint_requires_a_port_and_exact_browser_path() {
        for path in [
            "/devtools/browser",
            "/devtools/browser/0B03A2FB-6224-42F2-9C24-770ADC41DE21",
        ] {
            assert!(Endpoint::parse(&format!("9222\r\n{path}\r\n")).is_some());
        }
        for input in [
            "0\n/devtools/browser",
            "65536\n/devtools/browser",
            "+22\n/devtools/browser",
            "9222\n/devtools/page/id",
            "9222\n/devtools/browser/..",
            "9222\n/devtools/browser?a",
            "9222\n/devtools/browser/%2F",
            "9222\n/devtools/browser\nextra",
            "9222\n/devtools/browser/#",
        ] {
            assert!(Endpoint::parse(input).is_none(), "{input}");
        }
    }

    #[tokio::test]
    async fn refused_candidate_takes_precedence_over_missing_candidates() {
        let root = tempfile::tempdir().unwrap();
        let stale = root.path().join("stale");
        let absent = root.path().join("absent");
        let socket = tokio::net::TcpSocket::new_v4().unwrap();
        socket.bind("127.0.0.1:0".parse().unwrap()).unwrap();
        fs::create_dir(&stale).unwrap();
        fs::write(
            stale.join(ENDPOINT_FILE),
            format!(
                "{}\n/devtools/browser\n",
                socket.local_addr().unwrap().port()
            ),
        )
        .unwrap();
        assert!(matches!(
            attach_tcp(&[absent.clone(), stale, absent]).await,
            Err(Reason::NoListener)
        ));
    }

    #[tokio::test]
    async fn approval_deadline_does_not_reclassify_a_live_listener_as_missing() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let endpoint = Endpoint {
            port: listener.local_addr().unwrap().port(),
            path: "/devtools/browser".to_owned(),
        };
        let client = endpoint.tcp(false).await.unwrap();
        let (server, _) = listener.accept().await.unwrap();
        assert!(matches!(
            endpoint.upgrade(client, Duration::ZERO, true).await,
            Err(Reason::ApprovalTimeout)
        ));
        drop(server);
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn stopping_managed_without_a_cdp_socket_terminates_the_owned_child() {
        use std::os::unix::fs::PermissionsExt;
        let root = tempfile::tempdir().unwrap();
        let executable = root.path().join("browser-fixture");
        fs::write(&executable, b"#!/bin/sh\nexec /bin/sleep 120\n").unwrap();
        fs::set_permissions(&executable, fs::Permissions::from_mode(0o700)).unwrap();
        let profile = root.path().join("managed");
        let launch = Launch::prepare(Channel::Chrome, Some(&executable), &profile).unwrap();
        let mut browser = launch.spawn(None).await.unwrap();
        assert!(browser.running());
        assert!(lock_profile(&profile, &[]).is_err());
        assert!(browser.stop().await);
        assert!(lock_profile(&profile, &[]).is_ok());
    }

    #[cfg(unix)]
    #[test]
    fn profile_admission_rejects_a_dangling_personal_alias_before_creating_its_target() {
        let root = tempfile::tempdir().unwrap();
        let personal = root.path().join("personal");
        let managed = root.path().join("managed");
        std::os::unix::fs::symlink("managed", &personal).unwrap();
        assert!(lock_profile(&managed, &[personal]).is_err());
        assert!(!managed.exists());
    }

    #[test]
    fn profile_admission_rejects_personal_data_and_locks_owned_profiles() {
        let root = tempfile::tempdir().unwrap();
        let personal = root.path().join("existing");
        fs::create_dir(&personal).unwrap();
        fs::write(personal.join("Preferences"), b"user data").unwrap();
        assert!(lock_profile(&personal, &[]).is_err());
        assert!(!personal.join(PROFILE_MARKER).exists());
        let managed = root.path().join("managed");
        let (_, first) = lock_profile(&managed, &[]).unwrap();
        assert!(lock_profile(&managed, &[]).is_err());
        drop(first);
        lock_profile(&managed, &[]).unwrap();
    }
}
