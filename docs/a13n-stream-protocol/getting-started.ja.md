---
title: Stream Protocol クイックスタート
sidebarTitle: クイックスタート
description: Python で Harness の実行ストリームを型付きの AG-UI イベントに変換し、テキストの差分、ツール呼び出し、実行の最終結果を確認します。
---

この例では、テストモデルで Harness を動かし、イベントごとに JSON オブジェクトを 1 行ずつ出力します。どこまでが実行側の役割で、どこからがアプリケーション側の保存や配信の役割なのかを確認できます。必要なのは Python 3.13 と `uv` です。モデルの認証情報は不要です。

## ソースチェックアウトを準備する

リポジトリをクローンし、ロックファイルに従って Stream Protocol の依存関係をインストールします。

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-stream-protocol
```

以降の手順はこのディレクトリで実行します。既存のアプリケーションに組み込む場合は、公開済みの `a13n-stream-protocol` パッケージをインストールし、そのリリースのドキュメントに従ってください。パッケージは対応する Harness のバージョンに固定されています。

## 1 回の実行をイベントに変換する

次のコードを `stream_example.py` として保存します。

```python
import asyncio

from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent
from a13n_stream_protocol import HarnessAguiObserver
from ag_ui.core import Event
from pydantic import TypeAdapter
from pydantic_ai.models.test import TestModel


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=TestModel(custom_output_text="Hello from the stream"),
    )
    observer = HarnessAguiObserver()
    adapter = TypeAdapter(Event)
    terminal = None

    # This example has no children: every item belongs to the same Run.
    async with executable.stream("Say hello") as stream:
        async for item in stream:
            for event in observer.observe(item):
                print(adapter.dump_json(event, by_alias=True).decode())
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None
    assert terminal.output_or_raise() == "Hello from the stream"
    assert observer.snapshot()


if __name__ == "__main__":
    asyncio.run(main())
```

実行します。

```console
uv run python stream_example.py
```

アサーションをすべて通過すると、プログラムは終了します。出力で `RUN_STARTED`、`Hello from the stream` を含むテキスト、`RUN_FINISHED` を探してください。あわせて公開の CUSTOM 観測イベントも出力されます。ID とタイムスタンプは実行ごとに異なります。

ループ内の処理は次の 3 ステップです。

1. `executable.stream()` がエージェントを実行し、Harness が公開する項目を順に返します。コンテキストマネージャーが、そのスコープ内の後処理を担います。
2. `observer.observe(item)` が 1 つの項目を、0 個以上の型付き AG-UI イベントに変換します。
3. `dump_json(..., by_alias=True)` が `messageId` など、通信時のフィールド名で出力します。この例の出力処理は、Host での保存や送信に置き換えられます。

出力は JSON Lines 形式です。SSE エンドポイントでは、各イベントに SSE 用のフレーミングを加えます。

## 子の実行や複数の並行実行を扱う

ルートのストリームがインラインで動く子の観測データも転送する場合は、`HarnessAguiStreamObserver` に切り替えます。このオブザーバーはルートのストリーム内で子ごとの出力を追跡します。独立して実行されるルートや非同期の子の実行（Run）には、それぞれ専用のオブザーバーを用意してください。同じスレッドで別の実行を開始する場合も同様です。

処理の委譲を追加するときは、[ストリームオブザーバーの例](events.md#observe-a-harness-run)に従ってください。このクイックスタートのオブザーバーは 1 回の実行専用で、別の実行の観測データは拒否します。

## 配信方法と復旧範囲を決める

実際に組み込むときは、出力処理を Host の永続化・配信処理に置き換えます。新しいバッチはそれぞれ 1 回だけ配信し、再接続した受信側がどこまで復旧できるかを決めます。

| 受信側の要件                         | Host 側の設定                                                                                            |
| ------------------------------------ | -------------------------------------------------------------------------------------------------------- |
| ライブイベントを別の場所に保存する   | `retain_events=False` を設定し、`observe()` が返すバッチを永続化します                                   |
| 同一プロセス内でイベントを確認する   | デフォルトのイベント履歴を保持し、`snapshot()` で読み取ります                                            |
| メッセージとツール呼び出しを復元する | `DisplayFold` を使い、[表示チェックポイント](replay.md#restore-a-compact-display-checkpoint)を保存します |

配信経路では、永続的な ID、配信順序、保持方針、履歴の再生からライブ配信へ切り替える境界を定めます。配信に欠落があったことをクライアントにどう伝えるかも決めておきます。公開範囲のポリシーは配信前に適用します。こうした設計はアプリケーション側が担い、Stream Protocol はイベント変換と表示用の状態を提供します。

## 次のステップ

[イベントとプロセッサー](events.md)を参照して、ライブストリームを接続し、コンテンツをフィルタリングします。[再生と復旧](replay.md)では、途中まで届いたメッセージを復元し、配信が途切れなかった場合と最終内容が一致することを確認できます。
