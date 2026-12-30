---
title: Performance in long-running agents
description: How we store long conversations in Agent Foundation, share databases and remote connections across tasks, and compact context while tools run.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

An agent typically adds a few items to the end of a conversation at each step. The simplest way to save its progress is to write the whole conversation again. If each step adds roughly the same amount of data, doubling the number of steps means writing nearly four times as much data over the course of a task.

In Agent Foundation, we can summarize earlier messages to make room for the next model request. People still need to read the original tool output, though. And to resume execution, the runtime needs to know which calls have returned and which are still waiting for approval. The history we keep can grow well beyond the model's context window.

Much of our recent work has gone into limiting how much of that history we process at each step. Once several tasks run concurrently, we also have to account for the time they cost one another. Saving a checkpoint takes a database connection only briefly, but dozens of tasks saving at once can keep another task from renewing its lease. A few file transfers sharing a connection can delay even a very small control message.

## Storing and reading long conversations

A [checkpoint](/blog/agent-memory-and-durable-execution/) records where an agent can pick up its work. In Harness UI, our local app, each checkpoint references two separate records: the state needed to resume execution and the history we display. Opening a conversation reads the latter and skips loading the model messages and tool state needed to resume.

The display history lends itself to paging. Completed turns rarely change, so we can store them in immutable pages. The current turn is still receiving tool results, and what looked like the final answer can change as execution continues. We keep this part of the history separate and rebuild its pages on each save. For large tool outputs, the page holds a preview and a reference. We read the full output when someone expands it.

Once we had paged the messages, we compared how long it took to read the last 64 items in two conversations. Both had 50,000 items, with identical text at each position and just two items in the final turn. All we changed was which items counted as user inputs. That gave us 250 turns in one conversation and 25,000 in the other.

Both reads fetched two pages of messages, about 64 KB in total. One took 17 milliseconds. The other took 3.8 seconds.

The difference was in the directory. To let people jump to a turn, we record where it starts and ends, along with previews of the input and response. That lets us show an outline of the conversation without going through every message. With a few turns, it was convenient to keep the whole directory in one object. At 25,000 turns, the manifest and directory alone came to 22.4 MB after decompression.

Every read loaded that directory in full, and every save wrote it out again along with the latest turn. In two traces of the read, decompression itself took 6 and 15 milliseconds. Most of the time went into two passes over the same JSON, encoding it in canonical form first to verify the stored representation and then to compute the content hash. Editing the last four characters of the final response meant processing the previews of more than 20,000 earlier turns all over again.

![Two conversations with 50,000 items each require about 64 KB of message pages, but their directories differ in size](display-v2-results.svg "Figure 1. For the same 64-item read, increasing the turn count from 250 to 25,000 took the original manifest and directory from 0.31 MB to 22.40 MB. The message pages barely changed in size.")

We applied the same idea a second time and paged the directory. The display root now tracks the range each directory page covers and the tail that's still changing. Each directory page holds up to 128 turns and at most 256 KiB of encoded data. A read looks up the relevant ranges before fetching the messages. A save can reuse the directory pages along with the turns we've already sealed.

![A checkpoint references execution state and display history separately. The display root points to a directory for sealed pages and directly to the active tail.](display-layers.svg "Figure 2. In the 25,000-turn conversation, the last 64 items span one sealed page and the active tail page. Finding them takes one directory page.")

For that same 25,000-turn conversation, the amount of data we decompressed fell from 22.46 MB to 0.27 MB. We added a third case with a single user input followed by 5,000 outputs. Here are the median times before and after paging the directory.

| Conversation               |  Read last 64 items |     Save checkpoint |
| -------------------------- | ------------------: | ------------------: |
| 50,000 items, 250 turns    |    16.85 → 12.06 ms |     38.78 → 5.60 ms |
| 50,000 items, 25,000 turns | 3,811.83 → 11.06 ms | 2,951.29 → 21.11 ms |
| 5,001 items, one turn      |      9.78 → 7.91 ms |  310.98 → 331.82 ms |

With the directory paged, the smallest conversation took the longest to save. The whole turn was still open to revision, so each save had to walk all 5,001 items and work out the page boundaries again. Even when we could reuse most of the pages, figuring out which ones had stayed the same took time.

## Sharing and reclaiming checkpoint pages

