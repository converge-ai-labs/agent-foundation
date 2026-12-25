#[cfg(windows)]
use crate::windows_directory::Dir;
use crate::{config::Config, device_path, eip::EIPPath};
use cap_std::ambient_authority;
#[cfg(not(windows))]
use cap_std::fs::Dir;
#[cfg(unix)]
use std::ffi::CString;
#[cfg(unix)]
use std::os::unix::{ffi::OsStrExt, io::AsRawFd};
use std::{
    error::Error,
    fmt, fs,
    path::{Path, PathBuf},
    sync::{
        Arc, Mutex, PoisonError,
        atomic::{AtomicU64, Ordering},
    },
};

#[cfg(windows)]
fn windows_rename_target_name(path: &EIPPath) -> Result<PathBuf, PathError> {
    let native = device_path::to_native(&path.path)?;
    let opened = crate::windows_path::open_attributes(&native).map_err(PathError::from_io)?;
    crate::windows_path::nt_name(&opened).map_err(PathError::from_io)
}

const CANDIDATE_PREFIX: &str = ".eip-stage-";
const CANDIDATE_RANDOM_BYTES: usize = 16;

/// Native Device filesystem. Cwd and Session identity never constrain path access.
pub(crate) struct DeviceFilesystem {
    pub(crate) max_file_bytes: u64,
    staging_quota: StagingQuota,
    session_staging_limits: (u64, u64),
    pending_cleanup: Mutex<Vec<OwnedCandidate>>,
    cleanup_owner: Mutex<()>,
    staging_directories: Arc<Vec<(PathBuf, Dir)>>,
}

/// Guest paths selected by the VM owner before admitting execution.
#[derive(Clone, serde::Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct StagingDirectory {
    pub root: PathBuf,
    pub directory: PathBuf,
}

pub(crate) struct OpenedFile {
    pub(crate) file: fs::File,
    pub(crate) metadata: fs::Metadata,
}

#[derive(Clone)]
pub(crate) struct CommandCwd {
    pub(crate) native_path: PathBuf,
}

pub(crate) struct StagedCandidate {
    filesystem: Arc<DeviceFilesystem>,
    owned: Option<OwnedCandidate>,
}

pub(crate) struct OwnedCandidate {
    pub(crate) name: String,
    pub(crate) file: fs::File,
    destination: EIPPath,
    destination_name: std::ffi::OsString,
    parent: Dir,
    destination_parent: Dir,
    reservation: StagingReservation,
    removed: bool,
}

#[derive(Clone)]
struct StagingQuota {
    inner: Arc<StagingQuotaInner>,
}

struct StagingQuotaInner {
    state: Mutex<StagingQuotaState>,
    max_bytes: u64,
    max_objects: u64,
    parent: Option<StagingQuota>,
    cleanup_failures: Arc<AtomicU64>,
}

#[derive(Default)]
struct StagingQuotaState {
    bytes: u64,
    objects: u64,
}

pub(crate) struct StagingReservation {
    quota: StagingQuota,
    bytes: u64,
    state: ReservationState,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ReservationState {
    Active,
    Released,
    Retained,
}

impl StagingQuota {
    fn new(max_bytes: u64, max_objects: u64) -> Result<Self, FilesystemInitError> {
        if max_bytes == 0 || max_objects == 0 {
            return Err(FilesystemInitError::new(
                "staging byte and object limits must be positive",
            ));
        }
        Ok(Self {
            inner: Arc::new(StagingQuotaInner {
                state: Mutex::new(StagingQuotaState::default()),
                max_bytes,
                max_objects,
                parent: None,
                cleanup_failures: Arc::new(AtomicU64::new(0)),
            }),
        })
    }

    fn for_session(&self, limits: (u64, u64)) -> Self {
        Self {
            inner: Arc::new(StagingQuotaInner {
                state: Mutex::new(StagingQuotaState::default()),
                max_bytes: limits.0,
                max_objects: limits.1,
                parent: Some(self.clone()),
                cleanup_failures: self.inner.cleanup_failures.clone(),
            }),
        }
    }

    fn usage(&self) -> (u64, u64) {
        let state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        (state.bytes, state.objects)
    }

    fn reserve_object(&self) -> Result<StagingReservation, PathError> {
        self.charge_object()?;
        Ok(StagingReservation {
            quota: self.clone(),
            bytes: 0,
            state: ReservationState::Active,
        })
    }

    fn charge_object(&self) -> Result<(), PathError> {
        self.reserve(0, 1)
    }
    fn reserve_bytes(&self, bytes: u64) -> Result<(), PathError> {
        self.reserve(bytes, 0)
    }
    fn reserve(&self, bytes: u64, objects: u64) -> Result<(), PathError> {
        let mut state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        let next_bytes = state.bytes.checked_add(bytes).ok_or(PathError::Quota)?;
        let next_objects = state.objects.checked_add(objects).ok_or(PathError::Quota)?;
        if next_bytes > self.inner.max_bytes || next_objects > self.inner.max_objects {
            return Err(PathError::Quota);
        }
        if let Some(parent) = &self.inner.parent {
            parent.reserve(bytes, objects)?;
        }
        state.bytes = next_bytes;
        state.objects = next_objects;
        Ok(())
    }

