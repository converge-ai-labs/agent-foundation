---
title: 运行环境
description: 为 Harness 运行挂载沙箱工作区，强制执行文件与 Shell 权限上限，并跨本地与云目标管理后台进程。
---

`DynamicEnvironmentCapability` 为智能体提供由宿主 `EnvironmentSource` 驱动的文件、Shell 与可选桌面工具。Harness 在首次使用时按需打开环境、执行挂载权限上限，并在 Run 结束时释放执行资源，而底层目标的创建与销毁由宿主负责。

## 提供环境来源

实现 `EnvironmentSource`（在 `async def ensure_ready()` 中返回 `EnvironmentConnector`），并传给 `run(environment=...)`。下面用离线模型调用 `view`，从 `workspace` 读取 `message.txt`：

```python title="environment_demo.py"
import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration
from a13n_harness.environment.execution import EnvironmentConnector
from a13n_harness.environment.models import EnvironmentDescriptor, EnvironmentState
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel


@dataclass(frozen=True)
class PreparedSource:
    connector: EnvironmentConnector

    @property
    def provider_key(self) -> str:
        return self.connector.provider_key

    @property
    def environment_id(self) -> str:
        return self.connector.environment_id

    @property
    def descriptor(self) -> EnvironmentDescriptor:
        return self.connector.descriptor

    @property
    def state(self) -> EnvironmentState | None:
        return self.connector.state

    async def ensure_ready(self) -> EnvironmentConnector:
        return self.connector


async def read_message(messages, info):
    for part in messages[-1].parts:
        if isinstance(part, ToolReturnPart):
            yield part.content["content"]
            return
    yield {0: DeltaToolCall(name="view", json_args='{"alias":"workspace","file_path":"message.txt"}')}


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=read_message),
        capabilities=(DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),),
    )
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        (root / "message.txt").write_text("Hello from the workspace.\n", encoding="utf-8")
        connector = DIRECT_LOCAL.execution_connector(
            {"root": {"path": str(root)}}, environment_id="env-workspace"
        )
        result = await executable.run("Read message.txt.", environment=PreparedSource(connector))
        print(result.output_or_raise())


asyncio.run(main())
```

## 多挂载、路径路由与权限上限

传入 `environment=source` 即可将该环境设为默认挂载，别名为 `workspace`。要组合多个目录并限制操作权限，可通过 `environments=` 传入带有 `EnvironmentMount` 的映射：

```python
from a13n_harness import EnvironmentMount
from a13n_harness.environment import FILE_READ_ACTIONS, EnvironmentPermissionSet

result = await executable.run(
    "Build output from reference data",
    environments={
        "build": build_source,
        "data": EnvironmentMount(
            data_source,
            permission_ceiling=EnvironmentPermissionSet(operations=FILE_READ_ACTIONS),
            working_directory="/reference",
        ),
    },
    default_environment="build",
)
```

- **选择挂载：** `view(alias="data", file_path="rates.csv")` 读取 `data` 上的 `/reference/rates.csv`。省略 `alias` 时使用默认挂载（本例中为 `build`）。多挂载且未指定默认项时，每次调用都需要提供别名。
- **路径和工作目录：** 相对路径从所选挂载的 `working_directory` 开始解析。绝对路径和 Shell 的 `cwd` 也指向同一目标。按 `path_style` 书写路径，例如 POSIX 的 `/srv/data`、Windows 的 `C:/work` 或 `//server/share/work`。远程环境可能要到首次连接时才能提供这些信息。
- **跨挂载复制：** 为 `copy` 的每对路径分别指定来源和目标，例如 `{"src_alias":"data","src":"rates.csv","dst_alias":"build","dst":"input.csv"}`。`move` 仅在同一挂载内移动文件。
- **内置权限集：** `FILE_READ_ACTIONS`（`view`、`ls`、`glob`、`grep`）、`FILE_ACTIONS`（增加 `write`、`edit`、`multi_edit`、`mkdir`、`move`、`copy`、`delete`）、`FILE_EXECUTION_ACTIONS`（默认，增加 `shell_exec` 与进程控制）以及 `COMPUTER_ACTIONS`（桌面工具，需显式开启）。
- **系统隔离边界：** 权限上限仅约束模型可调用的环境操作；操作系统级隔离由所选后端提供（见 [Envd 隔离](../a13n-envd/isolation.md)、Docker 或[云沙箱](../environments/index.md)）。

在宿主代码中，用 `EnvironmentFileRef(alias="data", path="/reference/rates.csv")` 保存文件地址。已进入 `BoundEnvironment` 后，可先选择挂载，再在该挂载内读取文件：

```python
from a13n_harness.environment import EnvironmentFileRef

ref = EnvironmentFileRef(alias="data", path="/reference/rates.csv")
source = env.select_files(ref.path, alias=ref.alias)
async with env.open_files(source) as files:
    result = await files.read_text(ref.path)
await env.copy_files(source, env.select_files("input.csv", alias="build"))
```

## Shell 进程控制与状态归属

- **前后台 Shell：** `shell_exec` 默认前台等待 `ToolExecutionConfig.foreground_wait_seconds`（5 秒），超时未结束则返回活跃句柄（带宿主 `ToolExecutionRuntime` 时为 `exec-*`，否则为本轮 `process-*`），供模型通过 `shell_info`、`shell_wait`（显式传入 `next_offset`）、`shell_input` 与 `shell_signal` 继续跟进。
- **宿主状态生命周期：** 返回连接器前请在宿主存储中持久化权威 `EnvironmentState`（见[生命周期与状态](../environments/lifecycle.md)）；关闭 Run 不会销毁底层容器或目录。
