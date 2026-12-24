---
title: Upload and retrieve files
description: Upload message attachments to Service threads, download agent-published workspace assets, and subscribe to signed lifecycle webhooks.
---

Use assets to pass files into a conversation or retrieve files an agent produces. Use the separate [webhook guide](webhooks.md) for lifecycle notifications.

## Uploads

To attach a local file, first upload its bytes, then create an asset from the returned upload ID. You need a workspace API key with `write` permission. Set `A13N_SERVICE_URL` to your Service origin and `A13N_API_KEY` to that key.

1. Choose a local file such as `report.pdf`. The default file limit is 8 MiB (`objects.upload_bytes`).
2. Choose an idempotency key for this upload. Keep the key when retrying the same request.
3. Send multipart form data with a part named `file`:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: report-upload-1" \
  -F 'file=@report.pdf;type=application/pdf'
```

Save the response's `upload_id` for the next step. The response also reports the filename, content type, size and SHA-256 `digest`. An upload stages bytes in the workspace; it can become an asset or a [skill package](skills.md#add-a-skill).

A new upload returns `201`. A retry returns `200` with the same upload when the caller, workspace, key, bytes, filename and content type match. Changing the file or its metadata under that key returns `409 conflict` with reason `idempotency_key_reused`. Uploads also count against the per-principal limit of `objects.upload_limit` requests per `objects.upload_window_seconds`.

## Assets

Create the named, immutable asset using the upload ID. Set `UPLOAD` to the `upload_id` returned above:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/assets" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"upload_id\": \"$UPLOAD\", \"name\": \"report.pdf\"}"
```

The first creation returns `201` and an asset `id`. Repeating the same upload and name returns that asset with `200`. Each upload produces at most one asset; changing the name on a repeat request conflicts.

Add the asset ID to a [message's content](agents-and-runs.md#submit-a-message), alongside your question:

```json
[
  {"type": "text", "text": "Summarize the attached report."},
  {"type": "asset", "asset_id": "ast_..."}
]
```

Submit the message with an identity authorized to run the agent. The run reads the attachment with the submitter's access and supplies it as media, text or an environment file, depending on the [attachment type](agents-and-runs.md#attached-files).

To retrieve or retire assets:

| Task                            | Request                                                     |
| ------------------------------- | ----------------------------------------------------------- |
| List assets                     | `GET /api/v1/assets`                                        |
| Read metadata and its ETag      | `GET /api/v1/assets/{asset_id}`                             |
| Download bytes as an attachment | `GET /api/v1/assets/{asset_id}/content`                     |
| Retire an asset                 | `POST /api/v1/assets/{asset_id}/retire` with its `If-Match` |

Retirement returns `200` with the retired asset and its new `ETag`. New messages cannot attach it; its content remains readable for existing history.

For agent-produced files, enable the `assets` toolset and give the agent an environment containing the file. For example, the agent calls `publish_asset(alias="data", path="report.csv")` to publish from the `data` mount. The returned asset records its producing run, attempt and tool call in `source`. Published files are limited by `objects.max_bytes`.

In Console Chat, download an agent-published file from the attachment in the conversation, even after reopening the run. Chat marks retired files and disables their download action.

## Webhooks

<span id="manage-in-console"></span> <span id="create-through-the-api"></span> <span id="payload-and-signature"></span> <span id="delivery-and-retries"></span>

Use `GET /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}` to inspect one delivery. Append `/redeliver` and send a `POST` to retry an eligible dead delivery; `202` means the retry is queued. See [Receive lifecycle webhooks](webhooks.md#delivery-and-retries) for setup and retry behavior.
