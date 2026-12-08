//! Physical ownership of native worker state, including across broker restarts.
use super::boundary::{GrantSource, grant_identity, open_grant};
use crate::runtime::RuntimeState;
use serde::{Deserialize, Serialize};
use std::{
    fs, io,
    path::{Path, PathBuf},
};

pub(crate) const JOURNALS: &str = "native-workers";

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Record {
    path: PathBuf,
    identity: GrantSource,
    #[cfg(windows)]
    job: String,
}

pub(crate) struct StateDirectory {
    pub path: PathBuf,
    record: Record,
    journal: Option<PathBuf>,
    // The generation lock outlives worker termination and storage cleanup.
    _runtime: Option<RuntimeState>,
    cleanup_on_drop: bool,
}

fn random_id() -> io::Result<String> {
    let mut bytes = [0; 16];
    getrandom::fill(&mut bytes).map_err(|error| io::Error::other(error.to_string()))?;
    Ok(format!("{:032x}", u128::from_ne_bytes(bytes)))
}

impl StateDirectory {
    pub fn new(
        runtime: Option<&RuntimeState>,
        identity: Option<super::Identity>,
    ) -> io::Result<Self> {
        let name = format!("a13n-session-{}", random_id()?);
        let parent = fs::canonicalize(std::env::temp_dir())?;
        let mut builder = tempfile::Builder::new();
        builder.prefix(&name).rand_bytes(0);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            builder.permissions(fs::Permissions::from_mode(0o700));
        }
        let dir = builder.tempdir_in(parent)?;
        let path = dir.path().to_owned();
        let file = open_grant(&path)?;
        let record = Record {
            path: path.clone(),
            identity: grant_identity(&file)?,
            #[cfg(windows)]
            job: format!("Global\\a13n-envd-{}", random_id()?),
        };
        // Publish the complete identity record before handing the directory to a worker.
        let journal = if let Some(runtime) = runtime {
            let journals = runtime.generation().join(JOURNALS);
            fs::create_dir_all(&journals)?;
            let mut temp = tempfile::NamedTempFile::new_in(&journals)?;
            serde_json::to_writer(temp.as_file_mut(), &record).map_err(io::Error::other)?;
            temp.as_file().sync_all()?;
            let journal = journals.join(name);
            temp.persist_noclobber(&journal)
                .map_err(|error| error.error)?;
            #[cfg(unix)]
            {
                fs::File::open(&journals)?.sync_all()?;
                fs::File::open(runtime.generation())?.sync_all()?;
            }
            Some(journal)
        } else {
            None
        };
        let directory = Self {
            path: dir.keep(),
            record,
            journal,
            _runtime: runtime.cloned(),
            cleanup_on_drop: true,
        };
        #[cfg(windows)]
        if identity.is_some() {
            return Err(io::Error::other(
                "Windows workers do not accept Unix identities",
            ));
        }
        #[cfg(unix)]
        if let Some(identity) = identity {
            use std::os::fd::AsRawFd;
            if unsafe { libc::fchown(file.as_raw_fd(), identity.uid, identity.gid) } != 0 {
                return Err(io::Error::last_os_error());
            }
        }
        Ok(directory)
    }

    #[cfg(windows)]
    pub fn job_name(&self) -> &str {
        &self.record.job
    }

    pub fn retain(mut self) {
        self.cleanup_on_drop = false;
    }

    pub fn remove(mut self) -> io::Result<()> {
        self.cleanup_on_drop = false;
        self.cleanup()
    }

    fn cleanup(&self) -> io::Result<()> {
        self.record.remove(false)?;
        if let Some(journal) = &self.journal {
            fs::remove_file(journal)?;
        }
        Ok(())
    }
}

impl Drop for StateDirectory {
    fn drop(&mut self) {
        if self.cleanup_on_drop
            && let Err(error) = self.cleanup()
        {
            eprintln!(
                "worker state cleanup failed for {}: {error}",
                self.path.display()
            );
        }
    }
}

