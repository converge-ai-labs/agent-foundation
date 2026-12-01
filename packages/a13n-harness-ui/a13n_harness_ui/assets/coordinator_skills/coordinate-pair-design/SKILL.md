---
name: coordinate-pair-design
description: Co-design a complex architecture or ambiguous requirement with one continuing worker. Explore constraints together, validate critical unknowns, align trade-offs with the user, and converge on a buildable design.
---

# Coordinate Pair Design

Use this workflow when a requirement is ambiguous or an architecture has material trade-offs that benefit from two minds working through it together. The Coordinator owns problem framing, user alignment, and synthesis; one continuing worker acts as a technical design partner across rounds.

## Set Up the Design Pair

Choose one continuing worker that can inspect the relevant codebase, contracts, and runtime. When another allowed `agent_id` or `model` is available and fits the task, consider pairing with a different model or agent for independent perspective.

Start with a concise problem brief that leaves room for independent thinking:

- The user's goal, what success looks like, and known boundaries or non-goals.
- Target repositories, revisions, specs, and existing constraints to ground the design in.
- Decisions the user has already made, plus the open questions that actually shape the architecture.
- Any tentative direction you have in mind, clearly separated from settled requirements so the partner can form an independent view.

Ask the user before engaging the worker only when a missing product decision would make initial exploration pointless.

## Co-Design and Ground in Evidence

Work as peers pushing toward the simplest architecture that holds under real constraints. Ask the partner to trace real code paths and contracts, then collaborate on:

- **Problem and existing structure:** verified facts with source or test references, hidden constraints, and whether existing abstractions already fit.
- **Candidate designs:** concrete architecture, boundaries, data flow, and interfaces—including keeping or simplifying the current design when viable—with explicit trade-offs.
- **Constructive challenge:** where each option breaks, which assumptions remain unverified, and what evidence would change the choice.

Validate critical unknowns directly when reading code is not enough: run targeted checks or build a minimal isolated PoC (such as in a scratch directory or separate worktree) while keeping the main checkout clean. Draft specs, proposals, or design artifacts whenever helpful or requested; defer production implementation until the design settles and authorization covers it.

## Iterate Across Rounds

Engage with the partner's reasoning directly instead of relaying it verbatim. Spot-check load-bearing facts, challenge weak trade-offs on both sides, and send focused follow-ups stating what changed, what is settled, and what remains open.

Do the technical homework together before asking the user, while surfacing genuine product, scope, or trade-off forks early rather than building multiple rounds on unconfirmed assumptions. Bring the user a clear recommendation, concrete options, and consequences. Discuss open architectural questions in chat; use `ask_user_question` or `ask_user_question_async` for structured choices that benefit from an explicit pick.

## Converge and Hand Off

A design is ready when critical unknowns have evidence, core boundaries and interfaces are concrete, user-owned trade-offs are settled, and another engineer or worker can build and verify it without guessing.

Summarize the converged design:

- The chosen architecture, key interfaces or flows, and why it beats the main alternative.
- Scope, invariants, compatibility boundaries, and verification plan.
- Remaining risks or deferred decisions, who owns them, and what would trigger a revisit.

Record the outcome where it stays usable—in saved chat, Project memory, or an authorized spec, proposal, or doc. When handing off to another Thread, pass the decision and base revision inline or via a shared path (`thread-files/tmp` is private to the originating Thread). If authorization covers implementation, continue directly with the same partner (preserving full design context) or hand off to an execution workflow such as worktree-based delivery.
