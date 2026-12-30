# Device Browser Control

## Authority and Configuration

An operator can grant the Host of an outbound reverse-WebSocket Device browser-level Chrome DevTools Protocol (CDP) access to a headed Chromium browser on the Device. Envd owns local preparation, the approved browser connection, and the managed process when it launches one. The Host authenticates and admits the tunnel. Browser control uses no EIP Session or working directory and remains independent of native computer use and Session isolation.

The trusted `browser` configuration object accepts these fields. Ordinary startup layers apply in ascending precedence: config file, JSON environment overlay, individual environment variables, and CLI options.

| JSON field    | Environment                     | CLI                     | Values/default                                                                                   |
| ------------- | ------------------------------- | ----------------------- | ------------------------------------------------------------------------------------------------ |
| `mode`        | `A13N_ENVD_BROWSER_MODE`        | `--browser`             | `off` (default), `auto`, `attach`, or `managed`                                                  |
| `channel`     | `A13N_ENVD_BROWSER_CHANNEL`     | `--browser-channel`     | `chrome` (default), `chrome-beta`, `chrome-dev`, `chrome-canary`, `chromium`, `edge`, or `brave` |
| `executable`  | `A13N_ENVD_BROWSER_EXECUTABLE`  | `--browser-executable`  | Optional absolute native path; managed launch only                                               |
| `profile_dir` | `A13N_ENVD_BROWSER_PROFILE_DIR` | `--browser-profile-dir` | Optional absolute native path; managed launch only                                               |
| `cdp_url`     | `A13N_ENVD_BROWSER_CDP_URL`     | `--browser-cdp-url`     | Optional local loopback endpoint; valid with `attach` or `auto`                                  |

`connect` and standalone `reverse_websocket` support this capability. HTTP, stdio, and `connect-service` reject non-`off` configuration at startup. On Linux, startup also rejects non-`off` with the managed broker: `egress=controlled`, or `egress=deny` without a restricted sandbox. The broker's private root cannot host a local desktop browser. A disabled daemon does not advertise browser methods and rejects direct calls. No browser setting changes Session admission.

With `connect`, the default managed profile is `<instance>/hosts/<host>/browser/<channel>/`. In standalone reverse-WebSocket mode the installation-state directory holds the same layout with a stable Host alias derived from the configured endpoint. The profile is persistent. For `auto` and `managed`, startup rejects a profile and runtime directory that resolve to the same path or when either contains the other.

## Device Operations and Slot Fence

The authenticated EIP carrier advertises browser methods in `available_methods`. Each request supplies `expected_device_id` and `expected_generation` without Session selectors. A Device or generation mismatch returns `ProtocolIncompatible`. Results contain `device_id`, `generation`, `slot`, `policy`, `channel`, and `phase`, with optional `mode`, `reason`, `browser_name`, and `retained_slot`.

| Method                       | Additional arguments                                     | Acceptance and effect                                                                                                                                                                                                     |
| ---------------------------- | -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `browser.describe`           | None                                                     | Returns the snapshot without a local probe or launch.                                                                                                                                                                     |
| `browser.prepare`            | `expected_slot`; optional `mode` (`attach` or `managed`) | Rotates the slot and returns `preparing`. The selected mode must comply with daemon policy. Omitted mode under `auto` selects attach first. A same-mode call on an active slot returns its current state without new I/O. |
| `browser.open_cdp`           | `expected_slot`, `tunnel_token`                          | Claims a `prepared` socket for one tunnel. Disconnect closes the local socket.                                                                                                                                            |
| `browser.open_resumable_cdp` | `expected_slot`, `tunnel_token`, `continuity_key`        | Claims a `prepared` or retained socket for a fresh CDP epoch.                                                                                                                                                             |
| `browser.stop`               | `expected_slot`, `action` (`disconnect` or `stop`)       | Cancels preparation or closes active or retained sockets. `stop` also terminates any Envd-managed browser. The Host observes completion after `stopping`.                                                                 |

Envd generates an opaque `slot` even in `idle`. Mutations require the current slot. Stale slots, incompatible active modes and duplicate claims return `Conflict`. The Host reconciles uncertain outcomes through `browser.describe`; neither open method retries implicitly. Both secrets contain 1–256 printable ASCII characters (33–126) and stay out of logs and snapshots.

