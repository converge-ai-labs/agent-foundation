//! Session-local SDK contexts share a Device generation's runtime binaries and OCI image cache.
use super::{Plan, runtime_path::RuntimePath};
use microsandbox::{
    Context, ExecEvent, LocalContext, Sandbox,
    config::GlobalConfig,
    protocol::fs::FsSetAttrs,
    setup::{InstallOptions, InstallSource, ResolvedRuntime, install_runtime, resolve_runtime},
};
use std::{
    fs, io,
    os::unix::fs::{DirBuilderExt, PermissionsExt},
    path::{Path, PathBuf},
};
use tokio::task::JoinSet;

// A static has one address. The SDK's const slice was duplicated into async
// installation code paths, embedding the entire compressed runtime seven times.
static RUNTIME_ARCHIVE: &[u8] =
    include_bytes!(concat!(env!("OUT_DIR"), "/microsandbox-runtime.tar.gz"));

async fn generation_runtime(generation: &Path) -> io::Result<ResolvedRuntime> {
    // One daemon owns the generation; only cold installs contend on this lock.
    static INSTALL: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());
    let assets = generation.join("vm-assets");
    let directory = assets.join("microsandbox");
    if !directory.try_exists()? {
        let _install = INSTALL.lock().await;
        if !directory.try_exists()? {
            fs::create_dir_all(&assets)?;
            let staging = tempfile::tempdir_in(&assets)?;
            let archive = staging.path().join("runtime.tar.gz");
            tokio::fs::write(&archive, RUNTIME_ARCHIVE).await?;
            let config = GlobalConfig {
                home: Some(staging.path().to_path_buf()),
                ..Default::default()
            };
            let runtime = install_runtime(
                &config,
                InstallOptions {
                    source: InstallSource::Archive(archive.clone()),
                    ..Default::default()
                },
            )
            .await
            .map_err(io::Error::other)?;
            fs::set_permissions(runtime.msb_path, fs::Permissions::from_mode(0o500))?;
            fs::set_permissions(runtime.libkrunfw_path, fs::Permissions::from_mode(0o400))?;
            fs::remove_file(archive)?;
            // Publish both files together. Interrupted staging stays outside vms/.
            fs::rename(staging.path(), &directory)?;
        }
    }
    resolve_runtime(&GlobalConfig {
        home: Some(directory),
        ..Default::default()
    })
    .map_err(io::Error::other)
}

pub(crate) struct Backend {
    context: LocalContext,
    image_cache: Option<PathBuf>,
    sandbox: Option<Sandbox>,
    removed: bool,
    output: JoinSet<()>,
    _path: RuntimePath,
}

impl Backend {
    pub async fn new(generation: &Path, home: &Path) -> io::Result<Self> {
        let path = RuntimePath::new(home)?;
        let runtime = generation_runtime(generation).await?;
        let image_cache = generation.join("vm-assets/microsandbox-images");
        fs::DirBuilder::new()
            .mode(0o700)
            .recursive(true)
            .create(&image_cache)?;
        let mut config = tempfile::NamedTempFile::new_in(home)?;
        serde_json::to_writer(
            config.as_file_mut(),
            &serde_json::json!({"paths": {"msb": runtime.msb_path, "libkrunfw": runtime.libkrunfw_path}}),
        )
        .map_err(io::Error::other)?;
        config.persist(home.join("config.json"))?;
        let backend = Self::open(home, path, Some(image_cache))?;
        // The SDK applies environment and managed settings above the Session file.
        let paths = &backend.context.config().paths;
        if paths.msb.as_ref() != Some(&runtime.msb_path)
            || paths.libkrunfw.as_ref() != Some(&runtime.libkrunfw_path)
        {
            return Err(io::Error::other(
                "Microsandbox settings override Envd runtime paths",
            ));
        }
        backend.context.db().await.map_err(io::Error::other)?;
        Ok(backend)
    }

    /// Recovery opens the existing catalog and socket paths for removal only.
    pub fn reopen(home: &Path) -> io::Result<Self> {
        Self::open(home, RuntimePath::new(home)?, None)
    }

    fn open(home: &Path, path: RuntimePath, image_cache: Option<PathBuf>) -> io::Result<Self> {
        let context = LocalContext::builder()
            .home(path.path())
            .config_path(home.join("config.json"))
            .build()
            .map_err(io::Error::other)?;
        if context.config().home() != path.path() {
            return Err(io::Error::other(
                "Microsandbox settings override Envd Session home",
            ));
        }
        Ok(Self {
            context,
            image_cache,
            sandbox: None,
            removed: false,
            output: JoinSet::new(),
            _path: path,
        })
    }