    fn release(&self, bytes: u64) {
        self.release_usage(bytes, 1);
    }
    fn release_usage(&self, bytes: u64, objects: u64) {
        let mut state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        state.bytes = state
            .bytes
            .checked_sub(bytes)
            .expect("staging byte reservation releases exactly once");
        state.objects = state
            .objects
            .checked_sub(objects)
            .expect("staging object reservation releases exactly once");
        if let Some(parent) = &self.inner.parent {
            parent.release_usage(bytes, objects);
        }
    }
}

impl StagingReservation {
    pub(crate) fn shrink_to(&mut self, bytes: u64) -> Result<(), PathError> {
        if self.state != ReservationState::Active || bytes > self.bytes {
            return Err(PathError::Quota);
        }
        self.quota.release_usage(self.bytes - bytes, 0);
        self.bytes = bytes;
        Ok(())
    }

    fn reserve_bytes(&mut self, bytes: u64) -> Result<(), PathError> {
        if self.state != ReservationState::Active {
            return Err(PathError::Internal);
        }
        self.quota.reserve_bytes(bytes)?;
        self.bytes = self.bytes.checked_add(bytes).ok_or(PathError::Internal)?;
        Ok(())
    }

    fn release(&mut self) {
        if self.state == ReservationState::Active {
            self.quota.release(self.bytes);
            self.state = ReservationState::Released;
        }
    }

    fn retain(&mut self) {
        if self.state == ReservationState::Active {
            self.state = ReservationState::Retained;
        }
    }
}

impl Drop for StagingReservation {
    fn drop(&mut self) {
        self.release();
    }
}

#[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
pub(crate) struct SessionStagingReservation {
    quota: StagingQuota,
    bytes: u64,
    objects: u64,
    retained: bool,
}
#[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
impl SessionStagingReservation {
    pub(crate) fn retain(&mut self) {
        self.retained = true;
    }
}
#[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
impl Drop for SessionStagingReservation {
    fn drop(&mut self) {
        if !self.retained {
            self.quota.release_usage(self.bytes, self.objects);
        }
    }
}

impl DeviceFilesystem {
    /// Share byte/object accounting between in-memory images and staged files.
    pub(crate) fn reserve_staging(&self, bytes: u64) -> Result<StagingReservation, PathError> {
        let mut reservation = self.staging_quota.reserve_object()?;
        reservation.reserve_bytes(bytes)?;
        Ok(reservation)
    }

    #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
    pub(crate) fn reserve_session_staging(
        &self,
        bytes: u64,
        objects: u64,
    ) -> Result<SessionStagingReservation, PathError> {
        self.staging_quota.reserve(bytes, objects)?;
        Ok(SessionStagingReservation {
            quota: self.staging_quota.clone(),
            bytes,
            objects,
            retained: false,
        })
    }

    pub(crate) fn new(config: &Config) -> Result<Arc<Self>, FilesystemInitError> {
        Ok(Arc::new(Self {
            max_file_bytes: config.limits.max_file_bytes,
            pending_cleanup: Mutex::new(Vec::new()),
            cleanup_owner: Mutex::new(()),
            staging_directories: Arc::new(Vec::new()),
            staging_quota: StagingQuota::new(
                config.limits.max_device_staged_file_bytes,
                config.limits.max_device_staged_file_objects,
            )?,
            session_staging_limits: (
                config.limits.max_staged_file_bytes,
                config.limits.max_staged_file_objects,
            ),
        }))
    }

    pub(crate) fn for_session(&self) -> Arc<Self> {
        Arc::new(Self {
            max_file_bytes: self.max_file_bytes,
            staging_directories: self.staging_directories.clone(),
            staging_quota: self.staging_quota.for_session(self.session_staging_limits),
            session_staging_limits: self.session_staging_limits,
            pending_cleanup: Mutex::new(Vec::new()),
            cleanup_owner: Mutex::new(()),
        })
    }

    pub(crate) fn set_staging_directories(
        &mut self,
        directories: &[StagingDirectory],
    ) -> std::io::Result<()> {
        self.staging_directories = Arc::new(
            directories
                .iter()
                .map(|entry| {
                    Ok((
                        fs::canonicalize(&entry.root)?,
                        Dir::open_ambient_dir(&entry.directory, ambient_authority())?,
                    ))
                })
                .collect::<std::io::Result<Vec<_>>>()?,
        );
        Ok(())
    }

    pub(crate) fn cleanup_failures(&self) -> u64 {
        self.staging_quota
            .inner
            .cleanup_failures
            .load(Ordering::Relaxed)
    }

    pub(crate) fn staging_usage(&self) -> (u64, u64) {
        self.staging_quota.usage()
    }

    /// Retry failed native deletion without releasing its Session owner or Device charge.
    pub(crate) fn retry_cleanup(&self) -> bool {
        self.retry_cleanup_with(OwnedCandidate::delete)
    }

    fn retry_cleanup_with(
        &self,
        delete: impl Fn(&mut OwnedCandidate) -> Result<(), PathError>,
    ) -> bool {
        let _owner = match self.cleanup_owner.try_lock() {
            Ok(owner) => owner,
            Err(std::sync::TryLockError::WouldBlock) => return false,
            Err(std::sync::TryLockError::Poisoned(error)) => error.into_inner(),
        };
        let pending = std::mem::take(
            &mut *self
                .pending_cleanup
                .lock()
                .unwrap_or_else(PoisonError::into_inner),
        );
        let mut failed = Vec::new();
        for mut candidate in pending {
            if delete(&mut candidate).is_err() {
                self.staging_quota
                    .inner
                    .cleanup_failures
                    .fetch_add(1, Ordering::Relaxed);
                failed.push(candidate);
            }
        }
        let mut pending = self
            .pending_cleanup
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        pending.extend(failed);
        pending.is_empty()
    }

