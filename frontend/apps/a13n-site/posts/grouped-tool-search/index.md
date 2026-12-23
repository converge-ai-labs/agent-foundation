---
title: Grouped ToolSearch keeps five controls in the prompt
description: At 2,000 tools, a13n held the function list at 4,212 bytes. On GPT-6.2 Sol and GPT-6 Luna, fewer schema tokens came with more round trips.
date: '2026-12-23'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

The tool directory can grow independently of the prompt prefix. Grouped ToolSearch keeps every available operation in `ToolManager` and puts five fixed controls in `tools`. The model asks for the schemas it needs. They arrive in tool results, leaving the function list byte-for-byte unchanged.

## Where the schema travels

Appending a tool result preserves the existing prefix. Changing `tools` can affect cache reuse, depending on the provider. With Pydantic AI 2.82.0, we traced four ways to send definitions through the Responses API:

- **Exposed** declares every function up front. The model can call any of them immediately.
- **Native Deferred** uses `ToolSearch()` and `defer_loading=True`. With these model profiles, the adapter sent every definition marked deferred plus a server-side `tool_search`. A single response can contain both the server search and a function call for the client to execute.
- **Dynamic** uses the same upstream capability with native search and `tool_addition_mode` disabled in the profile. This isolates the local fallback: `search_tools` reveals functions that join the next request’s `tools` array. Disabling only native search still allows `additional_tools` in history.
- **Grouped Proxy** uses `ToolSearchCapability`. The provider sees `call_tool(group, tool, arguments)` with a generic object for `arguments`. The model has to read the target’s types from discovery; the target’s own validator checks the call.

![Three snapshots of the function list for each path, with all four dispatching through ToolManager.](request-shapes.svg "Figure 1. In Sol’s dispute workflow, only Dynamic changed the top-level tool list. Native Deferred kept all 100 definitions on the wire.")

## Find an operation, then read its inputs

`list_tool_groups` returns domains, descriptions and counts. `list_tools` pages through their members in canonical name order. `discover_tools` filters by optional group, then ranks exact names first, followed by distinct keyword coverage and relevance across names, descriptions, group IDs and input fields. A query for `post_credit` can also match `post_variance`. Setting `limit=1` hides the second row, not the second candidate.

`auto` expands a sole exact match on the first page if the whole response fits 8 KiB and the configured budget. Otherwise the model gets summaries. `full` returns whole definitions or fails if the first one cannot fit. The default ceiling is 32 KiB and 20,000 characters.

For an oversized definition, `describe_tool` returns an `index` with child pointers. The routing policy in our test referred to `#/$defs/RoutingRule`. The corresponding RFC 6901 pointer starts at the tool entry:

```json
{
  "group": "config",
  "tool": "apply_routing_policy",
  "pointer": "/parameters_json_schema/$defs/RoutingRule"
}
```

The result is a `fragment`; a long string pages as `text`. Follow `next_offset` with the same pointer. Harness redacts sensitive literals **before** selection: pointing directly at the synthetic `api_token` field’s `default` or `example` returned `[REDACTED]`. The redactor walks physical schema nodes; a `$ref` target is checked under its own name.

## One execution boundary

`call_tool(group, tool, arguments)` resolves the current member and forwards the call to `ToolManager.handle_call()`. The prepared target keeps its argument validation, permissions, approvals and retry budget. CodeAct checks eligibility separately, then uses the same dispatch path.

A grouped `ContextualMCP` uses local execution and resolves headers once per run. For native MCP, if the provider adapter drops required custom headers, Harness selects local execution when enabled or rejects the configuration. Service sorts tool names and schema object keys within each remote connection, preserving source order and array order.

Across handoff or compaction, Harness retains up to 32 recently called tools by name and source identity. A search alone never qualifies. It rechecks availability and rebuilds complete definitions from the current directory under a 64 KiB context budget. A large definition can displace several small ones.

## Pairing ToolSearch with just-in-time skills

A schema describes which arguments a tool accepts. A runbook describes which values to use. Grouping an entire source defers its schemas and toolset instructions to discovery. With [just-in-time skill injection](/blog/just-in-time-skill-injection/), `untriggered` keeps skills with triggers out of the initial catalog. Both directories can grow to thousands of entries without adding a description per entry to the first request.

