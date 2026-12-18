---
title: 'Building a13n with a13n, Part 2: Managing agent attention'
description: Repository-scale engineering mixes durable invariants with high-churn build state. Harness UI’s Coordinator schedules specialized root Threads, reactive wakeups, and automated rework loops so changes converge on repository contracts before human review.
date: '2026-12-15'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Delivering a non-trivial change in a production repository mixes two kinds of information with opposite lifetimes. The user’s intent, `spec/` contracts, ownership boundaries in `DEVELOPMENT.md`, and compatibility constraints must stay active from the first design question through final pull-request verification. File searches, discarded design sketches, code-generation logs, compiler diagnostics, and test retries matter intensely for a few minutes and turn into noise as soon as the local problem is resolved.

Agent workflows break down when those two lifetimes share one unmanaged attention budget. Put exploration, implementation, debugging, and self-review into a single continuous conversation and high-volume tool output steadily displaces architectural invariants. Split the stages across separate chats by hand and the human engineer becomes the message bus—copying context between windows, watching when each run stops, and routing routine fixes back and forth.

[Building a13n with a13n](/blog/building-a13n-with-a13n/) described the outer governance loop we use across the repository: public Issues establish goals and design conclusions, `spec/` and `DEVELOPMENT.md` define the shared standard for human- and agent-written code alike, and `MAINTAINERS.md` routes pull-request review by architectural boundary. In that earlier article’s workflow diagram, everything between an agreed Issue and an opened pull request sat inside a single box: an assignee picks tools and agents to implement and verify the change.

This second installment opens that inner loop. With dozens of active changes running concurrently across `.worktrees/` in `agent-foundation`, we use [Harness UI](/docs/a13n-harness-ui/)’s Coordinator mode—paired with `coordinate-pair-design` and `coordinate-worktree-pr`—to treat agent attention as a managed runtime resource. Much as [just-in-time skill injection](/blog/just-in-time-skill-injection/) keeps large procedural catalogs out of the prompt until a concrete action requires them, Coordinator mode partitions work across independent conversations so each model sees the exact abstraction layer its decision requires, and drives design, isolated execution, adversarial review, and rework to convergence automatically.

## Why one context cannot hold the whole loop

Long-horizon failures in coding agents are often misdiagnosed as reasoning limits or context-window exhaustion, leading teams to reach solely for larger windows or aggressive history compaction. Compaction solves token capacity for a continuing task, yet it preserves a single epistemic perspective: the summary still inherits the framing, sunk-cost commitments, and rationalizations of the session that wrote the code. After thirty turns spent getting a tricky multi-package build to compile, asking the same conversation to critique its own architecture invites anchored review—the model checks whether its latest patch passes, whereas a fresh reviewer asks whether the underlying abstraction violated a module boundary on turn three.

Inline subagents solve a narrower problem inside one Run. A parent agent can delegate a bounded codebase search or targeted check to a read-only child without flooding its own prompt with raw file contents, while suspending or awaiting that child within one execution tree. Repository delivery spans a broader lifecycle: multi-round architectural debate, long-running cross-language builds in an isolated checkout, adversarial contract audits, iterative rework, and post-push CI follow-through.

| Execution pattern                    | History & epistemic prior                                                   | Execution churn containment                                                  | Filesystem & branch isolation                                             | Human involvement                                                             |
| ------------------------------------ | --------------------------------------------------------------------------- | ---------------------------------------------------------------------------- | ------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| Single long Thread (with compaction) | One linear history; summaries retain prior commitments and self-review bias | Build logs and retries share the prompt budget with durable `spec/` rules    | Manual unless the agent manages worktrees inside the same loop            | Low routing overhead, high risk of late architectural drift                   |
| Parent Run + inline subagents        | Bounded child contexts nested inside one active parent Run                  | Read-only exploration stays out of the parent; edits remain on one mainline  | Shares the parent Run’s active Environment mount by default               | Coupled to one turn’s execution lifetime                                      |
| Coordinator + owned worker Threads   | Flat, independent root histories; fresh Threads provide unanchored priors   | Compiler errors and test retries remain permanently inside the worker Thread | Explicit per-worker `.worktrees/<task>` branches tracked via Thread links | Interrupts human only on product forks, authority gates, or verified outcomes |

Separating those responsibilities across independent root Threads works when two conditions hold together. First, the repository itself must encode objective convergence criteria—accepted contracts in `spec/`, ownership and simplicity rules in `DEVELOPMENT.md`, and deterministic checks in `CONTRIBUTING.md`—giving agents verifiable engineering invariants to converge toward. Second, the runtime must automate dispatch, isolation, wakeup, and rework routing so human attention stays focused on product trade-offs and architectural judgment.

