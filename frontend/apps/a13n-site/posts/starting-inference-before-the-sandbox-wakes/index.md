---
title: Starting inference before the sandbox wakes
description: a13n Service reuses bounded workspace observations to start inference while a sandbox wakes. An illustrative latency model compares eager preparation, parallel warmup, and on-demand activation.
date: '2026-12-11'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

A sandbox belongs on the critical path of the operations that need it. Compute-heavy jobs with I/O-sensitive workspaces can use sandbox-local NVMe to avoid the network latency of an NFS mount. That choice ties workspace access to sandbox readiness: preloading startup context through the live filesystem puts the whole wake on the first model request’s critical path, from 0.5 s to 5 s in the illustrative scenarios below.

[a13n Service](/docs/a13n-service/) can start inference from the last authorized workspace observations while sandbox preparation runs in parallel. The first tool that needs the sandbox waits only for the remaining preparation. When a Run can finish with text alone, on-demand mode can leave the sandbox stopped.

## Prepare the sandbox when the Run needs it

The [execution environments guide](/docs/environments/) covers environment preparation and reuse. For the command path that follows preparation, see [how an execution environment runs a command](/blog/how-an-execution-environment-runs-a-command/).

Service freezes the Environment mounts for the Run and validates those selections before constructing Harness sources. The effective `lazy_environment` setting determines when Service prepares the instances. Harness opens an execution through its source when it needs live access.

| `lazy_environment` | When preparation starts                                                                                                                                       | Where the first model request gets workspace context                  |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| `eager`            | Before Harness starts. Service waits for every frozen instance to be ready.                                                                                   | Live filesystem.                                                      |
| `warmup`           | In parallel with inference when Files, Shell, or Computer is enabled on the root Agent or an inline child. A tool joins the same durable readiness operation. | Admitted snapshot observations while the execution is still unopened. |
| `on_demand`        | At the first operation that needs the instance. Required input placement can trigger preparation before inference.                                            | Admitted snapshot observations while the execution is still unopened. |

`on_demand` is the default. A warmup that has already claimed a provider operation can continue after a text-only Run seals. That makes warmup a latency trade-off: Service can spend sandbox resources before it knows whether the model will call a tool.

## Bootstrap from bounded observations

Harness’s `EnvironmentBootstrapSnapshot` is a detached, provider-neutral record relative to one mount root. Service stores it in PostgreSQL for the selected Environment instance and canonical working directory. Harness resolves each observation request through the ordinary file route and mount permission ceiling, so the same route that governs live reads also governs snapshot context.

A `FileBootstrapObservation` records a bounded text prefix and its truncation flag, or a confirmed absence. A present prefix matches the path and read limits; confirmed absence applies across read limits for that path. A missing entry means **unknown**. A `ProjectGuidanceObservation` records a shallow index of `AGENTS.md` paths and Skill directories, with an incompleteness flag. A `WorkspaceOutlineObservation` records an outline for a specific scan profile.

An unknown optional observation waits for activation. Required explicit file context can open the mount before inference when there is no usable prefix; a cached absence for such a file is checked live. Optional context can use the last observation immediately, then reconcile against the live workspace after activation.

Service also builds the conversation root’s Skill catalog from pinned manifests in PostgreSQL, so the first prompt can include the catalog alongside workspace observations while the primary mount is unopened; Skill files are materialized when that mount opens for use.

## Model the overlap

The following timings are illustrative, with a single sandbox and all first-request context available without opening it in the two lazy modes. Time starts when preparation or model dispatch could begin. Assume **0.7 s model time to first token (TTFT)** and **1.5 s from dispatch until the model’s first sandbox tool call is ready**. Let `W` be the time until the sandbox is ready once preparation starts. Common dispatch overhead, execution opening and working-directory checks, and the tool’s own runtime are outside the model. The tool-start column marks when the model call and sandbox readiness prerequisites have both been met.

In `eager` mode, model dispatch waits `W`, so the first token arrives at `W + 0.7 s` and the tool can start at `W + 1.5 s`. In `warmup`, both tracks start together: the first token arrives at `0.7 s`, and the tool can start at `max(W, 1.5 s)`. In `on_demand`, the first token still arrives at `0.7 s`, but the tool starts preparation at `1.5 s` and can run at `1.5 s + W`.