A routing runbook can declare this trigger in its `SKILL.md` front matter:

```yaml
triggers:
  - tool_group: config
```

Browsing a group or inspecting `RoutingRule` never invokes the target’s review gate. Calling `apply_routing_policy` does. After native argument validation and before policy review, approval or execution, Harness checks the prepared target’s canonical `tool_id` and reads its group from `proxy_membership`. A `tool` rule such as `mcp/<connection_id>/*` in Service survives display prefixes and proxy wrapping. A `tool_group` rule matches the group on direct, forwarded and CodeAct calls alike.

If the model cannot see the full verified procedure, the gate returns `code: skill_review_required` and `executed: false`. The target has not run, and the pause consumes no tool retry. When exactly one skill matches and its `SKILL.md` fits the result and byte limits (8 KiB by default), `reject_and_inline` includes it in the checkpoint. The model can revise the traffic split and reissue `call_tool` without a file read.

Separate groups such as `config` and `site-release` narrow the search and typically match one or two runbooks per call. A catch-all group can match dozens, so none can be inlined. Each checkpoint lists up to eight read targets by default, which can mean several rounds of review.

When an approver changes arguments with `override_args`, Harness rechecks the forwarded target for new matches. After compaction, a rebuilt schema makes the tool discoverable again. If the verified runbook text left the visible context, the next matching call can pause again.

## A fixed payload still costs a scan

We generated 16 domains with nested tenant context, receipt IDs, enums and field descriptions. Every local catalog included one large routing schema. We encoded the Responses adapter’s `tools` array as compact UTF-8 JSON and counted it with `o200k_base`. These are payload estimates, separate from provider usage. The proxy stayed at 4,212 bytes and 886 tokens.

| Tools | Exposed (B) | Exposed (tokens) | Proxy (B) | Proxy (tokens) |
| ----: | ----------: | ---------------: | --------: | -------------: |
|    50 |     114,346 |           23,076 |     4,212 |            886 |
|   100 |     179,040 |           35,699 |     4,212 |            886 |
|   250 |     373,026 |           73,614 |     4,212 |            886 |
|   500 |     695,641 |          136,692 |     4,212 |            886 |
| 1,000 |   1,343,609 |          263,785 |     4,212 |            886 |
| 2,000 |   2,636,795 |          516,742 |     4,212 |            886 |

On an Intel Core i5-12450H with Python 3.13.7, we timed the local handlers against a prepared directory, rotating query order for 21 measurements after two warm-ups. Medians in milliseconds exclude source setup and inference. `summary`, broad `auto` and `full` searched for `search`; exact `auto` queried `Recertify`. The first page held ten summaries or five full entries.

| Tools | `summary` | `auto` · Exact | `auto` · Broad | `full` |
| ----: | --------: | -------------: | -------------: | -----: |
|   100 |      3.61 |           2.35 |           3.65 |   4.18 |
|   500 |     11.02 |           8.82 |          10.99 |  11.70 |
| 1,000 |     19.33 |          17.15 |          19.57 |  19.78 |
| 2,000 |     35.42 |          33.01 |          35.59 |  36.14 |

The scan reads input fields without a persistent index. Instrumentation counted zero schema copies and zero source instruction reads for summaries. At 500 tools, a full page copied ten schemas and read instructions five times. The routing schema alone took 51,290 bytes. Reading the index and one rule took 5,742 + 786 bytes and two calls. Each call still constructs the safe entry.

![Exposed bytes grow with catalog size. The routing rule fits in a 786-byte fragment.](catalog-scale.svg "Figure 2. The root index took 4.85 ms and the pointer 3.71 ms. The smaller response saves model context, not a proportional amount of CPU time.")

## Four workflows on two live models

GPT-6.2 Sol and GPT-6 Luna handled a disputed credit, a canary release, settlement reconciliation and a routing change. Each workflow crossed four or five groups in six sequential operations. Three reads led to three writes. An in-memory backend checked the JSON Schema, operation order, identifiers, tenant context and previous receipt. We checked committed values separately. Passing required all three correct writes, no invalid commit and the final receipt in the answer.