    pub(crate) fn resolve_command_cwd(&self, path: &EIPPath) -> Result<CommandCwd, PathError> {
        Ok(CommandCwd {
            native_path: device_path::resolve_directory(&path.path)?,
        })
    }

    pub(crate) fn resolve_executable(&self, path: &EIPPath) -> Result<PathBuf, PathError> {
        let native = self.resolve_followed(path)?;
        let metadata = fs::metadata(&native).map_err(PathError::from_io)?;
        if !metadata.is_file() {
            return Err(PathError::NotRegular);
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            if metadata.permissions().mode() & 0o111 == 0 {
                return Err(PathError::Denied);
            }
        }
        Ok(native)
    }

    pub(crate) fn resolve_target(&self, path: &EIPPath) -> Result<EIPPath, PathError> {
        Ok(EIPPath {
            path: device_path::from_native(&self.resolve_followed(path)?)?,
        })
    }

    pub(crate) fn open_regular(&self, path: &EIPPath) -> Result<OpenedFile, PathError> {
        let native = self.resolve_followed(path)?;
        // Reject FIFOs/devices before opening; freeze the final entry without following a replacement link.
        if !fs::metadata(&native).map_err(PathError::from_io)?.is_file() {
            return Err(PathError::NotRegular);
        }
        let (parent, name) = self.open_parent(&EIPPath {
            path: device_path::from_native(&native)?,
        })?;
        let mut options = cap_std::fs::OpenOptions::new();
        options.read(true);
        #[cfg(unix)]
        {
            use cap_std::fs::OpenOptionsExt;
            options.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
        }
        let file = parent
            .open_with(name, &options)
            .map_err(PathError::from_io)?
            .into_std();
        let metadata = file.metadata().map_err(PathError::from_io)?;
        if !metadata.is_file() {
            return Err(PathError::NotRegular);
        }
        Ok(OpenedFile { file, metadata })
    }

    pub(crate) fn metadata(
        &self,
        path: &EIPPath,
        follow_symlinks: bool,
    ) -> Result<fs::Metadata, PathError> {
        let native = device_path::to_native(&path.path)?;
        if follow_symlinks {
            fs::metadata(native)
        } else {
            fs::symlink_metadata(native)
        }
        .map_err(PathError::from_io)
    }

    pub(crate) fn resolve_followed(&self, path: &EIPPath) -> Result<PathBuf, PathError> {
        device_path::canonicalize(device_path::to_native(&path.path)?).map_err(PathError::from_io)
    }

    pub(crate) fn resolve_entry(&self, path: &EIPPath) -> Result<PathBuf, PathError> {
        let native = device_path::to_native(&path.path)?;
        let Some(name) = native.file_name() else {
            return Ok(native);
        };
        let parent = native.parent().ok_or(PathError::Invalid)?;
        Ok(device_path::canonicalize(parent)
            .map_err(PathError::from_io)?
            .join(name))
    }

    pub(crate) fn remove_file(&self, native: &Path) -> Result<(), PathError> {
        let (parent, name) = self.open_parent(&EIPPath {
            path: device_path::from_native(native)?,
        })?;
        parent.remove_file(name).map_err(PathError::from_io)
    }

    pub(crate) fn remove_dir(&self, native: &Path) -> Result<(), PathError> {
        let (parent, name) = self.open_parent(&EIPPath {
            path: device_path::from_native(native)?,
        })?;
        parent.remove_dir(name).map_err(PathError::from_io)
    }

    pub(crate) fn rename(
        &self,
        source: &EIPPath,
        destination: &EIPPath,
        replace: bool,
    ) -> Result<(), PathError> {
        let (source_parent, source_name) = self.open_parent(source)?;
        let (destination_parent, destination_name) = self.open_parent(destination)?;
        if replace {
            if let Err(error) =
                source_parent.rename(&source_name, &destination_parent, &destination_name)
            {
                use std::io::ErrorKind;
                match error.kind() {
                    ErrorKind::AlreadyExists | ErrorKind::DirectoryNotEmpty => {}
                    #[cfg(windows)]
                    ErrorKind::PermissionDenied => {}
                    _ => return Err(PathError::from_io(error)),
                }
                let source_metadata = source_parent
                    .symlink_metadata(&source_name)
                    .map_err(PathError::from_io)?;
                let destination_metadata = destination_parent
                    .symlink_metadata(&destination_name)
                    .map_err(PathError::from_io)?;
                if !source_metadata.is_dir() || !destination_metadata.is_dir() {
                    return Err(PathError::from_io(error));
                }
                #[cfg(windows)]
                {
                    // Resolve existing directory identities before the destructive fallback.
                    // NT names collapse alternate DOS mappings and filename spellings.
                    let original = windows_rename_target_name(source)?;
                    let displaced = windows_rename_target_name(destination)?;
                    if original.starts_with(&displaced) || displaced.starts_with(&original) {
                        return Err(PathError::Invalid);
                    }
                    // Access denied can mean either a nonempty destination or an
                    // immovable source. Prove the move before removing anything.
                    let staged =
                        PathBuf::from(random_candidate_name().map_err(|_| PathError::Internal)?);
                    rename_no_replace(
                        &source_parent,
                        Path::new(&source_name),
                        &destination_parent,
                        &staged,
                    )
                    .map_err(PathError::from_io)?;
                    if destination_parent
                        .remove_dir_all(&destination_name)
                        .and_then(|()| {
                            rename_no_replace(
                                &destination_parent,
                                &staged,
                                &destination_parent,
                                Path::new(&destination_name),
                            )
                        })
                        .is_err()
                    {
                        let _ = rename_no_replace(
                            &destination_parent,
                            &staged,
                            &source_parent,
                            Path::new(&source_name),
                        );
                        return Err(PathError::UnknownOutcome);
                    }
                }
                #[cfg(not(windows))]
                {
                    rename_atomic(
                        &source_parent,
                        Path::new(&source_name),
                        &destination_parent,
                        Path::new(&destination_name),
                        true,
                    )
                    .map_err(PathError::from_io)?;
                    source_parent
                        .remove_dir_all(&source_name)
                        .map_err(|_| PathError::UnknownOutcome)?;
                }
            }
        } else {
            rename_no_replace(
                &source_parent,
                Path::new(&source_name),
                &destination_parent,
                Path::new(&destination_name),
            )
            .map_err(PathError::from_io)?;
        }
        sync_directory(&destination_parent).map_err(|_| PathError::UnknownOutcome)?;
        sync_directory(&source_parent).map_err(|_| PathError::UnknownOutcome)
    }

