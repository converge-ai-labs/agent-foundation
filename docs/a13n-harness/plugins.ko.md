---
title: 플러그인과 확장
description: Python 진입점 또는 런타임 디렉터리에서 발견하는 실행 미들웨어 플러그인, 패키지로 배포하는 실행 환경 제공자, 생명주기 훅으로 Harness를 확장합니다.
---

커스터마이징하려는 계층에 맞는 확장 지점을 선택하세요.

| 목표                                      | 확장 지점                     | 연결 방법                                          |
| ----------------------------------------- | ----------------------------- | -------------------------------------------------- |
| 실행 전체 감싸기(감사, 메트릭, 입출력 훅) | Harness 미들웨어 플러그인     | `build(plugins=...)` 또는 활성화한 플러그인 팩터리 |
| 도구, 지시, 에이전트 루프 훅 추가         | [Capability](capabilities.md) | `AgentSpec` 또는 `build(capabilities=...)`         |
| 처음 사용할 때 실행 환경 대상 준비        | `EnvironmentSource`           | `run(environment=...)` 또는 `EnvironmentMount`     |
| 여러 마운트의 리소스 설정 및 해제         | `EnvironmentRunExtension`     | `create_environment_runtime(extensions=...)`       |
| 사용자 정의 샌드박스 백엔드 패키징        | 제공자 플러그인               | Python 진입점과 제공자 타입                        |

## Harness 미들웨어

`AbstractHarnessPlugin`을 상속하고 `wrap_run()`을 재정의해 실행 전후를 감싸고 상태를 관찰하거나 동작을 변환합니다.

```python title="plugin_demo.py"
import asyncio
from typing import Any

from pydantic_ai.models.function import FunctionModel

from a13n_harness import AbstractHarnessPlugin, AgentSpec, HarnessBuilder, HarnessRunResult
from a13n_harness.events import HarnessExtensionEvent
from a13n_harness.plugins import PluginRunExchange, PluginRunNext


class AuditPlugin(AbstractHarnessPlugin):
    def __init__(self, plugin_id: str) -> None:
        self._plugin_id = plugin_id

    @property
    def plugin_id(self) -> str:
        return self._plugin_id

    async def wrap_run(
        self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]
    ) -> HarnessRunResult[Any]:
        await exchange.context.events.emit(
            HarnessExtensionEvent(kind="diagnostic", payload={"phase": "before"})
        )
        result = await call_next(exchange)
        await exchange.context.events.emit(
            HarnessExtensionEvent(kind="diagnostic", payload={"phase": "after"})
        )
        return result


async def respond(messages, info):
    del messages, info
    yield "Plugin example completed."


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
        plugins=(AuditPlugin("audit-primary"),),
    )
    result = await executable.run("Run the example.")
    print(result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

### 플러그인 생명주기

플러그인은 불변 설정으로 생성되므로 인스턴스 하나로 여러 실행을 동시에 안전하게 처리할 수 있습니다. 플러그인은 `get_capabilities()`를 통해 Capability를 제공할 수도 있습니다. Harness는 여기에 `AgentSpec`과 빌더의 Capability를 조합합니다.

## 플러그인 팩터리 배포

Service나 Harness UI 같은 호스트에서 플러그인을 찾을 수 있도록 `pyproject.toml`의 `a13n_harness.plugins` 진입점 그룹에 인수가 없는 `HarnessPluginFactory` 서브클래스를 등록합니다.

```toml
[project.entry-points."a13n_harness.plugins"]
"acme.audit" = "acme_plugins:AuditPluginFactory"
```

패키지를 설치한 뒤 호스트 설정에서 팩터리 키를 선택합니다. 예를 들어 Service의 `plugins.keys` 또는 [Harness UI 플러그인 리소스](../a13n-harness-ui/extensions-and-mcp.md)를 사용하세요. Harness를 직접 내장할 때는 명시적 카탈로그를 사용합니다.

```python
from a13n_harness.plugin_factories import (
    HarnessPluginFactoryContext,
    build_harness_plugin_factory_catalog,
)

key = "acme.audit"
catalog = build_harness_plugin_factory_catalog(plugin_keys=(key,))
accepted = catalog.validate_configuration(key, {"mode": "metadata"})
source = catalog.plugin_source(
    HarnessPluginFactoryContext(
        plugin_key=key, plugin_id="audit-primary", configuration=accepted, extensions={}
    )
)
```

`AgentDefinition`을 생성하거나 `AgentSpec`을 넣어 `HarnessBuilder.build()`를 호출할 때 `plugins=(source,)`를 전달하세요. 빌드마다 이 소스에서 새 플러그인을 만듭니다. 이전 빌더 수준의 플러그인 파일이나 환경 설정에서 이전한다면 애플리케이션에서 기존 설정을 읽어 동일한 소스를 명시적으로 구성합니다.

## 제공자 플러그인

사용자 정의 실행 환경 백엔드는 `EnvironmentProvider` 규약을 구현하고 Python 진입점으로 배포합니다. 호스트에서 같은 방식으로 백엔드를 찾아 설정할 수 있습니다. 패키징 규약과 예제는 [제공자 카탈로그와 플러그인](../environments/provider-plugins.md)을 참고하세요.
