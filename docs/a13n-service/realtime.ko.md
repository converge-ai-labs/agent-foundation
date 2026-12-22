---
title: Realtime API (Alpha)
description: WebRTC 또는 WebSocket PCM을 통해 OpenAI, Azure OpenAI, Gemini Live 또는 xAI 모델로 Service에서 네이티브 음성 대화를 시작합니다.
---

Service Realtime은 클라이언트를 네이티브 실시간 모델을 사용하는 에이전트에 연결합니다. 음성과 텍스트는 같은 대화에서 오가며 에이전트의 도구와 이력을 공유합니다. 이 API는 **Alpha** 단계이므로 클라이언트는 필드나 이벤트 유형이 추가되어도 처리할 수 있어야 합니다.

## 대화 시작

실시간 통화 API를 제공하는 [모델](models.md)을 에이전트의 기본 모델로 선택합니다. 백엔드에서는 `run` 권한이 있는 [워크스페이스 API 키](connect-application.md)를 사용합니다. 지원 기능을 조회한 뒤 일회용 티켓을 요청합니다.

```bash
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime?agent_id=$AGENT_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"

curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime/sessions" \
  -H "Authorization: Bearer $A13N_API_KEY" -H 'Content-Type: application/json' \
  -d "{\"agent_id\":\"$AGENT_ID\",\"transport\":\"websocket\"}"
```

티켓을 생성하기 전에 `can_start`와 `transports`를 확인합니다. 사용 가능 여부를 조회하면 PCM 샘플링 레이트, 설정된 최대 통화 시간, 모델의 수동 중단 지원 여부도 반환됩니다. 선택한 모델의 이미지 첨부 지원 여부와 제약은 `accepts_images`, `supported_image_types`, `max_images_per_input`에서 확인합니다.

미디어 클라이언트에는 티켓 응답만 전달합니다. `expires_in`(30초) 안에 Service 오리진의 `websocket_path`에 연결해 티켓을 사용합니다. 프로토콜과 티켓은 다음 순서로 전달합니다.

```js
const endpoint = new URL(ticket.websocket_path, serviceOrigin);
endpoint.protocol = endpoint.protocol === "https:" ? "wss:" : "ws:";
const socket = new WebSocket(endpoint, [ticket.subprotocol, ticket.ticket]);
socket.binaryType = "arraybuffer";
socket.onmessage = ({ data }) => {
  if (typeof data !== "string") return; // Play PCM at audio_output_hz.
  const event = JSON.parse(data);
  if (event.type === "ready") {
    socket.send(JSON.stringify({ type: "text", text: "What can you do?" }));
  }
};
```

티켓 응답에는 `session_id`, `thread_id`, `run_id`가 포함됩니다. `accepted` 프레임은 실행이 생성되었음을 확인해 줍니다. 텍스트나 미디어를 보내기 전에 `ready`를 기다립니다. 티켓으로 연결한 경우 별도의 시작 프레임은 필요하지 않습니다. 통화를 끊으려면 `{"type":"stop"}`을 보내고 로컬 미디어를 즉시 중지합니다. `sealed`로 실행의 최종 상태를 확인합니다. 연결이 먼저 닫히면 다시 연결하기 전에 `GET /api/v1/runs/{run_id}`로 실행을 조회합니다.

## 대화 이어가기 또는 분기

티켓 요청에 `agent_id`를 보내고 어디서 통화를 시작할지 지정합니다.

| 목표               | 티켓 요청 필드                                                                                                                                                                       |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 새 대화 시작       | `thread_id`와 `fork_run_id`를 생략합니다. 첫 텍스트는 `draft`, 세션 메모리 설정은 `memory`, 스레드에 처음 마운트할 리소스는 `memories`와 `environments`로 지정합니다.                |
| 기존 대화 이어가기 | 스레드가 열려 있고 진행 중인 실행이 없을 때 기존 `thread_id`를 전달해 저장된 이력에서 대화를 이어갑니다. 사용 가능 여부를 조회할 때도 이 ID를 포함합니다.                            |
| 이전 통화에서 분기 | 확정된 실시간 실행의 ID를 `fork_run_id`로 보내고 당시의 `agent_id`도 함께 전달합니다. 같은 세션에서 새 스레드를 시작하며, 원본 실행의 이력, 에이전트 리비전, 실행 옵션을 상속합니다. |

