---
title: 파일 업로드 및 조회
description: Service 스레드에 메시지 첨부 파일을 업로드하고, 에이전트가 게시한 워크스페이스 에셋을 다운로드하고, 서명된 수명 주기 웹훅을 구독합니다.
---

에셋을 사용해 대화에 파일을 첨부하거나 에이전트가 생성한 파일을 가져옵니다. 수명 주기 알림은 별도의 [웹훅 가이드](webhooks.md)를 참고합니다.

## 파일 업로드

로컬 파일을 첨부하려면 먼저 파일의 바이트를 업로드한 다음, 반환된 업로드 ID로 에셋을 생성합니다. `write` 권한이 있는 워크스페이스 API 키가 필요합니다. `A13N_SERVICE_URL`에는 Service 오리진을, `A13N_API_KEY`에는 해당 키를 설정합니다.

1. `report.pdf` 같은 로컬 파일을 선택합니다. 기본 파일 크기 한도는 8 MiB(`objects.upload_bytes`)입니다.
2. 이 업로드에 사용할 멱등성 키를 정합니다. 같은 요청을 재시도할 때도 이 키를 사용합니다.
3. `file`이라는 파트를 포함한 멀티파트 폼 데이터를 전송합니다.

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: report-upload-1" \
  -F 'file=@report.pdf;type=application/pdf'
```

다음 단계에서 사용할 `upload_id`를 응답에서 저장합니다. 응답에는 파일 이름, 콘텐츠 유형, 크기, SHA-256 `digest`도 포함됩니다. 업로드한 바이트는 워크스페이스에 임시로 보관되며, 에셋이나 [스킬 패키지](skills.md#add-a-skill)로 만들 수 있습니다.

새 업로드는 `201`을 반환합니다. 호출자, 워크스페이스, 키, 바이트, 파일 이름 및 콘텐츠 유형이 모두 일치하는 재시도에는 `200`과 같은 업로드가 반환됩니다. 같은 키로 파일이나 메타데이터를 변경하면 사유가 `idempotency_key_reused`인 `409 conflict`가 반환됩니다. 업로드 요청에도 주체별 요청 한도가 적용됩니다. `objects.upload_window_seconds`마다 최대 `objects.upload_limit`건을 요청할 수 있습니다.

## 에셋

업로드 ID를 사용해 이름이 지정된 불변 에셋을 생성합니다. `UPLOAD`에 앞에서 반환된 `upload_id`를 설정합니다.

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/assets" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"upload_id\": \"$UPLOAD\", \"name\": \"report.pdf\"}"
```

처음 생성하면 `201`과 에셋 `id`가 반환됩니다. 같은 업로드와 이름으로 다시 요청하면 `200`과 해당 에셋이 반환됩니다. 업로드 하나로 에셋을 최대 하나만 만들 수 있습니다. 재요청에서 이름을 바꾸면 충돌이 발생합니다.

[메시지 콘텐츠](agents-and-runs.md#submit-a-message)에 질문과 함께 에셋 ID를 추가합니다.

```json
[
  {"type": "text", "text": "Summarize the attached report."},
  {"type": "asset", "asset_id": "ast_..."}
]
```

에이전트 실행 권한이 있는 ID로 메시지를 제출합니다. 실행은 제출자의 접근 권한으로 첨부 파일을 읽고, [첨부 유형](agents-and-runs.md#attached-files)에 따라 미디어, 텍스트 또는 환경 파일로 전달합니다.

에셋을 조회하거나 비활성화하려면 다음 요청을 사용합니다.

| 작업                        | 요청                                                                         |
| --------------------------- | ---------------------------------------------------------------------------- |
| 에셋 목록 조회              | `GET /api/v1/assets`                                                         |
| 메타데이터와 ETag 조회      | `GET /api/v1/assets/{asset_id}`                                              |
| 첨부 파일로 바이트 다운로드 | `GET /api/v1/assets/{asset_id}/content`                                      |
| 에셋 비활성화               | `POST /api/v1/assets/{asset_id}/retire`에 해당 에셋의 `If-Match`를 함께 전송 |

비활성화하면 `200`과 함께 비활성화된 에셋 및 새 `ETag`가 반환됩니다. 새 메시지에는 해당 에셋을 첨부할 수 없지만, 기존 이력에 있는 내용은 계속 읽을 수 있습니다.

에이전트가 만든 파일을 게시하려면 `assets` 도구 모음을 활성화하고 해당 파일이 들어 있는 환경을 에이전트에 제공합니다. 에이전트가 `publish_asset`을 호출하면 반환된 에셋의 `source`에 파일을 생성한 실행, 시도, 도구 호출이 기록됩니다. 게시할 수 있는 파일 크기는 `objects.max_bytes`로 제한됩니다.

Console의 Chat에서는 실행을 다시 열어도 대화의 첨부 항목에서 에이전트가 게시한 파일을 다운로드할 수 있습니다. Chat은 비활성화된 파일을 표시하고 다운로드 기능을 끕니다.

## 웹훅

<span id="manage-in-console"></span> <span id="create-through-the-api"></span> <span id="payload-and-signature"></span> <span id="delivery-and-retries"></span>

개별 전송 내역은 `GET /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}`로 조회합니다. 재시도할 수 있는 `dead` 상태의 전송은 경로 끝에 `/redeliver`를 붙여 `POST` 요청을 보냅니다. `202` 응답은 재시도가 대기열에 추가되었음을 뜻합니다. 설정 방법과 재시도 동작은 [수명 주기 웹훅 수신](webhooks.md#delivery-and-retries)을 참고합니다.