    pub async fn start(
        &mut self,
        plan: &Plan,
        check: &(impl Fn(&'static str) -> io::Result<()> + Sync),
    ) -> io::Result<()> {
        check("vm_create")?;
        let image_cache = self
            .image_cache
            .as_deref()
            .ok_or_else(|| io::Error::other("cannot start a reopened Microsandbox backend"))?;
        let mut builder = self
            .context
            .sandboxes()
            .builder("worker")
            .image(plan.image.as_str())
            .image_cache_dir(image_cache)
            .user("0:0")
            .cpus(plan.cpus)
            .memory(plan.memory_mib)
            .port(plan.port, super::super::worker::guest::PORT)
            .detached(false);
        for mount in plan
            .mounts
            .iter()
            .filter(|mount| mount.target != super::GUEST_DIRECTORY)
        {
            builder = builder.volume(&mount.target, |volume| {
                let volume = volume.bind(&mount.source);
                if mount.read_only {
                    volume.readonly()
                } else {
                    volume
                }
            });
        }
        let sandbox = builder
            .create()
            .await
            .map_err(|error| plan.failure("vm_create", error))?;
        let sandbox = self.sandbox.insert(sandbox);
        check("bootstrap_copy")?;
        // The 0.8.4 runtime returns EACCES executing a host-mounted ELF even
        // when the guest sees it as executable. Stage it on the guest rootfs.
        let filesystem = sandbox.fs();
        let copy = async {
            // The image must not redirect bootstrap writes into a Session mount.
            if filesystem.read_link("/opt").await.is_ok()
                || filesystem
                    .stat_with_follow(super::GUEST_DIRECTORY, false)
                    .await
                    .is_ok()
            {
                return Err(microsandbox::MicrosandboxError::InvalidConfig(
                    "guest image shadows the reserved Envd bootstrap directory".into(),
                ));
            }
            filesystem.mkdir(super::GUEST_DIRECTORY).await?;
            if filesystem.real_path(super::GUEST_DIRECTORY).await? != super::GUEST_DIRECTORY {
                return Err(microsandbox::MicrosandboxError::InvalidConfig(
                    "guest image redirects the reserved Envd bootstrap directory".into(),
                ));
            }
            filesystem
                .set_stat(
                    super::GUEST_DIRECTORY,
                    false,
                    FsSetAttrs {
                        mode: Some(0o700),
                        ..Default::default()
                    },
                )
                .await?;
            filesystem
                .copy_from_host(plan.control.join("envd"), super::GUEST_BINARY)
                .await?;
            filesystem
                .set_stat(
                    super::GUEST_BINARY,
                    false,
                    FsSetAttrs {
                        mode: Some(0o555),
                        ..Default::default()
                    },
                )
                .await?;
            filesystem
                .copy_from_host(
                    plan.control.join("bootstrap.json"),
                    super::super::worker::guest::BOOTSTRAP,
                )
                .await
        };
        copy.await
            .map_err(|error| plan.failure("bootstrap_copy", error))?;
        check("worker_exec")?;
        let mut execution = sandbox
            .exec_stream_with(super::GUEST_BINARY, |execution| {
                execution.args(["--internal-vm-worker"])
            })
            .await
            .map_err(|error| plan.failure("worker_exec", error))?;
        self.output.spawn(async move {
            let mut remaining = 4096;
            while let Some(event) = execution.recv().await {
                match event {
                    ExecEvent::Stdout(bytes) | ExecEvent::Stderr(bytes) => {
                        super::report_worker_output(
                            "microsandbox",
                            &String::from_utf8_lossy(&bytes),
                            &mut remaining,
                        );
                    }
                    ExecEvent::Failed(error) => {
                        super::report_worker_output(
                            "microsandbox",
                            &format!("worker failed: {error:?}"),
                            &mut remaining,
                        );
                        break;
                    }
                    ExecEvent::Exited { code } => {
                        super::report_worker_output(
                            "microsandbox",
                            &format!("worker exited: {code}"),
                            &mut remaining,
                        );
                        break;
                    }
                    _ => {}
                }
            }
        });
        Ok(())
    }

    pub async fn remove(&mut self) -> io::Result<()> {
        if self.removed {
            return Ok(());
        }
        self.output.abort_all();
        while self.output.join_next().await.is_some() {}
        let sandboxes = self.context.sandboxes();
        match sandboxes.get("worker").await {
            Ok(sandbox) => {
                if sandbox
                    .stop_with_timeout(std::time::Duration::from_secs(4))
                    .await
                    .is_err()
                {
                    sandbox.kill().await.map_err(io::Error::other)?;
                    sandbox.stop().await.map_err(io::Error::other)?;
                }
                sandboxes.remove("worker").await.map_err(io::Error::other)?;
            }
            Err(microsandbox::MicrosandboxError::SandboxNotFound(_)) => {}
            Err(error) => return Err(io::Error::other(error)),
        }
        self.sandbox.take();
        // Dropping the SDK context alone lets SQLite remove WAL sidecars after
        // Envd has already started recursively deleting the private home.
        let db = self.context.db().await.map_err(io::Error::other)?;
        for connection in [db.read().inner(), db.write().inner()] {
            connection.get_sqlite_connection_pool().close().await;
        }
        self.removed = true;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::MetadataExt;

    #[tokio::test]
    async fn embedded_runtime_installs_once_for_private_homes_without_kvm() {
        let generation = super::super::private_test_dir();
        let first_home = generation.path().join("vms/session-first/runtime");
        let first = Backend::new(generation.path(), &first_home).await.unwrap();
        let first_runtime = resolve_runtime(first.context.config()).unwrap();
        let assets = generation.path().join("vm-assets");
        let installed_at = fs::metadata(&assets).unwrap().modified().unwrap();
        assert!(
            first_runtime
                .msb_path
                .starts_with(assets.join("microsandbox"))
        );
        assert!(
            first_runtime
                .libkrunfw_path
                .starts_with(assets.join("microsandbox"))
        );
        let msb = fs::metadata(&first_runtime.msb_path).unwrap();
        let library = fs::metadata(&first_runtime.libkrunfw_path).unwrap();
        assert_eq!(msb.mode() & 0o777, 0o500);
        assert_eq!(library.mode() & 0o777, 0o400);
        let second_home = generation.path().join("vms/session-second/runtime");
        let second = Backend::new(generation.path(), &second_home).await.unwrap();
        assert_eq!(
            resolve_runtime(second.context.config()).unwrap(),
            first_runtime
        );
        assert_ne!(
            first.context.config().home(),
            second.context.config().home()
        );
        assert_ne!(
            fs::metadata(first_home.join("db/msb.db")).unwrap().ino(),
            fs::metadata(second_home.join("db/msb.db")).unwrap().ino()
        );
        for home in [&first_home, &second_home] {
            assert!(home.join("config.json").is_file());
            assert!(!home.join("bin").exists());
            assert!(!home.join("lib").exists());
        }
        drop(first);
        assert!(second._path.path().exists());
        let reopened = Backend::new(generation.path(), &first_home).await.unwrap();
        assert_eq!(
            resolve_runtime(reopened.context.config()).unwrap(),
            first_runtime
        );
        assert_eq!(
            fs::metadata(assets).unwrap().modified().unwrap(),
            installed_at
        );
        for (path, original) in [
            (&first_runtime.msb_path, msb),
            (&first_runtime.libkrunfw_path, library),
        ] {
            let current = fs::metadata(path).unwrap();
            assert_eq!(current.ino(), original.ino());
            assert_eq!(current.modified().unwrap(), original.modified().unwrap());
        }
    }

    #[tokio::test]
    async fn concurrent_backends_share_runtime_and_private_image_cache() {
        let generation = super::super::private_test_dir();
        let first_home = generation.path().join("vms/session-first/runtime");
        let second_home = generation.path().join("vms/session-second/runtime");
        let (first, second) = tokio::join!(
            Backend::new(generation.path(), &first_home),
            Backend::new(generation.path(), &second_home),
        );
        let first = first.unwrap();
        let second = second.unwrap();
        assert_eq!(
            resolve_runtime(first.context.config()).unwrap(),
            resolve_runtime(second.context.config()).unwrap()
        );
        let assets = generation.path().join("vm-assets");
        let cache = assets.join("microsandbox-images");
        assert_eq!(first.image_cache.as_deref(), Some(cache.as_path()));
        assert_eq!(second.image_cache.as_deref(), Some(cache.as_path()));
        assert_eq!(fs::metadata(cache).unwrap().mode() & 0o777, 0o700);
        assert_eq!(fs::read_dir(assets).unwrap().count(), 2);
    }
}
