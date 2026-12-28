---
title: Agent Skills and just-in-time skill injection
description: a13n uses SKILL.md triggers to pause a call for review. Inline delivery cut total tokens by 88–90% in workflow tests with a catalog of 1,000 skills.
date: '2026-12-11'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

An agent’s skill catalog and its prompt should scale independently. a13n binds skills to a run, projects a separate catalog into the model’s instructions, and delivers relevant procedures at the point of use. A call that matches an unread skill pauses before dispatch, while the model can still revise its arguments.

## Bind the catalog, project a shortlist

A personal agent may carry hundreds of procedures for the apps and projects it works with. An enterprise agent can carry thousands across teams, environments, and vendors. When every skill name and description goes into the instructions, each addition increases prompt size for unrelated requests too. Caching can reduce the cost of that repeated input; it still counts toward the model’s context.

`RunBindings.skill_selection` chooses the bound catalog. `SkillCatalogExposure` controls what appears in the system instructions: `all` shows the catalog, `none` hides it, `untriggered` shows only skills with no effective triggers, and `selected` shows an explicit shortlist. The default follows each `SKILL.md` declaration, so `expose-in-instructions: false` hides one entry. A hidden entry contributes zero upfront catalog tokens and keeps its ordinary read route and permissions.

## Review the operation before it executes

A skill can declare up to 128 trigger rules in `SKILL.md` front matter. Any one can match. Agent configuration sets `trigger_override` to `inherit`, `none`, `replace`, or `append`, with the same 128-rule limit after overrides. Service can replace the applicable skill policy for a Run. The four trigger types attach procedures to the surfaces an agent already uses:

- `shell` matches a literal executable basename plus up to four literal subcommand-prefix tokens. Wrapper names such as `sh`, `bash`, `sudo`, `npx`, and `uv` are invalid trigger executables.
- `path` matches a file operation against a concrete path or anchored glob on the resolved mount.
- `tool` matches a canonical tool ID or an explicit namespace prefix, such as `mcp/linear/*`.
- `tool_group` matches an entire named Tool Search group, including calls forwarded through the proxy.

After native argument validation, Harness checks applicable skills before policy review, human approval, or tool execution. An explicit deny takes precedence and reveals no skill through the gate. On an unread match, the tool result reports `code: skill_review_required` and `executed: false` without consuming a tool retry. The message says “the invocation is not necessarily wrong”: the model can review the procedure and reissue, change, or abandon the call.

`reject` returns the `SKILL.md` read targets. `reject_and_inline` can deliver the complete document in the checkpoint when exactly one skill matches and its text fits the result and byte budgets (8 KiB by default, up to 20,000 bytes). Both modes leave existing authorization in charge of what can execute. Skill review gives the model a chance to correct the operation; it grants no permission and does not validate business inputs.

This is useful when the cost of an extra model turn is small compared with the cost of a wrong call. A valid media-generation request can still start a billable render with the wrong preset or dimensions. Release CLIs can accept the wrong rollout profile, and specialized or commercial tools can require team-specific conventions. File triggers can bring design or product rules into view before an agent edits the files they govern.

![Bound skills feed instruction projection and trigger matching separately. Unread matches pause after argument validation, before policy, approval, and execution.](preflight-gate.svg "Figure 1. Both delivery modes pause the call. The next model decision can use the runbook from a file read or from the inline checkpoint.")

This `SKILL.md` front matter matches `make site-build` without adding the skill to the initial instructions.

```yaml title=".agents/skills/site-build/SKILL.md"
---
name: site-build
description: Validate the public site build.
expose-in-instructions: false
triggers:
  - shell: [make, site-build]
---
```

An explicit deny takes precedence. For an eligible call with an unread match, `reject` returns the read target; `reject_and_inline` can include the procedure in the same pause. When the model reissues the call after reading, the usual policy and approval checks still control execution.

[MCP, Agent Skills, and ACP](/blog/mcp-vs-skills-vs-acp/) shows where that review step sits in a read-only pull request workflow.

## Check what the model can still see

Harness derives review coverage from the exact prepared request sent to the primary model. Each `_SkillPage` receipt identifies the source and document revision, records the returned line range and `eof`, and carries a SHA-256 digest of the text. The text must still appear in the tool result with that digest. A document counts as read when verified ranges for one revision cover a contiguous span from offset `0` through EOF.

When compaction or a history filter drops or replaces that text, the next matching call can pause again. Inline checkpoints set `COLD_START_RETENTION_METADATA_KEY` to `"preserve"` so cold-start filtering can retain them. A parallel tool batch uses the visibility snapshot from the request that produced it: reading a skill alongside a side-effecting call does not clear that call’s checkpoint.

Direct calls, forwarded targets, and CodeAct use the same review boundary. A deferred call approved with unchanged arguments keeps its preflight; changed arguments can require review for a newly matched skill. A per-run circuit breaker stops pausing on behalf of a skill after four blocks by default. The ordinary permission and execution checks still apply.

## Scale matching and startup separately

Harness defaults to 2,048 skills and supports up to 10,000. Service applies the same default and ceiling to the combined workspace and built-in selection through `A13N_CONTROL__MAX_AGENT_SKILLS`. Service can build the catalog from pinned revision manifests and sync packages when the environment opens. Cold sync holds at most eight ZIPs per batch.