Each model ran each workflow once per condition. The 100-tool tier used a compact routing policy; 500 added 80 optional overrides and more tools. Both endpoints accepted 500 exposed functions and even 4,097 small test functions. At 8,192, the one-field probes returned HTTP 400 on Sol and 500 on Luna. Luna accepted 10,001 shorter, parameterless functions. We found no single count limit across payloads.

We measured tool discovery without enabling skill review. The tables combine 56 runs on `388064a09` and eight Sol Grouped Proxy runs on `5d9a83f83`.

All 64 runs passed, with 192/192 correct writes, zero invalid commits, zero `ModelRetry` events and zero schema errors.

Both models read the index, requested `RoutingRule` and applied the authorized 15% traffic split with a latency gate. With Native Deferred, the routing step pulled in the large schema: Sol’s input rose from 31,203 to 38,780 tokens on that step.

![Mean total tokens, uncached input, cache hit rates and correct writes for both models and both catalog sizes.](workflow-cost.svg "Figure 3. Dynamic used the fewest total tokens at both sizes. At 500 tools, Grouped Proxy averaged 18 requests on Sol and 18.25 on Luna. Native Deferred took seven on each.")

<details>
<summary>Per-run means across four workflows</summary>

| Tools | Model | Path            |     First |      Input |     Cached |  Uncached | Output |      Total | Hit rate |
| ----- | ----- | --------------- | --------: | ---------: | ---------: | --------: | -----: | ---------: | -------: |
| 100   | Sol   | Exposed         | 17,977.25 |  127,997.5 |  122,637.5 |     5,360 | 375.75 | 128,373.25 |   95.81% |
| 100   | Sol   | Native Deferred |     6,767 |     55,944 |  50,175.75 |  5,768.25 |    488 |     56,432 |   89.69% |
| 100   | Sol   | Dynamic         |       386 |     37,578 |     36,236 |     1,342 |    465 |     38,043 |   96.43% |
| 100   | Sol   | Grouped Proxy   |  1,636.75 |  70,692.75 |     64,669 |  6,023.75 | 684.75 |   71,377.5 |   91.48% |
| 100   | Luna  | Exposed         | 17,975.25 |  128,140.5 | 122,656.75 |  5,483.75 | 383.25 | 128,523.75 |   95.72% |
| 100   | Luna  | Native Deferred |  6,781.75 |     56,285 |  49,534.25 |  6,750.75 |    566 |     56,851 |   88.01% |
| 100   | Luna  | Dynamic         |       376 |  37,742.25 |     36,322 |  1,420.25 |    563 |  38,305.25 |   96.24% |
| 100   | Luna  | Grouped Proxy   |  1,635.75 |   67,738.5 |     61,726 |   6,012.5 |  834.5 |     68,573 |   91.12% |
| 500   | Sol   | Exposed         | 96,269.25 |  676,041.5 |  650,949.5 |    25,092 |    366 |  676,407.5 |   96.29% |
| 500   | Sol   | Native Deferred | 30,369.25 |  228,230.5 | 214,041.75 | 14,188.75 | 491.25 | 228,721.75 |   93.78% |
| 500   | Sol   | Dynamic         |    389.25 |  75,606.25 |  74,179.25 |     1,427 |    475 |  76,081.25 |   98.11% |
| 500   | Sol   | Grouped Proxy   |  1,635.25 |  76,717.75 |   70,323.5 |  6,394.25 | 688.75 |   77,406.5 |   91.67% |
| 500   | Luna  | Exposed         | 96,265.75 |  676,126.5 |    651,112 |  25,014.5 | 378.75 | 676,505.25 |   96.30% |
| 500   | Luna  | Native Deferred | 30,386.75 | 228,667.25 | 215,273.25 |    13,394 | 581.25 |  229,248.5 |   94.14% |
| 500   | Luna  | Dynamic         |     379.5 |   79,291.5 |  77,669.75 |  1,621.75 | 588.25 |  79,879.75 |   97.95% |
| 500   | Luna  | Grouped Proxy   |     1,637 |  83,983.75 |  76,760.25 |   7,223.5 | 844.25 |     84,828 |   91.40% |

