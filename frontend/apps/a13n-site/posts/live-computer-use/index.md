---
title: 'Live Computer Use in a13n: atomic tools, CodeAct and a line DSL'
description: We removed computer_batch from Live Computer Use and compared atomic tools plus CodeAct with a line-based DSL in 72 sessions across three realtime models.
date: '2026-12-25'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

In Agent Foundation (a13n), `a13n-envd` captures the desktop and delivers native input. `a13n-harness` manages the live stream and controls which tools can act on the desktop. `a13n-harness-ui` handles local interaction and `a13n-service` runs managed sessions.[^live-arch]

Once we shipped Live Computer Use, we had a specific question: how should a realtime multimodal model issue desktop actions? We built `computer_batch`, then removed it. We kept atomic desktop tools and the existing CodeAct runtime. To decide whether a line-based command language would be worth maintaining alongside them, we ran both designs on the same tasks.

## How desktop control works

The runtime has three layers:

- **Capture and input (`a13n-envd`).** `computer.open_screen_stream` sends binary `ESF1` frames. Before encoding, we sample a 64×36 grid to skip unchanged frames, refreshing after five seconds of stillness. The producer holds at most one encoded frame and drops stale ticks while the consumer catches up. Input consists of bounded operations: `click`, `move`, `drag`, `scroll`, `type_text` and `press_keys`. We also expose `zoom`, clipboard reads and writes, and the native accessibility tree (macOS AX, Windows UIA or Linux AT-SPI).
- **Shared control (`a13n-harness`).** A person and the model can change the same desktop. In `Guide`, the model can observe and draw temporary annotations on the host with `overlay_set`. In `Control`, each mutation pins `(share_epoch, control_epoch, mount_execution, geometry)` at validation and checks it again before dispatch. A mouse movement by the user, a target switch, a double tap on `Esc` or a voice interruption advances the epoch. `LiveControlGate` cancels queued actions without replaying them. Pointer coordinates are `normalized_1000` integers from 0 to 1000. With `observation_id="live"`, we resolve them against the current frame dimensions on demand.
- **Execution (atomic tools and inline CodeAct).** The model calls a tool directly for one action. For sequences, loops, branching on clipboard contents or filtering the accessibility tree before a click, it uses `run_code` from `CodeActCapability`.

![Frames travel from envd to the model. Direct calls and calls inside CodeAct share a control gate.](control-boundary.svg "Figure 1. Guide allows observation and annotations. Control rechecks each input before dispatch. Interrupted actions stay cancelled.")

We use the same arrangement for Browser Use. Native tool declarations carry the argument schemas on the wire. Restricted Python handles orchestration. With the `CodeActConfig` default of `catalog_argument_schemas=False`, the catalog in the instructions lists just the callable names, about 1 KB.

For a managed agent, see [Service Computer Use](/docs/a13n-service/computer-use/) to set up a desktop, grant observation or input permissions, and take over in Console. If the task only needs a desktop for the final check, follow the [sandbox-to-desktop verification workflow](/use-cases/computer-use-sandbox-agents/) to keep execution and verification separate.

## Why we removed `computer_batch` and skipped a DSL

We originally added `computer_batch` to save round trips between consecutive clicks and keystrokes. It took one to eight steps, each a tagged union of six action types. Three problems came up in practice.

- **Schema and validation.** All six step classes gave `kind` a default. Gemini Live declarations left it out of `required`, so omitting it produced `union_tag_not_found`.[^pr-2547] Without `extra="forbid"` on step and coordinate objects, a request with `mouse_button: "right"` silently became a left click.[^pr-2557] Only `computer_press_keys` documented lowercase names such as `enter`, `control` and `meta`. A model sending `Return` or `Enter` in a batch got no guidance there on how to correct it.[^pr-2569]
- **Two ways to run a sequence.** Even with those fixes, we had both `computer_batch` and `run_code`. A ninth step or a decision based on a clipboard or accessibility read still called for CodeAct.
- **Maintenance across components.** The batch contract also appeared in Harness UI prompts, the Service toolset catalog and persisted settings.

