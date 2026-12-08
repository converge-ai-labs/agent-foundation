//! Native execution policy, deployment ceilings, and checked directory grants.
use serde::{Deserialize, Serialize};
use std::{
    io,
    path::{Path, PathBuf},
};

#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
#[serde(tag = "mode", rename_all = "snake_case", deny_unknown_fields)]
pub(crate) enum Sandbox {
    Disabled {},
    Filesystem {
        grants: Vec<Grant>,
    },
    Restricted {
        grants: Vec<Grant>,
        #[serde(default)]
        full_disk_read: bool,
    },
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Grant {
    pub path: PathBuf,
    pub access: Access,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Access {
    ReadOnly,
    ReadWrite,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(tag = "mode", rename_all = "snake_case", deny_unknown_fields)]
pub(crate) enum Egress {
    Inherit {},
    Deny {},
    Controlled {},
}

impl Default for Egress {
    fn default() -> Self {
        Self::Inherit {}
    }
}

impl Default for Sandbox {
    fn default() -> Self {
        Self::Disabled {}
    }
}

impl Egress {
    pub(crate) fn controlled(self) -> bool {
        self == Self::Controlled {}
    }
}

/// Native directory objects authorized when the Device is prepared. Reopening
/// a changed path must fail rather than silently authorize its replacement.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
pub(crate) struct GrantSource {
    pub device: u64,
    pub inode: u64,
}

#[cfg(unix)]
impl GrantSource {
    pub(crate) fn from_metadata(metadata: &std::fs::Metadata) -> Self {
        use std::os::unix::fs::MetadataExt;
        Self {
            device: metadata.dev(),
            inode: metadata.ino(),
        }
    }

    pub(crate) fn check(&self, file: &std::fs::File) -> io::Result<()> {
        let metadata = file.metadata()?;
        if !metadata.is_dir() || *self != Self::from_metadata(&metadata) {
            return Err(io::Error::other("Sandbox grant directory was replaced"));
        }
        Ok(())
    }
}

impl Sandbox {
    pub(crate) fn sources(&self) -> io::Result<Vec<GrantSource>> {
        #[cfg(unix)]
        if let Self::Restricted { grants, .. } | Self::Filesystem { grants } = self {
            return grants
                .iter()
                .map(|grant| Ok(GrantSource::from_metadata(&std::fs::metadata(&grant.path)?)))
                .collect();
        }
        #[cfg(windows)]
        if let Self::Restricted { grants, .. } = self {
            return grants
                .iter()
                .map(|grant| {
                    super::windows::directory_identity(&super::windows::open_directory(
                        &grant.path,
                    )?)
                })
                .collect();
        }
        Ok(Vec::new())
    }

    pub(crate) fn restricted(&self) -> bool {
        matches!(self, Self::Restricted { .. })
    }

    pub(crate) fn filesystem(&self) -> bool {
        matches!(self, Self::Filesystem { .. })
    }

    pub(crate) fn confined(&self) -> bool {
        !matches!(self, Self::Disabled {})
    }

    pub(crate) fn grants(&self) -> &[Grant] {
        match self {
            Self::Disabled {} => &[],
            Self::Restricted { grants, .. } | Self::Filesystem { grants } => grants,
        }
    }

    /// Both policies have canonical, nonoverlapping paths. Requests can narrow
    /// deployment grants, but cannot turn a mandatory restriction into a default.
    pub(crate) fn permits(&self, requested: &Self) -> bool {
        if let Self::Filesystem { grants } = self {
            return requested.confined()
                && !matches!(
                    requested,
                    Self::Restricted {
                        full_disk_read: true,
                        ..
                    }
                )
                && requested.grants().iter().all(|grant| {
                    grants.iter().any(|allowed| {
                        path_contains(&allowed.path, &grant.path)
                            && (allowed.access == Access::ReadWrite
                                || grant.access == Access::ReadOnly)
                    })
                });
        }
        let Self::Restricted {
            grants: ceiling,
            full_disk_read,
        } = self
        else {
            return true;
        };
        let Self::Restricted {
            grants,
            full_disk_read: requested_read,
        } = requested
        else {
            return false;
        };
        (!requested_read || *full_disk_read)
            && grants.iter().all(|grant| {
                ceiling.iter().any(|allowed| {
                    path_contains(&allowed.path, &grant.path)
                        && (allowed.access == Access::ReadWrite || grant.access == Access::ReadOnly)
                })
            })
    }

    pub(crate) fn validate(&mut self, protected: &[PathBuf]) -> io::Result<()> {
        self.validate_with(protected, |path| {
            if !path.is_dir() {
                return Err(io::Error::other("Sandbox grant is not a directory"));
            }
            std::fs::canonicalize(path)
        })
    }

    pub(crate) fn validate_with(
        &mut self,
        protected: &[PathBuf],
        mut resolve: impl FnMut(&Path) -> io::Result<PathBuf>,
    ) -> io::Result<()> {
        if self.filesystem() && !cfg!(target_os = "linux") {
            return Err(io::Error::new(
                io::ErrorKind::Unsupported,
                "filesystem Sandbox requires Linux Landlock",
            ));
        }
        if matches!(
            self,
            Self::Restricted {
                full_disk_read: true,
                ..
            }
        ) && !cfg!(windows)
        {
            return Err(io::Error::other("full_disk_read requires Windows MXC"));
        }
        let (Self::Restricted { grants, .. } | Self::Filesystem { grants }) = self else {
            return Ok(());
        };
        #[cfg(windows)]
        let runtime_roots = super::windows::platform_roots()?;
        #[cfg(windows)]
        if runtime_roots
            .iter()
            .any(|root| protected.iter().any(|path| overlaps(root, path)))
        {
            return Err(io::Error::other(
                "Windows runtime view overlaps protected state",
            ));
        }
        for grant in grants.iter_mut() {
            if !grant.path.is_absolute() {
                return Err(io::Error::other(
                    "Sandbox grants must be existing absolute directories",
                ));
            }
            grant.path = resolve(&grant.path)?;
            #[cfg(windows)]
            if runtime_roots.iter().any(|root| overlaps(root, &grant.path)) {
                return Err(io::Error::other(
                    "Sandbox grant overlaps a Windows runtime path",
                ));
            }
            if protected.iter().any(|path| overlaps(&grant.path, path))
                || [
                    "/proc",
                    "/sys",
                    "/dev",
                    "/run",
                    "/usr",
                    "/bin",
                    "/sbin",
                    "/lib",
                    "/lib64",
                    "/etc",
                    "/System",
                    "/private/etc",
                    "/private/var/db",
                ]
                .iter()
                .any(|path| overlaps(&grant.path, Path::new(path)))
            {
                return Err(io::Error::other("Sandbox grant overlaps a protected path"));
            }
        }
        grants.sort_by(|a, b| a.path.cmp(&b.path));
        grants.dedup();
        for (index, grant) in grants.iter().enumerate() {
            if grants[..index]
                .iter()
                .any(|previous| overlaps(&previous.path, &grant.path))
            {
                return Err(io::Error::other(
                    "Sandbox grants overlap or have conflicting access",
                ));
            }
        }
        Ok(())
    }
}

pub(crate) fn open_grant(path: &Path) -> io::Result<std::fs::File> {
    #[cfg(windows)]
    return super::windows::open_directory(path);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        std::fs::OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_DIRECTORY | libc::O_CLOEXEC)
            .open(path)
    }
}

