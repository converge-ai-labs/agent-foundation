---
name: coordinate-worktree-pr
description: Delegate a repository change to one worker in an isolated Git worktree. Verify the authorized PR stages and keep review fixes on the same branch.
---

# Coordinate Worktree Pull Request

Use this workflow for one repository change with an isolated checkout and a pull-request handoff. Keep implementation and review fixes with one worker on the same task branch and PR. If a worker already holds the converged design from `coordinate-pair-design`, reuse that worker when its Environment and tools fit the delivery.

## Pin the Target and Stop Point

Give the worker a short brief:

- The requested outcome, non-goals, and acceptance checks.
- The target repository and forge, base remote and branch, and push destination, including a fork if applicable. For follow-ups, include the known worktree, head branch, and PR identity.
- The authorized stages: prepare, implement, validate, commit, push, and open or update the PR. State where to stop.

A worktree-to-PR request covers the necessary delivery stages. Stop earlier for a narrower request. Merge, published history rewrites, deployments, releases, and cleanup need their own authorization.

## Establish the Worktree

`create_worker` does not create a worktree, and choosing a different `agent_id` can change which mounts and tools the worker receives. Have the worker verify checkout access, follow the target repository's own workflow, skills, and PR template, and isolate all edits, validation, and Git operations in the task worktree.

For a new task, have the worker branch from the freshly fetched target base and record the starting SHA, leaving the original checkout and unrelated changes intact. Reuse an existing task worktree only when its repository, path, and branch match the brief. If the change depends on uncommitted work, settle what to carry over first.

Once the worktree path or PR URL is established, register active references with `link_thread_resource` (`worktree` / `url`) so they stay visible in the chat; unlink them after authorized cleanup.

## Gate on Evidence

Ask the worker to return only the evidence for stages performed:

- Repository, worktree path, branch, starting SHA, final head SHA, and intended diff scope.
- Validation commands, their results and revision, and any skipped or failed required checks.
- Push destination and remote head; PR URL or ID, base and head, and observed checks for that head.

Verify that the worker's reported evidence is consistent—validated changes match the delivered head, diff scope matches the request, and required checks were not skipped silently. Spot-check the local diff or remote PR state directly for high-risk changes, discrepancies, or uncertain push/PR outcomes before retrying, and mark anything you could not verify. If a prerequisite blocks publication, preserve completed local work and report the exact stop point.

## Keep the PR on One Mainline

Send in-scope review or CI fixes to the same worker and worktree. Revalidate affected behavior, then verify the new PR head and checks. Get authorization before expanding scope or posting review replies that the user did not request.

Report the verified delivery, including the worktree, commit, PR link when applicable, and observed CI state. Pending checks are a status, not a gate to wait on unless the user requested it.
