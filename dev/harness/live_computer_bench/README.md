# Live Computer Use format benchmark

This suite compares two ways of issuing desktop actions through Harness Live on 20 tasks in four fixed 1280 × 720 synthetic desktops. The tasks range from tiny-control targeting and exact text entry to ordered batches and clipboard, accessibility, and overlay workflows. The four committed screenshots and their [DOM geometry manifest](assets/manifest.json) make evaluation independent of Chrome and the host desktop.

| Desktop        | Fixture                                                                                                                               |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| SaaS Aurora    | [Operations table](assets/saas_aurora.png) with ten runs, five tiny Failed-row checkboxes, similar retry buttons and a floating toast |
| IDE Cyber      | [Editor](assets/ide_cyber.png) with similar Explorer filenames, syntax highlighting and a terminal                                    |
| Kanban Pop     | [Sprint board](assets/kanban_pop.png) with Q4 Budget, Q4 Forecast, a scroll region and a Done drop zone                               |
| Approval Glass | [Approval form](assets/approval_glass.png) with four inline items, decision buttons and a calendar                                    |

## Plan a run offline

Run commands from the repository root. Python 3.13 and the existing locked workspace are sufficient.

```sh
uv sync --locked
uv run --locked python -m dev.harness.live_computer_bench.runner --dry-run
uv run --locked python -m dev.harness.live_computer_bench.runner --dry-run \
  --suite core12 --model gemini-4-live --thinking-level low --task l3_fill_four_items --max-sessions 2
```

Dry-run is the default. It prints the ordered session plan and provider declarations captured from mocked session setup. Declaration bytes are the compact UTF-8 JSON size of the function declarations. Instructions bytes count the system instructions and CodeAct catalog separately. These are byte counts, not token estimates. The two arm orders alternate across tasks, repeats, and models. Choose a session cap that preserves complete arm pairs.

`--suite full20` selects all 20 tasks by default. `--suite core12` selects three tasks per tier: right-click, 350 ms drag, and extreme literal (L1); ordered sequences of four and eight actions, and a Kanban goal (L2); failed-row checks, four-item form, and multi-row tags (L3); clipboard approval, accessibility lookup, and overlay then act (L4). Use `--task` to narrow the selected suite. The default model set yields 120 sessions for `full20` and 72 for `core12`, before any session cap.

## Tool surfaces

Both arms publish describe, observe, zoom, clipboard read and write, accessibility, and overlay tools. They use the same environment, screenshots, and dispatch oracle.

- `atomic_codeact` publishes all six native atomic input tools directly and enables native inline CodeAct. The model can call any declared tool. The CodeAct catalog lists callable names without duplicating the argument schemas on the wire (`catalog_argument_schemas=False`). Instructions guide direct calls for single actions and keyword-argument `await` calls in `run_code` for sequences and workflows. This fixture has no file tools or file-backed CodeAct programs.
- `dsl_batch_v2` publishes `computer_batch(observation_id, commands, alias)` in place of the six atomic inputs. A batch takes up to 12 strings and compiles all commands to native atomic input requests before any dispatch. Invalid arguments, invalid coordinates, and oversize batches leave the entire batch undispatched. Execution stops at the first unsuccessful dispatch and reports how many preceding steps completed.

The DSL accepts `click X Y [button] [count]`, `double X Y`, `right_click X Y`, `move X Y`, `drag X Y X2 Y2 [duration_ms] [button]`, `scroll X Y dx dy [pixels|steps]`, `press ctrl+shift+p` (or `keys control shift p`), and `type <literal>`. The default drag is 250 ms with the left button, and click count accepts `x2`. Non-literal commands tolerate common verb and key aliases, mixed case, leading bullets or numbering, backticks, and parenthesized, comma-separated pointer arguments. Coordinates use the same normalized 0–1000 space as the atomic tools. Everything after the exact `type ` prefix is literal within its JSON string, including tabs, quotes, backslashes, leading and trailing spaces, and embedded newlines.

## Run a paid comparison

Paid sessions require `--live`, an explicit hard `--max-sessions` cap, and an explicit new `--output` filename. Set `GEMINI_API_KEY` for Gemini or `OPENAI_API_KEY` for OpenAI. The default model set is `gpt-realtime-2.1`, `gemini-3.8-live`, and `gemini-4-live`; use `--model` to select models explicitly. `--thinking-level minimal|low|medium|high` applies only to Gemini 4 Live.

