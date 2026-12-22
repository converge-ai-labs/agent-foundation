---
title: Harness クイックスタート
sidebarTitle: クイックスタート
description: 型安全な Python エージェントをオフラインで動かすところから、トークンイベントのストリーミング、複数ターンにわたるスレッド状態の管理、外部モデルプロバイダーへの接続までを試します。
---

API キーなしで動く **Harness** エージェントを作ります。まずはオフラインで実行し、次に複数ターンの状態管理、リアルタイムのストリーミング、実際の LLM プロバイダーへの接続を追加します。

## 前提条件

Python 3.13 以降を使い、[`uv`](https://docs.astral.sh/uv/) のプロジェクトまたは有効化した仮想環境に PyPI から Harness をインストールします。

```bash tab="uv"
uv add a13n-harness
```

```bash tab="pip"
pip install a13n-harness
```

pip でインストールした場合、以降の例では `uv run python app.py` の代わりに `python app.py` を実行します。

> [!NOTE]
> ソースから実行する場合は、Git でリポジトリをクローンし、ワークスペースを同期します。
>
> ```bash
> git clone https://github.com/converge-ai-labs/agent-foundation.git
> cd agent-foundation
> uv sync --locked --package a13n-harness
> ```

## オフラインでエージェントを実行し、同じスレッドで続ける

`app.py` として保存し、`uv run python app.py` を実行します。

```python title="app.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
    del messages, info
    yield "Hello from Harness!"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(instructions="You are a helpful assistant."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("First turn")
    second = await executable.run("Second turn", previous_state=first.state)
    assert second.thread_id == first.thread_id and second.run_id != first.run_id
    print(second.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

| 項目                          | 役割                                                                              |
| ----------------------------- | --------------------------------------------------------------------------------- |
| `AgentSpec`                   | プロンプト、モデルルート、上限、シリアライズ可能な Capability を宣言します。      |
| `HarnessBuilder().build(...)` | `AgentSpec`、`output_type`、Capability から再利用可能なエージェントを構築します。 |
| `executable.run(...)`         | 論理的な実行（Run）を1回行い、`HarnessRunResult` を返します。                     |
| `result.state`                | `previous_state=` に渡して引き継げる `HarnessState` のチェックポイントです。      |

## イベントをリアルタイムで受け取る

`async with executable.stream(...) as stream:` を使うと、届いたトークンを順次表示しながら、リソースの後処理も確実に行えます。

```python
from a13n_harness import HarnessEvent, HarnessRunResultEvent
from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

async with executable.stream("Stream a greeting") as stream:
    async for item in stream:
        if isinstance(item, HarnessRunResultEvent):
            item.result.raise_for_status()
        elif isinstance(item, HarnessEvent):
            ev = item.event
            if isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                print(ev.part.content, end="", flush=True)
            elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                print(ev.delta.content_delta, end="", flush=True)
```

## 実際のモデルに切り替え、Capability を追加する

ビルダーの `model=` を省き、`AgentSpec` に `model` を設定します。必要な機能を[Capability](capabilities.md)として組み込みます。

```python
import os
from a13n_harness.capabilities import RuntimeContextCapability, WorkingStateCapability

executable = HarnessBuilder().build(
    AgentSpec(
        model=os.environ["HARNESS_MODEL"],
        instructions="Provide concise, actionable answers.",
    ),
    output_type=str,
    capabilities=(RuntimeContextCapability(), WorkingStateCapability()),
)
```

```bash
export OPENAI_API_KEY="sk-..."
export HARNESS_MODEL="openai-responses:gpt-5"
uv run python app.py
```

## 次に読むページ

- [エージェントと実行](agents-and-runs.md) — `RunBindings`、ステアリング、上限、再試行
- [ツールと依存関係](tools-and-dependencies.md) — 独自の Python ツールとリクエスト単位の依存関係
- [状態と再開](state-and-resume.md) — JSON チェックポイントの永続化、分岐、人の判断を挟んだ再開
- [実行環境](environments.md) — サンドボックス内で使えるファイル、シェル、デスクトップの各ツール
