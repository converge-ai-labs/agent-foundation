---
title: 에이전트와 대화
description: Service, Harness, Harness UI에서 에이전트, 스레드, 실행, 사용자 승인, 영속 상태가 각각 어떤 역할을 하는지 알아봅니다.
---

Service, Harness UI, 그리고 Harness를 내장한 애플리케이션은 같은 실행 개념을 사용합니다. 모든 제품이 Harness로 동작하므로 한 제품에서 익힌 대화 처리 방식은 다른 제품에도 그대로 적용할 수 있습니다.

| 개념          | 실행 과정에서 하는 일                                                                                 |
| ------------- | ----------------------------------------------------------------------------------------------------- |
| **에이전트**  | 모델, 지침, 도구, 기능을 묶어 작업 방식을 정의합니다.                                                 |
| **스레드**    | 한 대화의 메시지 이력을 순서대로 보관하고 다른 실행에서도 이어 쓸 수 있는 기능 상태를 담습니다.       |
| **실행**      | 새 입력을 처리하거나 사용자 결정 이후 재개하는 한 차례의 실행입니다. 스레드를 다음 상태로 진행합니다. |
| **실행 환경** | 파일이나 명령 도구가 동작할 파일 시스템, 셸, 프로세스, 데스크톱 대상을 제공합니다.                    |
| **메모리**    | 여러 스레드와 세션에서 지식, 선호, 메모를 공유할 수 있도록 보관합니다.                                |

## 에이전트 선택

대화를 시작하려면 에이전트 정의를 선택하거나 새로 구성합니다.

- **Service:** Console에서 워크스페이스 에이전트를 선택하거나 API에 `agent_id`를 전달합니다. 설정이 바뀔 때마다 변경 불가능한 리비전을 저장하므로 진행 중인 실행도 재현할 수 있습니다. [Service 대화의 작동 방식](../a13n-service/core-concepts.md#choose-an-agent)을 참고하세요.
- **Harness UI:** 터미널의 `/agent`나 WebUI의 Agent 선택 메뉴에서 [인스턴스 설정](../a13n-harness-ui/configuration.md)에 정의한 Agent를 선택합니다.
- **Harness (Python SDK):** Python 프로세스에서 `AgentSpec` 또는 `AgentDefinition`을 구성하고 `HarnessBuilder`로 재사용 가능한 `ExecutableAgent`를 만듭니다. [Agent와 Run](../a13n-harness/agents-and-runs.md)을 참고하세요.

## 대화 시작

메시지를 보내면 호스트가 새 스레드나 기존 스레드에서 실행을 시작합니다.

- **Service:** [Console](../a13n-service/core-concepts.md#start-a-conversation)이나 [Service SDK 및 HTTP API](../a13n-service/connect-application.md)로 입력을 보냅니다. 이벤트를 실시간으로 받거나 실행 상태를 주기적으로 조회할 수 있습니다.
- **Harness UI:** [TUI](../a13n-harness-ui/everyday-use.md) 또는 [WebUI](../a13n-harness-ui/webui.md)에서 작업합니다. 두 인터페이스가 같은 로컬 대화 저장소를 공유하므로 터미널에서 시작해 브라우저에서 파일이나 변경 사항을 확인할 수 있습니다.
- **Harness (Python SDK):** 최종 결과를 받으려면 `await executable.run(...)`을 호출합니다. 모델이 텍스트를 생성하고 도구를 호출하는 동안 실시간 이벤트를 받으려면 `async with executable.stream(...)`을 사용합니다.

## 질문에 답하거나 도구 호출 승인

에이전트는 실행을 잠시 멈추고 사용자에게 필요한 정보를 묻거나 민감한 도구를 실행하기 전 승인을 요청할 수 있습니다. 외부 클라이언트의 도구 실행 결과를 기다리는 경우에도 일시 중지할 수 있습니다.

- **Service:** Console은 [응답을 기다리는 질문과 승인 요청](../a13n-service/core-concepts.md#answer-a-question-or-approve-a-tool-call)을 대화형 카드로 표시합니다. API 클라이언트는 실행의 `pending` 요청을 읽고 모든 응답을 한 묶음으로 `/resume`에 보냅니다.
- **Harness UI:** TUI 입력 영역이나 WebUI 스레드에 결정 카드가 나타납니다. 한 번만 승인하거나, 피드백과 함께 거부하거나, 도구 인수를 수정하고 계속 진행할 수 있습니다.
- **Harness (Python SDK):** [상호작용 핸들러](../a13n-harness/human-in-the-loop.md)와 [관리형 도구 승인 정책](../a13n-harness/managed-tools.md)을 설정합니다. 또는 일시 중지된 `HarnessState`를 저장하고 나중에 `DeferredToolResume`으로 재개합니다.

## 나중에 이어서 작업

대화 상태는 실행 중인 컴퓨팅 자원과 별도로 보관하므로 프로세스를 다시 시작한 뒤에도 같은 스레드에서 이어서 작업할 수 있습니다.

- **Service:** [스레드 이력](../a13n-service/core-concepts.md#continue-later)은 PostgreSQL에, 실행 체크포인트는 객체 스토리지에 저장합니다. 스레드를 공유 [Memory Space](../a13n-service/memory.md)와 연결할 수도 있습니다.
- **Harness UI:** 대화와 체크포인트를 로컬 SQLite 저장소에 자동으로 저장합니다. TUI에서 `/resume`을 사용하거나 WebUI에서 저장된 스레드를 선택하세요.
- **Harness (Python SDK):** 매 실행은 직렬화 가능한 `HarnessState`를 반환합니다. 다음 실행에 메모리의 상태를 `previous_state`로 전달하거나, JSON으로 직렬화해 데이터베이스에 보관하고 [프로세스 재시작 이후 재개](../a13n-harness/state-and-resume.md)할 수 있습니다.

## 필요할 때 실행 상세 확인

도구 호출을 디버깅하거나 토큰 사용량 및 장애 복구 방식을 살펴보려면 다음 기능을 사용하세요.

- **Service:** 관련 스레드(서브에이전트에 위임한 스레드 포함)를 하나의 **세션**으로 묶고 각 **실행**과 워커의 실행 **시도**를 추적합니다. Console의 Debug 화면이나 [Service 대화의 작동 방식](../a13n-service/core-concepts.md#understand-execution-when-you-need-it)을 확인하세요.
- **Harness UI:** TUI에서 `Ctrl+O`로 도구 인수와 변경 사항을 펼쳐 봅니다. `/usage`와 `/subagents`로 비용과 위임한 작업을 살펴보거나 구조화된 트레이스를 확인할 수 있습니다.
- **Harness (Python SDK):** [OpenTelemetry와 관찰 훅](../a13n-harness/observation.md)을 연결하거나 [Stream Protocol](../a13n-stream-protocol/index.md)로 스트림을 프런트엔드에서 사용할 수 있는 AG-UI 이벤트로 변환합니다.

내부 상태 머신, 스토리지 구조, 리스 펜싱, 다층 장애 복구가 궁금하다면 [플랫폼 아키텍처 상세](architecture.md)를 읽어 보세요.