## Coordinator runtime: flat threads and reactive wakeups

![A Coordinator dispatches design, execution, and independent review to separate workers. A finding returns to the original worktree before the PR is verified.](attention-stage.svg "Figure 1. The Coordinator holds durable goals and repository guardrails while routing bounded briefs to owned root workers. Indigo marks contract context, gray ticks represent local tool and build output, and black squares represent verified evidence.")

In Harness UI, `coordinator` is a durable role on an independent root Thread bound to a Project, either created directly or promoted one-way from an idle project Thread. A Project can host multiple independent Coordinators running distinct initiatives in parallel. When a Coordinator calls `create_worker`, Harness UI creates an owned root Thread (`role="worker"`, `parent_thread_id=null`) in the same Project with an immutable `coordinator_thread_id` pointer back to its owner.

### Asymmetric visibility and captured roles

Ownership is intentionally flat and non-recursive. Workers cannot promote themselves to Coordinators, cannot spawn further root Threads, and cannot inspect or message sibling workers or unrelated Project conversations. Free-form multi-agent meshes—where peers broadcast messages laterally across a shared board—suffer from lateral context contamination and diffused responsibility: tentative guesses travel horizontally as apparent requirements, acknowledgement loops burn tokens, and no single context owns the acceptance gate.

Harness UI enforces a strict hub-and-spoke boundary through `thread_capability`:

- **Scoped discovery and inspection:** Calling `list_threads` from a Coordinator lists only its owned workers, never unrelated root Threads in the Project. `get_thread` allows the Coordinator to inspect itself and its owned workers, applying a bounded output-disclosure budget so oversized diffs or transcripts spill cleanly to recoverable pages rather than blowing out the Coordinator’s prompt.
- **Single-hop upward reporting:** For a worker, `coordinator_thread_id` is the sole permitted `send_thread_message` destination. Workers execute autonomously within their assigned scope and report blockers, contract ambiguities, or verified candidates back to their Coordinator instead of prompting the user directly through `ask_user_question`.
- **Captured per-Run model composition:** Every Run snapshots its effective Agent, Model, thinking controls, capabilities, and Environment bindings at admission (`current_run`), separate from mutable `next_run` selections. Within the Project’s configured `agent_creation` allowlist, the Coordinator assigns distinct models to distinct cognitive tasks—for example, `Gemini 4 Carbon` on the Coordinator for problem framing, UI judgment, and synthesis; `GPT-6.3 Astra` for adversarial pair design and contract review; and `GPT-6.2 Sol` for high-throughput multi-package implementation.

Because nothing crosses laterally between workers, the Coordinator acts as an explicit distillation gate. When a three-round design exploration settles an interface, the implementation worker receives the resulting invariant, target paths, and verification plan—without the dead-end hypotheses explored along the way.

### Zero-cost waiting and next-Run buffering

Asynchronous multi-Thread coordination fails in practice if the orchestrator has to stay awake polling `get_thread` or sleeping in shell commands while workers compile Rust crates or run integration suites. In Harness UI, `create_worker` and `send_thread_message` confirm **admission only**, returning a receipt immediately.

Before ending its turn, the Coordinator records a compact assignment ledger—who owns each task, the last verified outcome, active blockers, and the next gate—persisted across turns via Bot Notes alongside explicit checkout and PR references registered through `link_thread_resource` (projected into `<thread-links>` so resource identities survive context compaction). Once active workers are dispatched and no independent Coordinator work remains, the Coordinator terminates its Run immediately. While workers execute forty or fifty tool calls, the Coordinator consumes zero tokens and holds no active model session.

Wakeup is event-driven through `auto_followup`:

1. **Live steer or idle start:** When an owned worker reports via `send_thread_message` or its Run settles (`completed`, `failed`, `cancelled`, or `suspended`), the Host attempts to start a new Run on an idle Coordinator or steer an active one.
2. **Bounded next-Run follow-up buffer:** If the Coordinator is mid-turn and cannot accept live steering—common for external ACP agents during tool execution—Harness UI queues up to 64 explicit cross-Thread messages in FIFO order plus one consolidated worker-settlement notice per receipt in a process-local buffer. As soon as the Coordinator’s current Run completes cleanly, the Host admits a single batched follow-up Run carrying those buffered reports and settlement notices. If a Run is cancelled, fails, or suspends, pending follow-ups bound to that receipt are discarded rather than firing against broken state.
3. **Inspect-before-acting discipline:** A settlement notice tells the Coordinator *when* a worker stopped, never *that* the assignment succeeded. On wakeup, the Coordinator reads the worker’s saved outcome via `get_thread`, reconciles its assignment ledger, and calls `finish_silently` whenever a trailing lifecycle notice requires no new user-facing reply.

