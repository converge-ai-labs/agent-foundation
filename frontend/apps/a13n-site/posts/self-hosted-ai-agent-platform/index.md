---
title: How to run a self-hosted AI agent platform
description: Start a13n Service with Docker Compose, separate control and worker processes, and follow a Run through checkpoint recovery after a worker crash.
date: '2026-12-18'
authors: [a13n team]
---

A self-hosted AI agent platform puts execution policy, credentials and durable task state under your administration. Model inference and tool execution have their own locations. A platform in your cluster can still send prompts to an external model and run commands on a remote machine. Draw those data paths before deciding which workloads belong on it.

In the open-source a13n stack, [Harness](/docs/a13n-harness/) runs the model and tool loop inside a Python process. [Harness UI](/docs/a13n-harness-ui/) gives an individual or a trusted small team an interactive workspace. [Service](/docs/a13n-service/) adds a shared API, Console, workspace access control and workers that can take over interrupted work. [Choose your path](/docs/overview/choose-your-path/) covers the deployment choices.

## Establish a local baseline

Start with a model-only conversation. This exercises registration, credential storage, inference and a second turn on saved history before a sandbox introduces another set of permissions.

On a trusted development machine with Docker Compose and `curl`, the [Service quickstart](/docs/a13n-service/get-started/) uses the published image. Review the Compose file before starting it: it mounts the host Docker socket, giving Service control of that Docker Engine.

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

Look for `"status":"ready"`. Open Console at `http://127.0.0.1:8080`. Keep the stack on loopback: the first person to register becomes administrator. Initialize a shared deployment through the operator procedure before exposing it. The source Compose file defaults to `latest`; use a pinned release for a repeatable rollout.

Connect a provider under **Models → Add model**. In **Agents → Create manually**, select the model and ask the agent to extract two action items from project notes. Use **Try agent** to submit a sample, then ask it to clarify the second item. Reopen the Thread in Console and check that both turns are present. Model calls may incur charges on the connected account.

## Split request handling from execution

The Compose stack runs the `all` role. For a deployment across hosts, put `control` replicas behind the application ingress and run `worker` replicas on a private network. Give both roles access to the same PostgreSQL database, Redis, S3-compatible object store and encryption keys. Run these commands in separate containers with the [shared configuration](/docs/a13n-service/configuration/):

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

| Component      | What it owns                                                                        | What to verify                                                                                       |
| -------------- | ----------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Control        | API, Console, server-sent events and background sweeps                              | Clients reach the intended public URL and can reconnect to a stream.                                 |
| Worker         | Leased execution attempts through Harness                                           | A worker can reach the model and the selected execution environment. Keep its health probes private. |
| PostgreSQL     | Input assignment, active attempt, committed checkpoint pointer and terminal outcome | A replacement worker sees the same committed state.                                                  |
| Object storage | Checkpoint bytes, transcripts, assets and Skill bundles                             | Every replica can read the objects referenced by the database.                                       |
| Redis          | Wakeup signals and live progress                                                    | Monitor degraded readiness separately from durable reads.                                            |

Scaling workers increases the number of model calls and sandbox operations the system can have in flight. Size that pool against provider quotas and environment capacity. Adding Control replicas solves a different problem: serving more requests and open client connections.

## Follow a Run through a worker crash

A **Run** is the logical execution. An **Attempt** is one worker’s leased right to advance it. For an ordinary text Run, the [execution protocol](/docs/a13n-service/architecture/) separates four transitions:

1. **Accept.** Service assigns input and pins the Agent revision and execution settings when the Run can start.
2. **Claim.** A worker obtains a renewable lease, then releases the database connection before calling the model.
3. **Execute.** The worker uploads a checkpoint to a new object key. A short PostgreSQL transaction checks the active Attempt and advances the checkpoint pointer.
4. **Seal.** Service records the outcome, the input it consumed and the usage at that point.

Kill a disposable staging worker after the upload but before the pointer update. The new object exists, yet the previous checkpoint is still authoritative. Once the lease expires and the Run is eligible for another attempt, a replacement worker can resume under the same Run ID. A late write from the old Attempt cannot advance the pointer.

This protects the conversation history. A ticketing API may already have accepted a request when the worker disappeared. Give ticket creation its own stable business key and query the ticketing system before retrying an uncertain write. Keep that key stable across Attempts.