Set provider variables in the shell or in the checkout root's gitignored `.env` file. The live runner reads only the two API keys and the two base URLs; exported variables take precedence. Keep the file private (for example, `chmod 600 .env`). URLs override the provider defaults only when non-empty. Set `GEMINI_BASE_URL=https://your-gateway.example.com` to route Gemini Live through a custom gateway. For `OPENAI_BASE_URL`, include the API prefix your endpoint expects (for example, `https://api.openai.com/v1`). Both endpoints must support the provider's native Realtime WebSocket protocol. Never commit the file or send a provider key to an endpoint you do not trust.

```sh
uv run --locked python -m dev.harness.live_computer_bench.runner --live \
  --model gpt-realtime-2.1 --task l4_clipboard_approve --max-sessions 2 --output clipboard.jsonl
uv run --locked python -m dev.harness.live_computer_bench.summarize var/live-computer-bench/clipboard.jsonl
uv run --locked python -m dev.harness.live_computer_bench.summarize var/live-computer-bench/clipboard.jsonl --format json
```

Bare output filenames resolve under gitignored `var/live-computer-bench/`; the runner opens the file exclusively and flushes one result row per session. The summarizer accepts multiple JSONL files to report several model runs together. Each session uses a fresh realtime connection and synthetic Environment. The runner does not retry failed sessions. It stops after recording a provider quota, rate-limit, or billing refusal, or after three consecutive startup realtime errors for a model or either of its arms. Partial JSONL remains available for analysis. OpenAI gets one typed turn with the PNG and no background frame feed. Google gets the static image through its native video-input path, with the adapter's built-in still-image handling for typed turns. The runner discards output audio. The provider account must have access to the selected model; mocked handshakes do not verify live account access.

## Scoring and reporting

- The oracle sees actual native dispatches and overlay snapshots, not model output or requested tool arguments. It requires exact event order, half-open pixel hitboxes for points, exact buttons, counts, durations, scroll units and deltas, chords, and literal text. Overlay boxes must have the right labels and tightly enclose the measured target bounds. Clipboard and accessibility tasks require the corresponding reads before the action. Static pixels do not change after inputs; this measures action production and orchestration, not recovery from a changing OS or application.
- A round is one host-initiated realtime exchange, which settles at the SDK's `RealtimeTurnCompleteEvent`. An exchange can contain several tool calls and the provider responses that follow their results. The runner allows two rounds for L1/L2 and four for L3/L4, prompting the model to continue only after a valid partial sequence. A separate ceiling admits up to 16 top-level work calls per session, including rejected arguments. Describe, observe, zoom, accessibility describe/inspect, and nested CodeAct calls do not count as top-level work. A native request cap and wall-clock timeout also apply. Each row records `rounds`, `work_calls`, and whether the model attempted `run_code` (`codeact_used`).
- First validity measures the first work attempt. First hit means completing in the initial typed exchange without tool errors, including naturally chained tool calls. Final hit scores the full recorded sequence. Repairs count work attempts after a failed attempt; recovery rate is the fraction of sessions that hit among sessions that attempted a repair. The error taxonomy separates validation, DSL parsing, CodeAct execution, provider failures, and dispatch mismatches. Result rows preserve allowlisted failure positions and categories. `mismatch_detail` records the first relevant step index (one-based), expected and actual action names, and the reason. Pointer misses include the distance in pixels to the nearest hittable point; argument mismatches include only differing field names. Rows omit raw arguments, errors, and provider messages. The summarizer separates work calls from rounds and also accepts older reports whose `turns` field counted work calls.
- End-to-end latency starts after the session opens and ends when the exchange settles; total latency includes connection and teardown. Token totals sum provider-reported fields only; a missing field stays `null`, while a reported zero stays zero. Grouped totals include the number of sessions that reported each field. Timing and usage describe the evaluation settings and provider, including provider response modality.

## Regenerate the desktops and verify

Regeneration needs `/usr/bin/google-chrome`, Liberation or Noto fonts, and the workspace's `websockets` package. The renderer uses a temporary Chrome profile and a local CDP connection. It measures the `[data-target]` elements at 1× device scale, checks bounds and occlusion, captures the four PNG files, then writes pixel and normalized bounds and SHA-256 hashes to the manifest.

```sh
uv run --locked python -m dev.harness.live_computer_bench.render_scenes
uv run --locked pytest -q dev/harness/live_computer_bench/test_bench.py
uv run --locked ruff check --no-fix dev/harness/live_computer_bench/
uv run --locked ruff format --check dev/harness/live_computer_bench/
uv run --locked ty check dev/harness/live_computer_bench/*.py
git diff --check
```

The offline tests replay all 40 task/arm pairs through `ExecutableAgent.live()`, verify true tool results and same-session repair, capture provider setup and wire traffic with mocked WebSockets, and check the report. The directory's Python files are passed explicitly to `ty` because the repository-wide type-check include list omits `dev/harness/`.
