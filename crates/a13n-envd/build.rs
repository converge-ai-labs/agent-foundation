#[path = "build_support/mod.rs"]
mod build_support;

use std::{env, fs, path::PathBuf};

use prost::Message;
use prost_reflect::DescriptorPool;
use prost_types::FileDescriptorSet;
use sha2::{Digest, Sha256};
fn main() -> Result<(), Box<dyn std::error::Error>> {
    const DESCRIPTOR_PATH: &str = "protocol/eip/v1/descriptor.pb";
    println!("cargo:rerun-if-changed={DESCRIPTOR_PATH}");
    println!("cargo:rerun-if-changed=build_support/mod.rs");

    let descriptor_bytes = fs::read(DESCRIPTOR_PATH)?;
    let descriptor_set = FileDescriptorSet::decode(descriptor_bytes.as_slice())?;
    let output_dir = PathBuf::from(env::var_os("OUT_DIR").ok_or("OUT_DIR is not set")?);

    let mut prost_config = prost_build::Config::new();
    prost_config.out_dir(&output_dir);
    prost_config.btree_map(["."]);
    prost_config.compile_fds(descriptor_set)?;

    let pool = DescriptorPool::decode(descriptor_bytes.as_slice())?;
    let descriptor_sha256 = format!("{:x}", Sha256::digest(&descriptor_bytes));
    let wire = format!(
        "pub const EIP_DESCRIPTOR_SHA256: &str = \"{descriptor_sha256}\";\n{}",
        build_support::render(&pool).map_err(std::io::Error::other)?
    );
    fs::write(output_dir.join("eip_wire.rs"), wire)?;
    #[cfg(feature = "vm-microsandbox")]
    if env::var("CARGO_CFG_TARGET_OS")? == "linux" {
        stage_microsandbox_runtime(&output_dir)?;
    }
    Ok(())
}

#[cfg(feature = "vm-microsandbox")]
fn stage_microsandbox_runtime(output: &std::path::Path) -> Result<(), Box<dyn std::error::Error>> {
    use microsandbox_utils::{PREBUILT_VERSION, bundle_download_url, http_client};
    use std::io::{self, Error};

    const OVERRIDE: &str = "MSB_EMBED_RUNTIME_BUNDLE_PATH";
    println!("cargo:rerun-if-env-changed={OVERRIDE}");
    let destination = output.join("microsandbox-runtime.tar.gz");
    if let Some(source) = env::var_os(OVERRIDE).map(PathBuf::from) {
        println!("cargo:rerun-if-changed={}", source.display());
        let source_name = source.display();
        fs::copy(&source, destination).map_err(|error| {
            Error::other(format!("cannot stage {OVERRIDE} ({source_name}): {error}"))
        })?;
        return Ok(());
    }

    // Build scripts execute on the host; runtime selection follows the target.
    let arch = env::var("CARGO_CFG_TARGET_ARCH")?;
    let os = env::var("CARGO_CFG_TARGET_OS")?;
    let url = bundle_download_url(PREBUILT_VERSION, &arch, &os);
    let fail = |cause: &dyn std::fmt::Display| {
        Error::other(format!(
            "Microsandbox runtime for {arch}-{os} from {url}: {cause}; set {OVERRIDE} to a local runtime bundle"
        ))
    };
    // Official GitHub release checksums (confirmed against the archives).
    let sha256 = match (PREBUILT_VERSION, arch.as_str(), os.as_str()) {
        ("0.7.13", "x86_64", "linux") => {
            "c41aeefc050e97f42cd55ce55cc139efc13c6ee2dc371e8d30c325a305a5c3b1"
        }
        ("0.7.13", "aarch64", "linux") => {
            "bd95fbc51954c2c20077c782262157bf5aed17b3717c5d4494d9d34035f3432c"
        }
        _ => return Err(fail(&"no pinned SHA-256 for this release and target").into()),
    };
    println!("cargo:rerun-if-env-changed=XDG_CACHE_HOME");
    println!("cargo:rerun-if-env-changed=HOME");
    let cache = env::var_os("XDG_CACHE_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .or_else(|| {
            env::var_os("HOME")
                .filter(|home| !home.is_empty())
                .map(|home| PathBuf::from(home).join(".cache"))
        })
        .map(|base| base.join("a13n-envd/microsandbox"))
        .unwrap_or_else(|| output.to_path_buf());
    let prefix = &sha256[..12];
    let bundle = cache.join(format!("{PREBUILT_VERSION}-{arch}-{os}-{prefix}.tar.gz"));
    if !bundle_verified(&bundle, sha256).unwrap_or(false) {
        fs::create_dir_all(&cache).map_err(|error| fail(&error))?;
        let temporary = bundle.with_extension(format!("{}.tmp", std::process::id()));
        println!("cargo:warning=downloading Microsandbox runtime v{PREBUILT_VERSION} from {url}");
        let download = (|| -> io::Result<()> {
            let response = http_client().get(&url).call().map_err(Error::other)?;
            let mut reader = response.into_body().into_reader();
            io::copy(&mut reader, &mut fs::File::create(&temporary)?)?;
            if !bundle_verified(&temporary, sha256)? {
                return Err(Error::other(format!(
                    "SHA-256 mismatch (expected {sha256})"
                )));
            }
            fs::rename(&temporary, &bundle)
        })();
        if let Err(error) = download {
            let _ = fs::remove_file(temporary);
            return Err(fail(&error).into());
        }
    }
    fs::copy(bundle, destination).map_err(|error| fail(&error))?;
    Ok(())
}

#[cfg(feature = "vm-microsandbox")]
fn bundle_verified(path: &std::path::Path, expected: &str) -> std::io::Result<bool> {
    let mut hash = Sha256::new();
    std::io::copy(&mut fs::File::open(path)?, &mut hash)?;
    Ok(format!("{:x}", hash.finalize()) == expected)
}
