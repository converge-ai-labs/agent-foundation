//! File-content confinement without a mount namespace or bubblewrap.
//! Install only in a fresh worker, before threads and request handlers exist.
//! Landlock does not mediate chmod/chown/timestamps/xattrs or hide metadata.
use super::boundary::{Access, GrantSource, Sandbox};
use std::{
    fs::{File, OpenOptions},
    io,
    os::{
        fd::{AsRawFd, FromRawFd, OwnedFd},
        unix::fs::OpenOptionsExt,
    },
    path::Path,
    sync::atomic::{AtomicU32, Ordering},
};

const READ: u64 = (1 << 0) | (1 << 2) | (1 << 3); // EXECUTE, READ_FILE, READ_DIR
const WRITE_FILE: u64 = 1 << 1;
const TRUNCATE: u64 = 1 << 14;
// ABI 3 handles content, creation/removal, cross-directory rename/link, and truncation.
const HANDLED: u64 = (1 << 15) - 1;
const FILE_ACCESS: u64 = (1 << 0) | WRITE_FILE | (1 << 2) | TRUNCATE;
const RUNTIME_READ_PATHS: &[&str] = &[
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/etc/ld.so.cache",
    "/etc/localtime",
    "/etc/passwd",
    "/etc/group",
    "/etc/nsswitch.conf",
    "/etc/hosts",
    "/etc/resolv.conf",
    "/etc/ssl",
    "/etc/os-release",
    "/proc/cpuinfo",
    "/proc/meminfo",
    "/proc/stat",
    "/proc/uptime",
    "/run/a13n-envd/ca.pem",
];

static INSTALLED_ABI: AtomicU32 = AtomicU32::new(0);

#[repr(C)]
struct Ruleset {
    handled_access_fs: u64,
}

#[repr(C, packed)]
struct PathRule {
    allowed_access: u64,
    parent_fd: i32,
}

pub(crate) fn installed_abi() -> Option<u32> {
    match INSTALLED_ABI.load(Ordering::Relaxed) {
        0 => None,
        abi => Some(abi),
    }
}

/// The bootstrap owns only standard descriptors. Landlock does not revoke
/// authority from files opened before restrict_self, so discard inherited ones.
pub(crate) fn close_inherited_descriptors() -> io::Result<()> {
    if unsafe { libc::syscall(libc::SYS_close_range, 3_u32, u32::MAX, 0) } != 0 {
        return Err(failure("inherited descriptor cleanup"));
    }
    Ok(())
}

/// Landlock grants are additive: a broad runtime grant cannot have a secret
/// file subtracted from it. Reject such layouts instead of exposing bootstrap data.
pub(crate) fn validate_protected(protected: &[std::path::PathBuf]) -> io::Result<()> {
    use std::os::unix::fs::MetadataExt;
    let protected = protected
        .iter()
        .map(|path| match std::fs::canonicalize(path) {
            Ok(path) => Ok(path),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(path.clone()),
            Err(error) => Err(error),
        })
        .collect::<io::Result<Vec<_>>>()?;
    let executable = std::env::current_exe()?;
    for path in RUNTIME_READ_PATHS
        .iter()
        .map(Path::new)
        .chain(std::iter::once(executable.as_path()))
    {
        let runtime = match std::fs::canonicalize(path) {
            Ok(path) => path,
            Err(error) if error.kind() == io::ErrorKind::NotFound => continue,
            Err(error) => return Err(error),
        };
        if protected
            .iter()
            .any(|path| path.starts_with(&runtime) || runtime.starts_with(path))
        {
            return Err(io::Error::other(
                "Landlock runtime grant overlaps protected bootstrap state",
            ));
        }
    }
    for path in protected {
        let metadata = match std::fs::metadata(path) {
            Ok(metadata) => metadata,
            Err(error) if error.kind() == io::ErrorKind::NotFound => continue,
            Err(error) => return Err(error),
        };
        if metadata.is_file() && metadata.nlink() > 1 {
            return Err(io::Error::other(
                "Landlock protected bootstrap file has extra hardlinks",
            ));
        }
    }
    Ok(())
}

fn require_abi(abi: u32) -> io::Result<u32> {
    if abi < 3 {
        return Err(io::Error::new(
            io::ErrorKind::Unsupported,
            format!("filesystem Sandbox requires Landlock ABI 3 or newer; found ABI {abi}"),
        ));
    }
    Ok(abi)
}

fn failure(stage: &str) -> io::Error {
    io::Error::new(
        io::ErrorKind::Unsupported,
        format!("Landlock {stage} failed: {}", io::Error::last_os_error()),
    )
}

