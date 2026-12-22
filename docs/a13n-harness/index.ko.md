---
title: Harness
sidebarTitle: 개요
description: Harness는 애플리케이션에 내장할 수 있는 오픈소스 Python 에이전트 하네스입니다. 조합 가능한 도구, CodeAct, 서브에이전트, 영속 상태를 활용해 타입 안전한 AI 에이전트를 실행합니다.
---

**Harness**(`a13n-harness`)는 Agent Foundation의 핵심을 이루는 내장형 Python 에이전트 SDK입니다. 지시문, 모델, 타입이 지정된 도구, 기능을 정의하면 Harness가 Python 프로세스에서 추론과 도구 호출을 반복하고, 검증된 출력과 다음 턴에 쓸 수 있는 직렬화 가능한 `HarnessState`를 반환합니다.

[빠른 시작](getting-started.md)에서 오프라인 에이전트를 실행하고, 같은 스레드에서 여러 턴을 이어 가고, 이벤트를 실시간으로 수신하고, 실제 모델 제공자에 연결하는 방법을 살펴봅니다.

## 핵심 실행 루프

다음 네 가이드를 순서대로 따라가면 프로덕션에서 사용할 수 있는 첫 통합을 구축할 수 있습니다.

| 단계                                          | 구현 내용                                                      | 결과                                                                    |
| --------------------------------------------- | -------------------------------------------------------------- | ----------------------------------------------------------------------- |
| 1. [빠른 시작](getting-started.md)            | 결과를 예측할 수 있는 오프라인 모델에 연결한 `ExecutableAgent` | 같은 스레드에서 두 턴을 실행하고 텍스트 이벤트를 실시간으로 수신합니다. |
| 2. [도구와 의존성](tools-and-dependencies.md) | 실행별 `AgentContext`에 접근하는 타입 지정 Python 함수 도구    | 에이전트가 `double(4)`를 호출하고 주입된 요청 메타데이터를 사용합니다.  |
| 3. [상태 저장과 재개](state-and-resume.md)    | 프로세스를 재시작해도 유지되는 JSON 체크포인트 저장            | 디스크에서 `HarnessState`를 불러와 같은 스레드 ID로 대화를 이어 갑니다. |
| 4. [테스트](testing.md)                       | `FunctionModel`과 `TestModel`을 사용한 결정적 단위 테스트      | 네트워크 호출 없이 도구 호출, 구조화된 출력, 정책을 검증합니다.         |

```mermaid
flowchart TB
    Spec["AgentSpec과 기능 정의"] --> Build["재사용 가능한 ExecutableAgent 빌드"]
    Build --> Run["RunBindings로 run() 또는 stream() 호출"]
    State["이전 HarnessState"] --> Run
    Run --> Result["상태와 타입이 지정된 출력 확인"]
    Result --> Save["반환된 HarnessState 저장"]
    Save --> State

    class Spec,Build,Run a13n
    class State,Save store
    class Result success
```

`HarnessBuilder`로 `ExecutableAgent`를 한 번 빌드합니다. 최종 결과만 필요하면 `await executable.run(...)`을 호출하고, 이벤트를 실시간으로 받으려면 `async with executable.stream(...)`을 사용합니다. 대화를 이어 가려면 `previous_state`를 전달합니다. 전체 실행 수명 주기는 [에이전트와 실행](agents-and-runs.md)을 참고합니다.

## 세 가지 수명 주기로 나뉜 아키텍처

Harness는 빌드 시점의 정의, 개별 실행에 적용되는 권한, 다른 실행으로 가져갈 수 있는 대화 상태를 분리합니다. 이를 바탕으로 멀티테넌시, 자격 증명, 저장소를 애플리케이션에서 관리합니다.

| 수명 주기                         | 주요 객체                                        | 포함하는 내용                                                                                             |
| --------------------------------- | ------------------------------------------------ | --------------------------------------------------------------------------------------------------------- |
| **빌드 시점(재사용)**             | `AgentSpec`, `AgentDefinition`, `HarnessBuilder` | 지시문, 출력 타입 또는 JSON Schema, Python 함수 도구, 정적 기능, 서브에이전트 정의, 플러그인              |
| **실행 시점(턴마다 새로 바인딩)** | `RunBindings`, 호출 인수                         | 현재 호출자의 신원, 실행 중 모델을 조회하는 리졸버, 승인된 `Environment` 마운트, MCP 연결, 호출 승인 정책 |
| **이어가기(이식 가능한 JSON)**    | `HarnessState`                                   | 변하지 않는 `thread_id`, 메시지 기록, 버전이 지정된 기능 상태, 이식 가능한 실행 환경 상태                 |

자격 증명, 접근 정책, 데이터베이스 저장은 애플리케이션이 담당합니다. 각 턴에서 저장해 둔 `HarnessState`를 읽고, 해당 턴의 권한을 반영한 `RunBindings`와 함께 전달합니다.

