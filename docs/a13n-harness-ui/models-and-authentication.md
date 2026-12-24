---
title: Models and authentication
description: Configure API keys and OAuth subscriptions (Codex, ChatGPT, Grok, GitHub Copilot), set reasoning effort, and manage context windows in Harness UI.
---

A **Model** is a reusable provider connection with request settings (`models/*.yaml`). An **Agent** selects a Model by ID and adds instructions and tools. Credentials are stored separately from YAML.

## Create and manage Models

Add a new Model in **Settings → Models** (WebUI) or via CLI:

```console
a13n-harness-ui add model
```

1. Choose an API provider/protocol or a subscription (ChatGPT, Codex, Grok, or GitHub Copilot).
2. Connect credentials: pick a saved key, enter a new key, reference an environment variable, or choose a subscription account group.
3. Select a suggested model or enter a provider model ID, review defaults (reasoning, speed tier, context budget), and save.
4. Select the Model in a conversation (`/model` in TUI or the composer footer in WebUI) and send a short prompt to verify connectivity.

In WebUI, open a Model and select **Model defaults → Context** to set **Context budget** (the working token budget Harness uses for context management), **Auto-compaction threshold** (default 90%), and **Context reminder threshold** (default 65%). Clear either threshold to restore its default; the editor shows approximate token counts whenever the context window is known.

In the TUI:

| Command                            | Effect                                                 |
| ---------------------------------- | ------------------------------------------------------ |
| `/agent` or `/agent agent-primary` | Select the full Agent configuration                    |
| `/model` or `/model model-primary` | Override the Model and remember it for this Project    |
| `/model default`                   | Clear the Model override and remembered Project choice |
| `/thinking` / `/thinking default`  | Inspect or reset reasoning effort for the next Run     |
| `/status`                          | Check active Agent, Model, and usage                   |

## Codex Model example

1. Sign in with `a13n-harness-ui login codex`.
2. Save `models/codex.yaml` beside your root config (`a13n-harness-ui config path`):

```yaml title="models/codex.yaml"
schema_version: "1"
kind: model
id: model-codex
name: Codex
route: openai-codex:gpt-6.2-sol
authentication:
  kind: codex_subscription
settings:
  openai_reasoning_effort: high
  openai_reasoning_summary: detailed
  openai_store: false
model_characteristics:
  context_window_tokens: 350000
  proactive_context_management_threshold: 0.65
  compact_threshold: 0.90
```

3. Run `a13n-harness-ui config validate`, then select `/model model-codex` and test a prompt.

Codex subscription Models use the provider’s default reasoning mode. Harness UI hides **Reasoning mode** and ignores any older Pro or Standard selection when you send or retry. You can still adjust thinking effort and speed. Explicit Reasoning mode is available on supported OpenAI Responses API Models.

## Model file reference

Every Model file requires `schema_version: "1"`, `kind: model`, a unique `model-` ID, and `name`:

| Field                   | Default  | Purpose                                                           |
| ----------------------- | -------- | ----------------------------------------------------------------- |
| `route`                 | Required | Provider and model ID (e.g., `openai-responses:gpt-5`)            |
| `authentication`        | Required | Credential source matching the route                              |
| `settings`              | `{}`     | Request parameters (reasoning, `max_tokens`, `temperature`, etc.) |
| `model_configuration`   | `{}`     | Connection wiring (`base_url`, `session_affinity_header`)         |
| `model_characteristics` | `null`   | Local context budget, compaction thresholds, and media policy     |

API-key authentication takes either an environment variable or a saved key (`a13n-harness-ui auth key set key-primary`):

```yaml
authentication:
  kind: api_key
  env: OPENAI_API_KEY # or credential_ref: key-primary
```

Subscription authentication uses `chatgpt_subscription`, `codex_subscription`, `grok_subscription`, or `copilot_subscription` (with optional `group` for Codex/Grok).

### Context and modality policy

Configure local budgets and media capabilities under `model_characteristics`:

| Field                                    | Default    | Meaning                                                                                                           |
| ---------------------------------------- | ---------- | ----------------------------------------------------------------------------------------------------------------- |
| `context_window_tokens`                  | `null`     | Local working context budget                                                                                      |
| `proactive_context_management_threshold` | `0.65`     | Context fraction for reminders after tool results; `null` disables those reminders                                |
| `compact_threshold`                      | `0.90`     | Fraction at which compaction triggers                                                                             |
| `capabilities`                           | `[]`       | Binary input types: `image_understanding`, `audio_understanding`, `video_understanding`, `document_understanding` |
| `image_input`                            | defaults   | Image limits (`max_images`, `image_retention_ratio`, `max_image_bytes`, `support_gif`); `null` disables           |
| `video_input.max_video_bytes`            | `10485760` | Base64-encoded video budget per video and per request                                                             |
| `audio_input.max_audio_bytes`            | `10485760` | Base64-encoded audio budget per file and per request                                                              |

## Native request settings and connection wiring

Open **Settings → Models → Prompt caching** to set the instance default and choose independent Anthropic and OpenAI retention. Use **Follow default** to inherit the instance setting, or **Off** to stop adding defaults for that provider. The equivalent `a13n-harness-ui.yaml` configuration is:

