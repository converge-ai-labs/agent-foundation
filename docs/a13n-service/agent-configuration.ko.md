---
title: 에이전트 설정하기
description: Service에서 변경할 수 없는 에이전트 리비전을 관리하고, 도구 권한과 LLM 위험 검토를 설정하고, 서브에이전트와 플러그인을 연결하고, 컨텍스트 압축을 활성화합니다.
---

Console이나 [Agent Composer](agent-composer.md)에서 에이전트 초안에 기능을 설정합니다. 설정을 검증하고 번호가 매겨진 리비전을 게시한 다음(`POST /api/v1/agents/{agent_id}/revisions`), 테스트를 거쳐 기본 리비전으로 지정합니다.

## 에이전트 설정

<span id="configuration-fields"></span>

| 기능                               | 에이전트 `config` 필드                                                                 | 가이드                                                 |
| ---------------------------------- | -------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| 모델 및 지침                       | `model`, `instructions`, `model_settings`, `model_characteristics`                     | [모델](models.md)                                      |
| 도구 및 연결                       | `toolsets`, `connection_tools`, `tool_search`                                          | [도구 및 연결](tools.md)                               |
| 스킬                               | `skills: [{skill_id, revision_id}]`                                                    | [스킬](skills.md)                                      |
| 클라이언트 도구 및 질문            | `client_tools`, `user_questions`                                                       | [클라이언트 도구 및 질문](#client-tools-and-questions) |
| 작업 위임                          | `subagents`                                                                            | [서브에이전트](#subagents)                             |
| 위험 검토 및 미디어 분석 대체 모델 | `reviewer`, `media_understanding`                                                      | [미디어 분석](models.md#media-understanding)           |
| 출력 계약 및 재시도                | `output_spec`(JSON Schema, `variants` 또는 `alternatives`), `retries: {tools, output}` | [실행 옵션](execution-options.md)                      |
| 기본 환경                          | `default_environment_template_id` 또는 `default_environment_id`, `lazy_environment`    | [환경](environments.md)                                |
| 메모리 및 압축                     | `memory`, `memory_mounts`, `background_compaction`                                     | [메모리](memory.md), [압축](#context-compaction)       |
| 런타임 플러그인                    | `plugins`                                                                              | [플러그인 설정하기](#configure-plugins-in-console)     |

음성 에이전트의 기본 모델로 [실시간 모델](realtime.md)을 사용합니다. 서브에이전트, `reviewer`, `media_understanding`에는 실시간 모델이 아닌 모델을 선택합니다. 통화 중 백그라운드에서 진행할 수 있는 작업에는 텍스트 모델을 사용하는 `async` 서브에이전트를 지정합니다. 동적 생성 기능을 사용한다면 `subagents.dynamic.default_model`에 `allowed_models`에 포함된 비실시간 모델의 키를 설정합니다.

## 도구 권한

<span id="set-approvals-and-automatic-review"></span>

`toolsets.<toolset>.tools.<tool>.permission`과 `connection_tools[].permission`에 `allow`, `ask`, `review`, `deny`, `inherit` 중 하나를 지정합니다. 연결의 도구별 권한은 `permissions`에서 재정의합니다.

- **`ask`:** 실행을 `waiting` 상태로 일시 중지하고 승인 요청을 `pending.approvals`에 기록합니다.
- **`review`:** 설정된 `reviewer` 모델로 위험 수준(`low`..`extra_high`)을 평가한 뒤 지정한 위험 기준에 따라 호출을 거부하거나 사용자 승인을 요청합니다. 기본적으로 `extra_high`는 거부하고, 검토 중 오류가 발생하면 승인을 요청합니다.

권한이 `inherit`인 도구에 MCP 서버의 힌트를 적용하려면 에이전트 설정 JSON에 `respect_mcp_annotations: true`를 지정합니다. `readOnlyHint: true`인 도구는 승인 없이 실행합니다. 그 외에 `destructiveHint: true`인 도구는 승인을 요청합니다. 두 힌트가 모두 없는 도구에는 해당 소스의 기본값을 적용합니다. 이 옵션의 기본값은 `false`이며, 명시적으로 지정한 권한이 항상 우선합니다.

## 클라이언트 도구 및 질문

애플리케이션에서 실행할 도구는 `client_tools`에 선언하고, `ask_user_question`을 사용하려면 `user_questions: true`를 지정합니다.

```json
{
  "user_questions": true,
  "client_tools": [{
    "name": "open_ticket",
    "description": "Open a support ticket in the customer's CRM.",
    "parameters_json_schema": {
      "type": "object",
      "properties": {"title": {"type": "string"}},
      "required": ["title"]
    }
  }]
}
```

두 경우 모두 호출을 `pending.calls`에 남기고 실행을 일시 중지합니다. 애플리케이션에서 도구를 실행하거나 질문에 답한 뒤 [대기 중인 실행을 재개](agents-and-runs.md#resume-a-waiting-run)합니다.

`async_user_questions: true`를 설정하면 `ask_user_question_async`를 사용할 수 있습니다. 실행이 계속되는 동안 Console에는 답변을 기다리는 질문이 메시지 입력란 위에 표시됩니다. 애플리케이션 도구를 비동기로 실행하려면 해당 `client_tools` 항목에 `"mode": "async"`를 지정합니다. 결과는 [도구 실행 응답 엔드포인트](execution-options.md#retained-tool-executions)로 제출합니다. 두 비동기 기능은 각각 활성화해야 합니다. 클라이언트 도구의 기본 모드와 종료 시의 `output.kind: "client_tool"`은 실행을 차단하는 방식으로 동작합니다.

## 서브에이전트

워크스페이스의 에이전트를 `async` 또는 `inline` 서브에이전트로 연결합니다. 기본값인 `async`는 [비동기 위임 도구](../a13n-harness/delegation-and-codeact.md#asynchronous-children)를 사용해 같은 세션에 자식 스레드를 생성합니다. 필요하다면 `spawn_subagent`로 서브에이전트를 필요할 때마다 생성하도록 설정합니다.

```json
{
  "subagents": {
    "mode": "async",
    "named": {
      "researcher": {
        "agent_id": "ap_...",
        "description": "Finds and summarizes sources.",
        "usage_limits": {"request_limit": 20},
        "environment": {"mode": "shared"}
      }
    },
    "dynamic": {"enabled": true}
  }
}
```

비동기 위임 관계에서는 `environment.mode`에 `"shared"`, `"dedicated"`(`template_id`와 함께 지정), `"none"` 중 하나를 설정합니다.

## 컨텍스트 압축

동기 압축과 컨텍스트 한도 초과 시 자동 복구는 기본적으로 활성화됩니다. 실행을 멈추지 않고 백그라운드에서 요약하도록 설정하려면 **Advanced → Context compaction**을 사용합니다.

```json
{"background_compaction": {"enabled": true, "blocking_threshold": 0.95}}
```

## Console에서 플러그인 설정하기

**Capabilities → Plugins → Add plugin**에서 운영자가 `plugins.keys`로 활성화한 플러그인 팩터리(`GET /api/v1/plugins`)를 선택합니다. 인스턴스에 고유한 이름을 부여하고 설정을 구성한 뒤 리비전을 저장합니다.

## 도구 간 미디어 재사용하기

스레드 전용 비공개 객체 라이브러리(`{"toolsets": {"object_store": {"enabled": true}}}`)를 활성화하면 스크린샷과 도구의 바이너리 출력에 `a13n-object://obj_...` 참조를 부여할 수 있습니다(`asset_ref`, `asset_store`, `asset_list`, `asset_info`, `asset_delete`). [객체 참조 전송](../a13n-harness/capabilities.md#object-reference-transport)을 사용하면 base64 데이터를 모델 토큰으로 주고받지 않고도, 이 기능을 활성화한 base64 MCP 도구(`config.object_ref_tools`)에 참조를 직접 전달할 수 있습니다.