Paging also changed how we save checkpoints. Most of the content stays the same from one save to the next. Two branches of a conversation also share a long stretch of history. Giving each checkpoint its own copy would duplicate a lot of data every time we added a few lines.

We name page files by the hash of their contents. Two checkpoints can reference the same page on disk. Saving takes two steps: first we write the new objects, then we use a short SQLite transaction to move the conversation's recovery point from the old checkpoint to the new one. We check that the recovery point is still where we expect it to be, so we don't overwrite progress another process has just saved.

Between those steps, the files are on disk but the new references are invisible to the database. The tricky case for the garbage collector is **an old page that has just come back into use**.

Suppose the collector finds a page that no checkpoint references and puts it on the list of files to delete. Another process produces exactly the same content, sees that the file is already there, and skips writing it. Even if the collector checks the database again right before deleting the file, it will still see no references until the new checkpoint commits.

We could serialize publication and collection with a single lock. The collector has to start from the recovery points of every conversation and follow the references down to the files still in use. Saving a handful of pages could end up waiting for a scan of the entire store.

We narrowed the scope of the lock to two operations. A writer reusing an old file refreshes its modification time under the lock. The collector takes the same lock to check that timestamp and delete the file. If the writer gets there first, the collector sees the change and skips the file. If the collector gets there first, the writer finds the file missing and writes a fresh copy.

The scan can now run outside that lock. A file becomes eligible for deletion at least 24 hours after it was last written or reused. Two scans at least an hour apart must also agree that the file is unreachable, with no change in its modification time. Before each batch of deletions, the collector checks whether the recovery points have changed. We give up some disk space for a little longer so that reads and new writes can continue throughout the scan.

![After two scans, a writer reuses a page and refreshes its timestamp. The collector sees the change and skips deletion.](gc-aba-and-contention.svg "Figure 3. The scan produces a list of candidates. The collector processes up to 64 at a time, checking modification times under the lock before deletion.")

We tested this with two processes. One worked through 4,096 candidates while the other saved 320 checkpoints, reusing a page from the list on every fourth save. Each of the two sweeps took about three seconds. In both runs, all 320 saves finished during the sweep, all 80 reused pages survived, and the collector removed the other 4,016 files. Across the two runs, the 99th percentile for a save rose from 10.21 milliseconds with the collector idle to 14.11 milliseconds with it running.

## Queuing SQLite writes

Once the files are written outside the transaction, SQLite has relatively little to do. A commit might update a single checkpoint reference or a usage record. With several tasks running at once, these small transactions tend to arrive in bursts.

SQLite allows one writer at a time. If each coroutine checks out a connection before it asks SQLite for the write lock, every waiting writer ties up a connection. A read from the UI can then be stuck waiting for a connection even when SQLite would let it proceed.

In Harness UI, a dedicated thread handles these short writes. Requests queue in the app and take the write connection only when it's their turn to start a transaction. Ordinary reads use a separate pool. While the writer is busy, a few more requests often accumulate, giving us an opportunity to commit them together.

There's no timer to wait for the next write. An idle writer takes a single request right away. When it finishes, if several eligible writes are already waiting together, it can run up to 32 of them in one transaction.

The writes share a commit but each gets its own result. If the second of three inserts violates a uniqueness constraint, we can roll it back to its savepoint and commit the first and third together. Callers learn the outcome only once the outer transaction finishes. That gives cancellation a precise meaning, too. A caller can withdraw a queued write. Once the writer takes it, the caller waits for the transaction's outcome.

![Three writes share a transaction. The second rolls back to its savepoint and the first and third commit together.](sqlite-group-commit.svg "Figure 4. Savepoints isolate a failed insert. The writer acknowledges successful writes only after the outer transaction commits.")

We ran 32 coroutines updating separate rows while another coroutine read continuously. Batching took just 155 commits for the same 3,072 updates. Writes got faster, but the concurrent reads got slower.

| 32 writers                 | Individual commits | Group commits |
| -------------------------- | -----------------: | ------------: |
| Updates per second         |              1,498 |         2,848 |
| Write acknowledgment (P95) |           29.47 ms |      18.19 ms |
| Read (P95)                 |           3.365 ms |      7.443 ms |

