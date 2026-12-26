---
title: Storage, locks, compaction and backpressure in an agent runtime
description: Agent Foundation benchmarks compare paged history indexes, lease renewals under load and the trade-off between WebSocket throughput and control latency.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Open a thread you've been working in for three weeks. There are tens of thousands of messages and tool records behind the last answer. You want to see one failed build. Other runs are saving checkpoints to the same local SQLite file, and the agent fixing the build has used 90% of its context window. You scroll up just as the next tool result lands.

On a hosted installation, a Service worker might have 128 runs to supervise and 32 database connections in its main pool. One sandbox is sending megabytes of output over a reverse WebSocket. You press Stop. The request fits in a few hundred bytes. How much of the build log has to drain before you see the answer?

In each case a small operation can inherit a queue of unrelated work. The queue can be hard to spot. One of our history reads fetched just two pages of messages and took nearly four seconds. We found the other 99.7% of the bytes in the metadata.

Our baseline was [Agent Foundation at `74eebcdb9`](https://github.com/converge-ai-labs/agent-foundation/tree/74eebcdb9). We repeated the storage and collection tests with the changes in [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591) (merged as `05f1d7a92`) and the transport tests with [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) (merged as `491cae7d1`). We ran on Linux with an i5-12450H and Python 3.13.7, using generated histories and workloads, temporary local stores on ZFS and a local PostgreSQL instance. We scripted model responses where timing mattered. The earlier checkpoint benchmark has its own baseline.

## Two pages of messages and a 22 MB directory

In the [original checkpoint benchmark](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/dev/harness-ui/README.md#long-history-performance-benchmark), encoding and publishing a checkpoint with 50,000 display items took 4.46 ms. With 5,001 items it took 826 ms. The smaller conversation was one long, unfinished turn.

The first display archive, introduced in [#1019](https://github.com/converge-ai-labs/agent-foundation/pull/1019), sealed earlier turns into immutable segments. The larger fixture paid 12.08 seconds once to seal its history. Only two items remained in the active tail. Publishing those and the other hot objects touched 20,000 bytes of uncompressed JSON, down from 66.21 MB for a full save. The single-turn case still had 5.98 MB to encode on every save. There was no earlier turn to seal.

### What stays on screen after the model forgets

An agent can summarize yesterday's work and continue from the summary. A developer looking for yesterday's failed assertion still needs the original tool result. [Agent memory and durable execution](/blog/agent-memory-and-durable-execution/) describes the two histories. Locally, a checkpoint manifest ties the native execution state and a separate display history to the same recovery point. We can read the display without rebuilding the model's conversation.

In [Display v2](https://github.com/converge-ai-labs/agent-foundation/pull/2451), every item gets an ordinal. Even the revisable tail is [split into pages](https://github.com/converge-ai-labs/agent-foundation/pull/2453), each holding up to 128 items and 256 KiB of encoded payload. An unanswered tool call can keep thousands of later items in the tail. A reader can go straight to the page containing the call. A writer still walks the tail and repaginates it, reusing objects whose contents match.

An eligible field over 16 KiB gets a preview and a `ContentRef` on the page. Harness UI retains the full value within its default 256 MiB limit per uncompressed object. An oversized object fails publication and leaves the old checkpoint selected. Service externalizes public display fields over 32 KiB and keeps at most 16 MiB of each, stopping at a complete UTF-8 character. A truncated JSON value comes back as text with `truncated=true`. Expanding it retrieves the retained prefix. The agent resumes from native state in both hosts.

### Change the speakers, keep the text

We held native state at about 14 KiB and timed an owner's `raw` window of the last 64 items through JSON encoding. A save changed the last four characters of the last answer, published the objects and conditionally selected the new checkpoint in SQLite. We prepared the sealed prefix before timing. Each median covers 11 trials after two warmups. A separate pass counted decompressed bytes returned by the object reader.

At 250 turns, going from 5,000 to 50,000 items moved the v2 median open from 15.31 to 16.85 ms. Then we kept the text of all 50,000 items and changed only which entries were user inputs. Every other item now started a turn. The tail still contained two items. Both reads touched two body pages, about 64 KB. Opening the 25,000-turn history took 3,811.83 ms. Saving the four-character edit took 2,951.29 ms.

Finding those pages meant decoding the entire directory. The reader decompressed 22.46 MB, of which 22,399,622 bytes belonged to the manifest and directory. The response was just 66,072 bytes. The `turns` array alone occupied 21.93 MB, including previews. In a separate profile, two passes over the large object in [`objects.py`](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/a13n_harness_ui/storage/objects.py#L787-L822) accounted for 92–97% of the time: one to check the canonical JSON against the stored bytes, the other to recompute the content digest.

In [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591) we paged the directory itself. The v3 `ContinuationDisplay` root holds ranges pointing to one layer of immutable `display_directory` pages. Each holds up to 128 turns and 256 KiB of encoded data. The reader looks up the ranges that overlap the window. The writer reuses the directory for sealed turns when only the tail changes. The existing v2 body pages, field references and WebUI OpenAPI contract stay the same.

![The checkpoint separates native state from a v3 display root that points through directory pages to body pages and large fields](display-layers.svg "Figure 1. A window reads the directory ranges it needs. Expanding a tool result follows one more reference to the field.")

|  Items |  Turns | Tail items | Open P50 (ms), v2 → v3 | Save P50 (ms), v2 → v3 | Decompressed bytes on open, v2 → v3 |
| -----: | -----: | ---------: | ---------------------: | ---------------------: | ----------------------------------: |
|  5,000 |    250 |          2 |          15.31 → 12.48 |           24.06 → 7.68 |                   341,413 → 225,675 |
| 50,000 |    250 |          2 |          16.85 → 12.06 |           38.78 → 5.60 |                   378,557 → 221,577 |
|  5,000 |  2,500 |          2 |         679.13 → 11.75 |          192.73 → 8.33 |                 2,342,112 → 188,291 |
| 50,000 | 25,000 |          2 |       3,811.83 → 11.06 |       2,951.29 → 21.11 |                22,463,620 → 270,192 |
|  5,001 |      1 |      5,001 |            9.78 → 7.91 |        310.98 → 331.82 |                   150,703 → 150,809 |

For 25,000 turns, v3 read one directory page and two body pages. The UI's adaptive `conversation` window returned just eight items in both versions. Its median fell from 3,043.43 to 11.11 ms. In the single-turn case all 5,001 items were still open to revision. The writer had to repaginate the entire tail, and the median save rose from 310.98 to 331.82 ms.

![Median open and save times for the same histories with the v2 inline directory and v3 directory pages](display-v2-results.svg "Figure 2. At 25,000 turns, opening the last 64 items went from 3,811.83 to 11.06 ms. A single unfinished turn still costs a full tail rewrite.")

We also put a 150 KiB tool result on the third item from the end of a 5,000-item history. Neither version read the field when opening the window. Expanding it took one field read and returned the original bytes. The median for that separate request fell from 12.39 to 9.87 ms at 250 turns and from 320.57 to 8.77 ms at 2,500 turns.

<details><summary>Upgrading old archives and interpreting the timings</summary>

On the 50,000-item, 25,000-turn fixture, the background worker built 196 directory pages and reduced the display root payload from 22,398,327 to 169,080 bytes. All 392 body page references and file modification times stayed the same. The worker took 7.51 seconds including startup and selection of the sidecar for the same source. The first durable checkpoint to adopt it spent 2.65 seconds verifying the graph. These are one-time observations, outside the save medians. Early v2 tails without row counts need one read to recover those counts during conversion.

The machine was shared and filesystem caches stayed warm. Two independent runs of the 5,000-item, 2,500-turn layout gave median opens of 679.13 and 313.93 ms on v2, then 11.75 and 11.14 ms on v3. Both runs decompressed exactly 2,342,112 bytes on v2 and 188,291 on v3. The counts measure decoding work, independent of physical disk traffic.

</details>

A window also needs to say where to resume reading. If a filter hides items 81–85 from a scan of 81–100, paging back from the first visible item, 86, scans those five again. The cursor pairs `source_id` with the scanned boundary `ordinal`, here 81. On screen, the browser tracks a visible item's position as older rows arrive above it. New output below it can change document height without moving that item. When the selected source changes, the UI relocates the item in the new source before paging again.

## The collector is about to delete a page we just reused

Page A was reachable yesterday. We replaced the checkpoint, and a sweep found A unreachable. Now a writer preparing a new checkpoint produces exactly A's bytes. It finds the existing file and reuses it. Before the writer commits its new reference, the collector checks the database again. A is still unreachable. If the collector unlinks it now, the next successful commit can point to a missing page.

This is the ABA problem in a content-addressed store. The name comes back unchanged. The file has acquired a new user invisible to the root scan. In [#2446](https://github.com/converge-ai-labs/agent-foundation/pull/2446) we built a SQLite gate between publication and sweeping, OS-locked pins for sources and a SQLite cache of object references. We removed all three in the same change. The two operations that need to agree about A are reusing an old file and removing it.

### Publish the bytes before choosing the head

The local writer computes a SHA-256 digest of canonical content. `ContinuationState` calls `json.loads` on the message history and environment state. It skips rebuilding and revalidating a tree of typed model messages. The encoder collects small JSON fragments into roughly 1 MiB blocks before passing them to the digest or compressor.

A new object's envelope includes its digest, so the writer needs the payload again after hashing. Four replay slots per process can each retain up to 16 MiB from the first pass. If the payload outgrows a slot, the writer drops the partial copy and encodes again. If all slots are busy, it streams without waiting. The writer verifies the compressed temporary file before linking it into place.

Once the manifest is ready, a short SQLite transaction compares the selected head with the one the writer started from. Only a match advances the head. A failed compare-and-swap (CAS) leaves valid files behind with no new root. Even a successful save can retire a manifest while a fork still refers to some of its pages.

Service's standard `RunState.to_json_bytes()` path splices validated history bytes directly into JSON. In [#1357](https://github.com/converge-ai-labs/agent-foundation/pull/1357) we kept the last committed display tail's encoded bytes for the current execution attempt. If the new bytes match and there are no new pages or fields, the save needs one object-store PUT, for execution state. A rolled-back upload never becomes the comparison baseline. A new attempt writes its first tail again.

### Two clocks protect different gaps

The collector considers files at least 24 hours old. It takes a short snapshot of durable roots, including retained restart points, then walks references outside the transaction. It records unreachable candidates on disk. A file needs a second complete observation at least an hour later, with the same modification time, before it can be deleted.

Before each batch of up to 64 deletions the collector checks for root changes. On the same SQLite connection, `pragma_data_version` detects other connections' commits and `total_changes()` covers local writes. A change or an unfamiliar connection calls for a fresh snapshot. New roots rescue their dependencies for the rest of the pass. A broken dependency under a still-selected root stops deletion.

That catches a committed reuse. For the earlier gap, a publisher reusing a file older than 12 hours refreshes its modification time under `objects.gc.lock`. The collector takes that same narrow lock to recheck age and modification time and unlink the file. If reuse wins, the file is young again. If unlink wins, the writer publishes a new copy. Fresh publications and ordinary reads stay out of this lock.

![An old page is touched before selection while a second process checks candidates for deletion](gc-aba-and-contention.svg "Figure 3. Refreshing an old page protects it before the new root is visible. A concurrent sweep still raises write latency.")

For the v2 baseline we built 384 threads with 768 roots and 6,402 files. In seven paired sweeps before the grace interval elapsed, median time fell from 530.41 to 300.80 ms on the second pass. The process-local edge cache matched file identity and metadata for 1,154 parent objects, cutting parent reads and verifications from 1,154 to zero. Both passes still inventoried files, checked leaves and recorded 4,096 candidates. Neither deleted anything.

For deletion we simulated file age and the first observation time, then ran the normal second pass in another process. We alternated idle, sweeping, sweeping and idle on copies of the store. Each run made 320 checkpoint saves. Every fourth save reused an aged candidate.

| Other process | Saves | Publish + select P50 (ms) | P95 (ms) | P99 (ms) |
| ------------- | ----: | ------------------------: | -------: | -------: |
| Idle          |   640 |                      6.53 |     8.91 |    10.21 |
| Sweeping      |   640 |                      7.81 |    11.09 |    14.11 |

In each active run all 320 saves fit inside the sweep. The collector removed 4,016 files and spared all 80 reused pages, whose inodes stayed the same. We reopened the final roots and read and verified 2,306 of 2,306 reachable objects. The writer kept committing throughout the sweep; its P99 rose by 3.90 ms.

In v3, `CheckpointPruner` also follows immutable `display_directory` pages to `display_page` objects and their field references under the same 24-hour age rule, one-hour recheck interval and narrow lock. In both repeat sweeps with 6,403 objects, we verified all 2,307 reachable objects, kept all 80 reused pages and reclaimed 4,016 orphans.

## Thirty-two writers, one SQLite file

Imagine 32 conversations finishing a tool call together. Each has an accounting update ready. Opening 32 transactions and letting them compete for SQLite's one writer would tie up connections while the work queues. A user opening a thread needs a connection too.

Harness UI's async pool has five connections plus ten overflow slots. Ordinary short reads can use 14 of those slots, leaving one for async writes. The common short, synchronous write path has a separate pool of one with zero overflow and one writer thread. Callers enqueue a function. The thread checks out the connection when it can run that function, takes write authority with `BEGIN IMMEDIATE`, reads the current values, applies changes and commits or rolls back.

For example, a usage update can prepare records against a ledger snapshot before joining the queue. The writer checks the snapshot again inside the transaction. If someone advanced the ledger, the caller prepares against the new version. This keeps expensive preparation outside the write lock without letting stale work overwrite a newer entry.

### Three inserts and two cancellations

Writes commit separately by default. A caller such as the usage ledger can opt into `group=True`. The first request schedules the batch immediately. Others can join the last compatible batch until the thread takes it, a standalone write intervenes or it reaches 32 requests. There is no timer waiting for a full batch.

In the [writer tests](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/tests/test_sqlite_writer.py), three inserts share one transaction. Each runs under its own `SAVEPOINT`, including the flush that can expose a constraint error. Insert 2 fails. The writer rolls back that savepoint and runs insert 3. Pause just before commit: another connection sees an empty table and all three callers are still waiting. Release the writer: rows 1 and 3 appear, and caller 2 gets its error. An error that aborts the outer transaction, such as a conflicting `INSERT OR ROLLBACK`, fails the whole batch.

Now cancel two callers. One job is still queued and can be withdrawn. The writer has admitted the other; its caller waits for the outcome before releasing ownership. Both callers receive cancellation. The admitted insert commits and its row survives. A successor has to read the database to know where to resume.

![Split read and writer pools batch three savepoints into one commit, and compare commits, write P95 and read P95 across 1, 8 and 32 writers](sqlite-group-commit.svg "Figure 4. Savepoints isolate ordinary failures. The outer commit determines when successful writes become visible.")

### The reader pays part of the bill

We ran SQLite 3.50.4 in WAL mode with `synchronous=NORMAL`. That setting allows recent commits to be lost on power failure. Each writing coroutine incremented its own row and awaited acknowledgment before submitting again. One reader continuously queried row zero. After 256 warmup updates per case, we pooled three rounds of 1,024 updates each.

| Writers | Group | Commits | Mean batch | Write P95 (ms) | Read P95 (ms) | Updates/s |
| ------: | ----- | ------: | ---------: | -------------: | ------------: | --------: |
|       1 | Off   |   3,072 |       1.00 |           1.24 |         2.434 |     1,309 |
|       1 | On    |   3,072 |       1.00 |           1.33 |         2.546 |     1,220 |
|       8 | Off   |   3,072 |       1.00 |           7.46 |         3.263 |     1,630 |
|       8 | On    |     661 |       4.65 |           6.12 |         5.419 |     2,195 |
|      32 | Off   |   3,072 |       1.00 |          29.47 |         3.365 |     1,498 |
|      32 | On    |     155 |      19.82 |          18.19 |         7.443 |     2,848 |

With one producer there's nothing to group. With 32, the writer made 155 commits for 3,072 updates. The P95 wait from the first enqueue in a batch to processing fell from 28.50 to 11.45 ms. Time on the writer after acquiring the lock, including commit and reporting, rose from 0.80 to 13.89 ms at P95. Short reads still completed on their own connections, but their P95 more than doubled. A page full of queries feels that cost even when the write throughput looks excellent.

Maintenance can give up its turn. An `advisory` request returns immediately if the local queue is busy. If accepted, it temporarily sets `busy_timeout` to 25 ms. We held `BEGIN IMMEDIATE` in another process for about 180 ms on five occasions. All five maintenance writes hit database contention and yielded, taking 27.11 ms at the median. The 1,689 reads completed entirely inside those lock intervals had a P95 of 0.914 ms. The next ordinary write saw the original 30,000 ms timeout. The short timeout limits waiting for a lock; the work done once inside still needs a size limit.

## Two PostgreSQL connections for the work that cannot wait

A [self-hosted Service](/blog/self-hosted-ai-agent-platform/) worker can be busy with 128 runs on a main pool of 32 connections and zero overflow. Most of those runs spend much of their time waiting for models or tools with no database session open. Trouble comes when many finish at once. The worker needs connections to save their results. It also needs a connection to check whether it still has permission to run them.

Caching a permission check for even a few seconds changes what revocation means. If an administrator revokes a grant or archives a workspace, a cache hit could keep execution alive past the next heartbeat. We check current authority on every heartbeat. In [#2033](https://github.com/converge-ai-labs/agent-foundation/pull/2033) we gave supervision its own pool, `supervisor_storage`, with two connections and zero overflow. We also tried issuing fewer Redis `EXPIRE` commands on batches of live output, then restored expiry on every stream batch.

### Who gets the next run?

Redis wakes a worker. PostgreSQL decides who owns the run. A thread holds the conversation, a run is one execution, and an attempt is one worker's leased turn at that execution. Operations that need all three lock `thread → run → attempt`. A claim uses the suffix `run → attempt`. It can pick due runs in availability order with `FOR UPDATE OF runs SKIP LOCKED` and leave a busy head row to whoever holds it.

One transaction looks up previous attempts in bulk, inserts new attempts, advances the runs and records work for delivery in an outbox. Recovery adds cleanup for the old attempt. A subscriber adds lifecycle notifications. That distinction explains how claiming one run can take ten SQL statements while claiming 128 takes nine.

We used PostgreSQL 17.12 over loopback with `fsync` and `synchronous_commit` enabled. We used the single-member claim path, which skips the extra query that divides a backlog among workers. After five warmup polls we counted statements in the calling task, excluding transaction control. A multirow statement counts once; `executemany` counts each parameter set.

| Claim                      | Trials | SQL | P50 (ms) | P95 (ms) |
| -------------------------- | -----: | --: | -------: | -------: |
| Empty queue                |     30 |   2 |     9.41 |    15.69 |
| 1, no subscriber           |     20 |   8 |    37.04 |    42.70 |
| 1, no subscriber, recovery |     20 |  10 |    41.06 |    50.94 |
| 1, first candidate locked  |     20 |   8 |    39.15 |    50.18 |
| 128, subscribed            |     15 |   9 |   281.29 |   764.08 |
| 128, subscribed, recovery  |     15 |  11 |   312.18 |   372.16 |

With the first candidate locked, a peer claimed the next one. Its median was 2.11 ms above the unlocked case. For these nonempty batches the count was `8 + int(recovery) + ceil(outbox_rows / 256)`. The two large batches produced 256 and 384 outbox rows. Larger payloads can reach the 1 MiB insertion budget before the row limit. The median batch times amortize to 2.20 and 2.44 ms per run, but every run in the first batch waited for the same 281.29 ms median transaction.

### A heartbeat still has to get into the pool

The supervisor observes cancellation and current authority for the whole set. It then tries to lock just the attempts due for renewal, skipping a row busy with a checkpoint. That attempt stays due. Extension checks that the attempt is current and unexpired against the database clock. The worker stops starting new work if it misses confirmation of a due renewal.

| Attempts | Observe SQL | Observe P50 (ms) | Observe + extend SQL | Observe + extend P50 (ms) |
| -------: | ----------: | ---------------: | -------------------: | ------------------------: |
|        1 |           4 |             8.11 |                    6 |                     14.35 |
|       64 |           4 |            12.87 |                    6 |                     37.29 |
|      128 |           4 |            17.58 |                    6 |                     64.09 |

Each cell summarizes 30 calls. The statement count stayed flat. Processing and updating all those rows still took time. To see what checkout added, we put 48 tasks through repeated 200 ms holds on the 32 main connections and renewed 128 leases at a time.

| Renewal pool    | P50 (ms) | P95 (ms) | Over 200 ms | With main pool pinned, 500 ms deadline |
| --------------- | -------: | -------: | ----------: | -------------------------------------- |
| Dedicated 2 + 0 |    70.24 |   100.49 |   0/25 (0%) | 10/10 completed                        |
| Shared 32 + 0   |   186.44 |   296.69 |  8/25 (32%) | 5/5 timed out                          |

For the last column we held all 32 main connections until the test finished. A shared-pool renewal could use up its entire deadline before issuing its first query. Two reserved connections let the supervisor keep working against the same database.

![Run claims skip locked rows and lease checks use a pool separate from checkpoint commits](postgres-pools-and-locks.svg "Figure 5. Row locks decide who owns the work. A separate pool lets the supervisor check that ownership when the main pool is full.")

This only works if we let go of a connection whenever we can. A worker uploads checkpoint objects outside the transaction. It then locks the rows in order, proves the lease token, expiry and current attempt, and checks the previous pointer before committing the new one. A late upload from a displaced worker becomes garbage. It cannot move the head.

A slow browser is another reason to let go. A Session stream reaching 1,024 queued signals or 4 MiB stops accepting live output, drains the queue and closes. [#2263](https://github.com/converge-ai-labs/agent-foundation/pull/2263) added a deadline for each network send. A send blocked for 15 seconds closes the response. The reader can reconnect from committed display state. The worker never has to hold the checkpoint transaction open until the browser catches up.

## How much work fits between 90% and 95%?

A tool reports a failure at 91% context usage. The agent can still run a narrower test and inspect the output. If we start summarizing older messages now, the time spent waiting for the test can pay for most of the summary. If the tool dumps enough output to jump straight to 96%, that opportunity is gone.

This is the same scheduling question as [starting inference before the sandbox wakes](/blog/starting-inference-before-the-sandbox-wakes/), with one extra constraint: the history being summarized can change before the result comes back.

With background compaction enabled, Harness can freeze a complete prefix starting at the 90% trigger. It leaves the outgoing request and any tool batch crossing the boundary in the suffix. A finite request budget must have room for at least two requests. Below 95% the foreground can continue after admission. At the blocking threshold it waits for a matching operation or falls back to synchronous compaction if it has no usable result in flight.

### A one-second summary with nowhere to hide

We seeded 20 turns and a 10,000-token context window. A scripted model took `G = 1,000 ms` to return a summary. We split the planned foreground work `W` between a tool and a model step. For the zero-overlap case the first check already saw 96%. We ran the real Harness loop and local SQLite background operator, with one warmup and five measured turns per mode and point.

Added wait is the turn duration minus the median of the same foreground sequence with compaction off. `max(0, G − W)` estimates the portion of generation still exposed to the foreground.

| W (ms) | Exposed generation (ms) | Baseline turn P50 (ms) | Sync added P50 (ms) | Background added P50 (ms) |
| -----: | ----------------------: | ---------------------: | ------------------: | ------------------------: |
|      0 |                   1,000 |                  31.65 |            1,018.27 |                  1,033.67 |
|    500 |                     500 |                 582.22 |            1,038.11 |                    492.00 |
|  1,000 |                       0 |               1,069.51 |            1,020.89 |                     28.30 |
|  1,500 |                       0 |               1,640.77 |              997.94 |                     18.01 |

At zero overlap, the background path checked stored state and fell back to synchronous work. It cost 15.40 ms more. At 1,500 ms of useful work the extra wait fell to 18.01 ms. Deliberately sleeping another half second to get there would be a bad trade: the whole turn took 1,658.78 ms, up from 1,097.81 ms at `W = 1,000`.

![Foreground tool work overlaps summary generation until the blocking threshold](compaction-overlap.svg "Figure 6. Useful work can hide generation time. A jump across both thresholds leaves the entire summary on the critical path.")

We timed the fixed steps separately over 30 trials. Freezing the prefix, taking the OS lock and recording admission took 11.68 ms at the median. Preparing settlement and selecting the checkpoint took 7.43 ms after object publication. Those medians sum to 19.11 ms, a useful scale for the bookkeeping that remains. The turn measurements include scheduling and baseline variation, so subtracting two medians can give a little less than the modeled 500 ms of exposed generation.

### A summary can outlive the run that requested it

The core Harness policy and Service agent revisions default to background compaction off. Harness UI turns it on for new native root threads with compaction enabled. Both hosts allow one unsettled operation per thread. Its identity includes the prefix length and a digest, so the next run can decide whether a finished summary still applies.

Imagine a new run refreshing its system instructions after the previous run asked for a summary. The digest strips only typed `SystemPromptPart` entries, preserving message slots and other parts in order. A user's text quoting the old instructions still counts. Editing an earlier tool result changes the digest. Appending another test result beyond the cutoff leaves the prefix intact.

On a match the lossy summary replaces the prefix and the newer messages follow it. Their meaning survives, but an old `provider_response_id` could reconnect the next request to a remote conversation that still contains the discarded prefix. Harness clears those IDs, conversation IDs and old provider compaction markers, retaining readable text from earlier summaries.

Locally, the generator holds an [OS file lock per operation](https://github.com/converge-ai-labs/agent-foundation/pull/2408). A `running` row whose lock is free signals interruption. Unclaimed results can expire seven days after `created_at` once the thread has no active consumer or generator. Service gives the `compactions` row its own renewable lease, independent of the triggering run. An idle thread's unconsumed result can expire seven days after `completed_at`. Neither host replays a lost owner's generation request.

A result is consumed when the corresponding checkpoint wins. Service settles it in the lease-checked commit. Locally we changed instructions between runs, applied the ready result, then forced a head CAS conflict. The transaction rolled back and the result stayed `ready`. Retrying selection succeeded with one summary generation in total. A [separate history test](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness/tests/test_background_compaction.py) changes typed system prompts across intervening work and checks that the current prompt and each intervening input survive exactly once.

## Stop is waiting behind the build log

The sandbox receives `process.kill` and can even act on it while the person who clicked Stop is still waiting. The request travels towards the sandbox. The reply has to travel back down the same side of the TCP connection as the output. A priority queue in the daemon can put the reply ahead of the next chunk. It cannot put it ahead of two megabytes already accepted by the kernel.

[How an execution environment runs a command](/blog/how-an-execution-environment-runs-a-command/) follows the command across that connection. To see where the queue forms, consider a transfer with eight chunks of credit, each carrying 64 KiB. At 4 MiB/s it takes 125 ms to drain one full window. Four streams can put 2 MiB ahead of the next reply, about half a second of transmission.

### Four acknowledgments, four different promises

The Rust daemon counts binary data bytes across streams on the reverse WebSocket, including frame headers and selectors. The original writer sent a Ping after a frame brought the batch to 64 KiB or more, then waited for the matching Pong before sending more data. The reader keeps receiving requests during a pending write, and control replies can pass while data waits. Once data is eligible, `MAX_CONTROL_BURST = 8` gives it a turn after eight consecutive control messages.

| Signal                          | What the sender can conclude                                                                                        |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| WebSocket Pong                  | The peer's transport reached the Ping after the previous bytes. The application may still be working through them.  |
| EIP `CREDIT`                    | The receiving side consumed a chunk on this stream and advanced its cumulative offset. One of eight slots opens up. |
| `END_ACK` on upload             | The receiver sealed the staged upload. Readers of the destination still see the previous file.                      |
| Successful `file.commit_writer` | The daemon checked the byte count, digest and destination policy and published the complete candidate atomically.   |

The distinction matters on disconnect. If session cleanup wins before commit acceptance, it can remove the staged candidate. If commit wins, cleanup must leave that candidate alone. A missing reply after that point calls for checking the outcome. Receiving a Pong could never answer the question of which file is now visible.

### What a round trip costs on a slow link

We put a 4.0 MiB/s shaping proxy on loopback and varied round-trip time. The real Python client drained one or four `file.open_reader` streams and issued sequential `environment.readiness` probes with a 30 ms pause. The probes use the `reconcile` class; `process.kill` uses `control`. Both replies share the outbound socket. We measured that wait with four connections per point, staggering the first probe and excluding probes started in the final 100 ms of a transfer when earlier samples were available.

On the original daemon, a 64 KiB batch took about 16 ms to transmit. At 50 ms RTT, the writer then spent roughly another 50 ms waiting for Pong. One stream delivered 0.840 MiB/s. Four streams shared the same stop-and-wait cycle and managed 0.856 MiB/s between them.

In [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590), we replaced the single Ping slot with a FIFO queue (`VecDeque`). The writer starts with room for two batches and can send the second before the first Pong arrives. The window varies from 1 to 16 batches of 64 KiB. The writer tracks both the number of Pings and the actual bytes awaiting acknowledgment. At the maximum it stops admitting data at 1 MiB, with at most one frame already in flight crossing that boundary.

The writer estimates queueing delay as `sample_rtt − min_rtt`. If the window is full and the delay is at most 20 ms, it adds one slot. Above 35 ms it removes one. A lower RTT immediately lowers the baseline. To follow a slower route, `MinRtt` can raise the baseline using the lowest sample from Pings sent with no earlier Ping outstanding over a 10-second window. A persistent queue of pipelined batches cannot raise it by itself.

[RFC 6455 §5.5.3](https://www.rfc-editor.org/rfc/rfc6455.html#section-5.5.3) allows a peer to send a single Pong for the latest of several pending Pings. The matching Pong therefore retires that Ping and all earlier ones. The oldest outstanding Ping sets the 20-second timeout.

![Four completion boundaries from WebSocket Pong to file.commit_writer, and four-stream readiness probe latency and throughput at 2 ms and 50 ms RTT](websocket-backpressure.svg "Figure 7. Four signals separate socket drain from atomic publication. At 50 ms RTT, pipelining 64 KiB batches raises four-stream throughput 2.69× while keeping the readiness probe P50 at 77.17 ms.")

We compared release builds of `a13n-envd` on the same 4.0 MiB/s link. Two synthetic responders ran without a connection-wide limit: one kept the eight-chunk credit per stream, the other pushed continuously. At 2 ms RTT we sent 4 MiB on one stream or 2 MiB each on four streams. At 50 ms we halved those sizes. Throughput is the median aggregate rate; the last two columns show the same readiness probe under load.

|   RTT | Streams | Throughput before → after (MiB/s) | Probe P50 before → after (ms) | Probe P50, credit only / continuous push (ms) |
| ----: | ------: | --------------------------------: | ----------------------------: | --------------------------------------------: |
|  2 ms |       1 |                     2.970 → 3.373 |                 11.34 → 33.06 |                             129.47 / 1,053.45 |
|  2 ms |       4 |                     2.934 → 3.359 |                 11.51 → 45.71 |                             552.66 / 2,117.26 |
| 50 ms |       1 |                     0.840 → 2.063 |                 53.25 → 73.49 |                               131.88 / 565.62 |
| 50 ms |       4 |                     0.856 → 2.302 |                 53.33 → 77.17 |                             548.00 / 1,136.69 |

At 50 ms RTT, pipelining raised throughput by 2.46× on one stream and 2.69× on four. The cost stands out on the short link. With four streams the median probe went from 11.51 to 45.71 ms, still well below 552.66 ms with credit alone and 2,117.26 ms with continuous push. The probes were sequential, so a slow reply delayed the next sample. Those last two medians cover 16 and five probes respectively.

At 20.0 MiB/s and 50 ms RTT, the bandwidth–delay product is 1 MiB. A single batch takes 3.125 ms to transmit. Waiting another 50 ms after every batch gives the original design a theoretical ceiling of `0.0625 MiB / 0.053125 s ≈ 1.176 MiB/s`. We measured the pipelined writer on that link:

| Streams | Transfer per stream | Single-batch ceiling (MiB/s) | Pipelined throughput (MiB/s) | Probe P50 (ms) |
| ------: | ------------------: | ---------------------------: | ---------------------------: | -------------: |
|       1 |               8 MiB |                        1.176 |                        6.643 |          54.66 |
|       4 |               4 MiB |                        1.176 |                       10.017 |          76.48 |

### Leave room for the reply at every hop

Service relays binary frames between Worker and Control through a pair of Redis Streams. Each direction had eight slots, exactly the EIP chunk allowance. The relay also carries attachment and terminal frames. A ninth frame arriving before the reader freed a slot put the producer to sleep for 20 ms.

[#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) raised `StreamPair` capacity from 8 to 10 frames per direction (`EIP_TRANSFER_WINDOW_CHUNKS + 2`). That leaves room for `ATTACH` plus eight `CHUNK`s, or eight `CHUNK`s plus `END`, without the extra sleep. The queue budget and the protocol serve different purposes: the sender still waits for outstanding credit before sending `END`.

A queued frame used to cost three round trips to Redis: check ownership, read, then acknowledge. One Lua script, `_TAKE`, now checks the owner and both stream keys, refreshes their expiry, reads the next frame after the cursor, checks its size and deletes it atomically. An empty stream still uses a blocking `XREAD` followed by a separate acknowledgment. We measured the relay separately with a real Redis 7 instance and four uploads per case.

| Redis link                          | Upload | Throughput before → after (MiB/s) | Ratio |
| ----------------------------------- | -----: | --------------------------------: | ----: |
| Loopback, about 0.15 ms RTT         |  8 MiB |                     46.26 → 59.23 | 1.28× |
| Simulated cross-zone link, 2 ms RTT |  4 MiB |                       3.84 → 5.90 | 1.54× |

A request also needs a slot before it can reach the socket. The client, Service router and Rust daemon use the same four `AdmissionClass` values. `ordinary` covers work like starting commands. `keepalive` and `control` have reserved capacity for keeping sessions alive and stopping work. `reconcile` can use ordinary capacity and fall back to a reserve for status checks. Service routing reserves two, eight and four slots respectively for those three classes. The Python session has separate lifecycle slots, four control slots and two for reconciliation. A full ordinary queue at any one hop would otherwise defeat the reserves at the others.

The same applies to encoded size. Service defaults `client_environments.message_bytes` to `M = 4 MiB`. A routed request changes shape as Control rewrites the JSON-RPC ID and can add a timeout. A reply changes shape on the way back.

| Hop                  | Budget in bytes                         | Why it differs                                                                                               |
| -------------------- | --------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| Worker request       | `min(M, native limit) − 64`             | Leave 64 bytes for forwarding; normally `M − 64`.                                                            |
| Redis envelope       | `M + 8,192`                             | Carry routing metadata around the same inner message.                                                        |
| Relayed response     | `max(4,096, B − 32)`                    | `B` is the smaller of the local and requested response limits. Restore the caller's ID and check size again. |
| Service binary frame | `min(1 MiB, native frame limit)`        | Count the 24-byte header, session and handle as well as data.                                                |
| Inline text write    | `min(1 MiB, max_request_bytes) − 4,096` | Allow for the control envelope and check UTF-8 and JSON escaping.                                            |

When `file.open_writer` is available, a larger text write switches to 64 KiB binary chunks. `append` stays on the text method because that method validates the existing prefix. Silently switching to binary append would change what counts as a valid text file.

## What has to finish before the next step?

| Operation                        | Where work piles up                                                   | What has to agree                                                        | Cost we accept                                                       |
| -------------------------------- | --------------------------------------------------------------------- | ------------------------------------------------------------------------ | -------------------------------------------------------------------- |
| Open and save history            | Turn index and body pages                                             | Select directory ranges and body pages from the same source              | A long active turn still needs a full pass on save                   |
| Reuse a page                     | Walk from the display root through directory and body pages to fields | Serialize old-file touches and deletion under one narrow lock            | Two observations delay reclamation; sweeps raise write tail latency  |
| Record local work                | SQLite's single writer                                                | Acknowledge after outer commit                                           | Longer batches and slower concurrent reads                           |
| Supervise runs                   | Pool checkout and row locks                                           | Reserve connections and prove the lease at commit                        | Extra connections and row work per batch                             |
| Replace context                  | Summary generation                                                    | Match the prefix and settle with the winning head                        | Lossy history and little benefit on a sudden jump                    |
| Stop a process during a transfer | Shared socket and binary relay                                        | Limit unacknowledged bytes across streams; take queued frames atomically | A wider window buys throughput with longer waits for control replies |

When a 64-item read takes seconds, count the bytes needed to find the items. When a six-statement heartbeat times out, check whether it ever got a connection. When Stop feels slow, timestamp both the arrival of the request and the departure of its reply. Each pair of measurements separates the work the caller asked for from the work it had to wait behind.
