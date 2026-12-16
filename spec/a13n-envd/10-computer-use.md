# Computer Use

## Design Position

Computer use is an optional Session operation family for observing and controlling a shared native desktop. It does not allocate a desktop, acquire ownership, reserve foreground focus, or lock out humans or other agents. The Session owns observation references, temporary image readers and operation evidence, not GUI applications or their state.

The ordinary and VM [binary flavors](08-protocol-source-client-and-generation.md#executable-distribution-and-installation) include native desktop backends. Slim excludes those dependencies, rejects `computer_use` before carrier startup and advertises no computer methods.

Trusted startup must explicitly enable `computer_use` (default `false`). The native implementation supports macOS, Linux X11 and Windows interactive user desktops with disabled Sandbox and inherited egress only. Wayland and XWayland are unsupported; Linux rejects a Wayland launch environment and servers advertising the XWAYLAND extension. Other platforms, restricted Sandbox and denied or controlled egress reject the opt-in; a worker cannot reach outside its boundary to operate the launcher's desktop. Full Control alone does not enable computer methods. Missing macOS Screen Recording or Accessibility permission is reported, never bypassed or implicitly granted.

[EIP](02-eip-protocol.md) owns method negotiation, Session selectors, operation admission and receipts. [Transfers](04-resource-operations.md) owns raw byte integrity and resource accounting. The [Harness Environment contract](../a13n-harness/08-environment-integration.md#computer-operations) owns model-facing references and exact action permissions.

## Startup Authorization

With `computer_use` enabled, startup verifies desktop readiness before opening any EIP transport, bounded by `computer_use_permission_timeout_ms` (`A13N_ENVD_COMPUTER_USE_PERMISSION_TIMEOUT_MS`, default `120000`); timeout or failure exits without starting a carrier:

- **macOS:** Checks Screen Recording and Accessibility (triggering native prompts if missing; stderr lists missing permissions and System Settings path). Runtime calls recheck permissions on each operation. A trusted launcher may set `A13N_ENVD_MACOS_EVENT_USER_DATA` to a signed 64-bit integer; Envd writes that value to `CGEventSourceUserData` on its synthetic input events.
- **Linux X11:** Connects to inherited `DISPLAY`/`XAUTHORITY` requiring RandR 1.5, XKB, and XTEST (rejects Wayland/XWayland). Each Session holds one X connection; server loss requires a fresh Session.
- **Windows:** Requires an active, signed-in, unlocked nonzero Windows session whose desktop accepts input (rechecked on capture/input; never elevates or requests UIAccess).

## Targets and Observations

`computer.describe` returns display targets (`target_id`, name, native width and height) and separate `observe_ready` and `input_ready` observations, plus supported `scroll_units`. X11 and Windows advertise only `steps`. macOS omits this additive field to preserve its original strict-client wire shape; an omitted or empty unit list means `pixels` only. X11 requires a client that understands this platform's step-scrolling contract. Method availability is stable startup capability; readiness can change with desktop availability and native permissions.

`computer.observe` accepts an optional target ID and a maximum image dimension (256–2048 pixels, default 1280). Omission selects the primary display (the first active monitor if X11 reports no primary). X11 targets are active RandR monitors on the configured X screen; capture requires a TrueColor root visual and at most 64 megapixels per target. Windows targets are active display monitors in physical virtual-desktop coordinates, including negative origins, with at most 64 megapixels per target. Windows capture preserves protected/excluded content restrictions; an image with black content is not by itself a permission diagnosis. It returns:

- an opaque Session-local `observation_id` and the selected `target_id`;
- actual image width and height, MIME type and capture timestamp;
- a Session-owned raw reader, exact immutable `size_bytes` and reader expiry.

The native implementation produces JPEG images bounded to 4 MiB. Images travel on the existing raw data plane, not as JSON/base64. Screenshot readers share transfer concurrency, staging byte/object limits and SHA-256 completion verification with file transfers. Capture reserves the 4 MiB encoded-image bound and one staging object against both Session and Device budgets before native capture, then shrinks the reservation to the actual image length at reader publication. The charge follows image bytes into the raw producer and is released only when those bytes are dropped. `computer.close_observation` closes the image reader and returns transfer completion; it does not invalidate the geometry reference. Client readers close on success, error or cancellation. Session cleanup releases remaining readers.

Observation geometry records the selected display's native origin and size and the returned image dimensions. Pointer coordinates are nonnegative image pixels with `x < width` and `y < height`; the daemon converts them through this recorded geometry. An unknown, expired or evicted reference, a missing display, or a changed display layout fails before input dispatch. References remain bounded (16 per Session, 120-second lifetime) and do not survive Session replacement.

A reference is not a pixel-freshness guarantee. An application, focus or window may change without changing display geometry. There is no desktop-wide effect counter. The agent must observe again when it needs current content; repeated observation does not eliminate shared-desktop races.

## Live Screen Streams

`computer.open_screen_stream` selects one display under the same authority as `computer.observe`. It returns the bound `reader`, `target_id`, initial native `display_width` and `display_height`, and `mime_type: "image/jpeg"`. Omit `target_id` to select the primary display. The reader follows that target for its lifetime; losing the target ends the stream. `max_dimension` bounds each encoded image (256–2048 pixels, default 1280), and `min_interval_ms` paces captures (100–10000 ms, default 1000).

With `diff_skip` enabled (the default), captures whose sampled pixels and geometry are unchanged emit no bytes and skip resize and JPEG encoding. An unchanged capture becomes eligible for a refresh five seconds after the last emitted frame. Frame dimensions in the record follow capture geometry. These views create neither pointer observations nor per-frame operation records; use `computer.observe` when input requires a coordinate basis.

Attachment starts capture. The daemon captures again only when pacing allows it and the previous frame has drained its chunk credit. Missed capture ticks are discarded. The producer holds at most one encoded frame, with no pending frame history. Each Session admits one live screen reader, and each capture process admits up to eight. Screen readers count against the existing Session and Device transfer quotas and follow their transfer deadlines. Quiet diff-suppressed intervals with no outstanding credit do not exhaust the transfer idle budget. Session keepalive is independent of the screen stream.

`computer.close_screen_stream` or transfer RESET stops capture and releases the reader, waiting for any native capture already in progress. Session detach, close, expiry, or attachment loss also stop capture. Reattachment opens a new reader. Capture failures after attachment terminate the data stream. The Python client exposes `async with session.open_screen_stream(...) as stream` and iterates decoded `ScreenFrame` values; context exit releases the reader.

### Screen Frame Record

A record has a 32-byte network-byte-order header followed by exactly `payload_len` JPEG bytes. Records concatenate across data chunks and HTTP body boundaries. Sequence values start at one and advance per emitted record. The payload is bounded to 4 MiB; no per-frame digest is sent.

| Field         | Width | Value                             |
| ------------- | ----: | --------------------------------- |
| Magic         |     4 | ASCII `ESF1`                      |
| Sequence      |     8 | Unsigned frame sequence           |
| Capture time  |     8 | Signed Unix milliseconds          |
| Width         |     4 | Unsigned encoded width in pixels  |
| Height        |     4 | Unsigned encoded height in pixels |
| `payload_len` |     4 | Unsigned JPEG byte count          |

## Regional Detail

`computer.zoom` accepts a live source `observation_id`, a `region` with half-open `left`, `top`, `right`, and `bottom` edges in that observation's image pixels, and `max_dimension` (256–2048, default 1280). The rectangle must be nonempty and wholly inside the source image; right and bottom may equal its width and height. Unknown, expired or evicted references and changed target geometry fail rather than selecting a replacement target.

Zoom captures a fresh native-resolution image of the same target, maps the region to the raw image dimensions, crops before downsizing, and returns a bounded JPEG. Lower edges round down and upper edges round up to cover the selected region. Raw image dimensions, rather than logical desktop dimensions, determine this mapping on high-density displays. The output preserves aspect ratio and is not enlarged beyond its native crop dimensions.

The result's `image` contains `source_observation_id`, `target_id`, `source_width`, `source_height`, `region`, `image_width`, `image_height`, MIME type and capture timestamp. It is auxiliary image metadata, not a new pointer observation. Zoom neither inserts a geometry reference nor extends the source reference's lifetime. Pointer input continues to use the original observation and full-frame coordinates. Zoom shows current content within the old geometric frame; it does not guarantee that application content is unchanged.

Zoom uses active-only admission and the same Session-owned capture, staging reservation, byte limits and verified raw-reader lifecycle as observe. Its result also carries `reader`, `size_bytes` and `expires_at`; `computer.close_observation` closes this image reader without invalidating the source geometry. Exact `computer.zoom` and reader-close method availability governs support. Older peers retain their existing observe and input contracts without a thumbnail-enlargement fallback.

## Input

Each call performs one complete bounded gesture:

| Method                | Input                                                                                                                                            |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `computer.click`      | Observation, point, left/right/middle button, one or two clicks                                                                                  |
| `computer.move`       | Observation and point                                                                                                                            |
| `computer.drag`       | Observation, start/end points, button and 100–3000 ms duration                                                                                   |
| `computer.scroll`     | Observation, point, optional `unit` and signed deltas; `pixels` (default) bounded to ±10000, `steps` to ±100 per axis; positive means right/down |
| `computer.type_text`  | 1–16384 UTF-8 bytes of literal text                                                                                                              |
| `computer.press_keys` | 1–8 explicit physical key names pressed as one chord and released                                                                                |

Text and keys act on current foreground focus and do not select a window or require an observation. Key names include lowercase ANSI letters/digits, punctuation, `meta` (Command/Super/Windows), `alt` (Option/Alt), `control`, `shift`, `enter`, `tab`, `escape`, `space`, `backspace`, `delete`, arrows, `home`, `end`, `page_up`, `page_down`, and `f1`–`f12`. Literal text uses Unicode rather than a keyboard-layout guess.

X11 does not advertise `computer.type_text`: temporary Unicode keyboard-map changes race application-side translation. It neither mutates the keymap nor substitutes clipboard paste. `computer.press_keys` resolves physical names through XKB, not layout-dependent keysyms or assumed numeric keycodes. A physical chord is not a literal-text substitute. Missing physical keys fail before dispatch.

X11 scrolling uses XTEST wheel button pairs (4/5 vertical, 6/7 horizontal); steps are discrete wheel increments, not pixel distances. macOS retains pixel scrolling only. Unsupported units fail before pointer movement. New clients send `steps` only when the daemon explicitly advertises it; omission preserves older macOS pixel requests.

Windows uses physical scan-code chords, UTF-16 Unicode text events and discrete wheel steps (positive right/down), without a clipboard fallback. A CRLF pair produces one carriage-return event rather than two line-break events; standalone control characters and Unicode surrogate pairs are preserved. Unicode entry depends on the application's text-message handling; native insertion does not prove literal text reached a raw-input application. Required keys/buttons already held, or held modifiers during text entry, reject input before dispatch rather than clearing someone else's input state. Pointer buttons follow the system's primary/secondary button mapping. Coordinate conversion and capture use a scoped physical-pixel DPI context that is restored after each operation.

There are no persistent key-down or button-down methods. An operation attempts to release only its own pressed keys/buttons on every exit, including interruption. This cleanup is not desktop ownership and cannot promise isolation from concurrent physical input.

## Plain-Text Clipboard

`computer.read_clipboard` (active-only) and `computer.write_clipboard` (terminal-evidence) access the Session's shared desktop clipboard (serialized per worker; native backends: macOS general pasteboard, Windows `CF_UNICODETEXT` with 5s contention retry, X11 `CLIPBOARD` with 5s deadline leaving `PRIMARY` untouched).

- **Bounds and encoding:** Read accepts `max_bytes` 1–16,384 (default 16,384 UTF-8 bytes after CRLF→LF normalization; returns `status` + `text`, `no_content`, or `no_text`; oversized fails with `quota_exceeded`). Write rejects NUL and UTF-8 payloads >16,384 bytes (Windows converts LF→CRLF). Native retrieval caps at 128 KiB before conversion; first clipboard use reserves 512 KiB and 1 staging object until Session cleanup.
- **Receipts:** Write returns `OperationReceipt`, `effect` (`executed` = native publication finished, `partial`, or `unknown`), and `cleanup_complete`. Reusing retained operation identity returns original evidence without republishing; ambiguous outcomes require reconciliation rather than replay.

## Completion, Interruption and Retry

Describe, observe and reader close use active-only operation admission. Input methods use terminal evidence and the existing mutation ledger; the same retained operation ID/digest can return evidence but cannot dispatch the gesture twice. Neither client nor Harness automatically retries input after a transport failure or ambiguous result.

Native capture and input remain Session-owned after an individual transport waiter disappears. Session close cancels and joins owned work before releasing its scope. Operation cancellation or timeout is not proof of native rollback. Capture interrupted before reader publication does not publish a usable screenshot reader.

An input result contains an `OperationReceipt`, `effect` (`not_executed`, `executed`, `partial`, or `unknown`) and `input_cleanup_complete`. `executed` means native event posting completed, not that an application accepted it or that the user's intended task succeeded. `partial` or `unknown`, failed cleanup and lost responses must remain visible and must not be converted to retry-safe failure. Preflight errors before any event prove no dispatch. Evidence loss after possible dispatch remains unknown even after a fresh Session is opened.

Known native preflight failures may carry controlled `safe_detail` values: `computer_windows_desktop_unavailable` with `provider_unavailable`, `computer_input_held` with `conflict`, and `computer_scroll_steps_required` with `unsupported`. Consumers map only these reason/type pairs to actionable guidance rather than exposing native messages. A no-dispatch claim requires `pre_dispatch` evidence. Windows input insertion failure does not reliably identify UIPI as the cause; attempted input failure preserves an unknown effect and cleanup evidence rather than reporting a permission denial or suggesting automatic replay.

## Compatibility and Invariants

- Methods are additive, negotiated through exact availability; old daemons expose no computer family.
- Computer authority is independent of file and shell access. Neither a cwd nor a file route confines GUI effects.
- A screenshot is an observation, not a file path or authority to control a different mount.
- Closing an observation reader releases image bytes without closing the desktop or its applications.
- Closing a Session cleans its resources without undoing already posted GUI effects.
- No transport reconnect, Run restart, observer error or display-copy failure causes automatic input replay.

## Native Accessibility

Accessibility extends the same opt-in Computer family on the configured interactive desktop. Native objects belong to an isolated Session-owned helper: AX elements/actions/native spans, UIA COM elements and opaque text ranges, or AT-SPI bus/path objects and character spans. Linux uses the accessibility bus of the inherited desktop user/session and retains the X11-only boundary. Bus availability never authorizes another desktop. Missing permission, bus, native interface or application data is reported explicitly.

The canonical accessibility IDL owns the closed request and result inventory. `computer.a11y_describe`, `a11y_roots`, `a11y_inspect`, `a11y_find`, `a11y_read`, `a11y_range`, and `a11y_range_read` use active-only admission. Each AX/UIA/AT-SPI mutation variant has a distinct `computer.<backend>_<op>` terminal-evidence method. Availability is exact and platform-specific; defining a wire method does not advertise an absent implementation. Readiness reports backend, epoch, same-desktop association, methods, limits and native frames without prompting for permission or starting another desktop.

Wire node references contain only backend, backend epoch and Session node handle. Ranges/actions/cursors retain their native owner and handle; Harness execution identity never crosses EIP. Native objects cannot be imported into another Session. A helper restart changes epoch and invalidates all its handles. Native destruction and bounded registry eviction can invalidate individual objects. Required operands stay retained for an executing call; returned handles must remain retained at response completion. Native text offsets preserve AX native positions, AT-SPI character positions and opaque UIA endpoints; UTF-8 byte limits apply independently.

A helper executes one request at a time with at most 32 admitted requests including the executing request. One absolute deadline covers queueing, startup and native execution. Cancellation/deadline/Session close are checked again after queue ownership and readiness, immediately before sending a request. An unsent cancelled call does not retire a healthy helper. A wedged executing helper is terminated and reaped; queued callers retain their own deadlines and do not kill an unrelated executing call. Session cleanup joins helper teardown. The private helper framing is bounded to 2 MiB; it is an implementation boundary separate from EIP transport framing.

The native adapter validates reference epoch, live object, exact operand owner/container, protection, native numeric domains and operation support before its explicit mutation boundary. Each mutation dispatches once. The parent Session owns EIP operation receipts and records native status separately: `returned_success`, `returned_false`, `error`, or `no_reply`. A native acknowledgement includes effect and dispatch completion; it never creates the parent receipt. Invalid or mismatched evidence after possible delivery becomes retained terminal unknown outcome with `reconcile_first`. Lost replies, timeout and cancellation after possible dispatch never cause replay. The parent receives the native acknowledgement before requesting optional readback within the remaining operation deadline. Readback unavailability, timeout or an invalid independent observer sample leaves that acknowledgement intact, with no observation attached. A timed-out helper is retired even during readback, invalidating its handles. Returned readback must name the original node and be a valid bounded observation. `application_outcome` remains `unverified` even after native success.

Read limits bound traversal depth, nodes, matches, each content item collection, UTF-8 text bytes, serialized bytes, native calls and elapsed time. The [Harness contract](../a13n-harness/08-environment-integration.md#native-accessibility) owns the public bounds and model projection. Native traversal counts native calls and returns usable partial results with explicit node/item/byte/call/deadline truncation. Known protected controls omit content and selection payloads. Unsupported and unavailable are distinct from an observed empty string or false state. AX attribute metadata preserves observed writability; AT-SPI Document selections retain cross-text-object endpoints instead of being flattened into unrelated ranges.

Screenshot-point acquisition resolves a Session observation through the same retained Basis as physical input and verifies the current target transform before mapping to a native point. Image projection uses that original target and current verified native transform after the semantic sample, returns separate tagged image bounds, and preserves native bounds. Missing/expired observations, changed displays and unverified coordinate conversion cannot select another target. Projection can report unavailable for rectangles crossing displays. AX native/logical positions require a verified per-display conversion; treating a numeric AX rectangle as physical pixels is invalid. Neither hit testing nor projection captures a screenshot or refreshes the source observation.
