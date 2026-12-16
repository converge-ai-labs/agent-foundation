# Live Computer

## Design Position

Live Computer is an opt-in WebUI surface for collaborating with a realtime Agent on the Harness UI host's desktop. The App owns session admission and its reserved Thread; [Harness Live Desktop](../a13n-harness/16-input-model-and-output.md#live-desktop) owns desktop observation, viewport and input effects. [Local runtime readiness](06-setup-and-environment-readiness.md) owns Envd lifecycle and host permissions. Voice Mode and Bot have independent Thread identities and execution lifecycles.

## Configuration and Authority

`webui.computer.enabled` defaults to `false`. The settings switch adds `envd.computer_use: true` to the same root draft when enabling Computer. Saving applies runtime settings without restarting the listener. An explicit process-level denial of desktop sharing takes precedence over saved configuration.

`model` selects an API-key realtime Model resource. Supported routes use Google Gemini Live or OpenAI Realtime. `thinking` defaults to `low` and is passed to compatible Google models. Optional `voice` leaves the provider default in effect when omitted. `POST /api/computer/quick-model` creates or reuses the Gemini Live resource `google-gemini:gemini-4-live` using a supported Google environment variable or a saved credential. Keys from the setup form are saved in the API key store. Creating the Model does not save the draft selection.

`default_mode` is `guide`; `native_overlay` defaults to `auto` and accepts `off` in Computer settings. Saving a change to `native_overlay` ends the current session; the next session uses the saved value. The dedicated workspace is `<configuration-directory>/computer/`. The Agent combines its built-in instructions, the workspace's `AGENTS.md` when present, and the configured `instructions`. It receives desktop and Accessibility tools with normalized coordinates and separate `computer` file memory. `files_enabled` and `shell_enabled` independently enable workspace file tools and host command tools; both default to `true`. The shell uses host-account permissions. Guide and yielding restrict desktop input through Harness; they do not sandbox commands. The tool roster excludes coordination, Thread management, schedules, inbox, user-question dispatch, subagents, and MCP.

## Session and History

The owner workbench exposes **Computer** beneath **Schedules** when enabled and **Settings → Workspace → Computer** for setup. Settings, Runtime, and Computer use the same readiness view. Screen observation unlocks Guide; Control also needs input permission. Both modes require an available display. The workbench places desktop and audio controls above the standard transcript and composer. The Agent receives continuous frames only when the provider supports that media path; other models inspect the desktop via tools.

`GET /api/computer` reports saved settings, eligible models, runtime support (`harness_available`), and session and history availability. When the installed Harness lacks Live Desktop, Settings prompts for a runtime update and accepts only a disabled Computer setting; the workbench keeps Start disabled. The same-origin owner WebSocket at `/api/computer/ws` authenticates before admission. `start` claims the single active session. Sending an instruction from the ready idle composer starts the session and submits that instruction once the connection is ready. A start that ends before dispatch leaves the draft intact. The page never requests a microphone on start; PCM16 audio in either direction is optional.

Text instructions, optional audio, session state, and projected conversation items share the duplex session. `switch` applies only its supplied display or mode without restarting the provider call. `yield` cancels remaining desktop input and returns to Guide until the user explicitly chooses Control again. `interrupt` barges into the current response and suppresses the interrupted audio, including the remaining PCM of the current speech part for non-interruptible models. `stop` or disconnect ends the session. Runtime retirement or disabling Computer revokes the session. A model screen-capture failure sends `failed` and closes the session, including failures before the first frame.

The reserved `thread_computer` stores its conversation in normal continuation checkpoints. The standard transcript renders saved display history plus the complementary live items. The ordinary Project, Recent, and Pinned lists exclude this Thread; ordinary submission, scheduling, and guest sharing do not authorize it. Provider sessions, pending frames and interrupted commands are not replayed from the checkpoint.

## Local macOS Overlay

Native annotations require a verified loopback owner connection, a supported unlocked on-console Mac session, host desktop sharing, and `native_overlay: auto`. Only these sessions receive `overlay_set` and its instruction. The helper renders snapshots on the matching display and share epoch; the WebUI receives neither desktop frames nor overlay snapshots.

The native panel is click-through, does not steal focus, and is excluded from screen capture where the platform honors the sharing policy. Envd tags synthetic input with a per-manager identifier. The local helper ignores matching synthetic events and matching short echoes, never records typed characters, yields on physical input during Control, and stops on two non-repeated Escape presses within 450 ms. If the native helper becomes unavailable during Control, the session yields to Guide. The toolbar shows a read-only indicator while the helper is active. The workbench always offers manual Stop and Yield control.
