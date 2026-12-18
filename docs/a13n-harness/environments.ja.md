---
title: 実行環境
description: Harness の実行にサンドボックス化されたワークスペースをマウントし、ファイル操作とシェル実行の権限に上限を設け、ローカルやクラウドのバックグラウンドプロセスを管理します。
---

`DynamicEnvironmentCapability` は、ホストが提供する `EnvironmentSource` を使って、ファイル操作、シェル実行、オプションのデスクトップ操作をエージェントに公開します。Harness は各ソースを最初に使うときに開き、マウントの権限上限を適用します。実行（Run）が終了すると実行用リソースを切り離します。接続先の作成と破棄はホストが管理します。

## ソースを渡す

`EnvironmentSource` を実装し、`async def ensure_ready()` から `EnvironmentConnector` を返すようにします。このソースを `run(environment=...)` に渡します。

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
from pydantic_ai.models.test import TestModel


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


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=TestModel(),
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

## マウント、パス、権限上限

`environment=source` を渡すと `/workspace` にマウントできます。複数のディレクトリを組み合わせ、許可する操作を制限するには、`EnvironmentMount` を使ったマッピングを `environments=` に渡します。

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

- **マウントのルーティング：** デフォルトのマウントは `/workspace`、名前付きのマウントは `/environment/{name}` に割り当てられます。`mount_path` で変更できます。
- **組み込みの権限セット：** `FILE_READ_ACTIONS` は `view`、`ls`、`glob`、`grep` を許可します。`FILE_ACTIONS` はさらに `write`、`edit`、`multi_edit`、`mkdir`、`move`、`copy`、`delete` を許可します。デフォルトの `FILE_EXECUTION_ACTIONS` では、`shell_exec` とプロセス制御が加わります。デスクトップ操作ツールの `COMPUTER_ACTIONS` は明示的に有効にします。
- **OS の境界：** 権限上限は、モデルから呼び出せる環境操作を制限します。OS レベルのサンドボックス化は、選んだバックエンド（[Envd の分離機能](../a13n-envd/isolation.md)、Docker、[クラウドサンドボックス](../environments/index.md)）が担います。

## シェルプロセスの制御と状態の管理

- **フォアグラウンドとバックグラウンドのシェル実行：** `shell_exec` は `ToolExecutionConfig.foreground_wait_seconds`（デフォルトは5秒）まで待機し、完了した処理の出力か、実行中のプロセスのハンドルを返します。ホストが `ToolExecutionRuntime` を提供する場合は `exec-*`、実行内でのみ有効な場合は `process-*` です。エージェントは `shell_info`、`shell_wait`（`next_offset` を明示）、`shell_input`、`shell_signal` で、その後の状態確認や操作を行います。
- **ホスト側の状態のライフサイクル：** コネクターを返す前に、正式な `EnvironmentState` をホストのストアに永続化してください（[ライフサイクルと状態](../environments/lifecycle.md)を参照）。実行を終了しても、接続先のコンテナやディレクトリは残ります。
