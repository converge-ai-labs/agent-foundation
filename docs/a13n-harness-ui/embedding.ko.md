---
title: Harness UI 앱 임베딩
sidebarTitle: Python 앱 임베딩
description: Harness UI Python 앱을 코드로 제어해 공용 설정과 SQLite 스레드를 사용하는 자체 프런트엔드 또는 자동화 스크립트를 만듭니다.
---

Python 애플리케이션에서 Harness UI의 YAML 설정, SQLite 스레드, 제출 전 첨부 파일, 실행 제어가 필요하면 `HarnessUiApp`을 사용합니다. 애플리케이션이 설정과 스토리지를 직접 소유한다면 [Harness 직접 사용](../a13n-harness/hosting.md)을, 워커 간 복구가 가능한 관리형 실행이 필요하다면 [Service](../a13n-service/index.md)를 선택합니다.

편집기나 다른 언어로 작성한 애플리케이션에서 Harness UI를 하위 프로세스로 시작하려면 [ACP](agent-client-protocol.md)를 사용합니다.

## 앱을 열고 입력을 제출하고 기다리기

애플리케이션의 Python 환경에 `a13n-harness-ui`를 설치하고 [설정](setup.md)을 마칩니다. `a13n-harness-ui config path`로 루트 `a13n-harness-ui.yaml`을 찾고 아래 코드를 `embedded_chat.py`로 저장합니다.

```python title="embedded_chat.py"
import argparse
import asyncio
from pathlib import Path

from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.settings_loader import load_harness_ui_settings


async def run_once(configuration_file: Path, prompt: str, thread_id: str | None):
    source = await load_harness_ui_settings(configuration_file)
    if source.candidate_error is not None:
        raise source.candidate_error

    async with open_harness_ui_app(
        source.settings,
        configuration_path=source.path,
    ) as app:
        if thread_id is None:
            thread = await app.create_thread(title="Embedded conversation")
            thread_id = thread.thread_id
        else:
            await app.get_thread(thread_id)

        print(f"Thread: {thread_id}")
        receipt = await app.submit_thread(thread_id=thread_id, prompt=prompt)
        operation = await app.wait_root_operation(receipt.receipt_id)
        print(operation.model_dump_json(indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--thread")
    parser.add_argument("prompt")
    args = parser.parse_args()
    asyncio.run(run_once(args.config, args.prompt, args.thread))
```

첫 턴을 실행하고 같은 스레드에서 대화를 이어갑니다.

```bash
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml "Reply with one short sentence."
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml --thread THREAD_ID "Explain your previous answer."
```

스토리지를 분리하려면 `load_harness_ui_settings(...)`에 `data_root=Path(...)`를 전달합니다. [HTTP 리스너](http-api.md)를 시작하지 않고 브라우저 모드의 협업 기능을 활성화하려면 `open_harness_ui_app(...)`에 `host_mode="webui"`를 전달합니다.

## 접수 기록과 도구 실행 확인 및 방향 조정

`submit_thread()`는 프로세스 로컬 `RootRunReceipt(receipt_id, thread_id, submitted_at)`를 반환합니다. 결과에 들어 있는 `execution`, `continuation`, `environment` 세 부분을 각각 확인합니다.

| 작업                                  | `HarnessUiApp` 메서드                                                                                                 |
| ------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| 실행 확인, 대기, 방향 조정, 취소      | `get_root_operation`, `wait_root_operation`, `active_root_operation`, `steer_root_operation`, `cancel_root_operation` |
| 보존된 도구 실행 확인 또는 취소       | `tool_executions(thread_id, offset=0, limit=20)`, `cancel_tool_execution(thread_id, execution_id)`                    |
| 스레드 생성, 목록 조회, 읽기          | `create_thread`(`NewThreadDefaults`), `get_thread`, `list_threads`, `get_thread_transcript`                           |
| 스레드 메타데이터 또는 선택 항목 편집 | `update_thread_metadata`, `update_thread_configuration`, `patch_thread_configuration`                                 |
| 위임한 서브에이전트 제어              | `query_child_executions`, `wait_child_executions`, `steer_child_execution`, `cancel_child_execution`                  |

신뢰된 호스트는 대화 기록에 추가하지 않고도 스레드별 업무 메타데이터와 요청 헤더를 재시작 이후까지 보관할 수 있습니다.

```python
from a13n_harness_ui.external_context import ExternalContext

await app.set_thread_external_context(
    thread_id=thread_id,
    context=ExternalContext(metadata={"tenant": "acme"}, headers={"x-trace-id": "trace-123"}),
)
```

## 보류 중인 결정 전체에 응답하기

작업이 일시 중지되면(`status == "suspended"`) 보류 중인 질문, 승인, 외부 도구 호출 전체에 한 번에 응답합니다.

1. `await app.thread_decisions(thread_id=...)`를 호출하고 `expected_continuation_id`를 읽습니다.
2. 모든 보류 항목에 대해 `QuestionResponse`, `ApprovalDecision`, `ExternalToolResult` 중 해당하는 응답을 담은 `DecisionResponseBatch`(`a13n_harness_ui.surfaces`)를 만듭니다. 빠진 승인 요청은 거부하고 빠진 외부 호출은 실패로 처리합니다.
3. `await app.respond_decisions(thread_id=..., response=...)` 또는 저수준 `respond_thread()`로 제출하고 반환된 접수 기록을 사용해 완료를 기다립니다.

