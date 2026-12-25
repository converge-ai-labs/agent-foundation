---
title: 'a13n의 Live Computer Use: 원자 도구, CodeAct, 줄 단위 DSL'
description: Live Computer Use에서 computer_batch를 제거했습니다. 실시간 모델 세 개로 72개 세션을 실행해 원자 도구와 CodeAct 조합을 줄 단위 DSL과 비교했습니다.
date: '2026-12-25'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Agent Foundation(a13n)에서 `a13n-envd`는 데스크톱 화면 캡처와 네이티브 입력을, `a13n-harness`는 실시간 스트림과 도구 실행 권한을 관리합니다. 로컬 상호작용은 `a13n-harness-ui`가, 관리형 세션 실행은 `a13n-service`가 맡습니다.[^live-arch]

Live Computer Use를 출시하고 나서 실시간 멀티모달 모델에 데스크톱 조작을 어떤 형태로 제공할지 검토했습니다. 처음에 만든 `computer_batch`를 없애고 원자 도구와 기존 CodeAct로 통일했습니다. 줄 단위 명령어를 별도로 유지할 가치가 있는지 같은 과제에서 비교했습니다.

## 데스크톱 제어 구조

런타임은 세 계층으로 나뉩니다.

- **캡처와 입력(`a13n-envd`).** `computer.open_screen_stream`은 바이너리 `ESF1` 프레임을 보냅니다. 인코딩 전에 64×36 격자에서 픽셀을 샘플링해 바뀌지 않은 화면은 건너뛰고, 5초간 변화가 없으면 한 장을 갱신합니다. 생산자는 인코딩된 프레임을 최대 한 장만 보관하며 소비자가 읽는 동안 밀린 전송 주기는 건너뜁니다. 입력은 `click`, `move`, `drag`, `scroll`, `type_text`, `press_keys` 여섯 가지입니다. `zoom`, 클립보드 읽기와 쓰기, 네이티브 접근성 트리(macOS AX, Windows UIA, Linux AT-SPI)도 제공합니다.
- **공유 데스크톱 제어(`a13n-harness`).** 사람과 모델이 같은 화면을 바꿀 수 있습니다. `Guide`에서는 관찰과 `overlay_set`으로 호스트에 임시 표시를 그리는 것만 허용합니다. `Control`에서는 변경 요청을 검증할 때 `(share_epoch, control_epoch, mount_execution, geometry)`를 고정하고 실행 직전에 다시 확인합니다. 사용자가 마우스를 움직이거나 대상을 바꾸거나 `Esc`를 두 번 누르거나 음성으로 개입하면 epoch가 올라갑니다. `LiveControlGate`는 대기 중인 작업을 취소하고 재실행하지 않습니다. 포인터는 `normalized_1000` 정수 좌표(0~1000)를 쓰며 `observation_id="live"`일 때 필요한 시점에 현재 프레임 크기에 맞춰 변환합니다.
- **실행(원자 도구와 인라인 CodeAct).** 단일 동작은 도구를 직접 호출합니다. 연속 동작, 반복문, 클립보드 값에 따른 분기, 접근성 트리를 필터링한 뒤 클릭하는 작업은 `CodeActCapability`의 `run_code`로 처리합니다.

![envd에서 모델로 화면을 보내고 직접 호출과 CodeAct 입력은 같은 제어 게이트를 통과한다.](control-boundary.svg "그림 1. Guide에서는 화면을 보고 표시할 수 있습니다. Control에서는 입력마다 권한을 다시 확인하며 중단한 동작은 재실행하지 않습니다.")

Browser Use와 같은 구조입니다. 네이티브 도구 선언에 인자 스키마를 싣고 제한된 Python으로 작업을 조합합니다. `CodeActConfig`의 기본값인 `catalog_argument_schemas=False`를 쓰면 지시문에 들어가는 카탈로그에는 함수 이름만 남아 약 1 KB입니다.

## `computer_batch`를 없애고 DSL을 도입하지 않은 이유

클릭과 입력 사이의 왕복을 줄이려고 여섯 동작을 태그가 있는 유니온으로 표현해 `computer_batch` 한 번에 1~8단계를 받았습니다. 실제 사용에서 세 가지 문제가 드러났습니다.