In [PR #2570](https://github.com/converge-ai-labs/agent-foundation/pull/2570) we removed `computer_batch` and the six `*Step` models. Service ignores legacy `computer.tools.batch` only when reading trusted persisted settings. It rejects the key as an unknown tool in new submissions.

Would a line-based domain-specific language (DSL) like `commands: list[str]` be a better fit for fixed sequences? We studied a reconstruction of the Skydive protocol and open-source implementations including `freefall` and `MiniSkydive`. `freefall` combines actions with `act(lines)` and has no general Python sandbox. Harness already has one. A second language would need a parser, alias rules and its own diagnostics. Reads and branches would still need another mechanism.

The question was whether realtime models could write a flat list of commands more reliably than Python in `run_code`. We built a benchmark to find out.

## The core12 benchmark: 72 sessions

The suite lives on the separate [`bench/live-computer-formats`](https://github.com/converge-ai-labs/agent-foundation/tree/bench/live-computer-formats/dev/harness/live_computer_bench) branch, under `dev/harness/live_computer_bench/`. We can replay the fixtures offline.

- **Four synthetic desktops at 1280×720.** Headless Chrome rendered fixed PNGs and exported each target’s DOM pixel bounds. We used a SaaS table with 16×16 checkboxes and similar retry buttons, a dark IDE with six nearly identical filenames, a three-column Kanban board with similar cards and a scroll region, and a translucent approval form.
- **Twelve tasks (`core12`), three per tier.**
  - **L1, single actions:** right-click the correct file, drag for exactly 350 ms, or type a literal containing quotes, backslashes, newlines and Chinese characters.
  - **L2, sequences:** follow explicit four- and eight-step instructions or work toward a stated goal on the board.
  - **L3, small targets and long sequences:** select five `Failed` rows and click the right retry button, fill a form in ten steps, or edit multiple fields.
  - **L4, state and orchestration:** use the clipboard to decide whether to approve, find a target in the accessibility tree before clicking, or annotate two regions with `overlay_set` before typing.
- **Scoring at dispatch.** The oracle checks the actual sequence of native actions, half-open pixel hitboxes, keys and literal text. The screenshot stays fixed. We record miss distances, differing argument names and extra or out-of-order actions. The model’s prose does not enter the score.

Both arms used `a54dd07dc`, the merge of PR #2570:

- **`atomic_codeact`** used the production stack: native atomic tools plus inline CodeAct with `catalog_argument_schemas=False` and no `computer_batch`.
- **`dsl_batch_v2`** replaced the six input tools with a `freefall`-inspired `computer_batch(observation_id, commands: list[str])`. Batches over 12 commands fail as a unit (`none ran`). `type <literal>` preserves everything after the first space. The parser accepts `click(x, y)`, `double X Y`, `right_click X Y`, `press ctrl+shift+p` and common key aliases. It validates the entire batch before dispatch through the same `LiveControlGate`.

A first-turn hit means finishing in the initial exchange without tool errors. Several calls can chain within that exchange. A final hit scores the full session’s dispatches. Work calls count top-level work, excluding calls inside CodeAct. End-to-end latency runs from the open session to the end of the exchange.

We ran **72 live sessions**, 24 per model, once per task and arm. We kept three startup `RealtimeError` failures in the denominator and retried no sessions.

| Model                   | Arm              | L1 / L2 / L3 / L4     | First turn | Final | P50 E2E |
| ----------------------- | ---------------- | --------------------- | ---------: | ----: | ------: |
| `gemini-4-live` (`low`) | `atomic_codeact` | 2/3 · 3/3 · 3/3 · 2/3 |      83.3% | 10/12 |  16.74s |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   | 3/3 · 3/3 · 2/3 · 3/3 |      83.3% | 11/12 |  14.38s |
| `gemini-3.8-live`       | `atomic_codeact` | 2/3 · 2/3 · 2/3 · 1/3 |      58.3% |  7/12 |   9.76s |
| `gemini-3.8-live`       | `dsl_batch_v2`   | 1/3 · 3/3 · 2/3 · 2/3 |      33.3% |  8/12 |   5.82s |
| `gpt-realtime-2.1`      | `atomic_codeact` | 1/3 · 0/3 · 0/3 · 0/3 |       8.3% |  1/12 |   9.75s |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   | 1/3 · 0/3 · 0/3 · 0/3 |       0.0% |  1/12 |   9.21s |

We report cached tokens separately without adding them to input. Parentheses after output show how many sessions reported usage; a dash means unreported.

| Model                   | Arm              | Used CodeAct | Mean work calls | Observed input (cached) / output tokens |
| ----------------------- | ---------------- | -----------: | --------------: | --------------------------------------: |
| `gemini-4-live` (`low`) | `atomic_codeact` |          75% |            1.17 |             416,326 (—) / 6,307 (11/12) |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   |           0% |            1.42 |             342,287 (—) / 4,781 (12/12) |
| `gemini-3.8-live`       | `atomic_codeact` |          50% |            2.50 |              917,999 (219,136) / 23,514 |
| `gemini-3.8-live`       | `dsl_batch_v2`   |           0% |            2.42 |              761,505 (217,088) / 19,438 |
| `gpt-realtime-2.1`      | `atomic_codeact` |          25% |            3.58 |       455,740 (373,682) / 8,774 (10/12) |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   |           0% |            1.58 |               228,101 (154,047) / 7,653 |

![Final hits, first-turn hit rate, median latency and observed input tokens for both arms on three models.](core12-results.svg "Figure 2. The DSL picked up one more final hit on each Gemini model. On the first turn, the arms tied on Gemini 4 and atomic tools plus CodeAct led by three tasks on Gemini 3.8.")

Three results informed our decision:

- **Final scores were close. Atomic tools plus CodeAct finished more tasks on the first turn.** `atomic_codeact` finished 18/36 (18/33, or 54.5%, after excluding startup failures), and `dsl_batch_v2` finished 20/36 (55.6%). Of 36 pairs, both hit in 16, neither in 14, atomic alone in two and the DSL alone in four. First-turn hits were 18/36 (50.0%) and 14/36 (38.9%). The DSL had six `dsl_validation` errors, five on `gemini-3.8-live`. Repairs closed the gap. Across 33 successful starts, `atomic_codeact` had one `codeact_runtime` error.
- **`gemini-4-live` split the work by task.** It called tools directly on L1 when the session opened and used `run_code` for every L2–L4 task. It finished all six L2 and L3 tasks without errors or repairs and averaged 1.17 work calls overall versus 1.42 for the DSL. It hit 10 of the 11 tasks that started in the atomic arm.
- **The DSL cut context size and latency.** On Gemini, top-level declarations fell from 22.7 KB to 13.1 KB. Observed input totals fell 17.8% on Gemini 4 (11 sessions reporting versus 12) and 17.0% on Gemini 3.8. Median latency fell by 2.4 and 3.9 seconds respectively. We decided those savings did not justify maintaining another language alongside CodeAct.

All three startup errors (two on OpenAI and one on Gemini 4) occurred with the 20-tool `atomic_codeact` setup. We saw none with the 11-tool DSL. Three failures are too few to attribute to tool count. Handshake timeouts and reconnects are worth tracking.

## Where the models and protocol fall short

The failures pointed to three constraints.

1. **Locating targets at screen resolution.** `gpt-realtime-2.1` hit 1/12 in each arm. Both hits were on `l1_extreme_literal`, which requires no coordinates. We recorded 15 `point_miss` errors. On the four-step search task the first click missed by 116 px with atomic tools and 58 px with the DSL. Both formats gave the same final score. Some desktop apps use accessibility references or a separate grounding model to locate targets.
2. **Streaming input and control.** The general-purpose Realtime and Live APIs we tested used turn-based `function_call` exchanges for desktop actions. Skydive streams `computer.commands` over a WebRTC data channel. Each command carries the video frame’s capture timestamp. The `begin`, `delta`, `ready` and `cancel` states let the client preview a command as it arrives and withdraw the preview on interruption.
3. **Planning and recovery.** Dense controls, ten-step sequences and recovering state across tools still tax realtime models. In both arms, `gemini-3.8-live` clicked once too often after selecting the five failed rows and pressing retry. In the accessibility task it skipped `find` and went straight to a click.

These problems call for joint work on model training and streaming protocols. With the Live APIs we have today, we kept atomic desktop tools and the existing CodeAct runtime.

[^live-arch]: `a13n-envd` [PR #2313](https://github.com/converge-ai-labs/agent-foundation/pull/2313) · Harness Live Desktop [PR #2321](https://github.com/converge-ai-labs/agent-foundation/pull/2321) · Harness UI `/computer` [PR #2323](https://github.com/converge-ai-labs/agent-foundation/pull/2323) · Service / Console [PR #2325](https://github.com/converge-ai-labs/agent-foundation/pull/2325) · [Issue #2391](https://github.com/converge-ai-labs/agent-foundation/issues/2391).

[^pr-2547]: Required discriminators for batch steps: [PR #2547](https://github.com/converge-ai-labs/agent-foundation/pull/2547).

[^pr-2557]: Strict validation of steps and coordinates: [PR #2557](https://github.com/converge-ai-labs/agent-foundation/pull/2557) superseded [PR #2552](https://github.com/converge-ai-labs/agent-foundation/pull/2552).

[^pr-2569]: Lowercase key names in schemas and batch guidance: [PR #2569](https://github.com/converge-ai-labs/agent-foundation/pull/2569).
