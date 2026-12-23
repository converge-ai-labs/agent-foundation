# a13n-envd

`a13n-envd` is the native Device daemon and Environment Interaction Protocol provider for Agent Foundation. The crate installs the `a13n-envd` binary.

## Device and Session runtime

The daemon implements EIP 1.0 over trusted stdio, authenticated HTTP(S), and outbound reverse WebSocket. One daemon owns a Device generation. Multiple independent Sessions select native or optional VM execution within its launch authority, with separate operations, process handles, transfers, receipts, and retained output.

- `initialize` negotiates the Device connection without creating a Session.
- `device.describe` and bounded `directory.list` work without a Session.
- `session.open.configuration` captures the Session boundary, working directory, command availability and lifecycle, then checks required methods.
- Session control and data frames carry the exact Session selector. Closing a Session cleans up only its resources, not its siblings or the Device.
- Explicit same-Session attachment can resume an existing owner before Session expiry with a newer owner epoch; opening a new Session never replays work or inherits process handles.

Device paths address the Host filesystem; Session paths address the selected native or guest filesystem. POSIX uses native absolute paths. Windows uses `/C:/...` and `/UNC/server/share/...`; directory discovery at `/` lists available volume roots. The fixed working directory is a default for commands and relative Host routing, not a filesystem access boundary.

The runtime supports bounded text and binary file operations, complete-candidate publication, structured foreground commands, background processes, stdin, retained stdout/stderr, cancellation, receipts, and local port observation. Opt-in [computer use](../../docs/a13n-envd/computer-use.md) adds screenshots and bounded desktop input on macOS, Linux X11, and Windows. It requires disabled Sandbox, inherited egress, and native desktop readiness. Each descriptor advertises exact methods and platform features. Session and aggregate Device quotas bound retained resources. A timeout after dispatch does not prove a mutation failed; clients must reconcile supported operations rather than blindly replay them.

## Launch configuration

Supply a trusted JSON file as an absolute path:

```bash
A13N_ENVD_RUNTIME_DIR=/absolute/path/to/private-runtime \
  a13n-envd --config /absolute/path/to/envd.json
```

```json
{
  "device_id": "device-local",
  "default_working_directory": "/absolute/path/to/workspace",
  "directory_discovery": true,
  "trusted_executable_roots": ["/usr/bin", "/bin"],
  "shell_profiles": [
    {
      "profile_id": "sh",
      "display_name": "POSIX shell",
      "native_executable": "/bin/sh",
      "fixed_arguments": ["-c"],
      "safe_base_environment": {},
      "executable_search_roots": ["/usr/bin", "/bin"],
      "max_script_bytes": 1048576,
      "allow_login_mode": false
    }
  ]
}
```

The default directory must exist; when omitted, it is captured from the daemon startup directory. `A13N_ENVD_DEVICE_ID` can supply the Device identity when the JSON does not. Executable roots and shell profiles are trusted launch policy, not Session configuration. Set both to empty for a file-only Device.

`A13N_ENVD_TRANSPORT` defaults to `stdio` and also accepts `http` or `reverse_websocket`. HTTP requires a bind address, credential file, and either native TLS or explicit loopback/private-link plaintext scope. Reverse WebSocket requires a Host URL and credential file. The daemon exposes no inbound WebSocket, browser, generic HTTP, or health endpoint. Readiness is an EIP operation. Stdio stdout is reserved for protocol frames; diagnostics go to stderr.

