---
name: ui-screenshots
description: Inspect rendered UI and capture screenshots across states, viewports, themes, or locales. Use for disposable local Harness WebUI or Service Console reviews, Docs and Site captures, and batch GitHub PR screenshot attachments.
---

# UI Screenshots

Choose the rendered states and viewport sizes that show the change. Use English UI for PR screenshots unless the image demonstrates localization. Inspect the resulting images for the expected state and sensitive data; keep them outside the repository.

## Start the right surface

- **Harness WebUI:** `uv run --locked python dev/harness-ui/review.py --seed minimal --webui`. Read `url` and `api_key` from the JSON readiness line, or pass `--state-file /tmp/<unique-review>.json` for scripts. Both ports are ephemeral by default. Use `--seed all --webui` for seeded Inbox, Bot, Question, and background-work states. See the [development guide](../../../dev/harness-ui/README.md#disposable-design-review) for prerequisites and options.
- **Service Console:** use `make dev` and read the checkout URL with `make dev-status`, or run `make console-review CONSOLE_REVIEW_DIR=/tmp/<new-review-directory>` for a disposable Console.
- **Docs and Public Site:** `make docs-serve` and `make site-serve`, respectively.

## Batch inspection and capture

When the Host Browser and CodeAct are available, compose dependent steps in one `run_code` program (or a reusable `run_program`): await `browser_navigate`, `browser_wait`, `browser_act`, `browser_js`, and `browser_resize` as needed. Use fresh refs after a page change, check action results, and wait for a concrete rendered state. Stop at `browser_screenshot` when its image determines the next step. The Host Browser returns an in-memory JPEG for model inspection; it does not write a lossless PNG file.

For disk PNGs, a shell session with `agent-browser` works from both Harness and external ACP/CLI agents. Inspect the page or DOM where it helps, then batch navigation, state setup, assertions, and captures with `agent-browser batch --bail` or a shell script. Set viewport and `prefers-color-scheme` directly; set any relevant app preference in fixture state or browser storage instead of clicking through Settings. Wait for the content to render and for fonts if they affect the capture. Reuse valid evidence when visible inputs stay unchanged.

For example, with `url` from the Harness launcher, `thread_path` from its fixture log, and `out` pointing to a temporary directory:

```bash
export AGENT_BROWSER_SESSION="harness-review-$$"
export AGENT_BROWSER_SCREENSHOT_FORMAT=png
trap 'agent-browser close' EXIT
agent-browser batch --bail \
  'set viewport 1440 900' 'set media light' "open $url" \
  "eval 'localStorage.setItem(\"a13n-harness-ui.api-key\", \"test-only-key\"); localStorage.setItem(\"a13n-harness-ui.language\", \"en\"); localStorage.setItem(\"a13n-harness-ui.appearance\", JSON.stringify({version: 1, theme: \"system\"}));'" \
  "open $url$thread_path" "wait --text 'Use the same order identifier'" \
  "screenshot $out/desktop.png" \
  'set viewport 390 844' 'set media dark' \
  "wait --fn 'document.documentElement.classList.contains(\"dark\")'" \
  "screenshot $out/mobile.png"
```

The storage login uses the disposable review key; use the normal sign-in flow when testing authentication itself. Adapt the routes, wait conditions, and appearance setup to the surface under review.

## Attach images to a GitHub PR

When PR publication is authorized, attach the images through authenticated `gh` on GitHub.com. The helper accepts `path` or `Caption=path` and emits Markdown in input order; `--repo owner/name` overrides the current repository and `--json` emits caption/URL pairs.

```bash
python3 .agents/skills/ui-screenshots/scripts/upload_screenshots.py \
  --cache-file "$out/uploads.json" \
  "Desktop conversation=$out/desktop.png" "Mobile conversation=$out/mobile.png"
```

Use the returned Markdown beside the behavior it shows in the PR body and verify the saved body. Reuse the cache for PR edit retries; unchanged files in the same repository keep their existing attachment URLs. If an upload fails, use the CLI/API error to diagnose it and keep the local evidence.
