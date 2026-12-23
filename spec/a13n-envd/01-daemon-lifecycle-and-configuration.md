# Daemon Lifecycle and Configuration

## Design Position

One envd daemon normally serves one machine or outer sandbox, with many Host-created Sessions. Trusted startup configuration selects native execution identity, default Sandbox and egress policy, and the authority ceiling. The authenticated Host supplies each Session's execution configuration within that ceiling.

The Host chooses the launch policy and any outer Docker container, VM or equivalent deployment before launching envd. Envd prepares and cleans up native, OS-sandboxed or internal VM workers per Session. [Session Execution Isolation](07-execution-isolation.md) defines configuration admission and backend support.

## Launch and Restart Ownership

- **`a13n-envd daemon` (default):** Runs one foreground daemon; external service managers own activation and restarts.
- **`a13n-envd supervise`:** Explicit foreground supervisor for HTTP or reverse-WebSocket deployments without a service manager (rejects stdio). Restarts exited daemon children up to 3 lifetime attempts with 1s, 2s, and 4s backoff (any child exit consumes budget; live reverse-WebSocket reconnects do not). On operator stop, sends a graceful drain via a private lifetime pipe (3s grace, then forced kill on Unix or kill-on-close Windows Job, 1s reap, plus up to 3s for Unix command supervisors to retire payload groups under [native cleanup](07-execution-isolation.md#native-cleanup)). Replacement preserves launch arguments, installation state, and credential-file references, starts a new generation, and retires prior runtime state.
- **`a13n-envd restart --runtime-dir <directory>`:** Requests the runtime's native supervisor (authenticated by a per-supervisor secret in the owner-private runtime dir) to drain and relaunch using the installed executable at the original launch path. `--version <version>` verifies the binary before draining and checks the child's compiled version before activation (no-op if already at that version; neither consumes nor resets crash-restart budget; stop takes priority).
- **Sandbox image:** The source-built sandbox image runs its default network daemon under native supervision after one-time credential setup; its desktop launcher owns display/human-access processes separately.

## Optional Health Probe

Trusted config can enable a plaintext HTTP liveness listener via `health.enabled` (default `false`, `A13N_ENVD_HEALTH_ENABLED`) and `health.bind` (default `127.0.0.1:8080`, `A13N_ENVD_HEALTH_BIND`; numeric IP + port, bind failure fails startup). `GET`/`HEAD` on `/healthz` and `/ping` return `200` (`ok\n` on GET, uncached); other methods return `405` and other paths `404`. Serves no EIP, metrics, credentials, or Device info, requires no auth, and tracks local daemon event-loop liveness independently of outbound reconnects.

## Device Identity and Generation

`device_id` identifies the daemon installation, not a folder, Environment definition, Session or Run. An operator can provide it explicitly; otherwise envd creates and persists one in its installation state directory. Display name and description are optional metadata, never routing authority. One active reverse connection represents this Device at its Host.

Each process start creates a fresh nonzero unsigned 64-bit `generation`. Reconnection retains it; restart changes it. This is an equality fence, not a durable recovery mechanism. Session, process, output, operation and transfer selectors are invalid after restart. Native workspace files are unaffected.

A Host binds its registered Device to an endpoint or authenticated attachment and expected identity. First-contact discovery is a trusted registration action. An ID or display name alone does not authenticate a daemon. Device identity is independent of working directory. Clients discover or select a path before opening a Session.

## Trusted Configuration

Bootstrap contains only what the daemon needs to run:

- installation identity and optional display metadata;
- installation-state and disposable-runtime directories;
- stdio, HTTP or reverse-WebSocket transport settings and credentials;
- the local [idle sleep policy](#idle-sleep-policy);
- [resource monitoring](11-resource-monitoring.md) sampling interval and observation targets, enabled by default for `connect` and opt-in for other daemon launches;
- `default_working_directory` and `directory_discovery` (default `true`);
- native execution UID/GID and `allow_sudo` policy;
- tagged `sandbox` (`disabled`, Linux `filesystem`, or `restricted` with directory grants) and `egress` (`inherit`, `deny` or `controlled`);
- explicit Full Control or shell profiles and executable search configuration;
- generous finite per-Session and aggregate resource limits;
- inactivity, optional maximum lifetime, completed-history retention and collection settings.

An omitted default working directory uses the daemon's startup cwd. An explicit value is an absolute native path. Envd resolves it to an absolute Device path and returns it in Device info. The default is a working starting point, not an access boundary. Restricted Sandbox supplies a fixed grant list, independent of the default directory; disabled Sandbox adds no filesystem ceiling. Unavailable defaults remain visible but fail Session opening; they do not prevent clients from selecting another path.

`full_control: true`, or `A13N_ENVD_FULL_CONTROL=1`, enables native command execution without shell-profile declarations. It selects a platform shell and preserves inherited `PATH` order and command environment, excluding daemon bootstrap variables and [native OTLP metrics settings](11-resource-monitoring.md#native-otlp-export). Full Control uses the execution account's authority and native sudoers, not a daemon-owned command allowlist. Explicit shell profiles and executable roots are an alternative to Full Control, not an additional policy layered over it. The flag does not alter an outer container, account or sandbox.

`computer_use: true`, `A13N_ENVD_COMPUTER_USE=true`, or `--computer-use true` explicitly enables [native computer use](10-computer-use.md). It is independent of Full Control and defaults off. Unsupported platform or execution-boundary combinations fail startup rather than exposing the host desktop through a restricted worker.

`vm_startup_timeout_ms`, or `A13N_ENVD_VM_STARTUP_TIMEOUT_MS`, configures the Device-wide VM startup admission budget in positive milliseconds (default `120000`). It covers preparation, image acquisition, VM startup and worker connection, and is fixed at daemon launch rather than selected by a Session. Timeout reports the current stage and budget; in-flight SDK work remains owned until settlement and cleanup, as defined by [VM reclamation](09-resource-lifetime-and-reclamation.md#vm-reclamation). Native Session admission and Session lifetime are unaffected.

Clients supply working directory, Sandbox, egress, command availability, lifecycle and isolation through `session.open.configuration`. Existing Sessions retain their effective configuration. Disabling directory discovery removes only Device-level enumeration; known paths and ordinary Session file access remain usable. No EIP method changes the daemon's launch identity or authority ceiling.

Configuration precedence is defaults, JSON file, `A13N_ENVD_CONFIG_JSON`, scalar `A13N_ENVD_*` variables, then explicit CLI arguments. The JSON environment layer accepts the same strict schema as the file, including nested limits and shell profiles. Objects merge recursively; arrays and scalar values replace earlier values. Every supplied JSON layer is validated even if a later layer overrides it. UID/GID pairing is validated after merging. Configuration requires valid types, required transport fields and positive finite bounds. Transport credentials stay out of command arguments, URLs, logs and child environment values. Native permissions protect configuration and runtime files within the chosen deployment boundary; envd does not claim to hide them from arbitrary code running as the same account.

`DaemonLimits` bounds concurrent Sessions, operations, commands, transfers, output records/bytes and staging bytes. Per-Session limits prevent one owner from accidentally consuming all capacity, while aggregate limits apply across every Session. Protocol messages, queues and individual transfers remain bounded. Capacity is reserved before allocation or native dispatch and released only after actual cleanup. Exhaustion triggers collection of eligible resources before returning `busy` or `quota_exceeded`; it does not terminate healthy sibling work.

The configured response limit reserves space for the envelope, four maximum encoded output previews, and a minimal output page. A command error can report stdout and stderr directly and repeat both previews inside process evidence.

Client-actionable bounds and lifecycle timings appear in the descriptor. Specific default sizes and collection intervals are implementation tuning, not additional wire protocols. [Resource Lifetime](09-resource-lifetime-and-reclamation.md) owns eligibility and cleanup semantics.

Optional [browser control](12-browser.md#authority-and-configuration) is disabled by default and admitted only for outbound reverse WebSocket, excluding `connect-service`. Browser policy, channel, managed executable, and managed profile are local bootstrap choices.

## Idle Sleep Policy

`keep_awake` accepts `off` or `active` through JSON, `A13N_ENVD_KEEP_AWAKE`, or `--keep-awake`. `connect` and `connect-service` (including `connect-link`) default to `active`. Standalone launches, including supervised HTTP and reverse WebSocket, default to `off`. Session workers and the Linux managed broker run with power management off. The setting belongs to the local launch, outside saved credentials, Device descriptors and Session configuration.

`off` performs no power probe. In `active` mode the outer daemon requests idle system sleep prevention during [active work](03-transports-and-sessions.md#activity-and-idle-sleep) or until 300 seconds after the most recent qualifying Host request, whichever ends later. Long work receives no additional grace period on completion. The daemon releases its request on shutdown without waiting for the window. Resource observation is independent of monitoring, with bounded tolerance for missing worker observations. Native failures produce a local warning and bounded retry rate without blocking startup or EIP dispatch.

The request allows display sleep and locking. It does not grant desktop access through a lock screen. Explicit sleep, lid closure, low battery and system policy can override it.

- macOS uses `PreventUserIdleSystemSleep`.
- Windows uses `PowerRequestSystemRequired` and renews the request after detected suspension if still needed. Modern Standby on battery can limit the request to five minutes beyond the system sleep timeout.
- Linux requests suspend inhibition from a running GNOME SessionManager or KDE PowerDevil. Without either, Envd uses a login1 `sleep` inhibitor only for a sleep-class `IdleAction`, with `block-weak` or its legacy `block` equivalent. It never requests a general idle inhibitor. Missing sd-bus, unavailable services and authorization refusals can leave the Device subject to normal idle sleep.

## Execution Identity and Native Sudo

On Linux, omitting `execution.uid`/`gid` keeps the launcher's UID/GID (including root). Explicit UID/GID must be paired (0 is valid; unprivileged launchers cannot switch accounts) and apply to native Session commands, file RPCs, transfers, cwd access, and directory discovery; VM Sessions use guest identity. Switching accounts initializes supplementary groups and `HOME`, `USER`, `LOGNAME`, `SHELL`; root-to-user transitions strip supervisor signaling authority before payload execution. `execution.allow_sudo` defaults to `true` (permitting native setuid/capabilities/sudoers); `false` (`A13N_ENVD_ALLOW_SUDO=false`, `--allow-sudo false`) sets Linux `no_new_privs` on execution workers (rejected on unsupported platforms).

### Reference Sandbox Image

The sandbox image ships `standard` and `slim` variants with identical slim daemon bytes (`desktop` uses the ordinary desktop-capable daemon; opt-in `vm` tags use the VM daemon; [Executable distribution](08-protocol-source-client-and-generation.md#executable-distribution-and-installation)). Both provision `sandbox` (`1000:1000`), launch the daemon as root with that execution identity, enable native shell commands, and default to `egress.mode: inherit` (`controlled` requires runtime tools and an explicit per-Session egress policy). `standard` adds the dev toolchain, agent-browser, Chromium, and passwordless sudo; `slim` ships only daemon + base runtime.

`standard` includes an optional entrypoint initializer (`a13n-sandbox-init`) that copies missing skill directories from `/usr/local/share/a13n/skills` (or `A13N_SANDBOX_SKILLS_DIR`) into `<cwd>/.agents/skills` without overwriting existing names or failing the command on copy errors. `slim` omits this initializer.

## Generation-Private Runtime State

Runtime state contains Session bookkeeping, spool files and daemon-owned temporary data, separate from workspace files and persistent installation identity. First startup publishes one complete generated Device ID in the installation state directory. Concurrent starts reuse the same ID. Unreadable or invalid stored identity fails startup without changing the file. Removing the identity file allows the next start to generate a new ID. A lifetime lock prevents two daemon processes from using the same runtime directory. On startup, remove only recognized daemon-owned stale generation data without following links into user data; unexpected content or failed deletion is reported rather than recursively treating an arbitrary directory as disposable.

Each generation gets fresh runtime storage. Reclamation journals identify owned VM resources and staging directories for cleanup after restart; they do not recover Sessions or execution. Upload candidates remain on the destination filesystem for atomic publication and are tracked by their owning Session/operation. The daemon never garbage-collects ordinary workspace files.

## Startup and Readiness

Startup loads configuration and establishes identity and runtime ownership. When computer use is enabled, the [desktop authorization gate](10-computer-use.md#startup-authorization) must succeed before the Session registry and aggregate accounting are initialized and the configured EIP transport is admitted. Disabled-Sandbox/inherit launches retain native execution. Restricted Sandbox prepares its platform boundary for each Session worker. Controlled egress additionally prepares the private management runtime before any Session is admitted, as defined by [Execution Boundary](07-execution-isolation.md#controlled-session-egress).

Three observations are distinct:

1. Local readiness: the daemon's own resources and configured transport can run.
2. Device readiness: an authenticated/private handshake verifies identity, generation and protocol.
3. Session readiness: the selected working directory is usable and an `environment.readiness` round trip verifies the new operation scope.

A Device can stay connected with zero Sessions. Failure to open or prepare one Session leaves siblings usable. Readiness is not a reservation for future work or proof that an external service is healthy.

## Runtime Ownership

The daemon owns its Session registry, transport and aggregate accounting. Each Session owns its immutable effective configuration, worker, operation admission/evidence, processes, output and transfers. Handlers receive the selected Session explicitly; there is no mutable global current workspace.

A carrier owns delivery, not native resource identity. An accepted file commit retains its frozen destination and candidate until completion or reported failure even if Session cleanup begins. Closing cannot turn possible publication into a claim of rollback. Cleanup waits or reconciles accepted native work under bounded deadlines before releasing its charges.

Session close and collection share one cleanup path. They stop admission, abort uncommitted transfers, cancel or settle active operations, terminate owned commands, remove daemon-owned output/temp data and retire the Session. Closing one adapter does not stop its shared daemon.

## Draining and Shutdown

Operator shutdown, Host-owned stdio EOF or unrecoverable daemon failure begins drain. There is no EIP daemon-shutdown method. An externally operated daemon does not stop merely because it has no Sessions.

Drain stops new admission, closes Sessions through the same cleanup path, waits boundedly for native cleanup and closes transport/runtime ownership. Failure is reported without claiming that unknown descendants or undeleted bytes are gone. The Host can tear down the outer sandbox when stronger guarantees are required. Resource locks do not remain held across native waits.

Daemon shutdown also settles [browser ownership](12-browser.md#device-operations-and-slot-fence): close CDP sockets and terminate only Envd-managed browser processes.

## Observability and Failures

Useful observations are Device/generation, transport state, Session counts, charged resource totals, collection counts and cleanup failures. Do not include credentials, full command text, output or native paths in ordinary diagnostics.

Malformed requests, stale selectors and quota exhaustion fail at the relevant boundary. One Session's failure is not a device-wide failure. Cleanup uncertainty remains charged and is retried boundedly; forgetting ownership is not reclamation. Authentication and framing remain necessary even though the Host is trusted to select folders within the Device boundary.

Omitted `sandbox` defaults to `{"mode":"disabled"}` and omitted `egress` to `{"mode":"inherit"}`. Present objects require an explicit mode. `egress.mode: controlled` requires [controlled Session preparation](07-execution-isolation.md#controlled-session-egress) and an explicit EIP destination policy for every controlled Session; inherit and deny reject such policy. Device configuration carries no injected secret values. `A13N_ENVD_EGRESS_MODE` and `--egress-mode` select the network mode using the same startup precedence. Grants are trusted structured configuration, not command-level parameters.
