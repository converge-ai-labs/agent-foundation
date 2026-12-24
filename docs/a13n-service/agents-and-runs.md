---
title: Agents, threads and runs
description: 'Master the Service execution API: pin agent revisions, submit idempotent inbox messages, batch human approvals on waiting runs, and steer active runs.'
---

All execution endpoints live under `/api/v1` and use a [workspace API key](http.md#authentication) (`read` to inspect, `run` to execute/steer/stop, `write` to edit agents). For a copy-paste shell script, start with [Connect an application](connect-application.md#direct-http-integration).

- **Agent revision:** Immutable versioned configuration (`ap_...` + revision).
- **Session & Thread:** A thread holds one conversation history; a session groups related threads (forks and async children).
- **Run:** One accepted execution advancement over a thread's inbox.

## Agents

Create an agent in Console (**Agents → Create manually**) or via `POST /api/v1/agents` using a saved model key from `GET /api/v1/models`:

```json
{
  "name": "Support",
  "config": {
    "model": "your-model-key",
    "instructions": "Answer product questions precisely."
  }
}
```

Edits (`POST /api/v1/agents/{agent_id}/revisions` with `{config, note?, make_default?}` and `If-Match`) publish a new numbered revision; unpinned runs use the current default revision while active runs keep their captured revision. Validate drafts via `POST /api/v1/agents/validate`.

<span id="set-approvals-and-automatic-review"></span> <span id="configuration-fields"></span> <span id="context-compaction"></span> <span id="tool-permissions"></span> <span id="client-tools-and-questions"></span> <span id="subagents"></span>

- [Configure an agent](agent-configuration.md)

## Start a conversation

Call `POST /api/v1/threads` with a unique `Idempotency-Key` header to create a thread (and session if `session_id` is omitted) alongside its first inbox entry. Save `{thread.id, thread.session_id, entry.id}` from the receipt and follow `entry.assigned_run_id` ([read or stream results](stream-and-read-results.md#results)).

Search past conversations across `/sessions`, `/threads`, and `/runs` with `?text_query=...`.

## Start a realtime conversation from an app

Use the [Realtime API (Alpha)](realtime.md) on a `control` or `all` replica. Select a realtime primary model, request a single-use ticket from your app backend, and hand the ticket to the client to connect. After `ready`, the client can send text, audio, or images using the selected model’s supported transport and inputs. A new call can continue saved history on the same idle thread.

## Submit a message

Send follow-ups to `POST /api/v1/threads/{thread_id}/inbox` with `agent_id`, `input`, optional `delivery`, and a fresh `Idempotency-Key`:

- **`delivery: "steer"` (default):** Joins a compatible active run. An incompatible agent, revision, or options returns HTTP 409 with `reason: "steer_incompatible"`; use `next_run` to start a separate run. On an idle thread, a steer can start a run.
- **`delivery: "next_run"`:** Waits in the inbox to start a separate run after the current run finishes.

A pending entry with `blocked_by_run_id` names the run that is waiting or has paused the thread. Manage queued `pending` entries with the thread's `If-Match` via `PATCH` / `DELETE /api/v1/threads/{thread_id}/inbox/{entry_id}` and `PUT .../inbox/order`. Pass one-run overrides or request caps via `options`:

```json
{
  "options": {
    "max_usage": { "requests": 40 },
    "overrides": { "instructions": "Answer in German." }
  }
}
```

<span id="caller-headers"></span> <span id="command-environment-variables"></span> <span id="retained-tool-executions"></span>

See [Advanced execution options](execution-options.md) for imported history, caller headers, and execution policy.

### Attached files

Include 1–32 parts (`text`, uploaded [workspace `asset`](files-and-webhooks.md#assets), HTTP(S) URL, or JSON):

```json
{"content": [{"type": "text", "text": "Summarize this report."}, {"type": "asset", "asset_id": "ast_..."}]}
```

Service sends supported media natively when declared on the model and inlines text up to 64 KiB. When a file needs storage, Service writes it under `.a13n/attachments/` in the working directory of the `workspace` mount and gives the model the alias and path.

## Waits, approvals and questions

When a run needs human approval (`pending.approvals`) or a client-tool / `ask_user_question` response (`pending.calls`), it seals as `waiting`.

```mermaid
sequenceDiagram
    participant App as Your application
    participant Service
    App->>Service: POST /threads or /inbox
    Service-->>App: Run 1 status = waiting (pending.approvals & pending.calls)
    App->>Service: POST /runs/{run_1}/resume (complete batch)
    Service-->>App: Successor Run 2 output
```

### Resume a waiting run

Submit **both** `approvals` and `calls` covering every pending ID to `POST /api/v1/runs/{run_id}/resume` with a fresh `Idempotency-Key` (and optional supplemental `input`). Service creates a new successor run while leaving the paused run sealed as `waiting`:

```json
{
  "approvals": {"call_delete": {"action": "deny", "reason": "Keep the file"}},
  "calls": {
    "call_question": {
      "status": "returned",
      "value": {"answers": {"Which color?": "blue"}}
    }
  }
}
```

Approval actions are `{"action": "approve"}` or `{"action": "deny", "reason": "..."}`; call results are `{"status": "returned", "value": ...}` or `{"status": "failed", "message": "..."}`.

<span id="interrupt-fork-and-archive"></span>

## Cancel, fork and archive

| Goal                                       | Endpoint                                                          |
| ------------------------------------------ | ----------------------------------------------------------------- |
| Stop an active or queued run               | `POST /api/v1/runs/{run_id}/cancel`                               |
| Branch into a new thread from an ended run | `POST /api/v1/runs/{run_id}/fork` (`fresh_environments` optional) |
| Permanently close a thread                 | `POST /api/v1/threads/{thread_id}/archive` (`If-Match` required)  |

<span id="follow-a-session-stream"></span> <span id="traces"></span> <span id="find-and-improve-execution-issues"></span> <span id="configure-plugins-in-console"></span>

- [Stream and read results](stream-and-read-results.md)
- [Inspect runs and improve agents](inspect-runs.md)
