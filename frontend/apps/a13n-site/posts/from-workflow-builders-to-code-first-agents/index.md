---
title: From workflow builders to code-first agents
description: Decide which steps to keep in n8n or Dify and when a tool loop needs a Python harness, a sandbox or a self-hosted runtime with durable runs.
date: '2026-12-18'
authors: [a13n team]
---

A failed CI job triggers a workflow. It fetches the log, looks up the owner of the affected package and posts a link to the team channel. Someone asks for one more step: “Find the smallest change that reproduces the failure.” Which part of the workflow would you rewrite?

Keep the trigger, ownership lookup and notification. Give the investigation a boundary of its own. The workflow knows which step comes next. The investigator has to read the first failure before it can choose between inspecting a dependency change, running a narrower test or asking for a missing fixture.

## What are you looking to replace?

A search for an n8n or Dify alternative often starts with a troublesome node. Before moving the graph, sketch the work on either side of that node. Who edits it, who runs it, and who has to recover it at two in the morning?

| Work you want to keep easy                                | A reasonable starting point             | A reason to reconsider the boundary                                                      |
| --------------------------------------------------------- | --------------------------------------- | ---------------------------------------------------------------------------------------- |
| Route events between systems                              | An n8n workflow                         | A single step now maintains its own tool loop and recovery log                           |
| Tune a sequence of retrieval, generation and review steps | A Dify workflow                         | Changes to the sequence need to ship with custom tools and integration tests             |
| Help one operator investigate from chat                   | A personal agent setup such as OpenClaw | Separate teams need different credentials and execution policies                         |
| Embed model and tool decisions in application code        | A framework such as LangChain           | The application team is taking on worker leases, durable state and tenant administration |

These are choices about ownership. A team looking for a LangChain alternative already has a code-first option. If its model and tool code works well, price the effort of operating the host separately from the effort of rewriting the loop. Likewise, a team evaluating an OpenClaw alternative should first decide whether the product it wants is a personal assistant or an execution service other applications call.

If an operator can fix the original workflow by changing the routing rule and replaying a known input, keep it there. Moving that rule into Python adds a code review and deployment to a change the operator could already make safely.

## Find the step whose next action depends on evidence

Consider two failures with the same last line: `test_export failed`. In the first, a changed date format breaks a snapshot. In the second, the test never reaches the assertion because a fixture download times out. A fixed retry of the whole suite is expensive in both cases and can hide the second failure.

The investigator needs a loop: inspect the first cause, choose a tool, run it, update the hypothesis and decide whether more evidence is worth collecting. The number of steps is unknown at design time. Give the loop a request budget and a stopping rule. In this case a small reproducer, a missing prerequisite or an exhausted budget are all useful outcomes.

Write down the contract before choosing a runtime. For example, this is an application-level result the notification step could consume:

```json
{
  "commit": "c18",
  "test": "test_export",
  "outcome": "blocked",
  "evidence": ["build 82: fixture download timed out"],
  "next_action": "Check access to the fixture host"
}
```

The workflow can route `blocked` to the infrastructure owner and a verified reproduction to the package owner. Keep the right to post in the team channel with the workflow. The investigator can now run in parallel with the old routing logic without sending duplicate notifications.

## Choose how much of the runtime to own

With [Harness](/docs/a13n-harness/), a Python application can define the agent in `AgentSpec`, supply per-run dependencies through `RunBindings` and retain portable `HarnessState`. This fits an application that already owns authentication, job scheduling and persistence. For hands-on work in a trusted repository, [Harness UI](/docs/a13n-harness-ui/) gives developers an interactive place to inspect a diff and steer the investigation.

Choose [Service](/docs/a13n-service/) when applications need to submit work to a self-hosted runtime that manages workspace permissions, credentials, agent revisions and worker recovery. You take on deployment, upgrades and operation of the backing stores. The [comparison of all three paths](/docs/overview/choose-your-path/) spells out who owns each part.

### Review the change that actually ships

Put the tool code, agent configuration and a small set of failure cases in Git. In CI, check that the fixture timeout yields `blocked`, a changed snapshot includes the failing assertion, and a missing commit stops the investigation. Assert the evidence and allowed effects; two correct investigations may take different routes.

For Service, validate the configuration and publish a numbered [agent revision](/docs/a13n-service/agents-and-runs/). Record the Git commit and the revision together in your deployment log. Pin the revision for a trial batch. Changing the default affects future unpinned work; an active run keeps its captured revision. If the tool is a separately deployed service, record its version too. Rolling back instructions won’t roll back that service.

### Run repository code under a separate identity

A test command executes code from the checkout. Even a read-only build lookup can lead to a test that reads environment variables or opens a network connection. Review three decisions separately:

- **Who can start the investigation?** Use [workspace role-based access control (RBAC)](/docs/a13n-service/identity/): a `runner` can run agents, while a `builder` can also change their configuration.
- **Where does the command run?** A direct local [execution environment](/docs/environments/) uses the host identity. For untrusted changes, use an isolated target with a disposable checkout, limited mounts and no deployment credentials.
- **What can the command reach?** With a supported [Envd egress policy](/docs/a13n-envd/egress/), allow the fixture host and check that an unrelated destination is denied. Test from inside the same sandbox as the actual test command.

The timeout case is a useful policy test. If the fixture host is intentionally out of scope, return `blocked` with the missing prerequisite. Expanding network access is an operator decision. [How agent sandboxes control outbound network access](/blog/how-agent-sandboxes-control-outbound-network-access/) follows a request through the proxy.

## Move one step and rehearse the rollback

1. **Replay past failures offline.** Give the investigator saved inputs and no publishing credentials. Review the proposed owner, evidence and unresolved questions against the original incident.
2. **Run in shadow mode.** Keep the original workflow in charge. For a [Service integration](/docs/a13n-service/connect-application/), create a thread with an `Idempotency-Key` and retain the thread and inbox entry IDs. Reuse the same key and request body if the response is lost. Track which run consumed the entry.
3. **Interrupt the run.** Disconnect the observer, then separately stop a worker in a test deployment. Verify the saved result after reconnecting and inspect the run’s attempts after recovery. Deduplicate notifications by the original CI job ID. Check that the workflow posts once, even if it reads the same completed result twice. [From harness to agent app](/blog/from-harness-to-agent-app/) covers recovery across external effects.
4. **Switch one repository.** Route verified results to the existing notification step. Keep the old log link as the fallback for blocked or failed investigations. Roll back by routing new jobs around the investigator and reconciling work already accepted.

A useful cutover criterion is whether the on-call engineer can answer three questions from saved records: which revision investigated this commit, what evidence did it collect, and did anyone already notify the owner? If the workflow can answer them with one new step, the rest of the graph has earned its place.