impl Record {
    fn remove(&self, recovery: bool) -> io::Result<()> {
        let metadata = match fs::symlink_metadata(&self.path) {
            Ok(metadata) => metadata,
            Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(()),
            Err(error) => return Err(error),
        };
        if !metadata.is_dir() || metadata.is_symlink() {
            return Err(io::Error::other("worker state directory was replaced"));
        }
        #[cfg(unix)]
        let file = {
            use std::os::unix::fs::OpenOptionsExt;
            fs::OpenOptions::new()
                .read(true)
                .custom_flags(libc::O_NOFOLLOW | libc::O_DIRECTORY)
                .open(&self.path)?
        };
        #[cfg(windows)]
        let file = {
            use std::os::windows::fs::OpenOptionsExt;
            use windows_sys::Win32::Storage::FileSystem::*;
            fs::OpenOptions::new()
                .access_mode(FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES | DELETE)
                .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE)
                .custom_flags(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
                .open(&self.path)?
        };
        if grant_identity(&file)? != self.identity {
            return Err(io::Error::other("worker state directory identity changed"));
        }
        #[cfg(unix)]
        {
            if recovery {
                match cap_primitives::fs::remove_open_dir_all(file.try_clone()?) {
                    Err(error) if error.kind() == io::ErrorKind::PermissionDenied => {
                        restore_directory_access(&file, self.identity.device)?;
                    }
                    result => return result,
                }
            }
            cap_primitives::fs::remove_open_dir_all(file)
        }
        #[cfg(windows)]
        {
            let _ = recovery;
            crate::windows_directory::Dir::remove_open_tree(file)
        }
    }
}

// Repair owner permissions only on opened directories in the recorded tree.
// Symlinks and hardlinked files must never change permissions on workspace data.
#[cfg(unix)]
fn restore_directory_access(dir: &fs::File, device: u64) -> io::Result<()> {
    use std::os::unix::fs::{MetadataExt, PermissionsExt};
    let meta = dir.metadata()?;
    if meta.dev() != device || meta.uid() != unsafe { libc::geteuid() } {
        return Err(io::Error::other(
            "cannot restore permissions on foreign worker directory",
        ));
    }
    let mode = meta.mode();
    if mode & 0o700 != 0o700 {
        dir.set_permissions(fs::Permissions::from_mode(mode | 0o700))?;
    }
    for entry in cap_primitives::fs::read_base_dir(dir)? {
        let entry = entry?;
        if entry.file_type()?.is_dir() {
            let child = cap_primitives::fs::open_dir_nofollow(dir, Path::new(&entry.file_name()))?;
            restore_directory_access(&child, device)?;
        }
    }
    Ok(())
}

pub(crate) fn reclaim_generation(generation: &Path) -> io::Result<()> {
    let journals = generation.join(JOURNALS);
    let entries = match fs::symlink_metadata(&journals) {
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(()),
        Ok(meta) if meta.is_dir() && !meta.is_symlink() => fs::read_dir(&journals)?,
        Ok(_) => return Err(io::Error::other("invalid worker journal directory")),
        Err(error) => return Err(error),
    };
    for entry in entries {
        let entry = entry?;
        let name = entry.file_name();
        let Some(id) = name.to_str().and_then(|s| s.strip_prefix("a13n-session-")) else {
            // Unpublished temporary records cannot have launched a worker.
            if name.to_string_lossy().starts_with(".tmp") && entry.file_type()?.is_file() {
                continue;
            }
            return Err(io::Error::other("unexpected native worker journal"));
        };
        if id.len() != 32
            || !id.bytes().all(|b| b.is_ascii_hexdigit())
            || !entry.file_type()?.is_file()
        {
            return Err(io::Error::other("invalid native worker journal"));
        }
        let record: Record =
            serde_json::from_reader(fs::File::open(entry.path())?).map_err(io::Error::other)?;
        if !record.path.is_absolute() || record.path.file_name() != Some(&name) {
            return Err(io::Error::other("invalid recorded worker state path"));
        }
        #[cfg(windows)]
        crate::windows_job::WindowsJob::confirm_empty(&record.job)?;
        record.remove(true)?;
        fs::remove_file(entry.path())?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn recovery_preserves_replaced_state_and_retries_the_recorded_identity() {
        let parent = tempfile::tempdir().unwrap();
        let runtime = RuntimeState::prepare(parent.path()).unwrap();
        let state = StateDirectory::new(Some(&runtime), None).unwrap();
        let path = state.path.clone();
        let original = path.with_extension("original");
        state.retain();
        drop(runtime);
        fs::rename(&path, &original).unwrap();
        fs::create_dir(&path).unwrap();
        let marker = path.join("unrelated");
        fs::write(&marker, "preserve").unwrap();
        assert!(RuntimeState::prepare(parent.path()).is_err());
        assert_eq!(fs::read_to_string(&marker).unwrap(), "preserve");
        fs::remove_dir_all(&path).unwrap();
        fs::rename(original, &path).unwrap();
        let _runtime = RuntimeState::prepare(parent.path()).unwrap();
        assert!(!path.exists());
    }
}
