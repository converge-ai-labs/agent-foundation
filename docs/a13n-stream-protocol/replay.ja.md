---
title: リプレイと復旧
description: ストリーミング中にコンパクトな表示チェックポイントを保存し、再接続したクライアントで AG-UI の表示状態を再現して受信を再開します。
---

ターンの途中でストリームのコンシューマーが再起動しても、チェックポイントがあればメッセージの続きをその位置から表示できます。表示内容とその解析状態を同じ位置で保存し、その直後からのデータを欠けなく渡します。ここでは表示の復元、ソース履歴のリプレイ、エージェントの実行の復旧との関係を説明します。

## 復旧方法を選ぶ

ホストが保持しているデータに合わせて方法を選びます。

| 保存済みデータ                                 | API                                                              | 結果                                             |
| ---------------------------------------------- | ---------------------------------------------------------------- | ------------------------------------------------ |
| 表示項目と再開情報                             | `DisplayFold.restore(snapshot)`                                  | メッセージ、ツール呼び出し、解析状態を復元       |
| オブザーバーの再開情報                         | `HarnessAguiStreamObserver.restore(continuation, processor=...)` | 同じルートストリームの変換を続行                 |
| Harness のソース履歴の先頭からの正確な有限区間 | `await observer.resume(history)`                                 | ソースの観測データをリプレイして変換状態を再構築 |
| `HarnessState`                                 | Harness で新しい Run を開始                                      | エージェントの実行を続行                         |

チェックポイントは、続きのデータを選び出すためのホスト側の位置と一緒に保存します。欠落や重複を避けるため、その位置の次の項目から再開します。再構築時には Harness と Stream Protocol のリリースおよびプロセッサーの方針をそろえます。

## コンパクトな表示チェックポイントを復元する

次の例は[クイックスタートの環境](getting-started.md)でそのまま実行できます。メッセージを `Hello` の直後で区切ってチェックポイントをシリアライズし、` world` を受信する前に復元します。

```python
from a13n_stream_protocol.display import DisplayFold, DisplaySnapshot

prefix = [
    {"type": "TEXT_MESSAGE_START", "messageId": "message-1", "role": "assistant", "timestamp": 1000},
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": "Hello", "timestamp": 1001},
]
suffix = [
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": " world", "timestamp": 1002},
    {"type": "TEXT_MESSAGE_END", "messageId": "message-1", "timestamp": 1003},
]
fold = DisplayFold("run-example")
fold.fold(prefix)
checkpoint_json = fold.export().model_dump_json()

restored = DisplayFold.restore(DisplaySnapshot.model_validate_json(checkpoint_json))
restored.fold(suffix)

uninterrupted = DisplayFold("run-example")
uninterrupted.fold(prefix + suffix)
assert restored.export() == uninterrupted.export()
item = next(iter(restored.items.values()))
assert item.content["text"] == "Hello world"
assert item.state == "completed"
```

アサーションでは、復元したスナップショット全体、最終テキスト、完了状態を確認します。`export()` は独立したコピーを返し、処理中のメッセージやツール呼び出しは開いたままです。ホスト側では `checkpoint_json` と対応する配信位置を一緒に保存します。プロセッサーを使う場合は `DisplayFold` の作成時と復元時に同じ `processor=` を渡します。

ネイティブの Harness ストリームには `DisplayFold` に組み込まれたコンバーターを使います。次の統合例では、`run_id`、`run_stream` と、ホストによる保存・配信の処理を用意しておきます。

```python
fold = DisplayFold(run_id)
async for source in run_stream:
    observed = fold.fold(fold.events(source), source)
    await host.persist_and_publish(observed)
```

`source` を渡すと、変換済みイベントの正規化に加えて失敗したツール結果もマークできます。ソース項目を処理した後にエクスポートします。チェックポイントにはネイティブの変換状態も含まれるため、復元した `DisplayFold` で同じループから次のソース項目を受け取れます。

全件エクスポートの負荷が高くなったら、`capture_delta()` を使います。

1. 以前に取得した項目を保持します。
2. 項目 ID で今回の変更を反映します。訂正には既存の ID を使います。
3. 反映済みの項目を、今回の再開情報と対応するホスト側の位置と一緒に保存します。

差分には変更項目だけが含まれます。完全なチェックポイントを作るには、前回までの項目と合わせてください。チェックポイントの取得とライブ配信の追跡は独立しています。ページ分割する場合は、今後変化しない項目だけを別管理に移し、次の通し番号を保持します。表示の型とコンテンツの上限は[API リファレンス](api-reference.md#display-apis)を参照してください。

## ソース履歴から再開する

ホストが Harness の生の観測データを保存している場合は、ソースをリプレイできます。新しいオブザーバーを作成し、有限の履歴で変換状態を再構築してから、次のソース項目を渡します。例の `source_journal`、`cursor`、`host` はアプリケーションが管理します。

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
await observer.resume(source_journal.read_prefix(run_id=run_id, through=cursor))

async for item in source_journal.tail(run_id=run_id, after=cursor):
    await host.persist_and_publish(observer.observe(item))
```

`resume()` は非同期イテラブルを消費し、`None` を返します。過去のイベントを配信することなく状態を再構築します。`retain_events=True` の場合は `snapshot()` に過去のイベントも入ります。この例では余分なジャーナルを保持しません。

### ホストが保証する条件

一つのルートストリームとそのインラインの子 Run を対象に、元の順序を正確に保った先頭からの履歴を渡します。`observer.resume()` が受け取るのは公開された Harness のソース項目にデコードしたデータです。シリアライズ済みの AG-UI イベントレコードは `DisplayFold.fold()` に渡します。

履歴の終端とライブデータの再開位置は、同じホスト側カーソルで選びます。変換の前に配信の重複を除き、欠落を検出します。一つのオブザーバーは呼び出しを順番に処理するため、リプレイが終わってからライブの観測データを渡してください。

`observer.export()` の結果があれば、`HarnessAguiStreamObserver.restore(saved, processor=process_event)` で直接復元できます。復元で作られるオブザーバーはイベントを保持しません。保存される再開情報には実行可能なコールバックが含まれないため、プロセッサーは再度渡します。

### 失敗時の再試行

`resume()` が失敗またはキャンセルされた場合、オブザーバーは初期状態のままです。履歴の取得元を修正し、先頭からの全履歴で再試行します。観測かリプレイが成功した後は `observe()` を使って続行します。同じオブザーバーで `resume()` を再度呼ぶと拒否されます。

## オブザーバーの再開とエージェント実行の復旧

モデルやツールの実行を続ける手順は[Harness の状態管理と再開](../a13n-harness/state-and-resume.md)を参照してください。実行を続けるときは、新しいオブザーバーで新しい Run を開始します。以前の Run の表示内容は別に保持します。この区別はホストが開始するコンパクション用の Run でも同じです。実行のチェックポイントと要約の表示内容は別々に保存します。

## エラーと処理の原子性

`AguiObservationError` はソースとの対応付け、リプレイの使い方、またはプロセッサーによる置換が無効な場合に発生します。Python の入力型が無効な場合は `TypeError` です。`observe()` が失敗した項目はオブザーバーにコミットされないため、ホスト側で原因を修正してから変換を再試行できます。

変換後の保存と配信には、ホスト側のトランザクション規約が適用されます。この段階で失敗しても変換状態は進んでいます。ソース項目ごとの観測を一度に保つには、保持しておいた出力バッチか、保存済みチェックポイントとその続きから配信を復旧します。