    pub(crate) fn open_parent(
        &self,
        path: &EIPPath,
    ) -> Result<(Dir, std::ffi::OsString), PathError> {
        let native = self.resolve_entry(path)?;
        Self::open_resolved_parent(&native)
    }

    fn open_resolved_parent(native: &Path) -> Result<(Dir, std::ffi::OsString), PathError> {
        let name = native.file_name().ok_or(PathError::Denied)?.to_os_string();
        let parent = native.parent().ok_or(PathError::Denied)?;
        let directory =
            Dir::open_ambient_dir(parent, ambient_authority()).map_err(PathError::from_io)?;
        Ok((directory, name))
    }

    pub(crate) fn create_candidate(
        self: &Arc<Self>,
        destination: &EIPPath,
    ) -> Result<StagedCandidate, PathError> {
        let native = self.resolve_entry(destination)?;
        self.create_candidate_resolved(destination, &native)
    }

    fn create_candidate_resolved(
        self: &Arc<Self>,
        destination: &EIPPath,
        native: &Path,
    ) -> Result<StagedCandidate, PathError> {
        let (destination_parent, destination_name) = Self::open_resolved_parent(native)?;
        let parent = match self
            .staging_directories
            .iter()
            .find(|(root, _)| native.starts_with(root))
        {
            Some((_, directory)) => directory.try_clone(),
            None => destination_parent.try_clone(),
        }
        .map_err(PathError::from_io)?;
        self.create_candidate_in(destination, parent, destination_parent, destination_name)
    }

    fn create_candidate_in(
        self: &Arc<Self>,
        destination: &EIPPath,
        parent: Dir,
        destination_parent: Dir,
        destination_name: std::ffi::OsString,
    ) -> Result<StagedCandidate, PathError> {
        self.retry_cleanup();
        let reservation = self.staging_quota.reserve_object()?;
        for _ in 0..32 {
            let name = random_candidate_name().map_err(|_| PathError::Internal)?;
            let mut options = cap_std::fs::OpenOptions::new();
            options.write(true).read(true).create_new(true);
            #[cfg(unix)]
            {
                use cap_std::fs::OpenOptionsExt;
                options.mode(0o600);
            }
            match parent.open_with(&name, &options) {
                Ok(file) => {
                    let file = file.into_std();
                    let candidate = StagedCandidate {
                        filesystem: Arc::clone(self),
                        owned: Some(OwnedCandidate {
                            name,
                            file,
                            destination: destination.clone(),
                            destination_name,
                            parent,
                            destination_parent,
                            reservation,
                            removed: false,
                        }),
                    };
                    return Ok(candidate);
                }
                Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(error) => return Err(PathError::from_io(error)),
            }
        }
        Err(PathError::Internal)
    }

    pub(crate) fn publish_candidate(
        &self,
        candidate: &mut StagedCandidate,
        destination: &EIPPath,
        replace: bool,
    ) -> Result<(), PathError> {
        if candidate.destination != *destination {
            return Err(PathError::Denied);
        }
        let source = PathBuf::from(&candidate.name);
        let target = PathBuf::from(&candidate.destination_name);
        let held = cap_std::fs::Metadata::from_file(&candidate.file).map_err(PathError::from_io)?;
        let named = candidate
            .parent
            .symlink_metadata(&source)
            .map_err(PathError::from_io)?;
        if !named.is_file() || named.is_symlink() || !same_cap_file(&held, &named) {
            return Err(PathError::Denied);
        }
        if replace {
            candidate
                .parent
                .rename(&source, &candidate.destination_parent, &target)
                .map_err(atomic_rename_error)
                .map_err(PathError::from_io)?;
        } else {
            rename_no_replace(
                &candidate.parent,
                &source,
                &candidate.destination_parent,
                &target,
            )
            .map_err(PathError::from_io)?;
        }
        candidate.mark_removed();
        let published = candidate
            .destination_parent
            .symlink_metadata(&target)
            .map_err(|_| PathError::UnknownOutcome)?;
        if !published.is_file() || published.is_symlink() || !same_cap_file(&held, &published) {
            return Err(PathError::UnknownOutcome);
        }
        sync_directory(&candidate.destination_parent).map_err(|_| PathError::UnknownOutcome)?;
        sync_directory(&candidate.parent).map_err(|_| PathError::UnknownOutcome)?;
        Ok(())
    }
}

impl StagedCandidate {
    pub(crate) fn filesystem(&self) -> &Arc<DeviceFilesystem> {
        &self.filesystem
    }
}

impl std::ops::Deref for StagedCandidate {
    type Target = OwnedCandidate;

