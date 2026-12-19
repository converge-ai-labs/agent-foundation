---
title: Harness アプリケーションのテスト
sidebarTitle: テスト
description: FunctionModel、TestModel、三段階の環境検証を使って、Harness エージェントの高速で再現可能な単体テストと統合テストを作成します。
---

まず、回答を返す、保存済みスレッドを復元する、ストリームを読み取る、という三つの高速なオフラインテストを用意します。続いてツール、環境、プラグインの個別テストを追加します。決定的に動作するモデルを使うと、ネットワーク用の認証情報がなくても結果を再現できます。

## `FunctionModel` で基本のオフラインテストを書く

開発用の依存関係を `uv sync --locked --package a13n-harness --group dev` でインストールし、`test_agent.py` を保存して `uv run python -m pytest -q test_agent.py` を実行します。

```python title="test_agent.py"
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent, HarnessState
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turns = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turns}"


def build_agent():
    return HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )


async def test_agent_returns_expected_output() -> None:
    result = await build_agent().run("First turn")
    assert result.output_or_raise() == "turn-1"
    assert result.state is not None


async def test_saved_state_resumes_a_rebuilt_agent(tmp_path: Path) -> None:
    first = await build_agent().run("First turn")
    assert first.state is not None
    checkpoint = tmp_path / "thread.json"
    checkpoint.write_text(first.state.model_dump_json(), encoding="utf-8")

    restored = HarnessState.model_validate_json(checkpoint.read_text(encoding="utf-8"))
    second = await build_agent().run("Second turn", previous_state=restored)

    assert second.output_or_raise() == "turn-2"
    assert second.thread_id == first.thread_id and second.run_id != first.run_id


async def test_stream_delivers_a_terminal_result() -> None:
    terminal = None
    async with build_agent().stream("First turn") as stream:
        async for item in stream:
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None and terminal.output_or_raise() == "turn-1"
```

Harness はストリーミングでモデルにリクエストを送るため、必ず `FunctionModel(stream_function=...)` を渡します。[ツールと依存関係](tools-and-dependencies.md)の例のように、`str` のチャンクまたは `DeltaToolCalls` を yield します。ホストが実際に使うチェックポイントの保存と読み込みもテストし、失敗やキャンセルで最後にコミットしたチェックポイントが保持されることを確認します。さらに、`async with executable.stream(...)` の内側で読み取り側が早期終了する場合も検証します。

## Capability、プロンプトのプレフィックス、バインディングを検証する

- **プロンプトのプレフィックスが安定すること:** Capability がモデル向けメッセージを変換する場合、ツール呼び出しの後に最終回答を返す複数ステップのテストを行います。最初のリクエストのメッセージ列が、二番目のリクエストの同じ長さの先頭部分と一致し、正式な履歴にも残ることを検証します。これにより、プロバイダーのプロンプトキャッシュを維持できます。
- **定義時と実行時の権限の分離:** 静的な指示とツールは実行オブジェクトに組み込み、リクエストごとの依存オブジェクトは新しい `RunBindings` で渡します。[ツールと依存関係](tools-and-dependencies.md#supply-a-live-application-dependency)を参照し、モデルに公開されるスキーマと、ポリシーが拒否する経路の両方を検証します。
- **インストール済みプラグイン:** 独立した仮想環境にパッケージをインストールして、エントリーポイントから検出できることをテストします。[`examples/plugins`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins) を参照してください。

## 環境を三段階で検証し、実環境の簡易テストを一つ残す

確認したい契約を検証できる範囲で、最も軽いテストを選びます。

| 段階           | 構成                                                     | 検証項目                                           |
| -------------- | -------------------------------------------------------- | -------------------------------------------------- |
| 単体           | 型付きの環境インターフェースや依存オブジェクトのフェイク | 引数、戻り値、ポリシー、エラー                     |
| ローカル統合   | Direct Local と `tmp_path`                               | 実際のファイル・プロセス操作と後処理               |
| 分離境界の統合 | Local Envd デーモン（`make local-envd-test`）            | EIP のネゴシエーション、分離、ライフサイクル、復旧 |

デーモンのテストと、実プロバイダーを使って型付きの出力スキーマや不変条件を確認する任意実行のスモークテスト一つは、既定のオフラインテストから分離します。詳しいパターンは [`examples/agent-app/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app/tests) と [`packages/a13n-harness/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/packages/a13n-harness/tests) を参照してください。