Preparation proceeds from `preparing` through `awaiting_approval` (attach) or `launching` (managed) to `prepared`. Only the preparing EIP carrier can claim this socket. An unclaimed socket expires after 30 seconds and reports `disconnected`. Both open methods return `opening` before the outbound upgrade and report `connected` on success. Preparation failure, any initial upgrade failure and terminal resume failures report `failed` and close the local socket. Only a transient upgrade failure on an already retained socket can return to `disconnected` with `retained_slot`. Loss of the carrier cancels unclaimed work and closes its tunnel. Tunnel failure leaves EIP and its Sessions usable. A graceful daemon shutdown closes all sockets and terminates only Envd-managed processes.

### Resumable CDP epochs

The first resumable claim binds the approved local socket to its original slot, daemon generation, configured endpoint, Device credential and Host-provided continuity key. A connected resumable socket reports that original identity as `retained_slot`. It is an observation, not a mutation precondition. When `Target.attachToBrowserTarget` is rejected on the first epoch, Envd uses the same socket for one ordinary tunnel with no `retained_slot`.

On transient tunnel or carrier loss, Envd discards partial frames, rotates `slot`, and reports `stopping` without `retained_slot`. It detaches the epoch's browser session on the physical CDP root. Only a successful `Target.detachFromTarget` reply within three awake seconds permits `disconnected` with `retained_slot`. Envd drains and discards local events while detached.

A new authenticated carrier or the current carrier can claim that retained socket with the current `expected_slot`, the same binding and a fresh tunnel token. The reply preserves `slot` and `retained_slot`. Reclaim never probes, launches, changes mode or redials Chrome. A failed binding check rejects the claim. Local closure, failed detach, expiry, credential change, revocation and explicit disconnect or stop clear retention. A subsequent connection then requires fresh preparation.

Retention ends after five minutes awake since detach or twelve hours including sleep since verified remote activity, whichever comes first. Failed upgrades and local events renew neither deadline. Before forwarding a command, Envd compares elapsed and awake monotonic time since the epoch started or the previous verified activity. More than 20 seconds of additional suspend time fences the epoch so buffered commands cannot reach Chrome after a long sleep.

Each epoch uses a fresh flattened browser session as the logical root. Envd reserves negative request IDs for physical-root control. Host request IDs are positive signed 32-bit integers; Envd adds the preceding epoch's high-water mark, tracks the epoch's maximum wire ID, and terminates the connection on non-positive IDs or signed 32-bit overflow. It injects the browser session for root commands and preserves child session IDs. Replies restore the Host ID even for errors without `sessionId`. Only current browser and live descendant events pass through, with the logical root's session ID removed. Old replies and events are discarded. In-flight effects remain unknown; no command is replayed.

## Local Browser Preparation

### Attach

By default, Envd reads `DevToolsActivePort` from the selected channel's user data directories. On Linux, a set `CHROME_USER_DATA_DIR` selects the sole directory for Chrome and Chromium channels; an empty or unresolvable override reports `endpoint_unreadable`. Otherwise the primary directory is under `CHROME_CONFIG_HOME` for those channels, then `XDG_CONFIG_HOME` or `~/.config`. Envd checks the primary directory first, followed by these package directories under the user's home, in order:

| Channel  | Additional directories                                                                                                    |
| -------- | ------------------------------------------------------------------------------------------------------------------------- |
| Chrome   | `.var/app/com.google.Chrome/config/google-chrome`                                                                         |
| Chromium | `snap/chromium/common/chromium`, `.var/app/org.chromium.Chromium/config/chromium`                                         |
| Edge     | `.var/app/com.microsoft.Edge/config/microsoft-edge`                                                                       |
| Brave    | `snap/brave/current/.config/BraveSoftware/Brave-Browser`, `.var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser` |

macOS uses the channel directory under `~/Library/Application Support`; Windows uses the channel's `User Data` under `%LOCALAPPDATA%`. The file contains a nonzero port and `/devtools/browser` or `/devtools/browser/<uuid>` on two lines. Envd dials loopback directly and tries another directory only for a missing file or a refused listener. When all candidates are exhausted, the result is `no_listener` if any valid file named a refused listener, or `no_endpoint` otherwise.