    fn deref(&self) -> &Self::Target {
        self.owned
            .as_ref()
            .expect("candidate ownership exists until Drop")
    }
}

impl std::ops::DerefMut for StagedCandidate {
    fn deref_mut(&mut self) -> &mut Self::Target {
        self.owned
            .as_mut()
            .expect("candidate ownership exists until Drop")
    }
}

impl OwnedCandidate {
    pub(crate) fn reserve_bytes(&mut self, bytes: u64) -> Result<(), PathError> {
        self.reservation.reserve_bytes(bytes)
    }

    pub(crate) fn verify_complete(&self, expected_size: u64) -> Result<bool, PathError> {
        self.file.sync_all().map_err(PathError::from_io)?;
        let metadata = self.file.metadata().map_err(PathError::from_io)?;
        Ok(metadata.len() == expected_size && !file_has_multiple_links(&metadata))
    }

    pub(crate) fn mark_removed(&mut self) {
        self.removed = true;
        self.reservation.release();
    }

    fn named_identity_matches(&self) -> Result<bool, PathError> {
        let held = cap_std::fs::Metadata::from_file(&self.file).map_err(PathError::from_io)?;
        let named = self
            .parent
            .symlink_metadata(&self.name)
            .map_err(PathError::from_io)?;
        Ok(named.is_file() && !named.is_symlink() && same_cap_file(&held, &named))
    }