- **스키마와 검증.** 여섯 단계 타입 모두 `kind`에 기본값이 있어 Gemini Live 선언의 `required`에서 빠졌습니다. 모델이 이 필드를 생략하면 `union_tag_not_found`가 발생했습니다.[^pr-2547] 단계와 좌표 객체에 `extra="forbid"`가 없으면 `mouse_button: "right"`가 무시돼 왼쪽 클릭이 실행됐습니다.[^pr-2557] `enter`, `control`, `meta` 같은 소문자 키 이름은 `computer_press_keys`에만 있어 배치에 `Return`이나 `Enter`를 쓰면 어떻게 고칠지 알기 어려웠습니다.[^pr-2569]
- **중복된 실행 경로.** 이 문제들을 고쳐도 `computer_batch`와 `run_code`가 모두 남습니다. 9단계부터는 물론이고 클립보드나 접근성 트리를 읽고 다음 동작을 결정할 때도 CodeAct가 필요했습니다.
- **여러 구성 요소의 유지보수.** Harness UI 프롬프트, Service 도구 카탈로그와 저장된 설정에도 같은 규칙을 반영해야 했습니다.

[PR #2570](https://github.com/converge-ai-labs/agent-foundation/pull/2570)에서 `computer_batch`와 `*Step` 모델 여섯 개를 삭제했습니다. Service는 신뢰하는 저장 설정을 읽을 때만 이전 `computer.tools.batch`를 무시하고 새 요청에서는 알 수 없는 도구로 거부합니다.

고정된 순서라면 `commands: list[str]` 형태의 줄 단위 DSL이 나을까요? Skydive 프로토콜 분석과 `freefall`, `MiniSkydive`의 구현을 살펴봤습니다. 범용 Python 샌드박스가 없는 `freefall`은 `act(lines)`로 동작을 묶습니다. Harness에는 이미 샌드박스가 있습니다. DSL을 추가하면 파서, 별칭 정규화, 오류 안내를 따로 관리해야 하고 읽기와 분기는 여전히 다른 방법이 필요합니다. 실시간 모델이 `run_code`의 Python보다 DSL을 더 안정적으로 작성하는지 측정했습니다.

## core12 설계와 72개 세션의 결과

오프라인에서 재생할 수 있는 평가 도구를 별도 브랜치 [`bench/live-computer-formats`](https://github.com/converge-ai-labs/agent-foundation/tree/bench/live-computer-formats/dev/harness/live_computer_bench)의 `dev/harness/live_computer_bench/`에 두었습니다.

- **1280×720 합성 화면 네 개.** 헤드리스 Chrome으로 고정 PNG를 만들고 DOM에서 대상별 픽셀 경계를 추출했습니다. 16×16 체크박스와 비슷한 재시도 버튼이 있는 SaaS 표, 파일명 여섯 개가 비슷한 어두운 IDE, 유사한 카드와 스크롤 영역이 있는 3열 칸반 보드, 반투명 결재 양식입니다.
- **`core12`는 난이도별로 세 문제씩입니다.**
  - **L1:** 올바른 파일을 오른쪽 클릭하기, 정확히 350 ms 동안 드래그하기, 따옴표·역슬래시·줄바꿈·중국어가 섞인 문자열 그대로 입력하기.
  - **L2:** 명시된 4단계와 8단계 순서 따르기, 목표만 주어진 칸반 작업 수행하기.
  - **L3:** `Failed` 행 다섯 개를 선택하고 올바른 재시도 버튼 누르기, 10단계 양식 작성하기, 여러 필드 수정하기.
  - **L4:** 클립보드 내용으로 승인 여부 결정하기, 접근성 트리에서 찾아 클릭하기, `overlay_set`으로 두 영역에 표시한 뒤 입력하기.
- **실행 시점의 채점.** 화면은 고정한 채 실제 전달된 동작 순서, 반열린 구간으로 정의한 픽셀 범위, 키와 입력 문자열을 대조합니다. 자연어 응답 대신 빗나간 거리, 다른 인자 이름, 순서 오류와 추가 동작을 기록합니다.

두 구성 모두 PR #2570이 병합된 `a54dd07dc`에서 실행했습니다.

- **`atomic_codeact`** 는 프로덕션과 같은 원자 도구와 인라인 CodeAct(`catalog_argument_schemas=False`)를 쓰며 `computer_batch`가 없습니다.
- **`dsl_batch_v2`** 는 입력 도구 여섯 개를 `computer_batch(observation_id, commands: list[str])`로 대체합니다. 12줄을 초과하면 전체를 거부합니다(`none ran`). `type <literal>`은 첫 공백 뒤의 문자를 보존합니다. `click(x, y)`, `double X Y`, `right_click X Y`, `press ctrl+shift+p`와 흔한 키 별칭을 지원합니다. 전체를 먼저 검증한 뒤 같은 `LiveControlGate`를 거쳐 실행합니다.

첫 턴 성공은 첫 교환에서 도구 오류 없이 완료한 경우로, 호출을 여러 번 이어 갈 수 있습니다. 최종 성공은 전체 세션의 동작 순서로 판정합니다. 작업 호출 수는 CodeAct 내부 호출을 제외한 최상위 호출만 셉니다. E2E는 연결이 열린 뒤부터 교환이 끝날 때까지입니다.

모델별로 각 과제를 각 구성에서 한 번씩, 총 **72개 세션**을 실행했습니다. 재시도 없이 시작 시 `RealtimeError` 세 건도 분모에 넣었습니다.

| 모델                    | 구성             | L1 / L2 / L3 / L4     | 첫 턴 성공률 | 최종 성공 | P50 E2E |
| ----------------------- | ---------------- | --------------------- | -----------: | --------: | ------: |
| `gemini-4-live` (`low`) | `atomic_codeact` | 2/3 · 3/3 · 3/3 · 2/3 |        83.3% |     10/12 |  16.74s |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   | 3/3 · 3/3 · 2/3 · 3/3 |        83.3% |     11/12 |  14.38s |
| `gemini-3.8-live`       | `atomic_codeact` | 2/3 · 2/3 · 2/3 · 1/3 |        58.3% |      7/12 |   9.76s |
| `gemini-3.8-live`       | `dsl_batch_v2`   | 1/3 · 3/3 · 2/3 · 2/3 |        33.3% |      8/12 |   5.82s |
| `gpt-realtime-2.1`      | `atomic_codeact` | 1/3 · 0/3 · 0/3 · 0/3 |         8.3% |      1/12 |   9.75s |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   | 1/3 · 0/3 · 0/3 · 0/3 |         0.0% |      1/12 |   9.21s |

캐시 토큰은 입력에 더하지 않습니다. 출력 뒤 괄호는 사용량을 보고한 세션 수이며 대시는 미보고를 뜻합니다.

| 모델                    | 구성             | CodeAct 사용률 | 평균 작업 호출 수 |       관측 입력(캐시) / 출력 토큰 |
| ----------------------- | ---------------- | -------------: | ----------------: | --------------------------------: |
| `gemini-4-live` (`low`) | `atomic_codeact` |            75% |              1.17 |       416,326 (—) / 6,307 (11/12) |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   |             0% |              1.42 |       342,287 (—) / 4,781 (12/12) |
| `gemini-3.8-live`       | `atomic_codeact` |            50% |              2.50 |        917,999 (219,136) / 23,514 |
| `gemini-3.8-live`       | `dsl_batch_v2`   |             0% |              2.42 |        761,505 (217,088) / 19,438 |
| `gpt-realtime-2.1`      | `atomic_codeact` |            25% |              3.58 | 455,740 (373,682) / 8,774 (10/12) |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   |             0% |              1.58 |         228,101 (154,047) / 7,653 |

![세 모델의 구성별 최종 성공 수, 첫 턴 성공률, 지연 중앙값과 관측 입력 토큰 합계.](core12-results.svg "그림 2. 두 Gemini 모델 모두 DSL에서 최종 성공이 한 문제 늘었습니다. 첫 턴에는 Gemini 4가 동률이었고 Gemini 3.8에서는 원자 도구와 CodeAct가 세 문제 더 풀었습니다.")

- **최종 성적은 비슷했고 첫 턴에는 원자 도구와 CodeAct가 앞섰습니다.** `atomic_codeact`는 18/36(시작 실패 제외 시 18/33, 54.5%), `dsl_batch_v2`는 20/36(55.6%)입니다. 둘 다 성공한 쌍은 16개, 둘 다 실패한 쌍은 14개, 전자만 성공한 쌍은 2개, 후자만 성공한 쌍은 4개입니다. 첫 턴은 18/36(50.0%) 대 14/36(38.9%)이었습니다. `dsl_validation` 오류 6건 중 5건은 `gemini-3.8-live`에서 나왔고 수정으로 격차를 좁혔습니다. 원자 도구 쪽은 시작된 33건 중 `codeact_runtime` 오류가 1건이었습니다.
- **`gemini-4-live`는 과제에 따라 도구를 골랐습니다.** 시작에 성공한 L1에서는 직접 호출했고 L2~L4에서는 모두 `run_code`를 썼습니다. L2와 L3는 오류나 수정 없이 6/6, 전체는 시작된 11건 중 10건에 성공했습니다. 평균 호출 수는 1.17회로 DSL의 1.42회보다 적었습니다.
- **DSL은 문맥 크기와 지연을 줄였습니다.** Gemini의 선언은 22.7 KB에서 13.1 KB로 줄었습니다. 관측 입력 합계는 Gemini 4에서 17.8%(보고 세션 11개 대 12개), Gemini 3.8에서 17.0% 감소했습니다. 지연 중앙값은 각각 2.4초, 3.9초 짧아졌습니다. 이 차이로는 CodeAct와 별도로 DSL을 유지할 이유가 부족했습니다.

시작 실패 세 건(OpenAI 두 건, Gemini 4 한 건)은 모두 도구 20개를 선언한 원자 도구 구성에서 발생했고 11개를 선언한 DSL에서는 없었습니다. 세 건으로 도구 수가 원인이라고 판단하기는 어렵습니다. 연결 협상 중의 시간 초과와 재연결은 계속 관찰할 항목입니다.

## 모델과 프로토콜에 남은 과제

1. **고해상도 화면에서의 위치 파악.** `gpt-realtime-2.1`은 두 구성 모두 좌표가 필요 없는 `l1_extreme_literal` 하나만 맞혔습니다(1/12). `point_miss`는 총 15건이었습니다. 4단계 검색 과제에서 첫 클릭은 각각 116 px, 58 px 빗나갔습니다. 접근성 참조나 별도의 위치 추정 모델을 쓰는 앱도 있습니다.
2. **스트리밍 입출력과 명령 제어.** 실험에 쓴 Realtime / Live API는 턴 단위 `function_call`로 동작합니다. Skydive는 WebRTC 데이터 채널로 `computer.commands`를 전송하며 각 명령에 프레임 캡처 시각을 붙입니다. `begin`, `delta`, `ready`, `cancel` 상태로 생성 중인 명령을 미리 보여 주고 중단 시 거둘 수 있습니다.
3. **계획과 복구.** 조밀한 화면, 10단계 작업, 도구 간 상태 복구는 여전히 어렵습니다. `gemini-3.8-live`는 두 구성 모두 실패한 다섯 행을 선택해 재시도한 뒤 한 번 더 클릭했고, 접근성 과제에서는 `find`를 건너뛰고 바로 클릭했습니다.

세 과제 모두 모델 훈련과 스트리밍 프로토콜을 함께 설계해야 풀 수 있습니다. 현재의 Live API에서는 원자 도구와 기존 CodeAct를 유지하기로 했습니다.

[^live-arch]: `a13n-envd` [PR #2313](https://github.com/converge-ai-labs/agent-foundation/pull/2313) · Harness Live Desktop [PR #2321](https://github.com/converge-ai-labs/agent-foundation/pull/2321) · Harness UI `/computer` [PR #2323](https://github.com/converge-ai-labs/agent-foundation/pull/2323) · Service / Console [PR #2325](https://github.com/converge-ai-labs/agent-foundation/pull/2325) · [Issue #2391](https://github.com/converge-ai-labs/agent-foundation/issues/2391).

[^pr-2547]: 단계 구분 필드 필수화: [PR #2547](https://github.com/converge-ai-labs/agent-foundation/pull/2547).

[^pr-2557]: 단계와 좌표의 엄격한 검증: [PR #2552](https://github.com/converge-ai-labs/agent-foundation/pull/2552)를 대체한 [PR #2557](https://github.com/converge-ai-labs/agent-foundation/pull/2557)이 병합됐습니다.

[^pr-2569]: 스키마와 배치 안내에 소문자 키 이름 적용: [PR #2569](https://github.com/converge-ai-labs/agent-foundation/pull/2569).
