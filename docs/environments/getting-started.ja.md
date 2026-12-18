---
title: 実行環境のクイックスタート
sidebarTitle: クイックスタート
description: Python から Direct Local のワークスペースを開き、共通の EnvironmentExecution インターフェースでファイルを読み書きして、リソースを確実に解放します。
---

この例では、Direct Local を使って一時ディレクトリを操作します。必要なのは Python 3.13 と `uv` です。モデル、デーモン、Docker、クラウドアカウントは不要です。

## チェックアウトからインストールする

リポジトリをクローンし、ロックファイルに従って Harness をインストールします。チェックアウト済みなら、リポジトリのルートで最後のコマンドだけを実行してください。

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-harness
```

実行用の API は `a13n-harness` に含まれます。各社の SDK は `docker`、`e2b`、`modal` の extras で追加できます。ローカルで動かすこの例では不要です。

## ファイルを読み書きするサンプルを動かす

1. 次のプログラムを、リポジトリのルートに `environment_example.py` として保存します。
2. `uv run python environment_example.py` を実行します。
3. `Hello from Environment` が表示され、正常終了することを確認します。

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL


async def main() -> None:
    with TemporaryDirectory(prefix="a13n-workspace-") as temporary:
        workspace = Path(temporary).resolve()
        connector = DIRECT_LOCAL.execution_connector(
            {"root": {"path": str(workspace)}},
            environment_id="env-example",
        )
        async with await connector.open() as execution:
            files = execution.operations.files
            assert files is not None
            await files.write_text("/hello.txt", "Hello from Environment", mode="upsert")
            assert (await files.read_text("/hello.txt")).text == "Hello from Environment"
            print("Hello from Environment")
        assert (workspace / "hello.txt").is_file()
        assert connector.state is None


asyncio.run(main())
```

処理の流れは次のとおりです。

1. `TemporaryDirectory` がホスト側にディレクトリを作成します。コネクターはこのディレクトリを記述するだけで、この時点では I/O を行いません。
2. `await connector.open()` で操作可能な実行を開きます。ファイル操作インターフェースは、論理パス `/hello.txt` を `workspace / "hello.txt"` に対応付けます。
3. 非同期コンテキストを抜けると実行が閉じます。直後の `assert` でファイルが残っていることを確認し、外側の `TemporaryDirectory` ブロックを抜けると一時ディレクトリごと削除されます。

Direct Local はホスト OS のアカウントで動作し、論理パスをワークスペースのディレクトリ内に対応付けます。OS レベルで分離されたサンドボックスが必要なら、[バックエンドの選び方](index.md#choose-a-backend)を参照してください。

## コネクターを Harness で使う

このワークスペースをエージェントに公開するには、[Harness にソースを渡すサンプル](../a13n-harness/environments.md#supply-a-source)を参照してください。このサンプルでは、ホスト側で管理する `PreparedSource` を渡し、ファイル操作ツール用に `DynamicEnvironmentCapability` を有効にします。

必要なオブジェクトを定義済みの非同期アプリケーションでは、実行時にソースを渡します。

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

実行が終わるまで、対象のディレクトリを維持してください。上の例なら `TemporaryDirectory` ブロック内でエージェントを実行します。Harness は最初の操作時に新たな実行を開き、その Run の終了時に閉じます。モデルが呼び出すツールは、ケイパビリティが提供します。

ファイル API は[操作](operations.md)、実行先の再利用は[ライフサイクルと状態](lifecycle.md)、エージェントでの詳しい使い方は [Harness との連携](../a13n-harness/environments.md)を参照してください。