| Tools | Model | Path            | Requests | Calls |  Seconds |
| ----- | ----- | --------------- | -------: | ----: | -------: |
| 100   | Sol   | Exposed         |        7 |     6 |   23.824 |
| 100   | Sol   | Native Deferred |        7 |    12 | 27.69625 |
| 100   | Sol   | Dynamic         |    11.25 | 10.25 | 27.54025 |
| 100   | Sol   | Grouped Proxy   |    17.75 | 16.75 |    34.81 |
| 100   | Luna  | Exposed         |        7 |     6 |   31.625 |
| 100   | Luna  | Native Deferred |        7 |    12 | 46.63375 |
| 100   | Luna  | Dynamic         |       10 |     9 |   35.806 |
| 100   | Luna  | Grouped Proxy   |       17 |    16 | 56.62225 |
| 500   | Sol   | Exposed         |        7 |     6 |  34.2525 |
| 500   | Sol   | Native Deferred |        7 |    12 | 36.61925 |
| 500   | Sol   | Dynamic         |    11.25 | 10.25 | 27.86325 |
| 500   | Sol   | Grouped Proxy   |       18 |    17 |    37.06 |
| 500   | Luna  | Exposed         |        7 |     6 | 41.15825 |
| 500   | Luna  | Native Deferred |        7 |    12 |  62.8035 |
| 500   | Luna  | Dynamic         |     11.5 |  10.5 | 44.73825 |
| 500   | Luna  | Grouped Proxy   |    18.25 | 17.25 | 61.33025 |

</details>

<details>
<summary>Totals across four workflows</summary>

| Tools | Model | Path            |   First |     Input |    Cached | Uncached | Output |     Total | Hit rate |
| ----- | ----- | --------------- | ------: | --------: | --------: | -------: | -----: | --------: | -------: |
| 100   | Sol   | Exposed         |  71,909 |   511,990 |   490,550 |   21,440 |  1,503 |   513,493 |   95.81% |
| 100   | Sol   | Native Deferred |  27,068 |   223,776 |   200,703 |   23,073 |  1,952 |   225,728 |   89.69% |
| 100   | Sol   | Dynamic         |   1,544 |   150,312 |   144,944 |    5,368 |  1,860 |   152,172 |   96.43% |
| 100   | Sol   | Grouped Proxy   |   6,547 |   282,771 |   258,676 |   24,095 |  2,739 |   285,510 |   91.48% |
| 100   | Luna  | Exposed         |  71,901 |   512,562 |   490,627 |   21,935 |  1,533 |   514,095 |   95.72% |
| 100   | Luna  | Native Deferred |  27,127 |   225,140 |   198,137 |   27,003 |  2,264 |   227,404 |   88.01% |
| 100   | Luna  | Dynamic         |   1,504 |   150,969 |   145,288 |    5,681 |  2,252 |   153,221 |   96.24% |
| 100   | Luna  | Grouped Proxy   |   6,543 |   270,954 |   246,904 |   24,050 |  3,338 |   274,292 |   91.12% |
| 500   | Sol   | Exposed         | 385,077 | 2,704,166 | 2,603,798 |  100,368 |  1,464 | 2,705,630 |   96.29% |
| 500   | Sol   | Native Deferred | 121,477 |   912,922 |   856,167 |   56,755 |  1,965 |   914,887 |   93.78% |
| 500   | Sol   | Dynamic         |   1,557 |   302,425 |   296,717 |    5,708 |  1,900 |   304,325 |   98.11% |
| 500   | Sol   | Grouped Proxy   |   6,541 |   306,871 |   281,294 |   25,577 |  2,755 |   309,626 |   91.67% |
| 500   | Luna  | Exposed         | 385,063 | 2,704,506 | 2,604,448 |  100,058 |  1,515 | 2,706,021 |   96.30% |
| 500   | Luna  | Native Deferred | 121,547 |   914,669 |   861,093 |   53,576 |  2,325 |   916,994 |   94.14% |
| 500   | Luna  | Dynamic         |   1,518 |   317,166 |   310,679 |    6,487 |  2,353 |   319,519 |   97.95% |
| 500   | Luna  | Grouped Proxy   |   6,548 |   335,935 |   307,041 |   28,894 |  3,377 |   339,312 |   91.40% |