/// A successful ABI query alone is insufficient: the provider's seccomp/LSM
/// configuration must also permit rule creation and restrict_self.
pub(crate) fn install(
    sandbox: &Sandbox,
    sources: &[GrantSource],
    state: Option<&Path>,
) -> io::Result<u32> {
    let Sandbox::Filesystem { grants } = sandbox else {
        return Err(io::Error::other("Landlock requires filesystem Sandbox"));
    };
    if sources.len() != grants.len() {
        return Err(io::Error::other("missing Landlock grant identities"));
    }
    let abi = unsafe { libc::syscall(libc::SYS_landlock_create_ruleset, 0, 0, 1) };
    if abi < 0 {
        return Err(failure("ABI query"));
    }
    let abi = require_abi(abi as u32)?;
    let attributes = Ruleset {
        handled_access_fs: HANDLED,
    };
    let fd = unsafe {
        libc::syscall(
            libc::SYS_landlock_create_ruleset,
            &attributes,
            size_of::<Ruleset>(),
            0,
        )
    };
    if fd < 0 {
        return Err(failure("ruleset creation"));
    }
    let ruleset = unsafe { OwnedFd::from_raw_fd(fd as _) };
    for (grant, source) in grants.iter().zip(sources) {
        let file = open(&grant.path)?;
        source.check(&file)?;
        add(
            &ruleset,
            &file,
            match grant.access {
                Access::ReadOnly => READ,
                Access::ReadWrite => HANDLED,
            },
        )?;
    }
    // Runtime files are additional, explicit platform grants, as in restricted
    // mode. Do not allow /etc, /proc, /run or /tmp wholesale in the host view.
    for path in RUNTIME_READ_PATHS {
        add_optional(&ruleset, Path::new(path), READ)?;
    }
    for path in [
        "/dev/null",
        "/dev/zero",
        "/dev/random",
        "/dev/urandom",
        "/dev/tty",
        "/dev/pts",
    ] {
        add_optional(&ruleset, Path::new(path), READ | WRITE_FILE)?;
    }
    if let Some(state) = state {
        // Session supervisors re-exec the daemon; discovery never executes children.
        add(&ruleset, &open(&std::env::current_exe()?)?, READ)?;
        add(&ruleset, &open(state)?, HANDLED)?;
    }
    super::disable_privilege_gain()?;
    super::clear_payload_capabilities()?;
    super::namespace::seccomp::install()?;
    if unsafe { libc::syscall(libc::SYS_landlock_restrict_self, ruleset.as_raw_fd(), 0) } != 0 {
        return Err(failure("restriction installation"));
    }
    INSTALLED_ABI.store(abi, Ordering::Relaxed);
    Ok(abi)
}

fn open(path: &Path) -> io::Result<File> {
    OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_PATH | libc::O_CLOEXEC)
        .open(path)
}

fn add_optional(ruleset: &OwnedFd, path: &Path, access: u64) -> io::Result<()> {
    match open(path) {
        Ok(file) => add(ruleset, &file, access),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(error),
    }
}

fn add(ruleset: &OwnedFd, file: &File, access: u64) -> io::Result<()> {
    let rule = PathRule {
        allowed_access: if file.metadata()?.is_dir() {
            access
        } else {
            access & FILE_ACCESS
        },
        parent_fd: file.as_raw_fd(),
    };
    if unsafe {
        libc::syscall(
            libc::SYS_landlock_add_rule,
            ruleset.as_raw_fd(),
            1,
            &rule,
            0,
        )
    } != 0
    {
        return Err(failure("path rule creation"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn protected_files_cannot_be_exposed_by_runtime_grants_or_hardlinks() {
        assert!(validate_protected(&["/usr/local/a13n-credential".into()]).is_err());
        let directory = tempfile::tempdir().unwrap();
        let secret = directory.path().join("secret");
        std::fs::write(&secret, "private").unwrap();
        validate_protected(std::slice::from_ref(&secret)).unwrap();
        std::fs::hard_link(&secret, directory.path().join("alias")).unwrap();
        assert!(validate_protected(&[secret]).is_err());
    }

    #[test]
    fn protected_symlink_targets_cannot_overlap_runtime_grants() {
        let directory = tempfile::tempdir().unwrap();
        let alias = directory.path().join("alias");
        std::os::unix::fs::symlink("/usr", &alias).unwrap();
        assert!(validate_protected(std::slice::from_ref(&alias)).is_err());
        assert!(validate_protected(&[alias.join("bin")]).is_err());
        std::fs::remove_file(&alias).unwrap();
        let private = directory.path().join("private");
        std::fs::create_dir(&private).unwrap();
        std::os::unix::fs::symlink(&private, &alias).unwrap();
        validate_protected(&[alias, private.join("not-created")]).unwrap();
    }

    #[test]
    fn old_abis_cannot_claim_truncation_protection() {
        for abi in 0..3 {
            assert_eq!(
                require_abi(abi).unwrap_err().kind(),
                io::ErrorKind::Unsupported
            );
        }
        assert_eq!(require_abi(3).unwrap(), 3);
        assert_eq!(require_abi(11).unwrap(), 11);
    }
}