`connect` and `connect-service` ask the OS to prevent idle sleep during remote work and for up to five minutes after the last request. The display can turn off and lock. Use `--keep-awake off` to opt out, or `--keep-awake active` to opt in on a standalone daemon. See [idle sleep during remote work](../../docs/a13n-envd/configuration.md#idle-sleep-during-remote-work).

Envd provides [read-only Device metrics](../../docs/a13n-envd/configuration.md#system-information-and-resource-monitoring) on Linux, macOS, and Windows over the existing EIP connection and authentication. The outer daemon collects cached CPU/memory, filesystem inventory, network/disk counters, socket counts and daemon usage, with optional cgroup v2 samples on Linux. Configure Prometheus or OTLP export when you need an external monitoring backend. `device.metrics` reads observations without opening a Session. The `connect` launcher enables default sampling; other launches enable it through `monitoring` configuration. The daemon retains the latest sample rather than a history.

The [configuration guide](../../docs/a13n-envd/configuration.md) owns all bootstrap fields and limits. The [Python client guide](../../docs/a13n-envd/python-client.md) shows shared Device ownership and independent Session scopes.

## Foreground daemon or native supervision

Use `a13n-envd daemon [daemon options]` under an external service manager and let that manager own restarts. Omitting the subcommand preserves the existing foreground behavior, including caller-owned stdio EOF.

For HTTP or reverse-WebSocket deployments without a reliable service manager, use `a13n-envd supervise [daemon options]`. The native parent starts this same executable as a separate daemon child. Any child exit, including zero, consumes one of three lifetime replacement attempts with 1/2/4-second backoff. Operator stop cancels replacement, requests drain and forcibly retires the owned tree after a three-second grace period. Windows reuses the existing kill-on-close Job ownership; Unix uses a private lifetime pipe and a dedicated daemon process group. This mode rejects stdio and does not probe for live hangs.

Each replacement preserves the installation identity, launch configuration and credential files, but creates a fresh generation. Old Sessions and handles become invalid; interrupted commands are never replayed. Readiness still requires an authenticated EIP handshake and a new Session probe. See [launch ownership](../../docs/a13n-envd/configuration.md#daemon-lifetime-and-restarts) for deployment guidance.

## Security and cleanup

Sessions use the configured execution identity and selected Sandbox/egress boundary. On Linux, an omitted execution UID/GID preserves the launcher identity; an explicit pair selects a provisioned account. Commands and file RPCs use that identity, while explicit sudo changes only the invoking command's authority. Linux deployments can opt into [Session egress](../../docs/a13n-envd/egress.md) for transparent destination policy and HTTPS header credential injection. Put mutually untrusted workloads behind separate Host-managed accounts, containers, VMs, or equivalent boundaries. Executable selection and resource accounting are not isolation.

Process cleanup owns the initial Unix process group or a non-breakaway Windows Job. Windows assigns a suspended child before execution and retains kill-on-close ownership. Platform limitations remain explicit in descriptors. Neither a process group nor a Job implies filesystem or network containment.

Complete-candidate writes publish via a same-filesystem rename after verification. They do not promise exclusive filesystem access or compare-and-swap: commands and external writers may race. The [operations guide](../../docs/a13n-envd/operations.md) explains capacity, output evidence, cleanup, and uncertain outcomes.

## Binary flavors

Ordinary builds enable the default `desktop` feature without VM backends. Build the headless slim daemon with `cargo build --locked -p a13n-envd --no-default-features`; it retains native isolation/egress, transports/TLS, monitoring/export, enrollment, supervision and update while excluding native desktop dependencies. Slim rejects computer-use opt-in before transport startup. Linux VM builds include desktop support and both VM backends. `--build-variant` reports `default`, `slim` or `vm` independently of `--version`.

Release archives add `-slim` or `-vm` before the extension; ordinary names stay unchanged. Installers default to ordinary, while `update` preserves its compiled flavor unless `--variant` explicitly switches it, including at the same version. Standard/slim sandbox images copy slim, desktop copies ordinary, and existing VM image tags copy VM. [Installation](../../docs/a13n-envd/installation.md) covers migration from older updaters.

## VM workers (Linux)

Default binaries and sandbox images use native execution without VM SDKs or runtime assets. Linux `-vm` archives and `vm`, `slim-vm`, and `desktop-vm` image tags opt into both embedded Rust SDK backends and their runtime assets. Release and development-image builds run natively on Linux x86_64 and ARM64. VM execution requires accessible Linux KVM and image-registry access. macOS and Windows binaries retain native execution; these Envd VM backends currently target Linux.

`make rust-build`, `make rust-check`, and `make rust-test` use the default native-only features. On Linux, use `make rust-vm-build`, `make rust-vm-lint`, and `make rust-vm-test` to opt into both VM backends. Set `VM_FEATURES=vm-boxlite` or `VM_FEATURES=vm-microsandbox` to select one backend. Install a C compiler and the Rust toolchain for VM development. Builds and checks that include BoxLite also require `protoc` 3.12 or newer on `PATH`.

BoxLite mode `2` downloads the SDK's versioned prebuilt runtime; mode `1` produces check-only stubs and must not be used for executable builds. Envd acquires Microsandbox's SDK-pinned runtime at build time and embeds one static archive, then delegates extraction and runtime validation to the SDK. `MSB_EMBED_RUNTIME_BUNDLE_PATH` selects a local runtime bundle for offline builds. Asset preparation failures stop the build. Plain Cargo builds without VM features remain available for native-only development. Guest images must provide a compatible Linux userspace for the Envd executable and `/bin/sh`.

Pass this object as `session.open.configuration` on a Device with inherited networking and Full Control commands:

```json
{
  "working_directory": "/work",
  "isolation": {
    "mode": "vm",
    "backend": "boxlite",
    "image": "ubuntu:24.04",
    "cpus": 1,
    "memory_mib": 1024,
    "mounts": [
      {"source": "/absolute/host/workspace", "target": "/work", "access": "read_write"}
    ]
  }
}
```

Official Linux VM releases and sandbox images embed a slim Envd executable for the guest. The host daemon stages that worker for each VM Session; host desktop and VM features stay in the distributed executable. Local builds that omit the embedded worker stage the running Envd executable instead.

The example allocates 1 GiB of guest memory. BoxLite 0.14.1 streams the worker executable into the guest root filesystem without staging a complete archive in guest temporary storage. Size guest memory for the workload and leave room on the VM filesystem for the worker executable.

To build the same single-binary layout locally, first build and stage the slim worker. The release profile already strips both binaries:

```bash
cargo build --release --locked -p a13n-envd --no-default-features --features ""
cp target/release/a13n-envd target/release/a13n-envd-guest-worker
A13N_ENVD_GUEST_WORKER_BINARY="$PWD/target/release/a13n-envd-guest-worker" \
  cargo build --release --locked -p a13n-envd --features vm
```

VM startup errors distinguish invalid configuration, unsupported backends, timeouts and runtime failures. A bootstrap-copy failure reports the backend, configured `memory_mib`, worker size and a storage-specific remedy. The `a13n-envd.vm_start_failed` JSON diagnostic on stderr includes the failed stage and the SDK cause; bootstrap tokens are never logged.

Startup admission defaults to 120 seconds and reports the current stage and configured budget. Set `vm_startup_timeout_ms` in the daemon JSON file or `A13N_ENVD_VM_STARTUP_TIMEOUT_MS` to a positive millisecond value for slower cold-cache image pulls; the scalar environment variable overrides the JSON setting. For example, `A13N_ENVD_VM_STARTUP_TIMEOUT_MS=600000` allows ten minutes. This Device-level budget covers preparation through worker connection, not Session lifetime. Set the client's Session-open readiness timeout above that budget so it can receive the daemon's diagnostic. Cancellation or timeout stops subsequent startup phases; an in-flight SDK call remains owned until it settles, then cleanup runs serially. A stuck SDK call can retain capacity beyond the admission deadline. Cleanup failures emit `a13n-envd.vm_cleanup_pending` with the stage, private directory and retry delay (1 second, doubling to 60 seconds); capacity remains charged until reclamation succeeds. Resolve the reported storage/runtime problem before retrying opens when capacity is exhausted.

Use `microsandbox` for the other backend. Both run the ordinary Session engine as guest root and report guest POSIX paths and methods. Native Sessions and multiple VMs can coexist. Host environment variables are not inherited. Controlled/deny networking, nested native Sandbox and guest computer use are unsupported and fail without fallback.

The SDK private carrier uses a loopback TCP forward and a per-start bootstrap token. Both SDKs bind their own listener, so Envd must release the selected port before SDK binding. Deploy the broker in a trusted local network namespace: a hostile Host process that wins this bind race can receive the bootstrap token or impersonate the worker. Loopback is not a security boundary against other Host users; isolate the broker's network namespace when those users are untrusted.

VMs use standard upstream path-based mounts. Keep source paths and their ancestors stable during startup: concurrent replacement can expose a different Host object than the intended grant. The [execution contract](../../spec/a13n-envd/07-execution-isolation.md#vm-sessions) describes this risk and the deployment's responsibility. Read-only exports apply to file APIs and guest-root commands alike.

Session close, expiry or guest failure removes the VM, private runtime storage and registered upload staging. Daemon restart reclaims journaled VM state before publishing a new generation. If any stale VM record cannot be reclaimed, startup fails after attempting the sibling records; `a13n-envd.vm_generation_cleanup_failed` identifies each failing private directory. Stop the daemon and repair the reported runtime/storage problem before restarting. If a record must be removed manually, first verify that its VM and processes are stopped and reclaim its registered staging/private storage; deleting the journal alone loses cleanup ownership. Preserve the runtime-parent lock file. Files published to Host mounts survive; private guest changes do not. Files moved or hardlinked outside registered staging are ordinary workspace data. Execution is never replayed after VM loss.

Opt-in real integration checks require the built backends and KVM:

```bash
strip -o target/debug/a13n-envd-vm-test target/debug/a13n-envd
python3 crates/a13n-envd/tests/vm_linux.py target/debug/a13n-envd-vm-test boxlite
python3 crates/a13n-envd/tests/vm_linux.py target/debug/a13n-envd-vm-test microsandbox
A13N_ENVD_TEST_BINARY="$PWD/target/debug/a13n-envd-vm-test" \
  A13N_ENVD_VM_TEST_BACKENDS=boxlite,microsandbox \
  uv run --locked pytest packages/a13n-envd-client/tests/eip/test_vm_e2e.py
```

The stripped copy reduces the data copied during bootstrap and keeps Cargo's original binary intact. To exercise the embedded worker in a 512 MiB guest, run `vm_linux.py` against the two-stage `target/release/a13n-envd` with `--memory-mib 512`.

## Rust integration boundary

`a13n_envd::eip` exposes generated request/result types, JSON and binary codecs, method metadata, and dispatch interfaces. The IDL and generator own these protocol artifacts. The daemon's transport and execution modules are private; use the binary for deployment and the Python client or an EIP implementation for remote access.

## Installation and validation

From the repository root, build the binary that matches this checkout's Python client:

```bash
cargo build --locked --package a13n-envd
./target/debug/a13n-envd --version
```

On Windows, the executable is `target\debug\a13n-envd.exe`.

For a published installation, [install the exact native release](../../docs/a13n-envd/installation.md) matching your `a13n-envd-client` version. `cargo install a13n-envd` without a version selects the latest crate, which may not match your client. Run `make eip-check` from the repository root to validate the generated protocol artifacts, native runtime, and Python integration tests.

## License

Licensed under the Apache License 2.0.