```yaml
auto_prompt_cache:
  anthropic: 5m
  openai: 12h
```

The default is **Provider default** (`true`). Set `auto_prompt_cache: false` to stop adding defaults for all models. Anthropic covers Anthropic Messages and OpenRouter Claude routes; OpenAI covers the OpenAI Responses and Chat Completions APIs. Available retention depends on the model and API.

Open a model's **Model defaults → Prompt caching** to override the instance policy. **Automatic** inherits it; **Disabled** writes `cache: false`. The route determines the available retention options. The editor shows **Custom** when the YAML contains a policy outside those options. Choosing another mode replaces only the model's cache settings. For Anthropic block caching, authored block values take precedence; the provider adapter can raise an earlier breakpoint's retention to match a later one.

Use `settings` for provider parameters (`max_tokens`, `temperature`, `thinking`, `openai_reasoning_effort`, `anthropic_thinking`, `google_thinking_config`, `service_tier`, `openai_transport: websocket|http`, `extra_headers`, `extra_body`).

Open a model's **Model defaults → Service speed** on OpenAI or Codex connections to choose **Provider default** (omits `openai_service_tier` and `service_tier`), **Standard** (`openai_service_tier: default`), or **Fast - priority usage** (`openai_service_tier: priority`). Codex subscription requests omit top-level `auto` as the provider default while preserving explicit tiers such as `default` and `priority` as well as raw `extra_body.service_tier` overrides.

Use `model_configuration.base_url` for custom HTTP/API-key endpoints or gateways (for example, `route: google-cloud:<model-id>` with `base_url: https://gateway.example.com`). Subscription routes and native `xai:` gRPC do not accept custom `base_url`.

## Subscription login and API keys

| Provider       | Login command                           | Notes                                                         |
| -------------- | --------------------------------------- | ------------------------------------------------------------- |
| API keys       | `a13n-harness-ui auth key set <key-id>` | Stored in the local key store; referenced by `credential_ref` |
| Codex / Grok   | `a13n-harness-ui login codex` / `grok`  | Browser OAuth; supports named account groups                  |
| ChatGPT        | `a13n-harness-ui login chatgpt`         | OAuth callback-URL paste flow                                 |
| GitHub Copilot | `a13n-harness-ui login copilot`         | Device authorization flow using the public Copilot App ID     |

Open **Settings → Accounts & keys → Subscription accounts**, choose **Add account**, and sign in. For a new named account, **Add to group** immediately saves membership in the group you select. You can also skip this step or create a group and review its members before saving. In **Models**, select the account status under a model to open its account or group.

If Codex rejects your authorization, choose **Sign in again** and use the same account. To connect a different identity, choose **Add account**. If only the usage refresh failed, choose **Retry refresh**. The card shows when it last obtained the saved allowance.

Harness UI skips accounts that require reauthentication when routing requests. If the login was imported from a CLI, sign in here to create an independent Harness UI session and keep the CLI login unchanged.

### GitHub Copilot subscription

Run `a13n-harness-ui login copilot`, open the printed GitHub verification URL, and enter the device code. No custom OAuth App registration is required. Use `route: github-copilot:<model-id>` with `authentication: {kind: copilot_subscription}`.

### Google AI Plan subscription

Google limits the [Ultra pilot](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) to listed apps through January 9, 2027 ([announcement](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)). Agent Foundation is not listed. To use Gemini without Google's approval for your own app, configure a Gemini API key instead. See [pilot eligibility, quota, and reference implementations](../a13n-harness/model-authentication.md#google-ai-plan-subscription).

For an approved integration, open **Settings → Accounts & keys → Subscription accounts**. Open the Google AI Plan account, choose **Configure**, and save your app's approved OAuth client pair. Then select **Connect account** and sign in as the eligible personal Ultra subscriber. For a remote Host, use manual callback and paste the full loopback URL from the browser. **Clear saved client** restores the deployment pair (`A13N_GOOGLE_AI_PLAN_CLIENT_ID` and `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Reconnect every seven days or when Google rejects the grant with `invalid_grant` or `invalid_dpop_proof`.

In **Configure → Request headers**, optionally set a `User-Agent` or add, edit, or remove individual headers. Leave an existing header value blank to keep it. Choose **Reset headers**, then **Save**, to restore deployment defaults. Saved values stay in the Host-private store and are not displayed. Changing headers preserves your sign-in.

The monthly allowance is shared across eligible apps and models and is separate from Antigravity. Google's [Unpaid Services terms](https://aistudio.google.com/docs/terms#unpaid-services) apply; prompts, code context, tool calls, and responses may be logged and used to improve products and models. Avoid confidential or regulated code. There is no automatic fallback to a paid Gemini API key.

### Account store locations

Credentials and subscription groups (`subscription_groups/*.yaml`) live under your Harness UI state directory (`~/.a13n-harness-ui/` by default) with owner-only file permissions. Never put raw API keys or OAuth tokens into YAML files.

### Media understanding defaults

When an active Model cannot read images, audio, or video natively, configure fallback Model IDs in **Settings → Models** (or `/model defaults` in TUI) under `media_understanding.image`, `.audio`, and `.video` in `a13n-harness-ui.yaml`.
