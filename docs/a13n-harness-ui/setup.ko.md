---
title: 첫 에이전트 설정
description: 모델 구독 또는 API 키를 연결하고 Full Control이나 Sandbox 실행 권한을 선택한 뒤 Harness UI에서 첫 저장소 작업을 실행합니다.
---

이 가이드를 끝까지 따라 하면 메시지에 답할 수 있는 에이전트가 준비됩니다. [Harness UI](installation.md)를 설치하고 지원되는 모델 구독이나 제공업체의 API 키를 준비합니다.

작업할 디렉터리에서 실행합니다.

```console
cd your-repository
a13n-harness-ui
```

`your-repository`를 작업 디렉터리로 바꿉니다. 기본 에이전트가 없거나 기본 에이전트에 모델이 지정되지 않았다면 설정 마법사가 열립니다. 에이전트를 이미 설정했지만 마법사를 다시 실행하려면 터미널 인터페이스를 종료하고 셸에서 `a13n-harness-ui setup`을 실행합니다. WebUI에서는 `a13n-harness-ui webui`가 출력한 로그인 링크를 열고 설정 화면을 이용합니다.

## 1. 모델 연결

**Model**은 모델 제공업체에 대한 연결을 저장한 리소스입니다. 첫 세션에 사용할 연결 하나를 선택합니다.

- **구독:** ChatGPT, Codex, Grok 또는 GitHub Copilot을 선택합니다. 감지된 계정을 재사용하거나 화면의 로그인 안내를 따릅니다. 바로 응답을 테스트하려면 다음 단계로 넘어가기 전에 로그인을 완료합니다.
- **API 키:** 제공업체나 프로토콜을 선택하고 마법사에서 입력값을 가리는 키 필드에 키를 입력합니다. 사용자 정의 엔드포인트라면 API 기본 URL도 입력하고 해당 엔드포인트가 지원하는 프로토콜을 사용합니다.

여기서 입력한 API 키는 Model YAML과 별도로 저장됩니다. 인증 정보를 이미 관리하고 있다면 `env:OPENAI_API_KEY`를 입력해 환경 변수를 읽거나 `key:key-primary`를 입력해 저장된 키를 재사용합니다. 환경 변수는 Harness UI를 시작하는 프로세스에서 읽을 수 있어야 합니다. 키는 반드시 전용 필드에 입력하고 대화 메시지에는 넣지 않습니다.

