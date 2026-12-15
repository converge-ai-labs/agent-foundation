---
title: 'Building a13n with a13n, Part 2: Managing agent attention'
description: Harness UI’s Coordinator assigns design, implementation, and review to separate Threads and routes corrections until the change meets the repository’s contracts.
date: '2026-12-15'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Managing agent attention means deciding which information must survive every round of work and which details can stay with the agent that produced them. The user’s goal, the repository’s contracts, and module boundaries have to survive from the first design question to the published revision. A search result, a discarded alternative, or a compiler diagnostic might matter for only a few minutes.

Keep all of that in one conversation and the latest test failure competes with the original goal. By the time the agent reviews its own work, it has spent dozens of turns explaining why the implementation should work. The last fix becomes the starting point for review. Split the conversations by hand and a person has to carry decisions between them, notice when work stops, and route every correction.

[Building a13n with a13n](/blog/building-a13n-with-a13n/) described our outer loop. We discuss changes in public Issues, review them in PRs, and use the same `spec/`, `DEVELOPMENT.md`, and `MAINTAINERS.md` to guide people and agents. The diagram in Part 1 gave one step to the assignee working with agents to implement and verify a change.

This second part opens up that step. With dozens of changes in flight across `.worktrees/`, we use Harness UI’s Coordinator mode to manage attention automatically. [Just-in-time skill injection](/blog/just-in-time-skill-injection/) puts a procedure in front of an agent when an operation needs it. The Coordinator makes a similar decision across conversations: **which Thread should take the next action, and what evidence does it need?**

## Automated attention boundaries

![A Coordinator dispatches design, execution, and independent review to separate workers. A finding returns to the original worktree before the PR is verified.](attention-stage.svg "Figure 1. The Coordinator keeps the goal and routes the work. Indigo tracks the contract, gray ticks represent local tool output, and black squares represent evidence.")

The Coordinator and its workers are independent root Threads in one Project. Each has its own history and execution lifecycle. Each Run captures its configuration, so we can choose different models for different roles. In the example above, Gemini 4 Carbon coordinates, GPT-6.3 Astra challenges the design, and GPT-6.2 Sol implements it. A second Astra Thread starts fresh for review.

The Coordinator uses `list_threads` to find its workers and `get_thread` to inspect their saved results. A worker can inspect itself and its Coordinator and can send messages only to that Coordinator. When a design decision affects implementation, Carbon can pass along the decision and its rationale without forwarding every argument that preceded it.

After `create_worker` starts an assignment or `send_thread_message` continues one, Carbon records who owns it, what was last verified, and what should happen next. A Bot Note can keep that handoff short. `link_thread_resource` associates the worktree and later the PR with the Thread. With no other work ready, Carbon ends its turn. A worker can run dozens of tools without adding a single tool result to Carbon’s history or requiring a model call to poll for progress.

A worker reports its findings directly. With `auto_followup` enabled, Harness UI also tries to start or steer the Coordinator when a worker Run ends. A notice tells Carbon **when to look**. The saved outcome tells it **what to do**. A failed check can go straight back to the worker. A change to the agreed product behavior goes to the user. When available, `ask_user_question_async` lets Carbon ask for that decision while independent work continues.

## Converge on the contract before touching code

The first assignment in `coordinate-pair-design` separates what the user has decided from what Carbon proposes. That distinction gives Astra room to reject the proposed mechanism while preserving the goal. Carbon asks for the relevant contract, the code path that implements it, and a case where the proposal would break.

Carbon checks the evidence and sends the remaining question back to the same Astra Thread. Each round retains the reasoning behind earlier decisions. The pair can stop when the next worker can name the interface, the behavior that must stay compatible, and a test that would fail if the design were wrong. The main checkout stays untouched throughout this discussion.

For the work in progress in `.worktrees/envd-screen-stream`, the design question is whether a passive viewer can displace an observation an agent needs for `click` or `zoom`. The EIP v1 design returns a `FileReaderHandle` from `computer.open_screen_stream` and streams frames without consuming any of the session’s 16 observation slots.

## Isolate execution churn from repository state

Two separate operations protect the rest of the work. `create_worker` gives Sol its own history. Under `coordinate-worktree-pr`, Sol fetches `origin/main`, records the starting commit, and creates a task branch in `.worktrees/<task>`. Source edits, generated bindings, and local test artifacts stay in that checkout. Other tasks can change the same files in their own worktrees; integration still has to reconcile overlapping edits.

Sol follows the repository’s `CONTRIBUTING.md` to select checks for the affected behavior. A change spanning Protobuf, native Rust capture, and a Python client can involve several rounds of generation, compilation, formatting, and transport tests. Keeping that history together gives Sol the evidence to debug the next failure. Carbon needs the result against the agreed contract.

The assignment sets a stop point before publication. Sol returns the base revision, `git status --short`, the tracked diff, the contents of new files, and the commands and outcomes for that candidate, including failed or skipped checks. Carbon can now decide whether the change is ready for review without reading a build transcript.

## Close the loop to maintain the repository

### Audit with an unanchored history

Carbon gives a new, read-only Astra Thread the original acceptance criteria and access to the candidate. The model is the same one that helped design the change. The history is different. Its first task is to find a way the candidate could violate the contract, before reading the implementer’s explanation of why it works.

Even the boundary of the candidate needs checking. In one snapshot of the screen stream worktree, `git status` marked `screen.rs`, `screen_stream.py`, and `test_screen_stream.py` as `??`. Reviewing `git diff HEAD` alone would have missed the producer, the consumer, and the test connecting them.

Carbon checks the findings against the actual files. Does the test distinguish the promised behavior from the old behavior? Does each shared rule have one owner, as `DEVELOPMENT.md` requires? When a contract changes, do `spec/`, code, tests, and `docs/` agree? Does every file belong in this change? These questions keep the repository maintainable across many individually plausible patches.

### Loop rework and verify publication

For each confirmed defect, Carbon sends the same Sol Thread the violated rule, the evidence, and the check that should demonstrate the correction. Sol revises the same worktree and returns the new diff and results. Carbon rechecks the affected paths. The loop preserves one writer’s working knowledge while keeping the acceptance criteria stable. If the fix requires a new product decision or exceeds authorization, Carbon surfaces that decision to the user.

Once the candidate passes review and publication is authorized, Sol follows `commit-push-pr` to commit, push, and open or update the PR. Carbon checks the target base and remote head SHA against the reviewed change, verifies the PR template and validation claims, and reads CI for that head. If a hook or rebase changed the content, the affected review and checks run again. CI failures and maintainer feedback return to the same worker. Merge and cleanup follow their own authorization boundaries.

Using a13n to develop a13n keeps feeding these needs back into Harness UI. Scoped Thread visibility tells the Coordinator where to look. Automatic follow-up tells it when. Resource links identify the checkout and PR to verify. With Inbox enabled, `post_to_inbox` brings a decision or a verified result back to the user. The person responsible for the change can spend their attention on the judgment the repository needs, while the Coordinator carries the work from one round to the next.