Harness builds a frozen inverted index for exact IDs, namespace prefixes, Tool Search groups, and shell executables. Path matching still walks its file rules, with globs resolved to mounts and compiled ahead of time. In the [matching benchmark from PR #2243](https://github.com/converge-ai-labs/agent-foundation/pull/2243), index construction took 88.6, 155.6, and 374.9 ms at 1,000, 2,000, and 5,000 skills, respectively (Intel Core i5-12450H, Python 3.13.7). Exact, prefix, and group lookups stayed around 2.5–2.9 µs, up to about 3,810× faster than the linear baseline at 5,000 skills. Shell matching took 10.4–11.8 µs (about 857× at 5,000); file matching took 0.5–2.4 ms (about 191× at 5,000).

With a fully hidden Environment-backed catalog, opt-in `preparation="background"` overlaps discovery and indexing with inference. The first tool decision waits for preparation; a text-only run can finish and cancel the unused work. With 5,000 manifest entries, a 100 ms synthetic scan delay, and a stub model, median time to start the first model request dropped from 2,090.9 ms with eager preparation to 11.4 ms in background mode.

![Log-scale matching times for a linear scan and a frozen index at 1,000, 2,000, and 5,000 skills, plus the eager and background startup measurements.](trigger-scaling.svg "Figure 2. The index removes the catalog scan for canonical tool, group, and executable lookups. Compiled globs reduce the cost of the file-rule scan.")

## What the models did at 1,000 skills

We ran GPT-6.2 Sol and GPT-6 Luna on operational workflows combining media rendering, staged releases, reconciliation exports, and compliance and ticketing calls. The models were live; tools used instrumented test backends so we could distinguish a proposed call from an executed operation and an invalid commit. Across the 125-, 255-, and 1,000-skill runs, hiding the catalog reduced first-request input from 9.4k to 2.7k (−71%), 16.9k to 2.7k (−84%), and 75.7k to 2.8k tokens (−96.3%). Workflow design also varied between catalog sizes.

At 1,000 skills the fully exposed baseline was healthy: each model passed 4/4 runs and completed 18/18 deliverables. Sol averaged 606.7k total tokens, 80.1k input tokens excluding cache reads, 7.8 model requests, and 42.5 s per run. Luna averaged 1.129M total tokens, 81.7k input tokens excluding cache reads, 14.5 requests, and 87.4 s. Luna’s nearly doubled request count carried the same large prefix through more turns: its total usage was 1.86× Sol’s, with most of the exposed input served from cache.

Hiding the catalog without a gate removed a working discovery path. Luna read 0/18 applicable skill instances, passed 0/4 runs and 0/18 deliverables, and committed two off-policy billable renders in the test backend. Sol recovered through workspace search and passed 4/4, but it also committed two off-policy renders and averaged 121.6k total tokens and 84.1 s. Correct final artifacts did not undo those earlier jobs.

With `reject_and_inline`, both models passed 4/4 runs and 18/18 deliverables with zero committed invalid side effects. Sol’s mean total fell from 606.7k to 63.2k (−89.6%) and Luna’s from 1.129M to 140.6k (−87.6%). Input excluding cache reads fell 82.4% and 61.4%, respectively. Luna’s mean wall time fell from 87.4 s to 74.6 s; Sol used fewer tokens but took 55.7 s versus 42.5 s exposed. These are measured usage counts and wall times under the observed cache and transport conditions.

![Total tokens and deliverables for both models across four policies at 1,000 skills, and first-request token counts at all three catalog sizes.](model-comparison.svg "Figure 3. Inline delivery matched the exposed baseline’s deliverables on both models. The lowest-token Luna run configuration, hidden without a gate, delivered none.")

The traces show where the gate helped. At 1,000 skills it stopped a guessed render call before dispatch; the corrected call used the approved parameters. At 255 skills, all eight ticket requests with the wrong queue and key returned `executed: false` and succeeded on retry. Trigger scope determines what gets that checkpoint: `shell: [media-gen]` covers invented subcommands such as `generate`, which `shell: [media-gen, render]` misses.

Link-only `reject` was also useful: Sol passed 4/4 at 87.7k tokens, and Luna passed 3/4 with 16/18 deliverables at 109.5k. Luna’s missing deliverables followed an aggregation error after it had read the export runbook. With inline delivery, Sol used all five release runbooks without extra `view` calls on those workflows and used 28% fewer total tokens per run than `reject` across the 1,000-skill tests. Luna reopened the inline documents and used more tokens with inline than with `reject`; it completed one additional run and still saved 87.6% against the exposed baseline.

Prompt exposure controls what the model can discover upfront. Trigger placement controls when it must stop and review. Keep a short discovery surface where the model needs to find a tool, attach specific procedures at the relevant operations, and let the downstream tool validate the work.

The review gate shipped in [PR #2233](https://github.com/converge-ai-labs/agent-foundation/pull/2233). See the [Harness skills guide](/docs/a13n-harness/skills/) and [Service skills guide](/docs/a13n-service/skills/) for configuration.