| Interruption                                    | Authoritative record                                 | Recovery action                                                                                      |
| ----------------------------------------------- | ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Checkpoint uploaded, pointer update uncommitted | Checkpoint pointer committed in PostgreSQL           | After lease expiry, an eligible replacement Attempt resumes from the committed checkpoint.           |
| External write has an uncertain outcome         | External system’s record for the stable business key | Look up the effect before retrying; keep the same key across Attempts.                               |
| Client loses the progress stream                | New session snapshot and persisted Run items         | Reconnect, rebuild the live display, and read saved items for Runs that finished while disconnected. |

## Separate login, application access and tool credentials

Use [OIDC and role-based access control](/docs/a13n-service/identity/) for people. Register the deployment’s callback with the identity provider, map claims to roles and test with an ordinary user. Organization grants apply across workspaces and add to workspace grants. A narrow workspace role cannot subtract an organization-wide grant.

For an application that submits work, create a workspace service account with the `runner` role and keep its API key on the backend. A `builder` can change agent definitions and providers; an `admin` can manage members and keys. Test the application key by running an agent and verifying that an administrative operation is denied.

Keep three credentials separate: the key that authenticates the application to Service, the model provider credential that pays for inference and any credential a tool needs to reach an upstream system. Rotating the application key should leave the other two integrations intact.

## Govern outbound access and spending

Service requires HTTPS by default for provider, MCP and webhook destinations. When a trusted internal endpoint needs HTTP, allow its exact origin in [outbound request settings](/docs/a13n-service/configuration/#outbound-requests). A shell running in a sandbox has a separate network path. Apply policy at the [execution environment](/docs/environments/) or network boundary and test it from inside the workload. [Envd](/docs/a13n-envd/) supports controlled egress on eligible Linux deployments.

In **Insights → Usage → Budgets**, set a daily or monthly USD or token budget for a workspace, agent or service account. Choose a time zone and reset hour. **Notify only** leaves admission open. **Block and notify** stops new execution once recorded usage reaches the limit.

That distinction matters for a batch submitted just before a reset. Concurrently admitted work can take the counter over the limit, and a USD budget counts only known prices. Review unpriced usage separately and use the [budget and monitoring guide](/docs/a13n-service/monitoring/) to route alerts to the team that can act on them.

## Choose what the next Session should know

A checkpoint helps recover the current task. A [Memory Space](/docs/a13n-service/memory/) carries selected knowledge into other conversations. In a support workflow, put the escalation policy in `global/` and case notes in `sessions/{session_id}/`. Ordinary Runs see the shared files and their own Session’s notes. The organizer can read across Sessions, so review its scope before enabling automatic organization.

Start with read access for agents that consult the policy. Give write access to the workflow responsible for maintaining it. The default always-loaded file is `global/MEMORY.md`; keep it short and point to the detailed procedures. Test with two Sessions using distinct sample case numbers and inspect which memory files entered each answer.

## Integrate the backend and rehearse recovery

Use **Connect to app** for the Service URL and Agent ID. The [SDKs](/docs/a13n-service/sdks/) expose the workflow in Python, TypeScript, Go and Rust. With [direct HTTP](/docs/a13n-service/connect-application/), keep the request key, Thread ID, inbox entry ID and Run ID with your application record.

- Submit the initial input to `POST /api/v1/threads`. If the response is lost, retry with the same body and `Idempotency-Key`.
- Follow the inbox entry to `consumed` and use its `assigned_run_id` to read `GET /api/v1/runs/{run_id}`. A `waiting` outcome needs a decision or tool result. Send the answers with a new request key and track the successor Run.
- Use the live stream for progress. After a disconnected client returns, read the saved outcome before offering to submit the job again.

Before upgrading, restore PostgreSQL, object storage and the encryption keys together in an isolated deployment. Read an old conversation, open a referenced artifact and verify a test provider connection. Those three checks exercise different parts of the backup.

By default, `control` and `all` migrate under a PostgreSQL advisory lock. Workers never migrate. If a dedicated job owns migrations, disable `database.auto_migrate` on serving replicas and run the job first. The [operations guide](/docs/a13n-service/operations/) covers readiness, shutdown grace periods and rollout order. Make the interrupted-Run test part of that rehearsal: it verifies the path users depend on when a rollout interrupts real work.

The [self-hosted managed agents use case](/use-cases/self-hosted-managed-agents/) follows a Run from submission to saved results. [Claude Managed Agents and a13n Service](/blog/claude-managed-agents-vs-a13n-service/) compares where each deployment keeps that history and runs its workers.