    pub(crate) fn delete(&mut self) -> Result<(), PathError> {
        if self.removed {
            return Ok(());
        }
        if !self.named_identity_matches()? {
            return Err(PathError::UnknownOutcome);
        }
        self.parent
            .remove_file(&self.name)
            .map_err(PathError::from_io)?;
        self.mark_removed();
        Ok(())
    }
}

impl Drop for StagedCandidate {
    fn drop(&mut self) {
        if self.delete().is_err() {
            let owned = self
                .owned
                .take()
                .expect("candidate cleanup transfers exactly once");
            self.filesystem
                .pending_cleanup
                .lock()
                .unwrap_or_else(PoisonError::into_inner)
                .push(owned);
        }
    }
}

impl Drop for OwnedCandidate {
    fn drop(&mut self) {
        if !self.removed {
            // A daemon shutdown may end retries; uncertainty never releases the charge.
            self.reservation.retain();
        }
    }
}

fn random_candidate_name() -> Result<String, getrandom::Error> {
    let mut bytes = [0_u8; CANDIDATE_RANDOM_BYTES];
    getrandom::fill(&mut bytes)?;
    let mut name = String::with_capacity(CANDIDATE_PREFIX.len() + CANDIDATE_RANDOM_BYTES * 2);
    name.push_str(CANDIDATE_PREFIX);
    for byte in bytes {
        use fmt::Write as _;
        let _ = write!(name, "{byte:02x}");
    }
    Ok(name)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(windows)]
    #[test]
    fn replacement_move_keeps_destination_when_source_is_locked() {
        use std::os::windows::fs::OpenOptionsExt;
        use windows_sys::Win32::Storage::FileSystem::{
            FILE_FLAG_BACKUP_SEMANTICS, FILE_SHARE_READ, FILE_SHARE_WRITE,
        };
        let root = tempfile::tempdir().unwrap();
        let source = root.path().join("source");
        let destination = root.path().join("destination");
        fs::create_dir(&source).unwrap();
        fs::create_dir(&destination).unwrap();
        fs::write(destination.join("data"), b"preserved").unwrap();
        let _lock = fs::OpenOptions::new()
            .read(true)
            .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE)
            .custom_flags(FILE_FLAG_BACKUP_SEMANTICS)
            .open(&source)
            .unwrap();
        let filesystem = DeviceFilesystem::new(&Config::for_test("test")).unwrap();
        let path = |native: &Path| EIPPath {
            path: device_path::from_native(native).unwrap(),
        };
        assert!(
            filesystem
                .rename(&path(&source), &path(&destination), true)
                .is_err()
        );
        assert_eq!(fs::read(destination.join("data")).unwrap(), b"preserved");
    }

    #[cfg(windows)]
    #[test]
    fn replacement_move_preserves_source_when_destination_contains_it() {
        let root =
            std::env::temp_dir().join(crate::operation::random_selector("ancestor-move").unwrap());
        let destination = root.join("Parent");
        let source = destination.join("source");
        fs::create_dir_all(&source).unwrap();
        fs::write(source.join("data"), b"preserved").unwrap();
        let filesystem = DeviceFilesystem::new(&Config::for_test("test")).unwrap();
        let original = EIPPath {
            path: device_path::from_native(&source).unwrap(),
        };
        let target = EIPPath {
            path: device_path::from_native(&root.join("parent")).unwrap(),
        };
        assert!(filesystem.rename(&original, &target, true).is_err());
        assert_eq!(fs::read(source.join("data")).unwrap(), b"preserved");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    #[cfg(any(target_os = "linux", target_os = "macos"))]
    fn atomic_rename_classifies_unsupported_primitives() {
        assert_eq!(
            PathError::from_io(std::io::Error::from_raw_os_error(libc::EXDEV)),
            PathError::Unsupported
        );
        for number in [libc::ENOSYS, libc::EINVAL, libc::EOPNOTSUPP, libc::EXDEV] {
            assert_eq!(
                PathError::from_io(atomic_rename_error(std::io::Error::from_raw_os_error(
                    number
                ))),
                PathError::Unsupported
            );
        }
        for number in [libc::ENOENT, libc::EACCES, libc::EIO, libc::EEXIST] {
            assert_eq!(
                atomic_rename_error(std::io::Error::from_raw_os_error(number)).raw_os_error(),
                Some(number)
            );
        }
    }

    #[test]
    fn replacement_move_publishes_a_whole_nonempty_directory() {
        let root = std::env::temp_dir()
            .join(crate::operation::random_selector("replacement-test").unwrap());
        fs::create_dir(&root).unwrap();
        let source = root.join("candidate");
        let destination = root.join("review");
        fs::create_dir(&source).unwrap();
        fs::create_dir(&destination).unwrap();
        fs::write(source.join("SKILL.md"), "new").unwrap();
        fs::write(destination.join("SKILL.md"), "old").unwrap();
        fs::write(destination.join("obsolete"), "old").unwrap();
        let filesystem = DeviceFilesystem::new(&Config::for_test("test")).unwrap();
        let source_path = EIPPath {
            path: device_path::from_native(&source).unwrap(),
        };
        let destination_path = EIPPath {
            path: device_path::from_native(&destination).unwrap(),
        };
        // Native Windows may classify a nonempty destination as access denied.
        assert!(
            filesystem
                .rename(&source_path, &destination_path, false)
                .is_err()
        );
        assert_eq!(fs::read_to_string(source.join("SKILL.md")).unwrap(), "new");
        assert_eq!(
            fs::read_to_string(destination.join("SKILL.md")).unwrap(),
            "old"
        );
        filesystem
            .rename(&source_path, &destination_path, true)
            .unwrap();
        assert_eq!(
            fs::read_to_string(destination.join("SKILL.md")).unwrap(),
            "new"
        );
        assert!(!destination.join("obsolete").exists());
        assert!(!source.exists());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn registered_staging_publishes_to_the_held_destination_parent() {
        use std::io::Write;
        let root = tempfile::tempdir().unwrap();
        let stage = root.path().join("stage");
        let destination = root.path().join("destination");
        fs::create_dir(&stage).unwrap();
        fs::create_dir(&destination).unwrap();
        let mut device = DeviceFilesystem::new(&Config::for_test("test")).unwrap();
        Arc::get_mut(&mut device)
            .unwrap()
            .set_staging_directories(&[StagingDirectory {
                root: root.path().into(),
                directory: stage.clone(),
            }])
            .unwrap();
        let filesystem = device.for_session();
        let target = EIPPath {
            path: device_path::from_native(&destination.join("target")).unwrap(),
        };
        let mut candidate = filesystem.create_candidate(&target).unwrap();
        candidate.reserve_bytes(4).unwrap();
        candidate.file.write_all(b"data").unwrap();
        assert!(stage.join(&candidate.name).exists());
        assert_eq!(fs::read_dir(&destination).unwrap().count(), 0);
        #[cfg(unix)]
        let published_parent = {
            let held = root.path().join("held");
            fs::rename(&destination, &held).unwrap();
            fs::create_dir(&destination).unwrap();
            held
        };
        // Windows keeps the open destination directory pinned against renaming.
        #[cfg(windows)]
        let published_parent = {
            assert!(fs::rename(&destination, root.path().join("held")).is_err());
            destination.clone()
        };
        assert!(candidate.verify_complete(4).unwrap());
        filesystem
            .publish_candidate(&mut candidate, &target, false)
            .unwrap();
        assert_eq!(fs::read(published_parent.join("target")).unwrap(), b"data");
        #[cfg(unix)]
        assert!(!destination.join("target").exists());
        assert_eq!(fs::read_dir(stage).unwrap().count(), 0);
        assert_eq!(device.staging_usage(), (0, 0));
    }

    #[cfg(unix)]
    #[test]
    fn staging_selection_and_destination_share_one_resolution() {
        let root = tempfile::tempdir().unwrap();
        let private = root.path().join("private");
        let shared = root.path().join("shared");
        let stage = shared.join("stage");
        fs::create_dir(&private).unwrap();
        fs::create_dir(&shared).unwrap();
        fs::create_dir(&stage).unwrap();
        let link = root.path().join("link");
        std::os::unix::fs::symlink(&private, &link).unwrap();
        let mut device = DeviceFilesystem::new(&Config::for_test("test")).unwrap();
        Arc::get_mut(&mut device)
            .unwrap()
            .set_staging_directories(&[StagingDirectory {
                root: shared.clone(),
                directory: stage.clone(),
            }])
            .unwrap();
        let filesystem = device.for_session();
        let target = EIPPath {
            path: device_path::from_native(&link.join("target")).unwrap(),
        };
        for (next, expected) in [(&shared, &private), (&private, &stage)] {
            let resolved = filesystem.resolve_entry(&target).unwrap();
            fs::remove_file(&link).unwrap();
            std::os::unix::fs::symlink(next, &link).unwrap();
            let candidate = filesystem
                .create_candidate_resolved(&target, &resolved)
                .unwrap();
            assert!(expected.join(&candidate.name).exists());
            assert!(!shared.join(&candidate.name).exists());
            drop(candidate);
        }
        assert_eq!(device.staging_usage(), (0, 0));
    }

    #[test]
    fn scoped_staging_quota_keeps_siblings_independent_and_releases_both_charges() {
        let device = StagingQuota::new(12, 2).unwrap();
        let first = device.for_session((8, 1));
        let sibling = device.for_session((8, 1));
        let mut a = first.reserve_object().unwrap();
        a.reserve_bytes(8).unwrap();
        assert!(matches!(first.reserve_object(), Err(PathError::Quota)));
        assert!(matches!(a.reserve_bytes(1), Err(PathError::Quota)));
        let mut b = sibling.reserve_object().unwrap();
        assert!(matches!(b.reserve_bytes(8), Err(PathError::Quota)));
        assert_eq!(sibling.usage(), (0, 1));
        b.reserve_bytes(4).unwrap();
        assert_eq!(device.usage(), (12, 2));
        let third = device.for_session((8, 1));
        assert!(matches!(third.reserve_object(), Err(PathError::Quota)));
        assert_eq!(third.usage(), (0, 0));
        drop(a);
        b.reserve_bytes(4).unwrap();
        assert_eq!(device.usage(), (8, 1));
        assert_eq!(first.usage(), (0, 0));
        drop(b);
        assert_eq!(device.usage(), (0, 0));
    }

    #[test]
    fn failed_candidate_deletion_retains_session_owner_and_device_quota_until_retry() {
        let directory =
            std::env::temp_dir().join(crate::operation::random_selector("candidate-test").unwrap());
        fs::create_dir(&directory).unwrap();
        let mut config = Config::for_test("device-test");
        config.limits.max_staged_file_bytes = 4;
        config.limits.max_staged_file_objects = 1;
        config.limits.max_device_staged_file_bytes = 4;
        config.limits.max_device_staged_file_objects = 1;
        let device = DeviceFilesystem::new(&config).unwrap();
        let first = device.for_session();
        let sibling = device.for_session();
        let destination = EIPPath {
            path: device_path::from_native(&directory.join("target")).unwrap(),
        };
        let mut candidate = first.create_candidate(&destination).unwrap();
        candidate.reserve_bytes(4).unwrap();
        assert_eq!(
            candidate.name.len(),
            CANDIDATE_PREFIX.len() + CANDIDATE_RANDOM_BYTES * 2
        );
        let named = directory.join(&candidate.name);
        let displaced = directory.join("displaced");
        fs::rename(&named, &displaced).unwrap();
        fs::write(&named, b"unrelated").unwrap();
        assert!(candidate.delete().is_err());
        drop(candidate);
        assert_eq!(first.pending_cleanup.lock().unwrap().len(), 1);
        let started = std::sync::Barrier::new(2);
        let checked = std::sync::Barrier::new(2);
        std::thread::scope(|scope| {
            let sweep = scope.spawn(|| {
                first.retry_cleanup_with(|candidate| {
                    started.wait();
                    checked.wait();
                    candidate.delete()
                })
            });
            started.wait();
            let observed_clean = first.retry_cleanup();
            checked.wait();
            assert!(
                !observed_clean,
                "in-flight cleanup still owns the candidate"
            );
            assert!(!sweep.join().unwrap());
        });
        assert!(matches!(
            sibling.create_candidate(&destination),
            Err(PathError::Quota)
        ));
        {
            let quota = device.staging_quota.inner.state.lock().unwrap();
            assert_eq!((quota.bytes, quota.objects), (4, 1));
        }
        assert_eq!(fs::read(&named).unwrap(), b"unrelated");
        fs::remove_file(&named).unwrap();
        fs::rename(displaced, named).unwrap();
        assert!(first.retry_cleanup());
        assert!(first.retry_cleanup());
        {
            let quota = device.staging_quota.inner.state.lock().unwrap();
            assert_eq!((quota.bytes, quota.objects), (0, 0));
        }
        drop(sibling.create_candidate(&destination).unwrap());
        fs::remove_dir(directory).unwrap();
    }
}

#[cfg(unix)]
fn same_cap_file(left: &cap_std::fs::Metadata, right: &cap_std::fs::Metadata) -> bool {
    use cap_std::fs::MetadataExt;
    left.dev() == right.dev() && left.ino() == right.ino()
}

#[cfg(windows)]
fn same_cap_file(left: &cap_std::fs::Metadata, right: &cap_std::fs::Metadata) -> bool {
    use cap_primitives::fs::_WindowsByHandle;
    match (
        left.volume_serial_number(),
        left.file_index(),
        right.volume_serial_number(),
        right.file_index(),
    ) {
        (Some(left_volume), Some(left_index), Some(right_volume), Some(right_index)) => {
            left_volume == right_volume && left_index == right_index
        }
        _ => false,
    }
}

#[cfg(not(any(unix, windows)))]
fn same_cap_file(_left: &cap_std::fs::Metadata, _right: &cap_std::fs::Metadata) -> bool {
    false
}

#[cfg(unix)]
fn file_has_multiple_links(metadata: &fs::Metadata) -> bool {
    use std::os::unix::fs::MetadataExt;
    metadata.nlink() != 1
}

#[cfg(not(unix))]
fn file_has_multiple_links(_metadata: &fs::Metadata) -> bool {
    false
}

#[cfg(unix)]
fn sync_directory(directory: &Dir) -> std::io::Result<()> {
    directory.open(".")?.sync_all()
}

#[cfg(not(unix))]
fn sync_directory(_directory: &Dir) -> std::io::Result<()> {
    Ok(())
}

fn rename_no_replace(
    source_dir: &Dir,
    source: &Path,
    destination_dir: &Dir,
    destination: &Path,
) -> std::io::Result<()> {
    rename_atomic(source_dir, source, destination_dir, destination, false)
}

#[cfg(target_os = "macos")]
fn rename_atomic(
    source_dir: &Dir,
    source: &Path,
    destination_dir: &Dir,
    destination: &Path,
    exchange: bool,
) -> std::io::Result<()> {
    let source = CString::new(source.as_os_str().as_bytes()).map_err(|_| {
        std::io::Error::new(std::io::ErrorKind::InvalidInput, "source contains NUL")
    })?;
    let destination = CString::new(destination.as_os_str().as_bytes()).map_err(|_| {
        std::io::Error::new(std::io::ErrorKind::InvalidInput, "destination contains NUL")
    })?;
    let result = unsafe {
        libc::renameatx_np(
            source_dir.as_raw_fd(),
            source.as_ptr(),
            destination_dir.as_raw_fd(),
            destination.as_ptr(),
            if exchange {
                libc::RENAME_SWAP
            } else {
                libc::RENAME_EXCL
            },
        )
    };
    if result == 0 {
        Ok(())
    } else {
        Err(atomic_rename_error(std::io::Error::last_os_error()))
    }
}

#[cfg(target_os = "linux")]
fn rename_atomic(
    source_dir: &Dir,
    source: &Path,
    destination_dir: &Dir,
    destination: &Path,
    exchange: bool,
) -> std::io::Result<()> {
    let source = CString::new(source.as_os_str().as_bytes()).map_err(|_| {
        std::io::Error::new(std::io::ErrorKind::InvalidInput, "source contains NUL")
    })?;
    let destination = CString::new(destination.as_os_str().as_bytes()).map_err(|_| {
        std::io::Error::new(std::io::ErrorKind::InvalidInput, "destination contains NUL")
    })?;
    let result = unsafe {
        libc::syscall(
            libc::SYS_renameat2,
            source_dir.as_raw_fd(),
            source.as_ptr(),
            destination_dir.as_raw_fd(),
            destination.as_ptr(),
            if exchange {
                libc::RENAME_EXCHANGE
            } else {
                libc::RENAME_NOREPLACE
            },
        )
    };
    if result == 0 {
        Ok(())
    } else {
        Err(atomic_rename_error(std::io::Error::last_os_error()))
    }
}

#[cfg(any(target_os = "linux", target_os = "macos"))]
fn atomic_rename_error(error: std::io::Error) -> std::io::Error {
    if matches!(
        error.raw_os_error(),
        Some(libc::ENOSYS | libc::EINVAL | libc::EOPNOTSUPP | libc::EXDEV)
    ) {
        std::io::Error::new(std::io::ErrorKind::Unsupported, error)
    } else {
        error
    }
}

#[cfg(windows)]
fn atomic_rename_error(error: std::io::Error) -> std::io::Error {
    error
}

#[cfg(windows)]
fn rename_atomic(
    source_dir: &Dir,
    source: &Path,
    destination_dir: &Dir,
    destination: &Path,
    exchange: bool,
) -> std::io::Result<()> {
    if exchange {
        return Err(std::io::Error::new(
            std::io::ErrorKind::Unsupported,
            "directory exchange is unsupported",
        ));
    }
    source_dir.rename_with_replace(source, destination_dir, destination, false)
}

#[cfg(not(any(target_os = "macos", target_os = "linux", windows)))]
fn rename_atomic(
    _source_dir: &Dir,
    _source: &Path,
    _destination_dir: &Dir,
    _destination: &Path,
    _exchange: bool,
) -> std::io::Result<()> {
    Err(std::io::Error::new(
        std::io::ErrorKind::Unsupported,
        "atomic no-replace rename is unsupported on this platform",
    ))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum PathError {
    Invalid,
    Denied,
    NotFound,
    AlreadyExists,
    NotRegular,
    Quota,
    Unsupported,
    UnknownOutcome,
    Io,
    Internal,
}

impl PathError {
    pub(crate) fn from_io(error: std::io::Error) -> Self {
        match error.kind() {
            std::io::ErrorKind::NotFound => Self::NotFound,
            std::io::ErrorKind::AlreadyExists => Self::AlreadyExists,
            std::io::ErrorKind::PermissionDenied | std::io::ErrorKind::ReadOnlyFilesystem => {
                Self::Denied
            }
            std::io::ErrorKind::NotADirectory | std::io::ErrorKind::IsADirectory => {
                Self::NotRegular
            }
            std::io::ErrorKind::Unsupported | std::io::ErrorKind::CrossesDevices => {
                Self::Unsupported
            }
            _ => Self::Io,
        }
    }
}

#[derive(Debug)]
pub(crate) struct FilesystemInitError {
    message: String,
}

impl FilesystemInitError {
    fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
        }
    }
}

impl fmt::Display for FilesystemInitError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.message)
    }
}

impl Error for FilesystemInitError {}