| Illustrative sandbox | Wake time | Eager: token / tool | Warmup + snapshot: token / tool | On demand: token / tool |
| -------------------- | --------- | ------------------- | ------------------------------- | ----------------------- |
| Warm container       | 0.5 s     | 1.2 / 2.0 s         | 0.7 / 1.5 s                     | 0.7 / 2.0 s             |
| Paused microVM       | 2.0 s     | 2.7 / 3.5 s         | 0.7 / 2.0 s                     | 0.7 / 3.5 s             |
| Cold resume          | 5.0 s     | 5.7 / 6.5 s         | 0.7 / 5.0 s                     | 0.7 / 6.5 s             |

![Three modeled wake times across eager, parallel warmup with a snapshot, and on-demand preparation. Each row marks the first model token and when the first tool can start.](startup-timeline.svg "Figure 1. Parallel warmup hides up to 1.5 s of sandbox preparation behind the first model turn in this scenario.")

The overlap is the smaller of wake time and the time the model takes to request the first sandbox tool. The 2.0 s wake leaves 0.5 s of tool wait in this model, and the 5.0 s wake leaves 3.5 s. If the model requests a tool after just 0.5 s, warmup can hide at most 0.5 s of either wake. For text-only work that needs no live context, on demand keeps the same early inference path and skips preparation entirely.

## Capture at Run close, reuse across Runs

Harness registers capture requests for the paths and profiles it uses for bootstrap. At the end of a Run, an opened execution rereads those observations while the sandbox and file client are still live, through ordinary file permissions and under current Attempt authority. The capture loop has a **2 s shielded timeout**. Service then persists the collected observations best-effort in PostgreSQL during Run teardown, with a fresh authority check for the write. A later idle pause or stop is a separate provider lifecycle operation: when capture and persistence succeed, the record is already in PostgreSQL before that operation begins.

On the next Run, that record can supply context before the execution opens, including while warmup is underway. Once a tool opens the mount, Harness refreshes file context from live data at the next input or tool-results boundary. Harness appends changed blocks in `REQUEST_EPILOGUE`, after the ordinary tool results at a tool boundary, and reuses retained history for unchanged blocks, keeping the earlier prompt prefix stable for prompt caching. This one-time prompt refresh and the later close-time capture have different jobs: the first updates the current conversation, and the second records the final workspace state for a future Run.

![Run N captures while its execution closes and saves to PostgreSQL before an idle pause or stop. Run N+1 uses the saved observations for inference while warmup runs, then refreshes from live files after opening.](lifecycle-loop.svg "Figure 2. Close-time capture crosses the idle interval. Live context refresh follows activation, and the next close can record another observation.")

## Bound retention and fence writes

Service caps a snapshot’s serialized JSON at **256 KiB** and retains the **eight most recently observed working directories** per instance. Within a generation, a partial capture preserves earlier observations when the merged snapshot fits. Changed data can be written immediately. If the effective payload is unchanged, Service refreshes only `observed_at`, at most once every **5 s**. This interval governs retention recency; it leaves the saved observation available between refreshes.

Service checks the instance’s current generation under a parent-row lock. Within the same generation, a capture older than the row’s `observed_at` loses. When a new capture cannot fit or cannot be represented in PostgreSQL JSONB, Service stores an empty snapshot and advances the fence. The empty record means **unknown** and prevents an older capture from restoring superseded context while that row is retained. Soft deletion clears the observations in the same transaction; a replacement instance starts with none.

![Present, absent, and unknown observations feed a write path fenced by generation and observation time. Unrepresentable captures store an empty snapshot and advance the fence.](snapshot-fencing.svg "Figure 3. The storage bounds apply to observations. The write fence orders captures, including the empty record for an unrepresentable capture.")

[PR #1866](https://github.com/converge-ai-labs/agent-foundation/pull/1866) separates inference startup from optional Environment readiness. The resulting choice is operational: eager preparation puts readiness ahead of every first request, warmup overlaps readiness with the model’s first turn, and on demand spends sandbox time only when something asks for it.