지금 연결을 설정하고 나중에 `a13n-harness-ui login <provider>`로 로그인할 수도 있습니다. 제공업체별 로그인 방법과 인증 정보 저장 방식은 [인증 가이드](models-and-authentication.md#subscription-login-and-api-keys)를 참고합니다.

## 2. 모델 및 설정 선택

내장 카탈로그에서 추천 모델을 선택하거나 대소문자를 구분하는 API 모델 ID를 입력합니다. 저장한 뒤 테스트 프롬프트를 보내 계정에서 해당 모델을 사용할 수 있는지 확인합니다. 새 OpenAI API Model은 Responses와 Chat Completions 모두 GPT-6.2 Sol을 기본으로 사용합니다. OpenAI Responses와 Codex에서는 GPT-6.3 Astra도 초기 선택지로 제공됩니다. 이미 저장된 Model의 설정은 유지됩니다.

첫 세션에서는 특별한 요구 사항이 없다면 제안된 모델 설정을 그대로 사용합니다. [추론 및 컨텍스트 예산](models-and-authentication.md#context-and-modality-policy)은 나중에 변경할 수 있습니다. Codex 연결에서 **Fast**는 우선 처리 서비스 등급을 요청합니다. 적용 여부는 제공업체의 처리 여력에 따라 달라지며 할당량을 더 소모할 수 있습니다.

API 키를 설정할 때 **Shell review model**을 선택할 수도 있습니다. 셸 명령을 검토할 모델을 선택하거나, 검토를 끄려면 건너뜁니다. 모델을 선택하면 동일한 엔드포인트와 키 참조를 사용하는 별도의 Model이 생성됩니다. 검토마다 모델 요청이 한 번씩 추가됩니다. 셸 검토와 실행 격리는 별개의 제어 기능입니다.

## 3. 실행 권한 선택

이 설정은 파일 및 명령 도구가 사용할 수 있는 권한을 결정합니다.

| 선택             | 용도 및 동작                                                                                                          |
| ---------------- | --------------------------------------------------------------------------------------------------------------------- |
| **Full Control** | 도구를 호스트 계정의 파일 시스템 및 네트워크 권한으로 실행합니다. 직접 실행에는 Envd 다운로드가 필요하지 않습니다.    |
| **Sandbox**      | 설정 중 로컬 격리 환경을 준비하고 저장 전에 필수 조건을 확인합니다. 검사에 실패해도 Full Control로 전환되지 않습니다. |

Sandbox를 선택한다면 [플랫폼 요구 사항](environments-and-projects.md#execution-permissions)을 확인합니다. Windows는 실험적 네이티브 MXC 격리를 사용합니다.

터미널 마법사에서는 선택을 마치면 설정이 저장됩니다. WebUI에서는 **Workspace** 검사가 끝난 뒤 **Save and start chatting**을 선택합니다. Sandbox를 준비하면서 Envd를 다운로드하고 검증할 수 있습니다. 진행 상황과 오류는 실행 옵션 옆과 하단에 표시됩니다. 준비를 취소하거나 실패한 검사를 다시 시도할 수 있습니다.

Project 파일을 직접 만들 필요는 없습니다. 터미널은 시작한 디렉터리를 사용하며, 첫 프롬프트를 보내면 루트가 하나인 Project를 선택하거나 생성합니다.

## 4. 응답 확인

터미널에서 처음 설정을 마치면 메시지 입력창이 열립니다. `setup` 명령을 직접 실행했다면 셸로 돌아가므로 `a13n-harness-ui`를 다시 실행합니다. WebUI에서는 설정을 저장하면 빈 대화가 열립니다. 저장 시 모델에 요청을 보내지는 않습니다.

파일이나 셸 도구가 필요하지 않은 메시지를 보냅니다.

```text
Reply with one short greeting. Do not use tools.
```

응답이 오면 선택한 Model이 요청을 처리할 수 있음을 확인한 것입니다. 다음으로 저장소에서 읽기 전용 작업을 시도합니다.

```text
Read the README and summarize what this project does. Do not modify files.
```

인사 요청에 응답하지 못하면 도구 문제를 조사하기 전에 모델 ID와 인증을 확인합니다. 인사 요청에는 응답하지만 파일 작업이 실패하면 작업 디렉터리와 [실행 환경 권한](environments-and-projects.md)을 확인합니다. 후속 메시지 보내기, 작업 중지, 저장된 대화 열기는 [일상적인 사용 가이드](everyday-use.md)를 참고합니다.

## 저장된 설정 확인

터미널 인터페이스를 종료하고 셸에서 다음 명령을 실행합니다.

```console
a13n-harness-ui config path
a13n-harness-ui config show --format json
a13n-harness-ui config validate
```

`config path`는 선택된 설정 경로와 데이터 경로를 보여 줍니다. 루트 YAML에는 기본값이 있고, 같은 위치의 `models/`와 `agents/` 디렉터리에는 각각 Model과 Agent 리소스가 있습니다. `config validate`는 파일과 참조를 검사합니다. 모델 요청은 보내지 않으므로 위의 응답 테스트는 따로 진행합니다.

설정 마법사는 선택한 채팅 Model을 `agent_creation.allowed_models`에 추가합니다. 고정 기본값은 지정하지 않으므로 동적 서브에이전트는 현재 채팅의 Model을 상속합니다. 정책을 변경하려면 **Settings → Agents**를 열고 **New chats & workers**, **Subagents** 또는 **Allowed models**를 사용합니다.

**기존 설치 업그레이드.** **Settings → Agents → Allowed models**를 확인합니다. 이전의 `subagents.dynamic.allowed_models`와 `subagents.dynamic.default_model` 키는 최상위 `agent_creation`으로 이동했습니다. 기존 YAML 파일을 불러오면 설정이 자동으로 옮겨지고 지원 중단 경고가 표시됩니다. 이전 키와 새 키의 값이 충돌하면 로드에 실패합니다. WebUI에서 생성용 모델을 저장하면 `agent_creation`으로 자동 마이그레이션됩니다. `agent_creation.allowed_agents`를 지정하지 않으면 설정된 모든 네이티브 및 ACP Agent를 허용합니다. 명시적으로 빈 목록을 지정하면 에이전트가 채팅이나 워커를 생성할 수 없습니다. `agent_creation.allowed_models`가 빈 목록이면 새 채팅과 워커는 각각에 설정된 Agent의 Model을 사용하며, 서브에이전트는 현재 대화의 Model을 사용할 수 있습니다. 동적 생성을 켜면 `spawn_subagent`를 사용할 수 있으며, 기본 Model 지정은 선택 사항입니다. Agent 설정의 `tools`에서 `run_thread`나 `steer_thread`를 명시적으로 허용했다면 해당 항목을 제거합니다. 이 항목이 남아 있으면 설정 로드에 실패합니다. 유휴 상태에서는 실행을 시작하고 실행 중에는 방향을 조정하는 두 동작이 모두 필요할 때만 `send_thread_message`를 추가합니다. 이전에 `webui.sidekick`에서 모델을 선택했다면 여기에서 다시 선택하고 기존 설정을 삭제합니다. 이전 필드가 남아 있으면 설정 로더가 필드 이름을 로그에 기록합니다.

## 연결 또는 에이전트 추가

첫 에이전트가 정상적으로 동작하면 셸에서 다음 명령 중 하나를 실행합니다.

```console
a13n-harness-ui add model
a13n-harness-ui add agent
```

`add model`은 재사용할 수 있는 Model을 생성하며 별도의 Agent 설정으로 이어갈 수 있습니다. `add agent`에서는 기존 Model을 재사용하거나 새로 생성한 다음 Agent 이름을 지정합니다. Model을 재사용하면 기존 리소스를 참조하며 복사하거나 수정하지 않습니다. 기존 기본값과 대화에서 선택한 값은 유지됩니다.

터미널에서 `/agent`를 사용하면 Agent 전체를 전환합니다. `/model`은 Agent의 지침과 도구를 유지하면서 현재 Project의 Model을 변경합니다. `/model default`를 실행하면 이 선택을 해제합니다. 파일에서 직접 설정을 변경하려면 [설정 레시피](configuration-recipes.md)를 참고합니다.

## 고급 설정

`a13n-harness-ui setup --advanced`를 실행하면 컨텍스트, 추론, 셸 검토, 서브에이전트, 지침 관련 옵션을 설정할 수 있습니다. 설정 결과는 YAML로 편집할 수 있습니다.

일반 설정에는 기본 제공 서브에이전트 역할 세 가지가 포함됩니다. 이 역할들은 상위 에이전트의 Model을 상속합니다. 고급 설정에서는 역할 전체를 포함하거나 제외할 수 있으며, 나중에 `subagents.include`에서 개별 역할을 선택할 수 있습니다. Codex 또는 Claude Code의 역할을 가져오려면 별도의 `/import` 워크플로를 사용합니다.

셸 검토를 선택하면 기존 검토 설정이 없는 경우에 한해 셸 실행을 검토하고 위험 등급이 `extra_high`일 때 승인을 요청하도록 초기화합니다. API 키 설정에서 검토 모델을 고르지 않으면 간편 검토 기능이 꺼진 상태로 유지됩니다. Codex 설정은 별도의 검토 Model을 생성하고 Guardian 크레딧 연동을 활성화합니다. 기존 검토 설정은 그대로 유지됩니다. 검토 모델이나 정책을 변경하려면 [셸 검토](configuration-recipes.md#configure-shell-review)를 참고합니다.

설정 마법사는 선택한 연결 경로에서 지원하는 것으로 알려진 미디어 입력 기능을 저장합니다. 사용자 정의 엔드포인트에 이미지, 오디오, 비디오 입력 지원을 추가하기 전에 실제로 해당 기능을 지원하는지 확인합니다. 자세한 내용은 [Model 입력 정책](models-and-authentication.md#context-and-modality-policy)을 참고합니다.

## 설정 취소 또는 복구

터미널 마법사에서는 위/아래 방향키와 Enter를 사용하거나 옵션 번호를 입력합니다. Esc는 이전 단계로 돌아가고 Ctrl+C 또는 Ctrl+D는 설정을 취소합니다. 초기 설정을 취소하면 셸로 돌아갑니다.

이미 완료한 로그인과 저장된 키는 취소 후에도 사용할 수 있습니다. 여러 파일을 저장하는 도중 실패하면 다시 시도하기 전에 오류에 표시된 경로를 확인합니다. 이전 버전의 `.a13n-harness-ui-setup-recovery-*` 디렉터리는 그대로 둡니다.