Breaking down the time for a batch, the median wait in the queue fell from about 20 milliseconds to 5. The time spent processing the batch after acquiring the write lock went from about 0.3 milliseconds to 5.8. We got a shorter queue and longer transactions. In an interactive app, we also look at read latency under that same load when choosing a batch size.

## Claiming work and renewing leases in PostgreSQL

In [a13n Service](/blog/self-hosted-ai-agent-platform/), several workers can claim tasks from PostgreSQL at the same time. If we made them take work strictly in order, a lock on the first task would leave the other workers waiting even with plenty of work ready behind it.

We use `FOR UPDATE SKIP LOCKED` to pass over rows another transaction has locked. In the same transaction, the worker records who owns this attempt and when its lease expires. It commits and returns the connection to the pool. Waiting for a model, running a command, and uploading checkpoint objects can all happen outside the transaction.

The row lock lasts only for the claim. Execution may take hours. The worker sends periodic heartbeats to check for cancellation, verify current permissions, and extend the lease when necessary. If the worker exits, another worker can take over once the lease expires. Even if the original worker eventually gets a tool result, it can no longer commit progress with an expired lease.

The [Service architecture guide](/docs/a13n-service/architecture/) traces this lease through task claim, checkpoint commit, and worker takeover.

There's a dependency here that's easy to miss. When many tasks finish work together, saving their results can use up all the database connections. The heartbeat can't even issue its first query. Tasks are still running, but the request responsible for confirming that they're alive is at the back of the queue.

A heartbeat can check many tasks at once. We tried batches of 1, 64, and 128 active attempts. Checking and renewing each batch took six SQL statements. Batching cuts round trips to the database, but it doesn't help with the wait for a connection. We set aside two PostgreSQL connections per worker for supervision, separate from the 32 that handle ordinary requests.

![While all 32 main connections are busy, heartbeats can still reach PostgreSQL through two dedicated connections.](postgres-pools-and-locks.svg "Figure 5. A short transaction protects the claim. A lease protects subsequent commits. The separate pool lets renewals start even when the main pool is busy.")

We had 48 tasks compete for the main pool, holding each connection for 200 milliseconds at a time, while the worker renewed 128 leases. In the shared pool, 8 of 25 renewals took over 200 milliseconds. With a dedicated pool, the slowest took about 105 milliseconds. We then kept all 32 main connections occupied. With a deadline of 500 milliseconds, all 5 renewals on the shared pool timed out and all 10 on the dedicated pool completed.

## Compacting context while tools run

A long task can spend a lot of time waiting for tools. Other tasks can use the database connection in the meantime, and the agent can get a head start on some of its own work. One example is summarizing earlier messages.

The natural time to compact context is just before the next model request needs more room. We summarize the older messages first, then make the request. That puts the full cost of generating a summary on the current task every time we compact. By the time the context window is nearly full, though, the messages we want to summarize have often been stable for quite a while.

With background compaction enabled, we separate the point at which we can start a summary from the point at which we need the space. With the default thresholds, the runtime can take a complete prefix of the history for summarization once context usage reaches 90%. Foreground work continues. At 95%, we wait for a matching summary in progress or compact synchronously if there isn't one.

Once the two can run concurrently, it matters who gets to rewrite history. The foreground task can append new messages or even finish its run while the summary is being generated. Writing back the history the background task started with would overwrite those additions.

The background task saves the summary alongside a record of where the prefix ended and a fingerprint of its contents. Before a model request, or when resuming from a checkpoint, the runtime decides whether to use it. If the fingerprint matches, we replace just that prefix and keep everything added since. If a user input or tool result within the prefix has changed, we skip the summary. We leave system prompts out of the fingerprint so that a new run can update its instructions and still use the summary from the previous run.

A file lock identifies the owner of the generation task locally. Service uses a separate lease. If the owner disappears, its successor won't automatically repeat the same model call. Once a summary is ready, we acknowledge its use in the transaction that selects the checkpoint. If another process has moved the recovery point and the transaction rolls back, the summary stays available. As long as the prefix still matches on retry, we can reuse the summary.

![Foreground work appends messages during summarization. Only the original prefix is replaced.](compaction-overlap.svg "Figure 6. We fix the range of the summary when generation starts. Tool results added later stay after the summary.")