Human attention gets the same protection. `post_to_inbox` is exposed to Coordinators and ordinary roots while withheld from workers, preventing four sub-tasks from emitting four fragmented notifications. The Coordinator posts to Inbox (`needs_human`, `milestone`, or `result`) only when a genuine product fork, authorization boundary, or verified deliverable requires human judgment—and uses `ask_user_question_async` when structured choices can wait asynchronously without blocking independent work.

## Three attention postures across one change

Structuring a repository change through Coordinator mode replaces one overloaded prompt with three distinct cognitive postures—dialectical design, isolated execution, and unanchored review—each bound to explicit repository artifacts.

### Falsify the mechanism before touching code

Single-agent planning often slides prematurely into implementation bias: once an agent sketches its first plausible plan, subsequent reasoning defends that plan so editing can begin. `coordinate-pair-design` counters that tendency by separating problem framing from mechanism stress-testing across two minds before any implementation branch exists.

The Coordinator opens a continuing design worker (`GPT-6.3 Astra`) with a structured brief that strictly partitions **settled user requirements and non-goals** from **tentative architectural directions**. That separation gives `Astra` explicit license to falsify the Coordinator’s tentative mechanism while preserving the user’s goal. The pair grounds every claim in `spec/` contracts, real call paths, and concrete failure cases—running minimal isolated probes in scratch space when static reading leaves an assumption unverified, while keeping the primary checkout at `0 dirty files`.

Consider `.worktrees/envd-screen-stream`, an active cross-language feature streaming a live desktop preview from `a13n-envd` while an agent operates the same computer session. The obvious shortcut is polling `computer.observe` on a timer, since it already captures screenshots. Tracing the session contract exposes why that breaks interaction: every `computer.observe` call allocates a pointer-observation ID tying image coordinates to display geometry inside a 16-slot ring buffer. A passive human viewer watching a live stream would rotate all 16 slots within seconds, evicting the observation ID the agent is about to pass to `computer.click` or `computer.zoom`.

Across two rounds of `send_thread_message`, the Coordinator spot-checks load-bearing code references, challenges over-complicated transport proposals, and converges with `Astra` on a sharp, testable invariant: `computer.open_screen_stream` returns a `FileReaderHandle` and initial display geometry, then streams `ESF1`-framed JPEGs over the existing EIP transfer channel while consuming **zero observation slots**—even across 5-second static-desktop refreshes—and gating capture on transfer credit so slow readers do not build unbounded queues. Design finishes only when another worker can implement and falsify the contract without guessing.

### Separate history isolation from worktree isolation

`create_worker` deliberately creates a conversation root without creating a Git checkout. Context isolation and filesystem isolation solve orthogonal problems: design partners and read-only reviewers need separate histories looking at existing code, whereas concurrent writers need isolated working trees so edits, generated protocol descriptors, and test runs never collide.

Under `coordinate-worktree-pr`, the Coordinator briefs one implementation worker (`GPT-6.2 Sol`) with the converged contract, compatibility boundaries, required checks from `CONTRIBUTING.md`, and an explicit **pre-publication stop point**. `Sol` fetches `origin`, branches a dedicated checkout at `.worktrees/<task>` directly from `origin/main` (never from a potentially stale or dirty local `main`), records the starting commit SHA, and keeps all dependency syncs, code generation, and edits inside that worktree. The Coordinator registers the path via `link_thread_resource(kind="worktree")`. Dozens of parallel efforts in `agent-foundation`—Rust Envd features, Service database work, Harness UI changes, and release branches—proceed simultaneously in sibling `.worktrees/*` directories without stashing or cross-talk.

Inside `.worktrees/envd-screen-stream`, `Sol`’s history absorbs the exact kind of high-churn detail that would poison a Coordinator or reviewer prompt: reconciling raw screen capture across macOS, Windows, and X11 in `crates/a13n-envd`, skipping redundant JPEG encoding via `64×36` thumbnail checks, regenerating Protobuf descriptors, and debugging Python `_FrameDecoder` state machines across arbitrary 11-byte header splits and 34-byte mid-payload chunk boundaries over stdio, HTTP, and reverse WebSocket. Keeping every compiler diagnostic and failed assertion in `Sol`’s unbroken history gives the implementer full local causality for the next fix, while keeping zero build noise in the Coordinator’s context.

