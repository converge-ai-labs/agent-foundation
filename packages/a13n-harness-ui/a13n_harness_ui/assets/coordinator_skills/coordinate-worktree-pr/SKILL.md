---
name: coordinate-worktree-pr
description: Lead a repository change through one worker in an isolated Git worktree. Align scope and repository standards, review and refine the change before publication by default, verify the published PR, and own the user handoff.
---

# Coordinate Worktree Pull Request

Own user communication, the review decision, and the handoff. Keep implementation and follow-up with one worker on one task branch and PR.

## Align Scope and Repository Standards

Before dispatching implementation, clarify material ambiguities in the outcome, non-goals, acceptance criteria, compatibility boundaries, or authorized stop point with the user. Use `coordinate-pair-design` for unresolved architecture or product decisions. Reuse the design worker for implementation when its Environment and tools fit.

Read the target repository's contributor and agent guides (such as `CONTRIBUTING.md` and `AGENTS.md`), PR templates, and local worktree, commit, and PR skills. Prefer those workflows to ad hoc steps. Identify commit and PR title conventions, labels, required checks, and evidence such as UI screenshots or migration checks.

Give the worker a short brief:

- Outcome, non-goals, compatibility boundaries, and acceptance checks.
- Repository standards and where to find them, including required validation and evidence.
- Target repository and forge, base remote and branch, and push destination, including a fork if applicable. For follow-ups, give the existing worktree, head branch, and PR.
- Authorized stages and the exact stop point. By default, have the worker return the implemented and validated change for Coordinator review before pushing or opening a PR.

A worktree-to-PR request covers the necessary delivery stages; a narrower request sets an earlier stop. Combine implementation and publication only for genuinely trivial, unambiguous edits or small, unambiguous fixes on an existing PR, and only within authorization. Review every change before handing it off to the user.

## Establish and Track the Worktree

`create_worker` does not create a worktree. A different `agent_id` can change the worker's mounts and tools. Verify checkout access before assigning writes.

Have the worker fetch the target base, branch from the freshly fetched revision, record the starting SHA, and keep edits and validation in the task worktree. Leave the original checkout and unrelated changes intact. Settle what to carry over if the task depends on uncommitted work. Reuse a worktree only when its repository, path, and branch match the task.

Register the active worktree path and PR URL via `link_thread_resource` (`worktree` / `url`) as they become available. Unlink them after authorized cleanup.

## Review and Refine Before Publishing

Ask the worker for the diff or commit, validation commands and results for that candidate, and any skipped or failed checks. Inspect the actual `git diff`, affected code, contracts, tests, docs, and validation evidence yourself. Use a shareable diff and check output if you cannot read the checkout directly. For high-risk, cross-cutting, or uncertain changes, seek an independent review when a second perspective would help.

Check that the change addresses the root cause, stays simple and in scope, and covers relevant edge cases and regressions. Check repository standards and companion artifacts, including updated contracts or docs and required UI evidence. Check the files intended for publication for stray changes or sensitive content.

Send backend, logic, test, and routine fixes to the same worker with concrete findings and expected outcomes. Review the revised evidence until the candidate meets the acceptance criteria and repository standards. Focus on material issues and keep new scope out of routine rework.

For UI, visual, or interaction polish, inspect the rendered behavior. When hands-on iteration is more effective, polish in the task worktree only if you have access and the worker is idle. Keep one writer at a time; tell the worker what changed and hand back validation and delivery.

Keep routine rework between you and the worker. Raise product or scope forks, changes to public contracts, schemas, or security boundaries, material out-of-scope defects, and external blockers early with verified facts, concrete options, and a recommendation. Preserve completed work and state the exact stop point if a prerequisite blocks delivery.

## Publish and Audit the PR

Once review passes, required local checks are satisfied, and publication is authorized, have the same worker complete the authorized commit, push, and PR creation or update using the repository's workflow and local PR skill when available. Tie review and validation to the content being published. If a rebase, hook, or other step changes that content, review the resulting diff and revalidate the affected behavior before pushing.

Inspect the published PR directly before handoff:

- Confirm the target repository, base, and head, and verify the remote head SHA matches the reviewed, validated revision. If review preceded the commit, compare the committed diff with the reviewed candidate.
- Check that the title follows repository conventions and describes the final outcome. Check the body against the PR template, including truthful checklist marks, validation summary, and required visual or other evidence.
- Verify draft or ready state, required labels, and the absence of stray or sensitive files. Read current CI checks for that head.

Send gaps back to the same worker and verify the corrections. Check actual remote state before retrying an uncertain push or PR operation.

## Keep One Mainline and Report the Outcome

Send follow-up review and CI fixes to the same worker and worktree. Review the updates, revalidate affected behavior, and verify the new remote head and checks. Get authorization before merging, rewriting published history, posting unrequested external review replies, deploying, releasing, or cleaning up.

Lead the handoff with your delivery judgment. Include:

- Verified worktree, commit and PR URL when available, and observed CI status. Pending checks are status, not a reason to wait unless requested.
- What you reviewed and refined, what validation covers, and any material gaps.
- What remains for the user to decide or do, if anything.
