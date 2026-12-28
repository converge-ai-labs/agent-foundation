---
name: coordinate-worktree-pr
description: Lead a repository change through one worker in an isolated Git worktree. Align scope and standards, keep authorized PR delivery continuous by default, review the candidate alongside CI when possible, and own the user handoff.
---

# Coordinate Worktree Pull Request

Own user communication, the review decision, and the handoff. Keep implementation, delivery, and follow-up with one worker on one task branch and PR.

## Align Scope and Delivery

Before dispatching, clarify material ambiguities in the outcome, non-goals, acceptance criteria, compatibility boundaries, or authorization. Consider [pair design](../coordinate-pair-design/SKILL.md) when unresolved architecture or product decisions benefit from collaboration. Choose the implementation worker separately for engineering fit: use available Agent and Model task guidance, repository access, tools, and relevant context.

Read the repository's contributor and agent guides, PR template, and worktree and PR skills. Give the worker a short brief covering:

- Outcome, non-goals, constraints such as compatibility boundaries, and acceptance checks, including required evidence such as rendered UI screenshots or migration checks. Carry forward relevant design decisions and their rationale, including material rejected alternatives.
- Repository standards and where to find them, including commit and PR conventions, labels, and required validation.
- Target repository and forge, base remote and branch, and push destination, including a fork if applicable. For follow-ups, give the existing worktree, head branch, and PR.
- Authorized stages and PR readiness or local stop point.

When opening or updating a PR is authorized, default to one continuous worker Run: implement, validate, capture evidence, inspect the diff, commit, push, and open or update the PR. Prefer a ready PR for well-scoped, aligned changes so CI and Coordinator review can run in parallel. Use a draft when the scope, trade-offs, or risk warrants review before committing CI resources or notifying reviewers. Check how the target repository handles draft CI and notifications, and preserve existing readiness unless a change is authorized.

Use an earlier local checkpoint for narrower authorization or when a product, contract, schema, security, or external blocker needs a decision before delivery. Preserve completed work and report where it stopped, with verified facts, options, and a recommendation.

## Establish and Track the Worktree

`create_worker` does not create a worktree. A different `agent_id` can change the worker's mounts and tools. Verify checkout access before assigning writes.

Have the worker fetch the target base, branch from the freshly fetched revision, record the starting SHA, and keep edits and validation in the task worktree. Leave the original checkout and unrelated changes intact. Settle what to carry over if the task depends on uncommitted work. Reuse a worktree only when its repository, path, and branch match the task.

Register the active worktree path and PR URL via `link_thread_resource` (`worktree` / `url`) as they become available. Unlink them after authorized cleanup.

## Review the Candidate and PR Together

Have the worker follow the repository's delivery skill, validate the candidate, and inspect its own diff. Conduct your own review as Coordinator. If a hook, rebase, or other step changes the validated content, have the worker inspect the new diff and rerun affected checks before pushing. Ask for the worktree, candidate commit or local diff, PR URL when published, validation commands and results, and any skipped or failed checks.

By default, review the reported candidate and PR presentation together while ready-PR CI runs:

- Inspect the committed diff (`git diff origin/main...HEAD` for an `origin/main` base), or the actual local diff if the candidate is uncommitted. Use a shareable diff and check output if you cannot read the checkout directly. Check the root cause, scope, affected contracts, tests, docs, and required rendered UI or other evidence. Check for stray changes and sensitive content.
- For a published candidate, confirm the repository, base, and head, and match the remote head SHA to the reviewed commit. Check the title, template, truthful checklist marks, validation evidence, labels, draft or ready state, and current CI for that head.

For high-risk, cross-cutting, security, persistence, or concurrency changes, get an independent review and run it alongside your own when possible. The [pair review](../coordinate-pair-review/SKILL.md) Skill can guide that collaboration. The Coordinator owns the review decision.

Send material code, test, and PR metadata fixes to the same worker and worktree in one consolidated follow-up. Recheck affected validation, the updated remote head, and its checks. Mark an approved draft ready when ready delivery was authorized, then inspect checks for that head. Check actual remote state before retrying an uncertain push or PR operation.

For hands-on UI polish, use the task worktree only if you have access and the worker is idle. Keep one writer at a time, tell the worker what changed, and hand back validation and delivery.

## Report the Outcome

Review every change before handing it off. Get explicit authorization before merging, rewriting published history, posting unrequested external review replies, deploying, releasing, or cleaning up.

Lead with your delivery judgment. Include the verified worktree, commit, PR URL when available, what review and validation covered, and any remaining gaps or decisions. Report observed CI status without waiting for pending checks unless requested.