| Tools | Model | Path            | Requests | Calls | Seconds | Runs | Writes |
| ----- | ----- | --------------- | -------: | ----: | ------: | ---: | -----: |
| 100   | Sol   | Exposed         |       28 |    24 |  95.296 |  4/4 |  12/12 |
| 100   | Sol   | Native Deferred |       28 |    48 | 110.785 |  4/4 |  12/12 |
| 100   | Sol   | Dynamic         |       45 |    41 | 110.161 |  4/4 |  12/12 |
| 100   | Sol   | Grouped Proxy   |       71 |    67 | 139.221 |  4/4 |  12/12 |
| 100   | Luna  | Exposed         |       28 |    24 |   126.5 |  4/4 |  12/12 |
| 100   | Luna  | Native Deferred |       28 |    48 | 186.535 |  4/4 |  12/12 |
| 100   | Luna  | Dynamic         |       40 |    36 | 143.224 |  4/4 |  12/12 |
| 100   | Luna  | Grouped Proxy   |       68 |    64 | 226.489 |  4/4 |  12/12 |
| 500   | Sol   | Exposed         |       28 |    24 |  137.01 |  4/4 |  12/12 |
| 500   | Sol   | Native Deferred |       28 |    48 | 146.477 |  4/4 |  12/12 |
| 500   | Sol   | Dynamic         |       45 |    41 | 111.453 |  4/4 |  12/12 |
| 500   | Sol   | Grouped Proxy   |       72 |    68 | 148.249 |  4/4 |  12/12 |
| 500   | Luna  | Exposed         |       28 |    24 | 164.633 |  4/4 |  12/12 |
| 500   | Luna  | Native Deferred |       28 |    48 | 251.214 |  4/4 |  12/12 |
| 500   | Luna  | Dynamic         |       46 |    42 | 178.953 |  4/4 |  12/12 |
| 500   | Luna  | Grouped Proxy   |       73 |    69 | 245.321 |  4/4 |  12/12 |

</details>

First is first-request input. Total is input plus output; uncached input subtracts cache reads. Hit rate divides summed cache reads by summed input. Calls include server searches and model-issued controls, counting each `call_tool` once. Timing covers the Harness run with up to four runs in flight. Caches were shared: three of four Luna runs with 500 exposed tools started with 95,872 cached tokens each.

## Choosing between proxy and deferred discovery

At 500 tools, Grouped Proxy used more requests but fewer tokens than both Exposed and Native Deferred. The reductions below compare per-workflow means.

| Grouped Proxy at 500 tools                  |   Sol |  Luna |
| ------------------------------------------- | ----: | ----: |
| Total token reduction vs Exposed            | 88.6% | 87.5% |
| Total token reduction vs Native Deferred    | 66.2% | 63.0% |
| Uncached input reduction vs Exposed         | 74.5% | 71.1% |
| Uncached input reduction vs Native Deferred | 54.9% | 46.1% |
| Proxy hit rate                              | 91.7% | 91.4% |

Dynamic used the fewest total tokens (76.1k on Sol, 79.9k on Luna) and the least uncached input (1.4k and 1.6k). Cache hit rates reached 98.1% and 98.0%. In Sol’s routing workflow, `tools` grew from 20 to 30 entries and the next request still reused 13,032 of 13,153 input tokens. Dynamic averaged 11.25 and 11.5 requests, versus 18 and 18.25 for Grouped Proxy.

Choose [Grouped ToolSearch](/docs/a13n-harness/tool-search/) for a fixed provider-facing list, selective reads of oversized `$defs` or narrow `tool_group` rules tied to runbooks. When native search can return a typed call in one response, or small schemas load dynamically with high cache reuse, compare round trips, uncached input and total tokens on the target provider.