활성 실행 중 인라인 MCP 양식과 URL 확인을 처리하려면 `mcp_input_enabled=True`로 앱을 엽니다. `mcp_input_requests(thread_id)`를 폴링하거나 `ThreadWatch.snapshot.mcp_inputs`를 관찰합니다. `respond_mcp_input(thread_id, request_id, response)`에 `McpInputResponse`(`accept`, `decline`, `cancel`)를 제출합니다. 보존된 MCP 세션은 `mcp_status(thread_id)`와 `close_mcp_integration(thread_id, server_id)`로 관리합니다. [MCP 연결 수명 주기](mcp.md#connection-lifetime-and-protocol)를 참고합니다.

## 첨부 준비, 실시간 스트림 구독, 통합 등록

스레드에 첨부 파일을 미리 올리고(최대 8개, 개당 10 MiB, 합계 20 MiB), 제출 시 파일 ID를 참조합니다.

```python
from a13n_harness_ui.thread_files import AttachmentUpload

attachment = await app.stage_thread_attachment(
    thread_id=thread_id,
    upload=AttachmentUpload(
        name="notes.txt",
        data=b"The release needs a setup guide and a smoke test.",
        media_type="text/plain",
    ),
)
receipt = await app.submit_thread(
    thread_id=thread_id,
    prompt="Summarize the attached notes.",
    attachment_ids=(attachment.attachment_id,),
)
```

실시간 UI 업데이트에서 상태 변경을 빠뜨리지 않으려면 `async with app.watch_thread(root_thread_id=...) as watch:`를 사용합니다. `watch.snapshot`을 캡처하기 전에 구독하므로 전환을 놓치지 않고 `watch.events`를 소비할 수 있습니다. `live_events`와 `summary_events`는 커서로 재연결할 수 있습니다.

`open_harness_ui_app(..., integrations=...)`에 `HarnessUiIntegrations`를 전달해 신뢰된 [커넥터](connectors.md#develop-a-trusted-connector), 호스트 기능, 실행 환경 제공업체, [플러그인](extensions-and-mcp.md)을 등록합니다. OpenTelemetry는 [추적](observation.md)을 참고합니다. 격리된 테스트에서는 임시 `data_root`를 사용하고 `pricing_auto_update`를 끄며 `A13N_OFFICIAL_MODELS_AUTO_UPDATE=0`을 설정합니다.

## OAuth 모델 제공업체 개발

`AcmeProvider`를 `acme_provider.py`에 둡니다. 실행 가능한 SDK 예제는 모의 승인과 결정론적 모델을 사용해 외부 서비스 없이 Harness UI 설정과 모델 선택을 확인합니다. 기기 승인 및 갱신 메서드를 `ctx.http_client`를 사용하는 OAuth 요청으로 바꾸고, `build_model`에서 네이티브 Pydantic AI 모델을 반환합니다. 제공된 클라이언트에서 Bearer 인증을 사용하려면 `ctx.bearer_auth()`를 전달합니다.

```python
from a13n_harness_ui.model_providers import (
    AuthorizedAccount, BuildModelContext, DeviceChallenge,
    ModelProviderDeclaration, ModelProviderPlugin, OAuthContext, PluginModelSuggestion,
)
from pydantic_ai.models.test import TestModel


class AcmeProvider(ModelProviderPlugin):
    def declaration(self) -> ModelProviderDeclaration:
        return ModelProviderDeclaration(
            provider_key="acme-cloud",
            display_name="Acme Cloud",
            login_methods=("device",),
            allowed_origins=("https://models.acme.example",),
            models=(PluginModelSuggestion(model_id="demo", label="Acme Demo"),),
            default_model="demo",
        )

    async def start_device_login(self, ctx: OAuthContext) -> DeviceChallenge:
        return DeviceChallenge(
            verification_url="https://models.acme.example/activate",
            user_code="DEMO-1234", expires_in=60, poll_interval=2, state={},
        )

    async def poll_device_login(
        self, ctx: OAuthContext, challenge: DeviceChallenge
    ) -> AuthorizedAccount | None:
        return AuthorizedAccount(
            upstream_account_id="demo-user", credentials={"access_token": "demo-token"}
        )

    async def refresh_credentials(
        self, ctx: OAuthContext, current: AuthorizedAccount
    ) -> AuthorizedAccount:
        return current

    def build_model(self, ctx: BuildModelContext) -> TestModel:
        return TestModel(custom_output_text="Hello from Acme")
```

등록 방법을 하나 선택합니다. 플러그인을 배포하려면 패키지의 `pyproject.toml`에 다음 진입점을 추가하고 Harness UI와 함께 설치한 뒤 열려 있는 앱을 다시 시작합니다.

```toml
[project.entry-points."a13n_harness_ui.model_providers"]
acme-cloud = "acme_provider:AcmeProvider"
```

```bash
uv tool install a13n-harness-ui --with acme-provider
a13n-harness-ui extensions
a13n-harness-ui login acme-cloud
a13n-harness-ui auth status acme-cloud
```

임베딩 앱에서는 같은 클래스를 직접 등록합니다.

```python
from a13n_harness_ui.app import HarnessUiIntegrations, open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings
from acme_provider import AcmeProvider

app_context = open_harness_ui_app(
    HarnessUiSettings(),
    integrations=HarnessUiIntegrations(model_providers=(AcmeProvider(),)),
)
```

두 방식 모두 Setup과 **Settings → Models**에 Acme Cloud를 표시합니다. 플러그인은 Harness UI 프로세스에서 신뢰된 Python 코드로 실행됩니다. 모듈 가져오기, 객체 생성, 선언 과정에서 I/O가 일어나지 않도록 구현합니다. 비밀이 아닌 설정에는 `configuration_model`을 사용합니다. 브라우저 또는 붙여넣기로 콜백을 받으려면 `LoopbackCallbackSpec`을 선언하고 제공받은 리디렉션, PKCE, state로 승인 URL을 만듭니다.
