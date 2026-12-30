---
title: Agent memory and durable execution
description: How does AI agent memory differ from an execution checkpoint? See what survives a disconnect or a worker crash and when a retry can create a duplicate issue.
date: '2026-12-18'
authors: [a13n team]
---

**AI agent memory** shapes what the model knows on its next turn and what it can recall in a later session. **Durable execution** answers a different question: where can an interrupted task resume? A build investigation needs three kinds of state.

| State                    | Question it answers                               | Example                                                           |
| ------------------------ | ------------------------------------------------- | ----------------------------------------------------------------- |
| In-context session state | What can the model see on this call?              | The failing commit and the relevant lines from the build log.     |
| Long-term memory         | What should other sessions be able to retrieve?   | The team’s rule for filing release failures.                      |
| Execution checkpoint     | What progress has the runtime saved for recovery? | The investigation is complete; the issue number is still unknown. |

Suppose the tracker creates the issue and the worker crashes before saving the number. The checkpoint still says “I’ll file the issue.” Retrying that non-idempotent write can create a duplicate. Check the tracker first.

## Trace the crash through a checkpoint

In [a13n Service](/docs/a13n-service/), disconnecting the client leaves an ordinary text run executing in the background. A worker crash interrupts execution. After its lease expires, a replacement worker can resume an eligible run from the last committed checkpoint. Each worker’s turn on that run is an **attempt**.

1. Worker A commits a checkpoint with the evidence for the failure. The tracker subsequently accepts its request to open an issue.
2. A uploads another state object containing the result, then loses its lease before it commits the new checkpoint pointer.
3. Once the expired attempt is recovered, worker B can claim the same run if attempts remain and cancellation hasn’t intervened. B reads the last **committed** checkpoint. It sees the evidence but no issue number.
4. A comes back and tries to publish its newer state. The database rejects the stale writer.

This is [lease fencing](/docs/a13n-service/architecture/). Each attempt uploads state to a fresh object key. A short PostgreSQL transaction checks the active lease before changing the pointer. The old worker can finish an upload without overwriting B’s state. Looking for the newest file in object storage would defeat that protection.

The tracker sits outside this transaction. Give the issue operation a stable identity, for example the repository, failing commit and test name together. Use a downstream idempotency key if available. Otherwise, include that identity in the issue and look it up before retrying. If search is eventually consistent, a missing result immediately after a timeout leaves the outcome uncertain. Reconcile it with the tracker or ask for review before issuing another write.

[Harness tool recovery](/docs/a13n-harness/state-and-resume/) can retry unanswered calls declared safe under the selected recovery policy and fresh permissions. Decide whether to make that declaration by testing the failure **after** the remote write succeeds and **before** the result is saved. This is the point where a duplicate becomes possible.

## Recover the screen separately

Now suppose only the browser went away. Submitting the original message again would ask for more work. An observer needs to rebuild its view of work that may have continued for the entire outage.

| What stopped?              | What to recover                         | What to inspect                      |
| -------------------------- | --------------------------------------- | ------------------------------------ |
| Browser connection         | Current display and saved items         | Session stream and run status        |
| Worker process             | Execution from the committed checkpoint | Attempts under the same run ID       |
| Run waiting for a decision | A successor run with the answers        | Pending calls and the resume receipt |

An application using [Stream Protocol](/docs/a13n-stream-protocol/) directly can save display items and parser continuation at the same position. [`DisplayFold.restore(snapshot)`](/docs/a13n-stream-protocol/replay/) reconstructs that display; feed it the exact suffix that follows the saved position. Repeating even one text delta can duplicate part of a sentence. Missing one can leave a tool argument incomplete.

The [Service session stream](/docs/a13n-service/stream-and-read-results/) handles reconnection differently. Each connection starts from current state. Discard unfinished displays, replace the relevant range on `items`, and let a fresh `items` frame repair a `gap`. Fetch saved items for runs that ended while offline. For the issue number, check the run output and the tracker. A perfectly reconstructed screen can still end at “I’ll file the issue.”

## Choose what the next model request needs

Two hours of build logs can obscure the few lines that matter. At the start of a new model request, the useful context might be the failing commit, the smallest reproduction, a link to the log and a note that issue creation is unresolved. Keep the original log somewhere the next worker can reach. A replacement worker may have a different [execution environment](/docs/environments/) and no access to A’s local disk.

Context engineering here has two parts. **Projection** chooses what to show the model for this request. **Compaction** replaces part of the conversation history with a shorter account. Harness can keep structured tasks and notes in `HarnessState` across compaction. Keep “verify the issue number” on that checklist until someone can supply the number.

### What if the summary arrives late?

Suppose a background summarizer starts with messages 1 through 40. While it works, a developer adds message 41: “The release branch has a different reproduction.” Replacing the whole history with the summary would discard the correction.

Harness records the length and digest of the prefix being summarized. When applying a compatible result, it replaces that prefix and retains the later messages. If the prefix changed, Harness skips the stale replacement. The [context guide](/docs/a13n-harness/context/) covers the host’s part in passing back a completed summary. For procedures that only matter at a particular tool call, [just-in-time skill injection](/blog/just-in-time-skill-injection/) keeps the runbook out of earlier requests entirely.

## Decide who should remember the result

“Build 82 failed” and “release builds use the compatibility test suite” have different audiences. The first fact belongs with the investigation. The second might save the next engineer an hour, provided someone verifies which branches it applies to.

### File Memory and Session Memory

[File Memory](/docs/a13n-harness/memory/) gives an agent a named tree of text files with version-checked edits. An application can mount a tree across threads. In Service, a standalone file memory can be attached to selected threads. If another writer changes a file after you read it, read the new version and reconcile the edit.

Service’s optional **Session memory** setting selects which [Memory Spaces](/docs/a13n-service/memory/) a session uses and with what access. Each Space is backed by file memory. An ordinary run can see `global/` and its own `sessions/{session_id}/` subtree. A fork in the same session can work from those session notes. Another session using the same Space sees the shared guidance and its own notes.

For this investigation, put the reproduction and confirmed issue URL in the session notes. Keep `global/MEMORY.md` short: link to a release-testing guide with the branch rule and its source. A memory organizer can examine notes across sessions and propose changes in a candidate tree. Review the diff before applying it. One flaky failure makes a poor permanent rule.

## Hand off a decision, with evidence

[Harness UI’s Coordinator](/docs/a13n-harness-ui/webui/) can split a long investigation across independent worker Threads. These workers are agents with separate conversations. A Service worker claiming a leased attempt is an execution process. The distinction matters when assigning responsibility for the issue.

Give one agent the reproduction and another the branch comparison. Keep issue creation with one owner. Have each worker return a result the Coordinator can check against a source:

> Commit c18 fails `test_export` on the release branch. The same test passes at c17. Build 82 contains the failing log. The tracker accepted a request, but I couldn’t confirm the issue number. Check for an existing issue before filing.

The Coordinator can now resolve one unknown without replaying two hours of investigation. [Partitioning attention in one repository](/blog/partitioning-attention-in-one-repository/) develops that division of work in detail.

A useful recovery drill ends by checking three things independently: one issue in the tracker, a saved run outcome that points to it, and a fresh session that knows the release rule without inheriting the old incident’s unfinished tasks.
