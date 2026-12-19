---
title: Inspect runs and improve agents
description: Analyze token usage, latency, and execution traces in Console, and record structured diagnostic findings to systematically improve agent configurations.
---

Open the conversation in Console and switch to **Debug** to inspect its run status, saved configuration, attempts and usage. Those records do not require a trace backend. For model and tool spans or Finding Agent analysis, an operator must separately configure a [trace backend](configuration.md#logs-metrics-and-traces). Use the evidence below to diagnose the run before proposing changes.

## Usage

Use `GET /usage?session_id=...` for complete model totals, and `GET /usage/runs?session_id=...&limit=50` for a paginated run breakdown. Totals cover every matching record, independently of which runs the UI has loaded. Both endpoints also filter by run, thread and ingestion time.

`/usage` returns `{models:[...]}`. `/usage/runs` returns `{items:[{run_id,thread_id,run_number,models}],next_cursor}`. Follow the cursor with unchanged filters until null. Runs are oldest first, with all model groups for each run kept together. `run_number` counts all runs in that thread, including those without usage.

Each model total records requests, token counts and cost from saved pricing. Cached input is included in input tokens. Unattributed model keys and wholly unpriced costs are null. `average_time_to_first_chunk_seconds` averages eligible completed streamed requests. `output_tokens_per_second` divides inclusive output tokens by summed full request duration for completed positive-duration requests, including non-streaming requests and time before the first chunk. Each metric is null without its eligible observations.

A run's `usage_at_seal` captures usage when it ended. Late reports still enter `/usage`; time filters select their ingestion time.

## Traces

Configure a [trace backend](configuration.md#logs-metrics-and-traces), then open **Traces** in Console to investigate a slow, expensive or failed execution. Each attempt exports Harness spans, including inline children. Without a backend, trace queries return `503 unavailable`.

1. Select a time range.
2. Filter by run/thread/session or root attributes. Open **Agent and Skills** to narrow by recorded Agent ID and exact available/accessed Skill names; all conditions also apply to sorted searches and subsequent pages. In **Metadata**, type a root attribute name such as `run.label.order_id` or pick a suggestion from the current page. You can query a key even when it has not appeared on that page.
3. Apply duration limits in seconds or cost limits in USD, then sort by **Duration**, **Cost** or **Started**.
4. Open a trace and inspect the relevant spans and evidence.

For example, minimum duration `60` and minimum cost `0.01`, sorted by descending cost, finds reported traces lasting at least a minute and costing at least $0.01. Bounds are inclusive. Trace cost sums reported span costs; missing cost is unknown, and trace totals are separate from Service run accounting.

Use `/traces/search` with explicit `started_after`, `started_before`, `order_by` and `direction`. Keep filters unchanged when following its keyset cursor. Searches have bounded collection and a 30-second deadline; narrow the range or add an ID filter when limits are exceeded. Results depend on backend sampling, ingestion and retention, and pagination does not freeze changing data. The [API reference](api-reference/index.md) lists trace, span and attempt endpoints.

Both `/traces` and `/traces/search` accept an optional `agent_id` through the API and corresponding MCP/platform tools. It matches the agent recorded on the owning Service run and combines with the other filters. Traces without agent correlation, including older records, are excluded when it is set. Omit it and use run, thread or session filters to investigate historical traces. Findings analysis keeps its separate selection rules below.

To find recorded Skill activity, pass `skill_accessed=<name>` to `/traces` or `/traces/search`. Use `skill_available=<name>` for availability; supplying both requires both to match. For example, `skill_accessed=review` selects roots that recorded a read of the exact name `review`. HTTP MCP and native `list_traces` / `search_traces` tools accept the same fields. Use the recorded name, including any namespace, rather than a managed Skill ID. Matching is case-sensitive and names can contain up to 256 UTF-8 bytes.

These filters inspect root-span telemetry, which retains at most 16 names per list. A read is evidence of access; inspect subsequent execution to judge how the Skill was applied. Missing, truncated or older telemetry can hide a match, and child-span activity does not select a root. Langfuse also needs the Harness Skill metadata aliases. Keep the Skill filters unchanged while following cursors.

To find traces for a business ID, set `options.labels` when submitting the first message or a later input in a thread. For example, send `{"options":{"labels":{"order_id":"order:123"}}}` and filter `/traces` or `/traces/search` with `attribute=run.label.order_id:order:123`. The value matches exactly; you can use the same selector in Findings.

- Each new attempt adds eligible labels saved when the run was accepted to its root span as `run.label.<key>`. Session and thread labels are separate.
- Up to 32 labels are exported. Use non-empty keys; the full attribute name can contain up to 128 characters and no colons. Values can contain up to 256 UTF-8 bytes. ASCII controls in keys or values, invalid UTF-8, and credential-like entries cause the label to be skipped.
- Labels are exported even when trace content is disabled. Existing traces keep the attributes they had when first exported.

## Find and improve execution issues

Use **Insights → Findings** to investigate a time window, review trace evidence and track when an issue recurs. Analysis requires a trace query backend.

1. Select **Analyze traces** and choose a workspace, agent or set of sessions. Set a time range and checks; add trace attributes, exact recorded available/accessed Skill names, or investigation instructions if needed. Skill conditions combine with the other selectors and appear in analysis history. On an ended trace, use **Analyze trace** to investigate that trace directly.
2. In **Analysis history**, open the analysis details to see its scope, actual trace reads and citations, new findings and recurrences. Open the run for the analyst's conclusions and coverage limits.
3. Open a finding and check the cited spans before you edit its assessment. **Recurrences** lists subsequent evidence for the same issue without changing the original diagnosis or review note.
4. To investigate a fix, choose **Review with Composer**, send the proposed message, and review any configuration change before approving it.

To run this regularly, open **Automatic analysis → Configure**. Enable it, choose a cadence and optionally narrow the scope to one agent. **Run now** applies the saved settings using your workspace permissions. It skips a quiet window without starting a run. Open the latest analysis link for the result; **Last covered** shows the cutoff the next check starts from. With automatic reopening enabled, newly verified post-close evidence can reopen a confirmed finding; assessments and notes remain unchanged.

Pass up to eight `attribute` selectors to the API. Every selector must exactly match an attribute on the root span. Use `run.label.<key>` for business labels set through `options.labels`; you can also filter on custom root span attributes such as `deployment` outside the reserved `a13n.` namespace.

```sh
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/finding-analyses" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: analyze-order-123' \
  -d '{"attribute":["run.label.order_id:order:123","deployment:production"]}'
```

For a Skill-focused manual API analysis, add `"skill_accessed":"review"`, `"skill_available":"review"`, or both to the request body. These exact recorded names combine with the other root selectors on broad scopes and cannot be combined with a single `trace_id`. The response's `scope` and the analysis Run's input retain the accepted conditions. Only prior successful analyses with the same Skill conditions supply a previous-analysis reference. Omit the fields, or pass null, for the existing unfiltered behavior. The [Trace filters](#traces) describe recorded-name and capture limits; an observed read does not establish successful Skill use.

The Finding Agent queries current runs, traces and reviews as it investigates. A manual request can start an analysis even when no traces match its window. If acceptance is uncertain, retry with the same request key and unchanged body. External producers can submit `POST /findings` with a stable `source_key` and evidence from the named agent revision.
