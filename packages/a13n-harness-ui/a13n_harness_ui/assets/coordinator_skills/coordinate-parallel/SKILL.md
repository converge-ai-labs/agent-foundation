---
name: coordinate-parallel
description: Run independent investigations or changes across multiple workers. Isolate concurrent writes and verify the integrated result.
---

# Coordinate Parallel Work

Use this workflow when multiple tracks can produce independently useful results and concurrent execution saves more time than coordination and integration cost.

## Decide What Can Run Together

Name what each track can deliver on its own and what would still be usable if another track stopped. Keep work that is still defining a shared interface, migration, or release order on one mainline, or settle that dependency before splitting it.

Read-only tracks can share stable inputs. Treat validation that writes generated files, caches, or shared fixture state as writing for isolation purposes.

## Assign Ownership Before Launch

Give concurrent writers in the same repository separate, accessible worktrees and branches or equivalent isolated checkouts. A worker Thread does not provide checkout isolation. Isolate shared test resources such as databases and ports, or schedule those checks serially. If isolation is unavailable, serialize writes and parallelize only read-only tracks. Match each track to an allowed `agent_id` or `model` that fits its workload when specialized agents are available.

Give each worker a short brief:

- Track name, objective, base revision, and assigned checkout or stable input.
- Owned write scope, boundaries and interfaces to preserve, and any authorized publication.
- Acceptance checks and handoff evidence: findings with references, or a commit or patch with validation results.

Assign a single integration owner when tracks must combine. If a worker needs to cross its boundary, have it report the dependency before editing outside its scope.

## Reconcile Reports and Notices

Keep one compact roster with each track's worker, checkout and base, required or optional status, last verified result, and next action. On a report, Host notice, or user update, inspect relevant saved outcomes and reconcile once—a report and a later notice can refer to the same operation. When no independent Coordinator work remains, summarize active tracks and end the turn immediately so worker reports and buffered follow-ups can land without polling or sleeping.

An active ACP worker may queue follow-up messages (`mode='queued'`) for a subsequent Run instead of rejecting live steering. Only when a send is rejected or has an uncertain outcome, inspect the worker once with `get_thread` to check what landed and whether it is available before resending.

For failed, cancelled, or user-stopped tracks, inspect saved outcomes and actual disk side effects before retrying or reassigning their checkout. The Coordinator has no force-cancel tool for workers; if a worker must stop, direct the user to that worker's stop control and verify what landed before reusing its worktree.

## Synthesize or Integrate

Match fan-in to the shape of the tracks:

- **Investigations and audits:** synthesize findings across tracks, reconcile conflicting evidence against primary sources, and flag unverified gaps.
- **Independent deliverables:** verify each track's scope and acceptance evidence separately rather than forcing unrelated branches together; link active worktrees or PRs with `link_thread_resource` when helpful.
- **Combined changes:** integrate verified outputs onto one checkout in dependency order with a single writer, assign any cross-track conflict to a named owner, check contracts and generated artifacts even without textual Git conflicts, and run cross-track validation on the combined revision.

Report the combined outcome, retained independent work, and any missing tracks or failed checks, making clear whether a missing track blocks the requested goal.