We fixed the time to generate a summary at one second and let foreground work run for half a second, one second, and a second and a half. After subtracting the time the foreground work took on its own, compaction added 492, 28, and 18 milliseconds respectively. A single large tool result can also take context usage from below 90% straight past 95%. With no time for overlap, both modes took about a second longer than the same task without compaction.

## Control messages during file transfers

A [remote execution environment](/blog/how-an-execution-environment-runs-a-command/) can connect back to the host over a single reverse WebSocket. Several file transfers can share that connection. Replies to requests to check the environment or stop a process travel in the same direction as the files we're reading.

Giving control messages priority moves them ahead of file chunks we've yet to send. Once we've handed bytes to TCP, a new reply has to go behind them. For priority to be useful, the sender needs to hold back enough data that it still has a choice about what goes out next.

The file transfer protocol already limits each stream to eight outstanding chunks of 64 KiB each. That bounds the space one stream can occupy. Four streams together can still queue 2 MiB of data. On a 4 MiB/s link, that's half a second of transmission time.

We added a limit for the connection as a whole. The daemon would send a `Ping` after about 64 KiB of binary data and wait for a `Pong` before sending the next batch. The reply tells us the WebSocket peer has read that far. Control messages can still go out during the wait.

This worked well on links with short round trips. At a round-trip time of 50 milliseconds, we spent about 16 milliseconds sending each batch and then waited another 50 before we could send the next one. Opening more streams didn't help. They were all waiting for the same `Pong`.

We kept the acknowledgments but allowed several batches in flight. We start by sending up to two batches in a row. A single reply to the second `Ping` can acknowledge both. We estimate queuing delay from the extra time a round trip takes above the baseline for the connection. If the window is full and the estimated delay is at most 20 milliseconds, we grow it by one batch. Above 35 milliseconds we shrink it by one. The gap keeps the window from changing size with every small fluctuation. All streams share this window of 1 to 16 batches, and control messages can still go out between data frames.

![Stop-and-wait and pipelined transfers, with the second Pong acknowledging both batches](websocket-backpressure.svg "Figure 7. With pipelining, the sender can start the second batch before the first Pong comes back. It can still send a control message between batches.")

We limited the link to 4 MiB/s and read files over four streams while repeatedly checking whether the environment was ready. The table shows combined throughput and median readiness latency, from stop-and-wait to pipelining.

| Round trip |   File throughput | Readiness latency |
| ---------- | ----------------: | ----------------: |
| 2 ms       | 2.93 → 3.36 MiB/s |  11.51 → 45.71 ms |
| 50 ms      | 0.86 → 2.30 MiB/s |  53.33 → 77.17 ms |

The larger gain came on the link with the longer round trip. Time we used to spend waiting for acknowledgments could go toward sending more data. With a 2-millisecond round trip, throughput increased less and a query took about 34 milliseconds longer. A file copy benchmark on its own would miss that cost.

## How we test long tasks now

When we first paged the display history, we focused on how many pages it took to open a conversation. The two cases that led us to redesign the directory both read exactly two pages. Extending a conversation from 5,000 items to 50,000 tests something different from dividing the same 50,000 items into more turns.

That observation has changed how we choose workloads. When we measure saves, we have a second process collect old pages. While measuring local write throughput, we keep one coroutine reading. To test lease renewal, we fill the main connection pool with ordinary requests first. For compaction, we try giving the summarizer plenty of time and then letting a single tool call use up the remaining space.

A task can run for hours. Throughout that time, people still open conversations, workers still need to renew leases, and a command may need to stop at any moment. We now measure those short operations alongside the long task they share the system with.

<details><summary>Test setup and storage upgrades</summary>

We ran the tests separately on the same Linux host. Conversation data was synthetic. Read times include storage access, validation, and JSON encoding of the response. For conversation reads and saves we took the median of 11 runs after two warmups. Save times cover object publication through committing the recovery point. The collection test used the v2 display format and included 640 saves each with the collector idle and active. SQLite ran in WAL mode. The lease tests used PostgreSQL 17. A scripted model generated summaries in a fixed amount of time. For file transfers we used the actual daemon and client, with a proxy controlling bandwidth and delay between them. The readiness query was `environment.readiness`.

Upgrading the local display history from v2 to v3 reuses existing message pages. If several Harness UI instances share a data directory, stop and upgrade all of them before allowing any of them to write a v3 checkpoint.

</details>