pub(crate) fn grant_identity(file: &std::fs::File) -> io::Result<GrantSource> {
    #[cfg(windows)]
    return super::windows::directory_identity(file);
    #[cfg(unix)]
    {
        let metadata = file.metadata()?;
        if !metadata.is_dir() {
            return Err(io::Error::other("Sandbox grant is not a directory"));
        }
        Ok(GrantSource::from_metadata(&metadata))
    }
}

/// The policy pathname and retained source identity describe the same open object.
pub(crate) fn grant_path(file: &std::fs::File) -> io::Result<PathBuf> {
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::AsRawFd;
        std::fs::read_link(format!("/proc/self/fd/{}", file.as_raw_fd()))
    }
    #[cfg(target_os = "macos")]
    {
        use std::os::{fd::AsRawFd, unix::ffi::OsStrExt};
        let mut path = [0_u8; libc::PATH_MAX as usize];
        if unsafe { libc::fcntl(file.as_raw_fd(), libc::F_GETPATH, path.as_mut_ptr()) } < 0 {
            return Err(io::Error::last_os_error());
        }
        let length = path
            .iter()
            .position(|byte| *byte == 0)
            .ok_or_else(|| io::Error::other("unterminated directory path"))?;
        Ok(PathBuf::from(std::ffi::OsStr::from_bytes(&path[..length])))
    }
    #[cfg(windows)]
    {
        crate::windows_path::canonicalize_handle(file)
    }
    #[cfg(not(any(target_os = "linux", target_os = "macos", windows)))]
    {
        let _ = file;
        Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "Sandbox grant resolution is unavailable",
        ))
    }
}

fn path_contains(a: &Path, b: &Path) -> bool {
    #[cfg(windows)]
    let (a, b) = (
        PathBuf::from(a.to_string_lossy().to_lowercase()),
        PathBuf::from(b.to_string_lossy().to_lowercase()),
    );
    b.starts_with(a)
}

