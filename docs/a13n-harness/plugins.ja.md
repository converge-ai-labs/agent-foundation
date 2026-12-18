---
title: プラグインと拡張
description: Python のエントリーポイントやランタイムディレクトリから検出できるミドルウェアプラグイン、環境プロバイダー、ライフサイクルフックで Harness を拡張します。
---

カスタマイズする層に合った拡張ポイントを選びます。

| 目的                                                   | 拡張ポイント                   | 追加方法                                                    |
| ------------------------------------------------------ | ------------------------------ | ----------------------------------------------------------- |
| 実行全体をラップする（監査、メトリクス、入出力フック） | Harness ミドルウェアプラグイン | `build(plugins=...)` または有効化したプラグインファクトリー |
| ツール、指示、エージェントループのフックを追加する     | [Capability](capabilities.md)  | `AgentSpec` または `build(capabilities=...)`                |
| 環境のターゲットを初回利用時に準備する                 | `EnvironmentSource`            | `run(environment=...)` または `EnvironmentMount`            |
| 複数のマウントにまたがるリソースを準備・後処理する     | `EnvironmentRunExtension`      | `create_environment_runtime(extensions=...)`                |
| 独自のサンドボックスバックエンドをパッケージ化する     | プロバイダープラグイン         | Python エントリーポイントとプロバイダータイプ               |

## Harness ミドルウェア

実行の前後に観測や変換を行うには、`AbstractHarnessPlugin` を継承して `wrap_run()` をオーバーライドします。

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

### プラグインのライフサイクル

プラグインは不変の構成から生成するため、一つのインスタンスを複数の実行で安全に共有できます。また、`get_capabilities()` で Capability を追加できます。Harness はそれらを `AgentSpec` やビルダー側の Capability と組み合わせます。

## プラグインファクトリーを公開する

Service や Harness UI などのホストがプラグインを検出できるようにするには、引数を取らない `HarnessPluginFactory` のサブクラスを `pyproject.toml` の `a13n_harness.plugins` エントリーポイントグループに登録します。

```toml
[project.entry-points."a13n_harness.plugins"]
"acme.audit" = "acme_plugins:AuditPluginFactory"
```

パッケージをインストールしたら、ホストの設定でファクトリーキーを選びます。たとえば Service では `plugins.keys`、Harness UI では [プラグインリソース](../a13n-harness-ui/extensions-and-mcp.md)を使います。Harness を直接組み込む場合は、明示的にカタログを使います。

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

`AgentDefinition` を構築するか、`AgentSpec` を渡して `HarnessBuilder.build()` を呼び出すときに `plugins=(source,)` を指定します。ビルドごとに、そのソースから新しいプラグインが作成されます。以前のビルダー用プラグインファイルや環境設定から移行する場合は、アプリケーション側で設定を読み込み、同じソースを明示的に構築してください。

## プロバイダープラグイン

独自の環境バックエンドは `EnvironmentProvider` の契約を実装し、Python のエントリーポイントとして公開します。これによりホストは共通の方法で検出・設定できます。パッケージ化の契約とサンプルは[プロバイダーカタログとプラグイン](../environments/provider-plugins.md)を参照してください。