### Reconstruct the full candidate, then audit fresh

By default, the implementation worker stops once local validation passes—before committing, pushing, or opening a pull request. How that candidate crosses back to the Coordinator determines whether review catches real defects or rubber-stamps an incomplete patch.

During `envd-screen-stream` development, `git status --short` in the task worktree included three untracked paths:

```text
?? crates/a13n-envd/src/computer/screen.rs
?? packages/a13n-envd-client/a13n_envd_client/screen_stream.py
?? packages/a13n-envd-client/tests/eip/test_screen_stream.py
```

Inspecting `git diff HEAD` alone showed the Protobuf definitions, daemon wiring, and exports while omitting the Rust frame producer, the Python frame decoder, and the integration test connecting them. Under `coordinate-worktree-pr`, a valid candidate handoff must reconstruct the complete workspace delta: the starting `origin/main` SHA, `git status --short -uall`, tracked diffs, full contents of untracked files intended for publication, and exact validation commands with passed, failed, and skipped outcomes.

For cross-cutting or high-risk changes, the Coordinator then spawns a **second, read-only `GPT-6.3 Astra` worker**—same model capability as the design partner, completely fresh Thread history. Reusing the original design Thread and relabeling it "reviewer" would forfeit independence, because that Thread spent rounds defending the chosen design. Starting a fresh Thread from the contract and tests inverts the reading order: in the screen-stream case, the reviewer starts from the test that fills all 16 observation slots, clicks with the oldest ID, waits through a static refresh, and zooms with that same oldest ID—giving it an immediate lens to trace every code path that might silently allocate a slot or leak the single stream reader on mid-open cancellation.

## Close the loop to keep the repository coherent

Fast agent output degrades a repository when individually plausible patches erode global invariants: duplicating a shared rule in two callers instead of fixing its owner, changing runtime behavior while leaving `spec/` or bilingual `docs/` behind, bundling stray edits, or claiming validation gates that never ran. The Coordinator’s unpolluted context exists to enforce those repository-wide invariants before a change ever becomes a public pull request.

Reviewer findings are treated as advisory evidence, not automatic mandates. The Coordinator verifies each finding against actual code and `DEVELOPMENT.md`—discarding speculative hardening or out-of-scope refactors—and routes confirmed defects back to the **same `Sol` Thread and worktree** with the violated invariant, file evidence, and the check required to prove the fix. When visual or interaction polish on a frontend surface benefits from direct inspection, the Coordinator opens the rendered page in the Host browser and either sends targeted UI corrections to `Sol` or applies bounded single-writer polish while confirming the worker is `inactive`, then hands re-validation back to the worker. Keeping one continuing implementation Thread on one task branch preserves local context across rework rounds while keeping acceptance standards immovable.

Once the candidate satisfies contract review and local validation, and user authorization covers publication, the same worker executes `commit-push-pr` to stage intended paths, commit, push the task branch, upload native UI evidence when applicable, and open or update the pull request. Convergence still requires one final Coordinator audit against live GitHub state:

- **Revision identity:** Verify the PR targets the intended repository and base branch, and confirm the remote `head` SHA matches the exact tree that passed review and validation. If pre-commit hooks, formatters, or branch synchronization altered any file, affected checks and diff review run again.
- **Truthful presentation and hygiene:** Check the Conventional Commit title, labels, checklist marks, and validation summary against `.github/pull_request_template.md` and actual executed commands, confirming zero stray or sensitive files entered the commit.
- **Mainline follow-through:** Read `gh pr checks` for the published head and register the PR via `link_thread_resource(kind="url")`. Subsequent CI fixes or human maintainer review comments route back to the same `Sol` worker and worktree on one continuous branch through authorized merge and clean worktree retirement.

Dogfooding this workflow daily in `agent-foundation` continuously sharpens Harness UI itself. The friction of multi-agent repository work directly shaped flat owned-worker scoping in `thread_capability`, non-polling `auto_followup` and next-Run settlement buffers, compaction-resilient `<thread-links>`, single-writer worktree handoffs, and coordinator-gated `Inbox` notifications. Shared specifications in `spec/` and engineering rules in `DEVELOPMENT.md` define *where* the repository must converge; Coordinator mode supplies the automated attention control loop that gets each change there while sparing human attention for the architectural and product decisions that actually require an owner.