fn overlaps(a: &Path, b: &Path) -> bool {
    #[cfg(windows)]
    let (a, b) = (
        PathBuf::from(a.to_string_lossy().to_lowercase()),
        PathBuf::from(b.to_string_lossy().to_lowercase()),
    );
    #[cfg(windows)]
    let (a, b) = (a.as_path(), b.as_path());
    a.starts_with(b) || b.starts_with(a)
}

/// Nonsecret effective policy. The launcher owns this statement; worker facts
/// cannot replace it. Destinations and credentials have a separate lifetime.
pub(crate) fn descriptor(
    config: &crate::config::Config,
) -> io::Result<crate::eip::ExecutionBoundary> {
    use crate::eip;
    let sandbox = match &config.sandbox {
        Sandbox::Disabled {} => eip::SandboxPolicy::Disabled(eip::DisabledSandbox {
            mode: "disabled".into(),
        }),
        Sandbox::Filesystem { grants } => eip::SandboxPolicy::Filesystem(eip::FilesystemSandbox {
            mode: "filesystem".into(),
            grants: wire_grants(grants)?,
        }),
        Sandbox::Restricted {
            grants,
            full_disk_read,
        } => eip::SandboxPolicy::Restricted(eip::RestrictedSandbox {
            mode: "restricted".into(),
            full_disk_read: *full_disk_read,
            grants: wire_grants(grants)?,
        }),
    };
    let backend = if config.sandbox.filesystem() {
        eip::ExecutionBackend::LinuxLandlock
    } else if config.sandbox.restricted() {
        if cfg!(target_os = "macos") {
            eip::ExecutionBackend::MacosSeatbelt
        } else if cfg!(windows) {
            eip::ExecutionBackend::WindowsMxc
        } else {
            eip::ExecutionBackend::LinuxBubblewrap
        }
    } else if managed(&config.sandbox, config.egress) {
        eip::ExecutionBackend::LinuxManaged
    } else {
        eip::ExecutionBackend::Native
    };
    let mut boundary = eip::ExecutionBoundary {
        identity: config.execution.map(|identity| eip::ExecutionIdentity {
            uid: identity.uid,
            gid: identity.gid,
        }),
        sandbox,
        egress: match config.egress {
            Egress::Inherit {} => eip::EgressMode::Inherit,
            Egress::Deny {} => eip::EgressMode::Deny,
            Egress::Controlled {} => eip::EgressMode::Controlled,
        },
        // Seatbelt confines access across exec, but does not provide Linux's
        // no_new_privs credential guarantee. Report only the enforced property.
        privilege_gain_blocked: cfg!(target_os = "linux")
            && (config.sandbox.confined() || !config.allow_sudo),
        backend,
        policy_digest: String::new(),
        vm: None,
        landlock_abi: None,
    };
    digest(&mut boundary)?;
    Ok(boundary)
}

fn wire_grants(grants: &[Grant]) -> io::Result<Vec<crate::eip::SandboxGrant>> {
    grants
        .iter()
        .map(|grant| {
            Ok(crate::eip::SandboxGrant {
                path: crate::device_path::from_native(&grant.path)
                    .map_err(|_| io::Error::other("invalid grant path"))?,
                access: match grant.access {
                    Access::ReadOnly => crate::eip::GrantAccess::ReadOnly,
                    Access::ReadWrite => crate::eip::GrantAccess::ReadWrite,
                },
            })
        })
        .collect()
}

pub(crate) fn digest(boundary: &mut crate::eip::ExecutionBoundary) -> io::Result<()> {
    use sha2::{Digest, Sha256};
    let mut value = serde_json::to_value(&*boundary).map_err(io::Error::other)?;
    value
        .as_object_mut()
        .expect("boundary object")
        .remove("policy_digest");
    // serde_json::Value maps sort keys; no secrets or runtime identity enter this hash.
    boundary.policy_digest = format!(
        "{:x}",
        Sha256::digest(serde_json::to_vec(&value).map_err(io::Error::other)?)
    );
    Ok(())
}

