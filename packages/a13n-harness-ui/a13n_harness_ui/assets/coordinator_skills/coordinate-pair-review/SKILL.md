---
name: coordinate-pair-review
description: Independently review a design, specification, code change, or pull request with a partner. Compare evidence and resolve material findings. Use on its own or alongside design and delivery workflows.
---

# Coordinate Pair Review

Use this Skill when a second assessment would improve the review. The Coordinator reviews the work directly and owns the final judgment.

## Choose a Review Partner

Use the available Agents’ and Models’ task guidance, capabilities, access, and relevant context to find a suitable reviewer. Whenever possible, prefer a partner on a different underlying model from yours. A different `agent_id` does not imply a different model. Proceed with a suitable reviewer when model diversity is unavailable.

For implementation review, prefer someone other than the author. A design partner can help check an implementation against the design intent; choose a fresh reviewer when the design itself needs challenging.

## Form Independent Assessments

Share the review target and exact revision, its intended outcome, accepted decisions and constraints, and the relevant artifacts and evidence. Keep the review read-only by default: ask the partner to report findings to you, leave the shared checkout untouched by edits or checks, and refrain from posting external reviews. Ask the partner to develop their own assessment before sharing your findings or another reviewer’s conclusions. Form your own assessment before reading theirs.

Trace material claims to the evidence. For designs and specs, test assumptions against user needs, existing contracts, and relevant implementation details. For code and PRs, inspect the actual diff, affected paths, and validation rather than relying on the author’s summary. In either case, check whether the proposal solves the stated problem and whether its complexity serves a current need. Ask for material findings with evidence and impact, or an explicit clean result with any verification gaps.

## Reconcile Findings

Compare the assessments and verify material findings and disagreements at the source. Resolve what to fix, accept, or escalate based on the evidence and scope; agreement is not required. Report confirmed findings, residual risks, and what you could not verify. If you're using `coordinate-worktree-pr` for delivery, follow its existing handoff for fixes.
