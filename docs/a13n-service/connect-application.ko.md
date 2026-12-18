---
title: 애플리케이션 연결
description: 워크스페이스 API 키와 공식 SDK 또는 HTTP API로 Service의 매니지드 AI 에이전트를 백엔드에 연동합니다. 멱등성 키와 사용자 승인 후 실행을 재개하는 방법을 설명합니다.
---

**Service URL**, **에이전트 ID**, 워크스페이스 **API 키**(`runner` 이상)를 사용해 백엔드를 테스트를 마친 Service 에이전트에 연결합니다. 프로덕션 앱에는 [서비스 계정](identity.md#service-accounts)을 사용하고 키는 서버에만 보관합니다.

## 자격 증명 설정

Console에서 에이전트 메뉴를 열고 **Connect to app**을 클릭합니다. `A13N_SERVICE_URL`에는 배포 기본 URL을, `A13N_AGENT`에는 에이전트 ID를 설정합니다. 워크스페이스 API 키를 생성하거나 기존 키를 선택한 다음 백엔드에 `A13N_API_KEY`로 전달합니다.

Live 음성 모드에는 [Realtime API(Alpha)](realtime.md)를 사용합니다. 백엔드에서 워크스페이스 API 키를 일회용 티켓으로 교환하고 해당 티켓을 클라이언트에 전달합니다.

## SDK로 시작하기

예제를 `call_agent.py`로 저장하고 `uv run --python 3.13 --with 'a13n==0.9.0' call_agent.py`를 실행합니다. TypeScript, Go, Rust를 사용하려면 [SDK 빠른 시작](sdks.md#choose-a-client)을 참고합니다.

```python title="call_agent.py"
import asyncio
import os
from a13n import Client

async def main():
    async with Client() as client:
        run = await client.agents(os.environ["A13N_AGENT"]).run("Name two colors.")
        print(run.output if run.status == "completed" else run.status)

asyncio.run(main())
```

Console의 **Sessions**에서 대화를 찾을 수 있도록 `run.thread_id`를 저장합니다. 이후 `agent.run(...)`을 호출할 때 `thread=run.thread_id`를 전달하면 같은 대화를 이어갈 수 있습니다.

## 대기 상태 처리

`run.status == "waiting"`이면 Python에서 `run.pending_approvals`와 `run.pending_calls`를 확인합니다. 사용자의 승인 결정이나 클라이언트 도구 실행 결과를 수집합니다. `tool_call_id`를 키로 사용해 모든 응답을 담은 맵을 `await client.runs(run.id).resume(answers)`에 전달한 뒤, 반환된 핸들에서 `await successor.result()`를 호출합니다.

HTTP를 직접 호출하는 경우 새 `Idempotency-Key`와 함께 `approvals` 및 `calls` 맵을 [실행 재개 엔드포인트](agents-and-runs.md#resume-a-waiting-run)로 보냅니다.

## HTTP API 직접 연동

위의 환경 변수를 설정한 뒤 `curl`, `jq`, `uuidgen`으로 메시지를 제출합니다. 응답을 받지 못해 재시도할 때는 `Idempotency-Key`와 요청 본문을 그대로 재사용합니다.

```sh
MESSAGE_KEY=$(uuidgen)

curl --fail-with-body -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$A13N_AGENT\",\"input\":{\"content\":[{\"type\":\"text\",\"text\":\"Name two colors.\"}]}}" \
  > submitted.json

THREAD_ID=$(jq -r '.thread.id' submitted.json)
SESSION_ID=$(jq -r '.thread.session_id' submitted.json)
ENTRY_ID=$(jq -r '.entry.id' submitted.json)
```

수신함 항목의 상태가 `consumed`가 될 때까지 폴링합니다. `failed` 또는 `withdrawn` 상태가 되면 폴링을 중지하고 해당 항목을 확인합니다.

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, assigned_run_id}'
```

항목이 `consumed` 상태가 되면 해당 항목의 `assigned_run_id`를 `RUN_ID`에 설정합니다. 실행 상태가 `accepted` 또는 `running`인 동안 실행을 폴링합니다.

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, output, pending, failure}'
```

후속 메시지는 새 `Idempotency-Key`와 함께 `POST /api/v1/threads/$THREAD_ID/inbox`로 보냅니다. 진행 상황을 실시간으로 받으려면 [세션 SSE 스트림](stream-and-read-results.md#follow-a-session-stream)(`$SESSION_ID`) 또는 [웹훅](webhooks.md)을 구독합니다.

내장 [커넥터 이벤트](connector-events.md)를 사용하면 Composio 계정 이벤트를 받아 에이전트와 바로 대화를 시작할 수 있습니다.
