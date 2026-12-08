---
title: 插件与扩展
description: 通过运行中间件插件、环境提供方插件和生命周期钩子扩展 Harness，支持 Python Entry Points 与运行时目录发现。
---

按需定制的层次选择合适的扩展点：

| 目标                                     | 扩展点                    | 挂载方式                                     |
| ---------------------------------------- | ------------------------- | -------------------------------------------- |
| 包裹完整运行（审计、指标、输入输出钩子） | Harness 中间件插件        | `build(plugins=...)` 或已启用的插件工厂      |
| 添加工具、指令或智能体循环钩子           | [能力](capabilities.md)   | `AgentSpec` 或 `build(capabilities=...)`     |
| 在首次使用时准备环境目标                 | `EnvironmentSource`       | `run(environment=...)` 或 `EnvironmentMount` |
| 跨挂载点准备与清理资源                   | `EnvironmentRunExtension` | `create_environment_runtime(extensions=...)` |
| 封装自定义沙箱后端                       | 提供方插件                | Python Entry Point + 提供方类型              |

## Harness 中间件

继承 `AbstractHarnessPlugin` 并重写 `wrap_run()`，在运行前后观测或改写执行：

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

### 插件生命周期

插件以不可变配置构造，单个实例可安全服务于并发运行。插件还可以通过 `get_capabilities()` 贡献能力，Harness 会将其与 `AgentSpec` 和构建器能力统一组合。

## 发布插件工厂

若要让 Service 或 Harness UI 等宿主发现插件，在 `pyproject.toml` 的 `a13n_harness.plugins` 入口组中注册可无参构造的 `HarnessPluginFactory` 子类：

```toml
[project.entry-points."a13n_harness.plugins"]
"acme.audit" = "acme_plugins:AuditPluginFactory"
```

安装扩展包后，在宿主配置中选择工厂键，例如 Service 的 `plugins.keys` 或 [Harness UI 插件资源](../a13n-harness-ui/extensions-and-mcp.md)。直接嵌入 Harness 时，用工厂目录显式选择插件：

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

构造 `AgentDefinition` 时传入 `plugins=(source,)`，也可在用 `AgentSpec` 调用 `HarnessBuilder.build()` 时传入同一参数。每次构建都会从该来源创建新的插件实例。如果此前由构建器读取插件文件或环境变量，迁移时改由应用读取配置，再按上述方式构造插件来源。

## 提供方插件

自定义环境后端实现 `EnvironmentProvider` 契约并通过 Python Entry Point 发布，供宿主统一发现与配置。打包契约与示例见[提供方目录与插件](../environments/provider-plugins.md)。