pub(crate) fn managed(sandbox: &Sandbox, egress: Egress) -> bool {
    egress.controlled() || (!sandbox.restricted() && egress == Egress::Deny {})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn filesystem_ceiling_preserves_grants_and_cannot_weaken_restricted() {
        let ceiling = Sandbox::Filesystem {
            grants: vec![Grant {
                path: "/work".into(),
                access: Access::ReadOnly,
            }],
        };
        let narrow = vec![Grant {
            path: "/work/child".into(),
            access: Access::ReadOnly,
        }];
        assert!(ceiling.permits(&Sandbox::Filesystem {
            grants: narrow.clone()
        }));
        assert!(ceiling.permits(&Sandbox::Restricted {
            grants: narrow.clone(),
            full_disk_read: false
        }));
        for requested in [
            Sandbox::Disabled {},
            Sandbox::Filesystem {
                grants: vec![Grant {
                    path: "/work".into(),
                    access: Access::ReadWrite,
                }],
            },
            Sandbox::Filesystem {
                grants: vec![Grant {
                    path: "/other".into(),
                    access: Access::ReadOnly,
                }],
            },
            Sandbox::Restricted {
                grants: narrow.clone(),
                full_disk_read: true,
            },
        ] {
            assert!(!ceiling.permits(&requested));
        }
        assert!(
            !Sandbox::Restricted {
                grants: narrow,
                full_disk_read: false
            }
            .permits(&ceiling)
        );
        let mut filesystem = Sandbox::Filesystem { grants: vec![] };
        assert_eq!(filesystem.validate(&[]).is_ok(), cfg!(target_os = "linux"));
    }

    #[test]
    fn tagged_policy_requires_explicit_mode_and_rejects_unused_fields() {
        for input in [
            "{}",
            r#"{"enabled":true}"#,
            r#"{"mode":"inherit","hosts":[]}"#,
        ] {
            assert!(serde_json::from_str::<Egress>(input).is_err());
        }
        for input in [
            "{}",
            r#"{"mode":"disabled","grants":[]}"#,
            r#"{"mode":"restricted"}"#,
        ] {
            assert!(serde_json::from_str::<Sandbox>(input).is_err());
        }
        assert_eq!(
            serde_json::from_str::<Egress>(r#"{"mode":"inherit"}"#).unwrap(),
            Egress::Inherit {}
        );
        assert_eq!(
            serde_json::from_str::<Sandbox>(r#"{"mode":"restricted","grants":[]}"#).unwrap(),
            Sandbox::Restricted {
                grants: vec![],
                full_disk_read: false,
            }
        );
        let mut broad: Sandbox =
            serde_json::from_str(r#"{"mode":"restricted","grants":[],"full_disk_read":true}"#)
                .unwrap();
        assert_eq!(broad.validate(&[]).is_ok(), cfg!(windows));
    }

    #[test]
    fn grants_are_canonical_unique_and_nonoverlapping() {
        let mut random = [0_u8; 8];
        getrandom::fill(&mut random).unwrap();
        let path =
            std::env::temp_dir().join(format!("a13n-grant-{:016x}", u64::from_le_bytes(random)));
        std::fs::create_dir(&path).unwrap();
        let grant = Grant {
            path: path.clone(),
            access: Access::ReadWrite,
        };
        let mut sandbox = Sandbox::Restricted {
            full_disk_read: false,
            grants: vec![grant.clone(), grant.clone()],
        };
        sandbox.validate(&[]).unwrap();
        assert_eq!(
            sandbox,
            Sandbox::Restricted {
                full_disk_read: false,
                grants: vec![Grant {
                    path: std::fs::canonicalize(&path).unwrap(),
                    access: Access::ReadWrite,
                }]
            }
        );
        // Config supplies canonical bootstrap paths, including on macOS where
        // the temporary directory may be reached through /var -> /private/var.
        assert!(
            sandbox
                .validate(&[std::fs::canonicalize(&path).unwrap()])
                .is_err()
        );
        let mut conflict = Sandbox::Restricted {
            full_disk_read: false,
            grants: vec![
                grant,
                Grant {
                    path,
                    access: Access::ReadOnly,
                },
            ],
        };
        assert!(conflict.validate(&[]).is_err());
        let mut parent = Sandbox::Restricted {
            full_disk_read: false,
            grants: vec![Grant {
                path: PathBuf::from("/"),
                access: Access::ReadWrite,
            }],
        };
        assert!(parent.validate(&[]).is_err());
        if let Sandbox::Restricted { grants, .. } = sandbox {
            std::fs::remove_dir(&grants[0].path).unwrap();
        }
    }

    #[test]
    fn only_network_boundaries_requiring_privilege_use_management() {
        let restricted = Sandbox::Restricted {
            grants: vec![],
            full_disk_read: false,
        };
        assert!(!managed(&restricted, Egress::Deny {}));
        assert!(!managed(&restricted, Egress::Inherit {}));
        assert!(managed(&restricted, Egress::Controlled {}));
        assert!(managed(&Sandbox::Disabled {}, Egress::Deny {}));
        assert!(!managed(&Sandbox::Disabled {}, Egress::Inherit {}));
    }
}