진행 중인 실행이 없는 스레드에서는 일반 텍스트 실행과 실시간 통화를 번갈아 사용할 수 있습니다. 통화할 때는 실시간 모델이 기본으로 설정된 리비전을 선택하거나, 티켓 요청의 `options.overrides.model`에 실시간 모델 키를 설정합니다. 모델을 재정의했다면 사용 가능 여부 쿼리의 `model`에도 같은 키를 전달합니다. [일반 텍스트 실행](agents-and-runs.md#submit-a-message)으로 돌아갈 때는 비실시간 모델을 선택합니다. WebSocket에서 텍스트나 지원되는 이미지를 입력으로 보내고 음성으로 답변을 받으려면 `audio: false`를 설정합니다. WebRTC에는 오디오 입력이 필요합니다.

## 음성 통화에 이미지 첨부

통화 전이나 통화 중에 이미지를 첨부할 수 있습니다. 텍스트는 함께 보내거나 생략할 수 있습니다. Console은 선택한 모델이 지원하는 경우에만 첨부 기능을 제공합니다.

- OpenAI Realtime 및 Azure OpenAI Realtime: 메시지마다 JPEG 또는 PNG 이미지를 최대 4개 첨부할 수 있습니다.
- Gemini Live: 텍스트로 입력한 턴에서는 가장 최근 프레임만 사용할 수 있으므로 메시지마다 JPEG 이미지 1개를 첨부할 수 있습니다.
- NexusHub Live — 메시지당 JPEG 이미지 한 장을 보낼 수 있습니다.
- OpenAI GPT-Live 및 Grok Voice: 첨부를 지원하지 않습니다. GPT-Live 어댑터는 텍스트로 입력한 질문과 이미지를 시각 처리 백엔드에 함께 보내지 않습니다.

이미지당 최대 4 MiB이며, 배포 환경의 업로드 한도도 적용됩니다.

API 클라이언트는 `GET /api/v1/realtime`에서 `accepts_images`, `supported_image_types`, `max_images_per_input`을 읽습니다. 각 파일을 `POST /api/v1/uploads`로 업로드한 뒤 `POST /api/v1/assets`로 에셋을 생성합니다. 첫 메시지 초안에 이미지를 포함하려면 티켓 요청의 `draft_asset_ids`에 에셋 ID를 전달합니다. 통화 중에는 WebSocket으로 `{"type":"input","text":"What do you see?","asset_ids":["ast_…"],"respond":true}`를 보냅니다. 이미지만 보내려면 `text`를 생략합니다. `respond`의 기본값은 `true`입니다. 답변을 요청하지 않고 입력만 추가하려면 `false`로 설정합니다. 텍스트 필드에는 최대 8,192자까지 입력할 수 있습니다. `recoverable: true`를 포함한 `invalid_argument` 프레임은 입력이 거부되었으며 재접속 없이 수정할 수 있다는 뜻입니다.

## 공급자와 전송 방식 선택

| 모델 API          | 공급자                | 음성 전송 방식        | PCM 입력 / 출력 | Service 검증 범위                     |
| ----------------- | --------------------- | --------------------- | --------------- | ------------------------------------- |
| `openai.realtime` | OpenAI Realtime       | WebRTC, WebSocket PCM | 24 / 24 kHz     | 업스트림 어댑터 및 결정적 테스트      |
| `openai.live`     | OpenAI GPT-Live       | WebRTC, WebSocket PCM | 24 / 24 kHz     | 업스트림 어댑터 및 결정적 테스트      |
| `nexushub.live`   | NexusHub GPT-Live 1.2 | WebSocket PCM         | 24 / 24 kHz     | 로컬 WebRTC 루프백 및 모의 게이트웨이 |
| `azure.realtime`  | Azure OpenAI Realtime | WebRTC, WebSocket PCM | 24 / 24 kHz     | 업스트림 어댑터 및 결정적 테스트      |
| `google.realtime` | Google Gemini Live    | WebSocket PCM         | 16 / 24 kHz     | 업스트림 어댑터 및 결정적 테스트      |
| `xai.realtime`    | xAI Grok Voice        | WebSocket PCM         | 24 / 24 kHz     | 업스트림 어댑터 및 결정적 테스트      |

이 표의 검증은 모의 전송 계층과 어댑터를 사용한 결과입니다. 배포할 모델과 전송 방식은 실제 공급자 자격 증명으로 통화해 확인합니다.

- **WebSocket PCM:** 모노 부호 있는 16비트 리틀 엔디언 PCM을 바이너리 프레임으로 주고받습니다. 각 입력 프레임에는 잘리지 않은 온전한 샘플만 담아야 하며, 크기는 최대 16 KiB입니다. 캡처한 오디오는 `ready.audio_input_hz`에 맞춰 리샘플링하고, 출력은 `ready.audio_output_hz`로 재생합니다. 기존 별칭인 `ready.audio_hz`는 항상 출력 샘플링 레이트를 뜻합니다. 수동 중단을 제공할지는 `ready.supports_interruption`으로 판단합니다.
- **WebRTC:** 오디오 전용 `RTCPeerConnection`을 생성합니다. 티켓의 `ice_servers`로 STUN 또는 TURN을 구성할 수 있습니다. 브라우저 구성을 만들 때 선택 사항인 사용자 이름이나 자격 증명이 없는 항목은 생략합니다. WebSocket 연결이 수락된 뒤 10초 안에 로컬 SDP(최대 32,768자)를 `{"type":"offer","sdp":"…"}`로 보내고 `answer.sdp`를 적용합니다. `ready`를 받고 피어 연결도 준비된 뒤에 오디오를 시작합니다. 브라우저는 Service가 보고한 PCM 샘플링 레이트와 별개로 미디어 형식을 협상합니다.

다음 제한 사항은 직접 연결에 적용됩니다. NexusHub Live는 별도로 설정합니다. 공급자 자격 증명은 Service에 보관합니다. 공식 엔드포인트인 `api.openai.com`, `api.x.ai`, `generativelanguage.googleapis.com` 또는 `*.openai.azure.com`의 Azure OpenAI `resource_endpoint`를 사용합니다. 공급자의 API 키를 사용하며, OpenAI는 기본 Bearer 인증을 사용합니다. 실시간 통화는 커스텀 게이트웨이, 추가 헤더, 세션 어피니티 헤더를 허용하지 않습니다. Azure와 Gemini에서는 `base_url`을 설정하지 않습니다. Azure는 `resource_endpoint`를 사용하고 Gemini는 기본 엔드포인트를 사용합니다.

### NexusHub Live

NexusHub에서 `gpt-live.v1` 프로토콜의 `POST /v1/live/tasks` 및 `POST /v1/chat/completions` 호출을 지원해야 합니다. 두 권한을 같은 토큰에 부여하세요. Control과 Worker에서 `providers.nexushub_live_base_url = "https://gateway.example.com/v1"` 설정의 예시 도메인을 실제 도메인으로 바꾸세요. 이 설정을 생략하면 연동이 비활성화됩니다. Worker에서 HTTPS 게이트웨이와 티켓에 지정된 WSS 시그널링 서비스에 연결할 수 있도록 하고, 원격 WebRTC 피어와의 UDP 통신을 허용하세요.

**모델 → 모델 추가**에서 기본 URL이 설정값과 정확히 일치하는 `openai` 유형의 호환 공급자를 선택하세요. Bearer 인증을 사용하고 API 키 필드에 NexusHub 토큰을 입력하세요. 추가 헤더나 세션 선호도는 설정하지 마세요. **NexusHub GPT-Live 1.2**(`nexushub.live`)를 선택하고 `live-ability+vision-planner` 형식으로 Live 기능 키, `+`, 이미지 인식과 함수 호출을 지원하는 Chat Completions 모델 이름을 차례로 입력하세요. 저장한 모델을 에이전트에 지정하세요. 티켓 발급 전에 `can_start` 값과 통화 시간 제한을 확인하세요. 최대 통화 시간은 270초와 배포 설정값 중 더 짧은 쪽입니다.

WebSocket PCM으로 녹음과 재생을 동시에 처리하세요. 화면을 공유하려면 `{"type":"input","asset_ids":["ast_…"],"respond":false}` 메시지마다 기존 JPEG 자산 한 개를 지정해 연속으로 보내세요. Worker는 송신 전용 WebRTC 비디오 트랙으로 최신 화면을 전송합니다. 프레임별 업로드는 저장 공간 사용량과 지연 시간을 늘립니다. Computer 데스크톱이 연결되어 있으면 Worker에서 응답을 요청하지 않고 화면을 직접 보낼 수 있습니다. 클라이언트와 Service 사이에서는 원본 비디오 트랙을 협상하지 않습니다.

GPT-Live는 위임한 작업을 ID로 구분합니다. Worker는 최근 대화 기록, 최신 JPEG 이미지가 있는 경우 해당 이미지, 에이전트 지침과 사용 가능한 도구 정의를 같은 게이트웨이의 두 번째 모델에 보냅니다. 이 모델은 각 작업에 대해 도구 호출을 하나 제안할 수 있습니다. 에이전트가 인수를 검증하고 승인 절차를 거쳐 도구를 실행하면 텍스트 결과가 음성 세션으로 돌아갑니다. 두 모델 모두 비용이 발생할 수 있습니다. 데이터 정책에서 두 모델과 화면 및 대화를 공유할 수 있는지 확인하세요.

## 자막, 도구 실행 승인 및 끼어들기 처리

- **자막:** `transcript` 프레임으로 `message_id`와 `role`(`user` 또는 `assistant`)에 해당하는 자막을 갱신합니다. 현재 텍스트를 `text`로 교체합니다. `final: true`는 전사가 완료되었음을 뜻합니다. 통화가 끝나면 [실행의 표시 항목](stream-and-read-results.md#results)에서 저장된 전사 내용을 읽습니다.
- **도구 실행 승인:** `approval_required`에 포함된 도구 `name`과 문자열 `arguments`를 표시합니다. `{"type":"approval","call_id":"…","approve":true}`를 반환하거나 `approve`를 `false`로 설정해 반환합니다. 결정을 전송했거나 해당 `call_id`의 `approval_expired`를 받으면 승인 창을 닫습니다. 연결이 종료되면 모든 승인 창을 닫고 기록된 도구 결과에서 실제로 실행된 작업을 확인합니다.
- **PCM 끼어들기:** 로컬에서 버린 프레임까지 포함해 출력 바이너리 프레임마다 0부터 바이트 오프셋을 추적합니다. 출력이 누락된 뒤에는 `playback_position.offset`이 다음 프레임의 시작 오프셋을 지정합니다. 중단 시 재생을 멈추고 대기 중인 오디오를 버린 후 `{"type":"interrupt","played_bytes":6000}`을 보냅니다. 예를 들어 기기가 오프셋 4,800에서 시작하는 프레임의 1,200바이트까지 재생했다면 `played_bytes`는 6,000입니다. 새 오디오는 `interrupted`를 받은 뒤 재생합니다. 잘라내기를 지원하는 모델은 이 위치를 기준으로 이미 재생된 부분을 유지합니다.
- **WebRTC 끼어들기:** 로컬 재생을 음소거하고 `{"type":"interrupt"}`를 보냅니다. 새 음성이 시작되는 `playback_start`에서 음소거를 해제합니다. GPT-Live처럼 공급자가 중단된 답변을 이어가는 경우에는 `playback_end`에서 해제합니다. `interrupted` 프레임은 중단 요청이 처리되었음을 알립니다. 서버는 발화 시작을 감지하거나 공급자로부터 중단 신호를 받으면 `barge_in`을 보낼 수 있습니다. 클라이언트는 이 이벤트에 대응하고 `ready.supports_interruption`을 보고 수동 중단 버튼을 표시할지 결정합니다.

## 한도 및 실패 처리

티켓은 실제 적용되는 `max_duration_seconds`를 반환합니다. 요청에서 이 필드를 생략하면 서버의 최대값(기본 30분)을 사용합니다. 값을 지정할 때는 30초 이상, 서버 최대값 이하로 요청합니다. 공급자 연결이 열리는 시점부터 시간이 흐릅니다. 제한이 60초를 초과하면 `remaining_seconds: 60`을 담은 `limit_warning`을 한 번 보냅니다. Service는 기본적으로 대화에 5분간 활동이 없으면 통화를 종료합니다. 발화, 텍스트 입력, 도구 작업, 승인 결정은 활동에 포함됩니다. 포그라운드에서 도구 작업이 진행 중이거나 승인 요청을 표시하는 동안에는 비활동으로 인해 만료되지 않습니다. 운영자는 `worker.realtime_idle_seconds`를 `0`으로 설정해 비활동 만료를 끌 수 있습니다. 해당되는 경우 `options.max_usage.requests`로 모델 요청 횟수를 제한합니다.

`ending`은 Service가 실행을 저장하는 동안 클라이언트에 캡처와 재생을 중지하라고 알립니다. `sealed.status`, `sealed.reason`(있는 경우), 오류 프레임의 `code`를 확인합니다. 롤아웃 중에는 `code: "worker_draining"`을 담은 `draining` 프레임도 확인합니다.

| 코드 또는 사유                                 | 클라이언트 동작                                                                                           |
| ---------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `duration_limit`, `idle_timeout`               | 실행이 `completed` 상태로 끝났습니다. 대화를 이어가려면 같은 스레드에서 새 통화를 시작합니다.             |
| `usage_limit_exceeded`, `authority_revoked`    | 예산이나 접근 권한이 변경될 때까지 기다렸다가 다시 시작합니다.                                            |
| `invalid_argument`                             | 요청이나 프레임을 수정합니다. 오류 프레임에 `recoverable: true`가 있으면 같은 연결에서 입력을 수정합니다. |
| `realtime_transport_failed`, `worker_draining` | 실행과 스레드를 확인한 뒤 백오프를 적용해 새 티켓을 요청합니다.                                           |
| `realtime_unavailable`                         | 사용 가능 여부와 Service 또는 공급자의 준비 상태를 다시 확인합니다.                                       |