An operator-configured `cdp_url` replaces file discovery. It accepts `http` or `ws` with an explicit nonzero port and host `127.0.0.1`, `[::1]`, or `localhost` (literal IPv4 loopback, then IPv6 loopback on refusal). Credentials, query strings, fragments, and redirects are rejected. A `ws` URL must name `/devtools/browser` or `/devtools/browser/<uuid>`. An `http` URL accepts no path, `/`, or `/json/version`; Envd sends an HTTP/1.1 `GET /json/version` with the literal loopback Host header and `Accept-Encoding: identity`. The request has a 3-second timeout and a 64 KiB body limit. The JSON `webSocketDebuggerUrl` must be a valid loopback `ws` URL on the same port with a browser-level path. Only local operator configuration supplies the endpoint; EIP requests and browser state carry no endpoint URL.

Envd reports `awaiting_approval` for up to 120 seconds during WebSocket upgrade. A 403 during discovery or upgrade reports `approval_rejected`. Envd retains the exact approved socket for the tunnel and does not terminate the attached browser or issue `Browser.close` during attach cleanup.

### Managed

Envd discovers the configured channel or uses the trusted executable override. The managed profile is created or adopted only when empty or already marked as an Envd profile, outside personal browser directories (including package directories and any explicit user data override), and exclusively locked for the lifetime of the owned process. Envd checks for overlap before and after creating the managed directory, and rejects unresolved personal paths before marking the directory as owned.

Envd launches the browser with `--user-data-dir=<managed_profile_dir>`, `--remote-debugging-address=127.0.0.1`, `--remote-debugging-port=0`, `--no-first-run`, `--no-default-browser-check`, and `about:blank`. Envd waits up to 20 seconds for the managed endpoint and upgrades its browser-level socket. Preparation can reuse a still-running browser that Envd launched. Explicit stop and graceful shutdown request browser exit, with bounded forced cleanup if the owned process does not leave.

### Auto

Auto falls back from file discovery only for `no_endpoint` or `no_listener` after a brief re-read and retry of each refused candidate. With `cdp_url`, only an explicit TCP refusal on the initial endpoint after a brief retry triggers fallback. The snapshot records the fallback reason while preparing or connected. Invalid or unreadable endpoints, malformed HTTP responses, other connection errors, timeouts, approval rejection, and subsequent socket closure do not trigger fallback. Explicit `attach` under `auto` has no managed fallback.

## Reverse WebSocket CDP Profile

Envd dials the same configured URL with the same TLS trust and Device Bearer credential as the owning EIP carrier. It requests only `a13n.cdp.v1`, with no redirects, query token, or WebSocket extensions. The upgrade carries the opaque, single-use Host-issued `X-A13n-Tunnel-Token` header. The accepting Host binds the token to the registered Device, credential, exact EIP attachment, generation, and slot, and invalidates admission when the attachment is lost or revoked. Neither peer logs the token or exposes it in browser state.

Each WebSocket binary message contains one byte of flags and 1–262,143 payload bytes. Bit 0 is `END`; other bits are zero. A non-final chunk has exactly 262,143 payload bytes. Each direction sends non-interleaved sequences of chunks. At `END`, the receiver validates and forwards the reassembled UTF-8 CDP message as one text message, with a maximum logical size of 32 MiB. A WebSocket text message on the tunnel, an invalid chunk size, or invalid flags are protocol errors.

The upgrade and each write have a 10-second deadline. Each direction bounds a logical message to 30 seconds from the first non-final chunk, starting at its first write attempt for the sender and at receipt for the receiver. Envd sends Ping every 20 seconds and requires a matching Pong within 60 seconds. Transport resets and timeouts end the epoch. Protocol errors and unauthorized closes also terminate retention. No pending chunks are replayed.

| Close code | Meaning                                     |
| ---------- | ------------------------------------------- |
| `1000`     | Normal close                                |
| `1002`     | Protocol or framing error                   |
| `1007`     | Invalid UTF-8 at logical message completion |
| `1008`     | Unauthorized or revoked                     |
| `1009`     | Logical message exceeds 32 MiB              |
| `1011`     | Upstream failure or timeout                 |

The Python Envd client provides the Device methods, the wire codec, and a message-oriented adapter for an already accepted tunnel. Cancelling a send waiting for the writer leaves the wire untouched. After the write begins, a bounded writer keeps that message contiguous through `END` or closes the tunnel if writing fails. The caller receives cancellation and treats a dispatched write as uncertain; it does not resend automatically. Host authorization and upgrade lifetime remain the Host's responsibility.
