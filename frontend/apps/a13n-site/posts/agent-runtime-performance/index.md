---
title: Keeping long-running agents fast
description: How we isolate interactive reads, lease heartbeats, context compaction, and control signals from bulk work across Agent Foundation.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Long-running agents mix two workloads with incompatible latency budgets on the same runtime. In the background, sessions accumulate tens of thousands of turns, sweep expired checkpoint blobs, flush usage accounting, summarize old context, and stream megabytes of build output from sandboxes. In the foreground, a user opens a thread, a worker renews an execution lease, or an operator clicks Stop. Whenever those two paths share an unpartitioned index, connection pool, or socket buffer, a small operation inherits the queue of unrelated bulk work.

Keeping [Agent Foundation](https://github.com/converge-ai-labs/agent-foundation) responsive over multi-week sessions came down to applying one queueing rule across six layers of the stack: bound the state an interactive read touches, reserve dedicated capacity for liveness and control signals, and hide unavoidable background work behind latency the agent is already paying.

When we benchmarked all six layers, two bottlenecks stood out immediately: a 25,000-turn flat display directory that turned a 64-item history read into a 3.8-second pause ([#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591)), and a stop-and-wait reverse WebSocket fence that capped 50 ms WAN transfers below 0.9 MiB/s ([#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590)). Both are fixed on `main`; the six sections below trace where hidden queues form, what we simplified, and which trade-offs stay.

## Paging the turn directory alongside message pages

An agent can summarize yesterday's work and continue reasoning from the summary, while an engineer inspecting yesterday's failed assertion still needs the original tool output on screen. As covered in [Agent memory and durable execution](/blog/agent-memory-and-durable-execution/), a checkpoint manifest ties native execution state (`HarnessState`) and a separate UI display projection to the same recovery point so opening a thread skips model state completely.

Earlier storage iterations ([#1019](https://github.com/converge-ai-labs/agent-foundation/pull/1019), [#2451](https://github.com/converge-ai-labs/agent-foundation/pull/2451), [#2453](https://github.com/converge-ai-labs/agent-foundation/pull/2453)) split display items into immutable `DisplayPage` objects capped at 128 items or 256 KiB—even across the revisable active tail—and externalized large fields into on-demand `ContentRef` blobs (over 16 KiB lossless in Harness UI; over 32 KiB in Service up to a 16 MiB UTF-8 prefix). Upward scrolling pairs `source_id` with the scanned `ordinal` boundary so hidden filtered items are not rescanned while live output appends below.

Paging the messages looked sufficient until we varied turn density. At 250 turns, growing a conversation from 5,000 to 50,000 items barely moved Display v2 window-open latency (15.31 ms to 16.85 ms). We then kept the exact same 50,000 items of text and changed only speaker roles so every other item started a new user turn—25,000 short turns with a two-item active tail. Fetching the last 64 items still touched only two body pages (64 KB), yet opening the window jumped to 3,811.83 ms and saving a four-character edit took 2,951.29 ms.

The hidden queue sat in the directory used to find those two pages. Display v2 stored every turn's span and preview inline on the root `ContinuationDisplayV2` object, forcing the reader to decompress 22.46 MB (22.40 MB of manifest and directory) to serve a 66 KB response. Profiling [`objects.py`](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/a13n_harness_ui/storage/objects.py#L787-L822) showed 92–97% of the time went into canonical JSON verification and SHA-256 hashing of that single 22.40 MB root.

In [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591), Display v3 pages the turn directory itself into immutable `DirectoryPage` objects (up to 128 turns or 256 KiB), shrinking the 25,000-turn root to 169 KB. Readers fetch only the directory ranges overlapping the window, and tail updates reuse sealed directory pages unchanged while keeping existing v2 body pages, `ContentRef` blobs, and the WebUI OpenAPI contract intact.

![The checkpoint separates native state from a v3 display root that points through directory pages to sealed body pages, the tail page, and large fields](display-layers.svg "Figure 1. Opening a window skips native execution state and reads overlapping directory ranges plus a sealed body page and the tail page; expanding a large tool output follows one ContentRef.")

| Fixture (items / turns)                     | Open P50, v2 → v3 (ms) | Save P50, v2 → v3 (ms) | Decompressed on open, v2 → v3 |
| ------------------------------------------- | ---------------------: | ---------------------: | ----------------------------: |
| 50,000 / 250 turns (2-item tail)            |          16.85 → 12.06 |           38.78 → 5.60 |                0.38 → 0.22 MB |
| 5,000 / 2,500 turns (2-item tail)           |         679.13 → 11.75 |          192.73 → 8.33 |                2.34 → 0.19 MB |
| 50,000 / 25,000 turns (2-item tail)         |       3,811.83 → 11.06 |       2,951.29 → 21.11 |               22.46 → 0.27 MB |
| 5,001 / 1 unfinished turn (5,001-item tail) |            9.78 → 7.91 |        310.98 → 331.82 |                0.15 → 0.15 MB |

At 25,000 turns, opening the last 64 items now reads the root, one directory page, and two body pages (0.27 MB), cutting open latency 345× to 11.06 ms and save latency 140× to 21.11 ms. Expanding a folded 150 KiB tool result on a 2,500-turn thread drops from 320.57 ms to 8.77 ms.

![Median open and save times for the same histories with the v2 inline directory and v3 directory pages](display-v2-results.svg "Figure 2. Paging the turn directory removes the multi-second stall at 25,000 turns, while a single unfinished 5,001-item turn still repaginates its active tail on save.")

Two boundaries remain deliberate. When all 5,001 items belong to one unfinished turn—for example, behind a pending tool approval—the entire turn stays revisable, so saves still repaginate the tail (331.82 ms) while reusing unchanged page files. During background v2-to-v3 conversion on the 25,000-turn fixture, all 392 existing body pages are reused unchanged beneath 196 new directory pages; operators sharing one data root across multiple Harness UI App instances must stop and upgrade every instance before any instance writes v3 checkpoints.

## Reclaiming immutable objects without blocking writers

Content-addressed pages keep incremental saves and thread forks cheap: writers publish verified Zstandard-compressed blobs by SHA-256 digest first, then advance the thread head in a short SQLite compare-and-swap (CAS) transaction. In Service ([#1357](https://github.com/converge-ai-labs/agent-foundation/pull/1357)), each execution attempt also caches the encoded bytes of its last committed display tail so saves with an unchanged tail and no new pages or externalized fields require only one object-store `PUT` for execution state.

Reclaiming unreferenced blobs introduces a content-addressed ABA race. Suppose page `P` became unreachable yesterday and a collector pass marked it for deletion. Today, a writer produces the exact same bytes, finds `P` on disk, and reuses it. If the collector rechecks SQLite before the writer's CAS commits, `P` still looks unreachable; unlinking it then leaves the next checkpoint pointing at a missing file.

In [#2446](https://github.com/converge-ai-labs/agent-foundation/pull/2446), we first built a heavy coordination layer—a SQLite mutex between publication and sweeping, OS file-lock pins on active sources, and a SQLite table of reference edges—before deleting all three in the same PR. Only two operations ever race on `P`: reusing an aged file and unlinking it.

Production GC uses two time windows and one narrow lock. Files must be at least 24 hours old and appear unreachable in two root walks at least one hour apart with an unchanged `mtime`, checking whether SQLite roots changed every 64 deletions. A writer reusing a file older than 12 hours refreshes its `mtime` under `objects.gc.lock`, and the collector acquires that same lock to recheck age and `mtime` right before `unlink`. Fresh writes and all reads stay out of the lock.

![An old page has its mtime refreshed under a narrow lock before head selection while a second process sweeps deletion candidates](gc-aba-and-contention.svg "Figure 3. Touching an aged file under objects.gc.lock closes the ABA race without gating fresh writes; an in-memory edge cache cuts warm mark passes by 43%.")

Across 384 threads, 768 roots, and 6,402 objects on the v2 baseline, caching verified parent edges in memory by file identity cut warm mark passes by 43% (530.41 ms to 300.80 ms). Across two cross-process sweeps (640 checkpoints total per mode; 320 per sweep, reusing an aged candidate every fourth save) that each deleted 4,016 orphans, all 80 reused pages survived per sweep with unchanged inodes and writer P99 rose by 3.90 ms (10.21 ms to 14.11 ms).

## Grouping SQLite writes and bounding what readers pay

When dozens of local tool calls finish together, SQLite's single-writer lock becomes a scheduling hazard: letting 32 coroutines open write transactions directly ties up pool connections that interactive UI reads also need.

Harness UI splits the pools. Short reads use at most 14 slots of a `5 + 10` async WAL pool, while short synchronous writes queue behind one writer thread backed by a dedicated `1 + 0` sync connection pool. Callers like the usage ledger prepare records against an optimistic snapshot outside the lock, verify the version inside `BEGIN IMMEDIATE`, and opt into `group=True` so requests arriving while the writer is busy coalesce immediately into batches of up to 32 without a waiting timer.

Within a grouped batch ([`test_sqlite_writer.py`](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/tests/test_sqlite_writer.py)), each caller runs inside its own `SAVEPOINT` so an ordinary constraint error rolls back only that item while sibling writes commit together. Cancellation follows admission: a queued job can be withdrawn cleanly, whereas an admitted job waits for its transaction outcome (commit or rollback) so successors reconcile progress from SQLite.

![Split read and writer pools batch three savepoints into one commit, and compare commits, write P95 and read P95 across 1, 8 and 32 writers](sqlite-group-commit.svg "Figure 4. At 32 writers, group commit cuts WAL commits 20× and lowers write P95, while longer batched write holds double concurrent WAL read P95.")

Batching helps writers while taxing concurrent readers. Across 3,072 updates at 32 concurrent writers, `group=True` cut WAL commits from 3,072 to 155, nearly doubled throughput (1,498 to 2,848 updates/s), and lowered write P95 from 29.47 ms to 18.19 ms—yet holding the writer across ~20-item batches pushed concurrent read P95 from 3.365 ms to 7.443 ms. Low-priority `advisory` maintenance avoids piling onto that lock by aborting when the queue is busy and lowering `busy_timeout` to 25 ms, yielding in 27.11 ms median against a 180 ms peer lock while reads stay at 0.914 ms P95.

## Reserving PostgreSQL connections for lease heartbeats

In a [self-hosted Service](/blog/self-hosted-ai-agent-platform/) deployment, a worker can supervise 128 concurrent runs over a `32 + 0` PostgreSQL main pool. Runs hold no database session while waiting on models or sandboxes, until a burst of completions arrives at once: checkpoint and outbox commits saturate all 32 connections right when the supervisor must verify its authority and renew active leases.

Caching permission checks for even a few seconds would weaken immediate revocation when an administrator revokes a grant or archives a workspace. In [#2033](https://github.com/converge-ai-labs/agent-foundation/pull/2033), we kept live authority checks on every heartbeat and isolated supervision onto a dedicated two-connection `supervisor_storage` pool (`2 + 0`).

Writers follow a strict `thread → run → attempt` lock order. Claiming due work locks `run → attempt` with `FOR UPDATE OF runs SKIP LOCKED`, bypassing a locked head row at 39.15 ms P50 (+2.11 ms over the 37.04 ms unlocked baseline) and claiming 128 subscribed runs in 9 SQL statements (281.29 ms median, or 2.20 ms per run) on normal claims and 11 statements (312.18 ms) on recovery, with all runs in the batch waiting for that commit. Heartbeat supervision reads run authority lock-free in 4 SQL statements and extends due leases with `SKIP LOCKED` in 6 SQL statements across 1 to 128 attempts.

![Run claims skip locked rows and lease checks use a pool separate from checkpoint commits](postgres-pools-and-locks.svg "Figure 5. While 48 tasks saturate the 32-connection main pool, a dedicated 2-connection supervisor pool keeps 128-lease renewals within 100.5 ms P95 and prevents timeouts.")

When 48 tasks contended for the 32 main connections with 200 ms holds, renewing 128 leases on the shared pool degraded to 296.69 ms P95 (32% over 200 ms) and timed out 5 of 5 times when the main pool was pinned past a 500 ms deadline. On `supervisor_storage`, renewals held at 70.24 ms P50 / 100.49 ms P95 with 10 of 10 completions under a pinned main pool. Keeping transactions short completes the design: checkpoint blobs upload before row locks are taken, and slow browser streams close at 1,024 queued signals, 4 MiB, or a 15-second send deadline ([#2263](https://github.com/converge-ai-labs/agent-foundation/pull/2263)) to reconnect from committed state.

## Overlapping context compaction with foreground work

When an agent hits 91% context occupancy on a test failure, it often still has a targeted rerun to execute before hitting the context wall. Starting history summarization immediately lets tool execution hide summary latency—the same overlap idea as [starting inference before the sandbox wakes](/blog/starting-inference-before-the-sandbox-wakes/), except the history being summarized keeps advancing while generation runs.

With background compaction enabled (default for new compacted root threads in Harness UI; opt-in in core Harness and Service), crossing 90% occupancy makes a clean prefix `[1..k]` eligible for background summarization while foreground work continues up to the 95% blocking threshold, where the run awaits a matching in-flight summary or falls back to synchronous compaction. For summary duration `G` and overlapping foreground work `W`, added user wait tracks `max(0, G − W)` plus coordination overhead.

![Foreground tool work overlaps summary generation until the blocking threshold](compaction-overlap.svg "Figure 6. Overlapping 1,000–1,500 ms of foreground work hides a 1,000 ms summary behind 18–28 ms of added wait; jumping straight past 95% falls back to synchronous wait.")

With a `G = 1,000 ms` summarizer on a 20-turn, 10,000-token window, synchronous compaction added ~1 second of stall regardless of `W`. Background compaction cut added wait to 492.00 ms at `W = 500 ms`, 28.30 ms at `W = 1,000 ms`, and 18.01 ms at `W = 1,500 ms`—in line with separately measured prefix freeze plus admission (11.68 ms) and CAS settlement (7.43 ms). Jumping straight past 95% (`W = 0`) paid 15.40 ms extra to check state before falling back (1,033.67 ms vs. 1,018.27 ms).

Three invariants keep cross-run settlement safe:

- **Prompt-resilient prefix digests.** One unsettled operation is allowed per thread under a local OS file lock ([#2408](https://github.com/converge-ai-labs/agent-foundation/pull/2408)) or an independent Service lease. The prefix digest omits typed `SystemPromptPart` entries while hashing message slots in order, so system-prompt updates between runs preserve ready summaries.
- **Detaching remote conversation chains.** Applying a lossy summary strips `provider_response_id` and remote compaction markers so subsequent requests never reconnect to an upstream server thread still holding the discarded prefix.
- **CAS-coupled consumption.** Summaries settle inside the checkpoint commit itself; on a head CAS conflict, the transaction rolls back and the summary remains `ready` for retry without a second model call.

## Pipelining backpressure on a shared reverse WebSocket

As shown in [How an execution environment runs a command](/blog/how-an-execution-environment-runs-a-command/), a remote sandbox dials back to its host over one reverse WebSocket (`eip.v1`). Clicking Stop sends `process.kill` inbound quickly, yet its small reply shares the outbound TCP stream with bulk output. Daemon priority queues cannot jump ahead of bytes already accepted into kernel TCP send buffers: even with an 8-chunk (`512 KiB`) EIP credit window per stream, four concurrent streams can queue `2 MiB`—half a second at 4 MiB/s—ahead of a control reply.

Originally, `a13n-envd` fenced every `64 KiB` of binary frames with a WebSocket `Ping` and paused data until `Pong` returned, letting control and reconcile replies interleave (`MAX_CONTROL_BURST = 8`). Four-stream `environment.readiness` probes stayed responsive (11.51 ms P50 at 2 ms RTT; 53.33 ms at 50 ms RTT), at a severe WAN throughput penalty: waiting 50 ms after every 16 ms batch capped four-stream throughput at 0.856 MiB/s, with a 1.176 MiB/s theoretical ceiling even on a 20 MiB/s link.

In [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590), we replaced single-batch stop-and-wait with a `1..=16` batch FIFO window (`64 KiB` batches, initial window 2, stopping new data admission at `1 MiB` unacknowledged bytes with at most one in-flight frame crossing the cap) governed by queueing delay (`sample_rtt − min_rtt`: grow by 1 when the window is full and delay is `<= 20 ms`, shrink by 1 above `35 ms`, tracking upward route shifts via 10-second solo-Ping `MinRtt` samples). Control frames continue interleaving between data frames alongside end-to-end `AdmissionClass` slot reserves, and cumulative `Pong` handling ([RFC 6455 §5.5.3](https://www.rfc-editor.org/rfc/rfc6455.html#section-5.5.3)) retires earlier outstanding batches when peers coalesce replies.

![Four completion boundaries from WebSocket Pong to file.commit_writer, and four-stream readiness probe latency and throughput at 2 ms and 50 ms RTT](websocket-backpressure.svg "Figure 7. Four signals separate socket drain from atomic file publication; pipelining 64 KiB batches raises 50 ms RTT throughput 2.69× while keeping readiness P50 at 77.17 ms.")

Wire acknowledgments stay distinct from durability: `Pong` proves transport drain ahead of the `Ping`; EIP `CREDIT` frees one stream window slot; `END_ACK` seals and hashes staged upload bytes without touching the target path; and `file.commit_writer` verifies policy and digest before atomically publishing the file, so disconnects before commit takeover discard staging cleanly.

| Link RTT & streams (4.0 MiB/s pipe) | Throughput, single → pipelined | Readiness P50, single → pipelined | Readiness P50, credit-only / continuous |
| ----------------------------------- | -----------------------------: | --------------------------------: | --------------------------------------: |
| 2 ms RTT, 1 stream                  |              2.97 → 3.37 MiB/s |                  11.34 → 33.06 ms |                    129.47 / 1,053.45 ms |
| 2 ms RTT, 4 streams                 |              2.93 → 3.36 MiB/s |                  11.51 → 45.71 ms |                    552.66 / 2,117.26 ms |
| 50 ms RTT, 1 stream                 |      0.84 → 2.06 MiB/s (2.46×) |                  53.25 → 73.49 ms |                      131.88 / 565.62 ms |
| 50 ms RTT, 4 streams                |      0.86 → 2.30 MiB/s (2.69×) |                  53.33 → 77.17 ms |                    548.00 / 1,136.69 ms |

Pipelining lifts 50 ms RTT four-stream throughput 2.69× on the 4.0 MiB/s pipe and reaches 10.02 MiB/s (76.48 ms readiness P50) on a 20.0 MiB/s, 50 ms WAN link. On the 2 ms link, deeper in-flight windows raise readiness P50 from 11.51 ms to 45.71 ms, still an order of magnitude below stream credit alone (552.66 ms) or continuous push (2,117.26 ms). In Service, widening the Redis `StreamPair` relay from 8 to 10 frames (fitting `ATTACH` plus eight `CHUNK`s without 20 ms full-queue sleeps) and replacing three-RTT reads with one atomic `_TAKE` Lua script lifted 2 ms cross-zone relay throughput 1.54× (3.84 to 5.90 MiB/s).

## Six boundaries, one queueing rule

| Runtime boundary    | Where bulk work piles up              | How the fast path stays isolated                                                         | Trade-off we accept                                                             |
| ------------------- | ------------------------------------- | ---------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| History open & save | Turn index and body pages             | Paged `DirectoryPage` ranges (`#2591`), skip `HarnessState`, lazy `ContentRef`           | An unfinished giant turn still repaginates its active tail on save              |
| Object reclamation  | Multi-thousand-file reachability walk | 24h age + two passes `>= 1h` apart; narrow `objects.gc.lock` on aged reuse/unlink        | Delayed disk reclamation and +3.9 ms write P99 during active sweeps             |
| Local SQLite state  | Single writer lock                    | `1 + 0` writer pool with savepoint-isolated `group=True` batches; `25 ms` advisory yield | Longer batched write holds double concurrent WAL read P95 (`3.37 → 7.44 ms`)    |
| Run supervision     | Saturated `32 + 0` main DB pool       | Dedicated `2 + 0` `supervisor_storage` pool (`#2033`) and `SKIP LOCKED` claims           | Two reserved connections per worker and batch-commit wait on initial claim      |
| Context compaction  | Multi-second summary generation       | Freeze prefix at 90%, overlap work until 95%, settle via head CAS                        | Lossy prefix summary and +15 ms check overhead when one turn jumps >95%         |
| Reverse WebSocket   | Shared outbound TCP send buffer       | Queue-delay `1..=16 × 64 KiB` Ping window (`#2590`) + 1-RTT Redis `_TAKE`                | Higher LAN probe P50 (`11.5 → 45.7 ms`) for 2.69× measured 50 ms WAN throughput |

Multi-second stalls in agent runtimes rarely come from the small operation the caller asked for. When fetching 64 messages takes four seconds, count the directory bytes decoded to locate them. When a six-statement heartbeat times out, measure how long it waited for a pool connection before issuing its first query. When Stop feels slow, timestamp both when `process.kill` arrived in the sandbox and when its reply cleared the outbound socket. Separating the request from the queue ahead of it tells you directly which boundary needs its own budget.

<details><summary>Benchmark setup</summary>

All benchmarks ran locally on Linux 6.14 (`12th Gen Intel Core i5-12450H`, Python 3.13.7, Rust 1.100.1 `--release`, SQLite 3.50.4 WAL `synchronous=NORMAL`, `postgres:17-alpine` 17.12 with `fsync=on` and `synchronous_commit=on`, `redis:7-alpine`, temporary stores on ZFS) against [Agent Foundation `74eebcdb9`](https://github.com/converge-ai-labs/agent-foundation/tree/74eebcdb9), repeating storage tests with [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591) (`05f1d7a92`) and transport tests with [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) (`491cae7d1`). Display timings measure an owner's 64-item `raw` window (11 trials after 2 warmups, native state ~14 KiB); compaction uses deterministic scripted pacing (`G = 1,000 ms`) with zero external model calls; WebSocket tests run real `a13n-envd` and `a13n_envd_client` endpoints over a loopback `TCP_NODELAY` shaping proxy with sequential `environment.readiness` probes alongside credit-only and continuous-push synthetic responders.

</details>