## 도구, 컨텍스트, 기능 추가하기

에이전트에 필요한 기능을 하나씩 추가합니다.

| 목표                                                                     | 가이드                                                                                                |
| ------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------- |
| OpenAI, Anthropic, Gemini, Bedrock, Vertex 또는 커스텀 게이트웨이에 연결 | [모델](models.md), [인증과 HTTP 클라이언트](model-authentication.md)                                  |
| Python 함수를 등록하고 실행 중인 애플리케이션 서비스를 주입              | [도구와 의존성](tools-and-dependencies.md)                                                            |
| 사람에게 질문하거나 민감한 도구 호출을 승인받을 때 일시 중지             | [사람이 개입하는 실행](human-in-the-loop.md), [관리형 도구](managed-tools.md#select-tool-permissions) |
| 호출자의 프런트엔드나 외부 워커에서 도구 실행                            | [클라이언트 도구](client-tools.md)                                                                    |
| Pydantic 출력을 검증하거나 멀티모달 입력을 전달                          | [입력과 출력](inputs-and-outputs.md), [멀티미디어 이해](multimedia-understanding.md)                  |
| 에이전트에 샌드박스 기반 파일, 셸, 데스크톱 도구 제공                    | [실행 환경](environments.md)                                                                          |
| MCP 서버와 대화형 MCP Apps 연결                                          | [MCP](mcp.md)                                                                                         |
| `SKILL.md` 워크플로를 필요할 때 불러오기                                 | [스킬](skills.md)                                                                                     |
| 네이티브 또는 그룹 단위 탐색으로 수백 개의 도구 지원                     | [ToolSearch](tool-search.md)                                                                          |
| 서브에이전트에 위임하거나 Python CodeAct로 도구 오케스트레이션           | [위임과 CodeAct](delegation-and-codeact.md)                                                           |
| 실시간 양방향 음성 세션 사용                                             | [Live](live.md)                                                                                       |
| 기본 제공 기능이나 커스텀 기능을 조합                                    | [기능](capabilities.md)                                                                               |

## 긴 대화 관리와 프로덕션 운영

| 목표                                                                   | 가이드                                                                      |
| ---------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| 상태를 저장·복원하거나 스레드를 분기하고, 중단된 도구 호출을 복구      | [상태 저장과 재개](state-and-resume.md)                                     |
| 긴 기록을 압축하고 컨텍스트를 필터링하며 작업 메모와 할 일을 관리      | [컨텍스트](context.md)                                                      |
| 여러 스레드에서 파일 또는 레코드 메모리를 공유                         | [메모리](memory.md)                                                         |
| Harness를 내장한 멀티테넌트 호스트 설계                                | [호스팅](hosting.md), [플러그인](plugins.md)                                |
| 토큰 및 요청 예산을 적용하고 비용을 계산                               | [사용량과 제한](usage-and-limits.md)                                        |
| OpenTelemetry 트레이스를 내보내거나 AG-UI 이벤트를 브라우저로 스트리밍 | [관측](observation.md), [Stream Protocol](../a13n-stream-protocol/index.md) |

터미널과 브라우저에서 바로 사용할 수 있는 Harness 기반 대화형 워크벤치가 필요하면 [Harness UI](../a13n-harness-ui/index.md)를 살펴봅니다. Console, RBAC, 백그라운드 워커를 갖춘 셀프 호스팅 멀티테넌트 플랫폼이 필요하면 [Service](../a13n-service/index.md)를 살펴봅니다.

## 바로 실행할 수 있는 예제 프로젝트

저장소의 [`examples/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples) 디렉터리에는 여러 파일로 구성된 완전한 예제 애플리케이션이 있습니다.

| 예제                                                                                                             | 구현 내용                                                   |
| ---------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------- |
| [에이전트 애플리케이션](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app)       | 오프라인 턴 스트리밍, 체크포인트 저장, 재시작 후 복구       |
| [실행 환경 제공자](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider) | Direct Local, Local Envd, Docker의 실행 수명 주기           |
| [플러그인](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)                      | 커스텀 기능, Harness 미들웨어 플러그인, 실행 환경 확장      |
| [설치형 제공자](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/provider-plugin)         | Python 엔트리 포인트를 통한 실행 환경 제공자 패키징 및 탐색 |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/mcp-apps)                      | stdio MCP 서버에 연결되는 대화형 브라우저 도구 UI           |

## 버전 관리와 명세

이 가이드는 `main` 브랜치를 기준으로 합니다. 빠른 시작에서는 PyPI에 배포된 Harness 패키지를 설치합니다. `examples/` 아래의 실행 가능한 예제는 각각 자체 잠금 파일을 사용합니다. `a13n-harness`와 `a13n-stream-protocol`은 항상 정확히 같은 버전으로 함께 릴리스합니다. 상세한 아키텍처 계약은 [`spec/a13n-harness/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-harness)에서 확인할 수 있습니다.
