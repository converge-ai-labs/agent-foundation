---
title: Resource basics
description: Understand Service workspace resource ownership, optimistic concurrency with ETag/If-Match, credential write-only semantics, and revision pinning.
---

To build a project-notes agent, first connect a provider account, save a model from that provider, and select the model in an agent. Add a connection for business-system tools or an environment template for file work. These saved objects are **workspace resources**. This page explains how to identify, change and retire them.

For the creation steps, use [Models](models.md), [Tools and connections](tools.md), [Skills](skills.md), [Environments](environments.md), [Memory](memory.md) or [Files and webhooks](files-and-webhooks.md).

## Workspaces

Select the workspace before configuring resources. Each resource belongs to one workspace and stays there; its references must point to resources in that same workspace. A model, for example, selects one of the workspace's model providers. A request for a resource outside the selected workspace returns `404`.

API collections sit under `/api/v1`, such as `/api/v1/agents`. Credentials select the workspace as described in [HTTP conventions](http.md#workspace). Creating and changing resources requires `write`; webhook subscriptions require `admin`. In Console, manage provider accounts under **Workspace settings → Providers**.

## Lifecycles

Choose the operation based on what you are changing:

| Change                                                                           | What happens                                                                                                                 |
| -------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Edit a provider, model, connection, environment template, subscription or memory | The live resource changes in place. Changed versioned fields advance its `version`; later uses resolve the current resource. |
| Edit an agent or skill configuration                                             | Service publishes an immutable, numbered revision. The head identifies the resource and selects its default revision.        |
| Rename an agent or skill, or change its description or labels                    | Only the head changes; its configuration revisions remain intact.                                                            |

A run pins the revisions it accepts; changing an agent's default applies to subsequent unpinned runs while already accepted runs finish on their pinned revision. Live resources remain live: disabling a provider or connection blocks new use. Publishing configuration identical to the current default returns that revision with `201`, without changing the head, even with `make_default: false`.

Use the resource's retirement operation when you no longer need it:

| Resource                           | Operation and result                                                                                 |
| ---------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Providers, models                  | `PATCH {"enabled": false}` stops new use. Unused providers can also be deleted; see below.           |
| Connections, environment templates | `PATCH {"enabled": false}` stops new use. `POST …/revoke` removes a connection's credential.         |
| Agents, skills                     | `POST …/archive` keeps the head and revision history; `POST …/unarchive` restores availability.      |
| Assets                             | `DELETE` retires the asset while keeping its bytes readable for history.                             |
| Subscriptions, environments        | Use the kind's `DELETE` operation.                                                                   |
| Standalone memories                | `DELETE` removes mounts, files and history, or purges the record namespace. See [Memory](memory.md). |

## Common conventions

Use a **model key** in model paths and agent configuration. Keys are immutable and workspace-unique: 1–128 lowercase letters, digits, `-` and `.`, starting with a letter or digit (`^[a-z0-9][a-z0-9.-]{0,127}$`). Model views have no `id`. Other resources use kind-prefixed IDs, such as `ap_…` for an agent and `sk_…` for a skill; revisions have their own IDs.

Read the current resource and retain its ETag before an update. Send that exact value as `If-Match`; a stale value returns `412`, and a missing required value returns `428`. Follow the complete [conditional-update exercise](http.md#concurrency-control), then read the resource again to verify the change.

Use up to 32 `labels` on agents, skills and environment templates to organize resources. Filter with `?label=key:value`; up to eight selectors must all match. Agent and skill lists also accept `q` for case-insensitive name/description search and `archived=true|false`. Views include creator/editor IDs and timestamps; the [audit trail](identity.md#audit) records resource changes.

## Providers

A provider stores one configured backend account. Choose the kind for the work you need:

| Kind          | Use it for                                              |
| ------------- | ------------------------------------------------------- |
| `model`       | [Model inference](models.md)                            |
| `web`         | [Web search and scrape](tools.md#web-search-and-scrape) |
| `environment` | [Execution environments](environments.md)               |
| `connector`   | [Connector connections](tools.md#composio-connections)  |
| `memory`      | [Record memories](standalone-memory.md#record-memories) |
| `browser`     | [Managed browser accounts](browsers.md)                 |

1. Open **Workspace settings → Providers**, choose the category and add a provider of the required type.
2. Fill in its configuration and credentials. Console builds the form from `GET /api/v1/provider-types/{kind}`: the response contains configuration/credential JSON Schemas, credential requirements and setup links. Model types also describe APIs/settings; web types list operations; environment types describe recipes and lifecycle support.
3. Save the provider and use its ID when creating the dependent model, connection, template or memory. API clients create it in `/{kind}-providers` with `type`, `name`, `config` and the credential required by that type.
4. Run the provider test where supported, then test the actual workflow. `POST …/{provider_id}/test` requires `run` and returns `succeeded`, `failed` or `unsupported`. After a connectivity probe passes, test the resource in an actual agent run to verify end-to-end task permissions.

An `unsupported` result means the type has no probe; verify it through a run. Web types have no probe. Among environment types, only Docker is tested, by pinging the engine without creating anything. Model types use their declared connection probe; memory providers list one page of a namespace no memory uses.

When rotating credentials or moving an endpoint, keep these update rules in view:

- Credentials are encrypted and write-only; views expose `credential_configured` only. In a `PATCH`, a supplied `credential` replaces it, `null` removes it, and omission preserves it.
- Changing `config`, including its base URL, preserves an omitted credential and omitted model-provider extra headers. An empty `extra_headers` also preserves saved values; set a named header to `null` to remove it. The new configuration must permit the retained credential and header names.
- Endpoints must pass the deployment's [outbound policy](configuration.md#outbound-requests). Plain HTTP needs an explicit origin allowance. This policy permits private IP addresses; enforce network restrictions at the deployment boundary.

Disable a provider with `PATCH {"enabled": false}` to stop new use. Maintenance of its existing environments continues. To remove an unused provider, open its edit dialog, choose **Delete** and confirm. This permanently removes local configuration and credentials in Service while leaving the upstream vendor account and native resources untouched. References from resources, retained configurations or pending cleanup block deletion with `provider_in_use`; disable the provider instead. [Environment providers](environments.md#providers) show template and environment references before deletion.

## Egress credentials

Use egress credentials to let Envd Sessions authenticate HTTPS requests to exact domains. A workspace credential can hold an inline token or reference a value in an external secret manager. Both sources use the same `ecred_…` ID in Agent and Session bindings.

1. In Console, open **Capabilities → Credentials → Secret stores** and select **Add secret store**. Choose a backend and supply a **Workspace credential**, or select an **Operator profile** available to this workspace. A workspace runner can use **Test connection** to check authentication without selecting a secret.
2. On **Egress credentials**, select **Add credential**, enter the name and exact allowed domains, then choose **External secret store**. Select an enabled store and enter the upstream key; add a field when the form requires it (for example, `token` in a Vault KV v2 entry) and a version if you need to pin a supported backend version. Choose **Inline value** to enter a token directly.
3. Bind the credential in the Agent or Session configuration below. Open the credential's **Session application** tab to confirm the version applied in each Session. The view refreshes every ten seconds while open; the Environment details **Credentials** section provides the same check for one environment.

```mermaid
flowchart TD
  Admin[Workspace writer] --> Cred[Egress credential]
  Cred -->|Inline| Inline[Encrypted token]
  Cred -->|External| Store[Workspace secret store]
  Store --> Backend[Secret manager]
  Cred --> Session[Envd Session]
  class Admin app
  class Cred,Session a13n
  class Inline,Store store
  class Backend ext
```

**Store authentication.** Both modes create a workspace-scoped `secret_stores` resource with the same API and list. In workspace credential mode, Service encrypts the backend authentication material; editing name, description or enabled state keeps it, while changing backend configuration requires a complete replacement credential. In profile mode, the operator owns the backend configuration and credentials in `secrets.profiles`. The operator scopes each profile by a `{workspace_id}` key-prefix template or explicit, disjoint workspace bindings. Each profile trusts its own configured origins; use `secrets.allowed_origins` to share trust with workspace-created stores. Use an exact HTTPS origin for private backends; HTTP is limited to trusted loopback origins. See the [settings reference](configuration-reference.md) for the `secrets` section.

Profiles for Doppler (`doppler`), Bitwarden Secrets Manager (`bitwarden_sm`), 1Password Connect (`onepassword_connect`), and 1Password Cloud (`onepassword_sdk`) require explicit `workspace_bindings`; `key_prefix_template` is unavailable for these backends. Put each workspace's container identifier in its binding, and omit the bound field from the shared profile `config`: `config` for Doppler, `project_id` for Bitwarden, or `vault_id` for either 1Password backend.

| Transport                           | Built-in secret managers                                                                                                                                                                                                        |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Guarded HTTPS                       | HashiCorp Vault / OpenBao KV v2 (`vault_kv2`), Google Cloud Secret Manager (`gcp_secret_manager`), Azure Key Vault (`azure_key_vault`), 1Password Connect (`onepassword_connect`), Infisical (`infisical`), Doppler (`doppler`) |
| Guarded HTTPS with AWS SigV4        | AWS Secrets Manager (`aws_secrets_manager`), AWS Systems Manager Parameter Store (`aws_ssm`)                                                                                                                                    |
| Isolated native zero-knowledge SDKs | Bitwarden Secrets Manager (`bitwarden_sm`), 1Password Cloud (`onepassword_sdk`)                                                                                                                                                 |

**Rotate in place.** Select **Rotate credential** and choose either source. Switching from inline to external or back keeps the ID, allowed domains, and bindings. Each successful rotation advances the credential version; check Session application for rollout. Existing selectors and token values are write-only and start blank in the form.

**Refresh after upstream rotation.** Select **Refresh external secret** or configure an upstream rotation webhook to call `POST /api/v1/egress-credentials/{id}/refresh` with a workspace API key that has `write`. For an active external credential, Service rereads the upstream value and advances the credential version when the value changes, disappears, or returns. Service also checks external credentials used by active Sessions every five minutes by default (`secrets.refresh_seconds`); idle Sessions pick up changes on next use. **Sync active Sessions** requests another application check without changing the resource version or attaching idle Sessions.

```bash
curl --fail-with-body -X POST \
  -H "Authorization: Bearer $SERVICE_API_KEY" \
  "$SERVICE_URL/api/v1/egress-credentials/$EGRESS_CREDENTIAL_ID/refresh"
```

**Security boundaries.** Workspace `read` lists metadata, `run` permits a connection test, and `write` manages stores and credentials. A store in use cannot be deleted until its credential references are removed. Credential views show the source and store identity; Service protects the token and external selector and does not pass the plaintext to agent context or the guest process environment. Resolved values are scoped to the credential's allowed DNS destinations. Direct requests use controlled origins; native SDK operations run in separate processes.

**HTTP lifecycle.** Create with `POST /api/v1/egress-credentials` using `name`, optional `description`, exact DNS names in `allowed_hosts`, and one of `value` or `secret_ref`. A reference has `store_id`, `key`, and optional `field` and `version`; the backend's schema determines whether it requires a field. A token is 1–8192 UTF-8 bytes without ASCII control characters. Retain the ETag and send `If-Match` to edit metadata (`PATCH /api/v1/egress-credentials/{id}`), rotate (`PUT /api/v1/egress-credentials/{id}/value` with either source), or revoke (`POST /api/v1/egress-credentials/{id}/revoke`). Revocation clears the token or reference permanently; create a new resource to resume use. For a compromised token, revoke it at the upstream provider as well.

Use `GET /api/v1/egress-credentials/{id}/sessions` to inspect each Session's application state, or `GET /api/v1/environments/{id}/credential-sessions` for one Environment. Follow `next_cursor` without changing the target. `applied` means the last confirmed version matches the recorded native Session; it does not probe whether that connection is online. `pending` and `retry` refer to a live tracked execution, `on_next_use` waits for another attach, `on_create` waits for native creation, and `unknown` means the current Session cannot be confirmed. Revocation is confirmed in a Session only when the revoked credential version is applied there.

`POST /api/v1/egress-credentials/{id}/sync` requires workspace `write` and returns `202` after requesting another version check by active Session owners. It works for both active and revoked resources, changes no resource version, requires no `If-Match`, and leaves idle Sessions detached; inspect the Session application endpoints above to track rollout progress.

A `202` confirms that Service saved the rotation or revocation and queued asynchronous Session updates; revoke compromised tokens directly at the upstream provider as well. Credential writes are unavailable to agent platform tools and management MCP; MCP exposes only metadata queries.

To select credentials for an Agent, open **Environment → Default Session configuration** in its editor. Configure controlled HTTPS egress, allowed destinations, and a credential binding such as `GH_TOKEN` for `api.github.com`. Each injection domain must also be an allowed destination when using an allowlist. **Agent usage preview** shows the variable and a command example. Save the Agent to publish these defaults for new primary environment bindings; existing conversation bindings keep their own configuration. **Edit Session JSON** retains access to other Session settings and updates the draft before you save. Importing an Agent into another workspace requires selecting available credentials in that workspace.

For an existing conversation, open **Session configuration** on its environment mount to inspect or edit the persistent binding. Saving requires workspace `run` and applies to later Runs; an accepted Run keeps its configuration, and a new Run cannot replace a Session policy while existing work still uses that binding. Conflicts preserve your draft. Load the current version, compare it with your draft, then save explicitly. In Run details, expand **Environments and memory → Captured Session configuration** to inspect the references accepted for that Run (the displayed current credential version shows the latest resource version for comparison alongside the Run's captured snapshot).

Each application page includes whole-collection `summary` counts. Console shows these above the paged references. Each binding version counts once, even with multiple variables; it counts as confirmed only when all selected references are applied. Counts also distinguish waiting for active synchronization, retry, next use, creation and unconfirmed state. These counts do not probe native connections.
