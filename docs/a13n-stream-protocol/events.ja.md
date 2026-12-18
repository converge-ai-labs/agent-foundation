---
title: イベントとプロセッサー
description: カスタムイベントプロセッサーと構造化された表示データを使い、Harness の実行から得られる AG-UI イベントを変換、フィルタリング、バッチ処理します。
---

[オフラインのクイックスタート](getting-started.md)が動作したら、標準出力への書き出しをアプリケーションの配信処理に置き換えます。公開されたソース項目を順に変換し、返されたバッチをシリアライズしてホスト側で保存または送信します。

## Harness の実行を監視する

この統合例では、`executable`、`input_value`、`bindings` と、ホストが実装する `persist_and_publish()` がすでに用意されているものとします。

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
async with executable.stream(input_value, bindings=bindings) as run_stream:
    async for item in run_stream:
        new_events = observer.observe(item)
        await host.persist_and_publish(new_events)
```

`new_events` には、今回の項目から生成されたイベントだけが含まれます。初期テキストを持つ項目からは開始イベントと内容イベントの両方が生成されることがあり、観測データを除外するとバッチは空になることがあります。増分バッチは受け取り次第配信します。

独立して実行するルート Run と非同期の子 Run には、それぞれストリームオブザーバーを作成します。オブザーバーは最初に観測が成功した時点で `thread_id` と `run_id` を確定し、転送されたインラインの子 Run は別に追跡します。対象が単一の Run に限られる場合は `HarnessAguiObserver` を使えます。

インラインの子 Run の出力には、元のメッセージ ID とツール呼び出し ID に加えて `subagentRunId` が付きます。表示のキーにもこの帰属情報を含めます。子 Run の完了は、出力の変換と状態の保持を経て委譲結果が確定した後に通知されるため、親の表示には Harness が実際に受理した結果が反映されます。

### イベントをシリアライズする

オブザーバーは型付きの AG-UI モデルを返します。データベースや通信路に渡すときは、通信形式のエイリアスを使って JSON 互換のデータにシリアライズします。

```python
from ag_ui.core import Event
from pydantic import TypeAdapter

EVENT_ADAPTER = TypeAdapter(Event)

payloads = [
    EVENT_ADAPTER.dump_python(event, mode="json", by_alias=True)
    for event in new_events
]
```

永続的な配信 ID とカーソルは、イベントを包むホスト側のエンベロープに保持します。プロトコル側のソースとの対応を保ったまま、コンシューマーに再接続時の開始位置を提供できます。

### イベントの対応表

メッセージ、ツール呼び出し、Run の結果には標準イベント型を使います。CUSTOM イベントは名前とペイロードに応じて処理します。

| ソースの観測データ                   | AG-UI の出力                                                                              |
| ------------------------------------ | ----------------------------------------------------------------------------------------- |
| 論理的な Run の開始                  | `protocolVersion: "1.0"` を持つ `RUN_STARTED`                                             |
| テキストの開始、内容、終了           | `TEXT_MESSAGE_START`、`TEXT_MESSAGE_CONTENT`、`TEXT_MESSAGE_END`                          |
| 推論の内容と署名                     | 推論メッセージのイベントと `REASONING_ENCRYPTED_VALUE`                                    |
| ツール呼び出しの引数が確定           | `TOOL_CALL_START`、`TOOL_CALL_ARGS`、`TOOL_CALL_END`                                      |
| ツールの成功結果                     | `TOOL_CALL_RESULT`                                                                        |
| 完了、キャンセル、または中断した Run | 対応する結果を持つ `RUN_FINISHED`                                                         |
| 失敗した Run                         | `RUN_ERROR`                                                                               |
| インライン委譲                       | `SUBAGENT_STARTED`、`SUBAGENT_FINISHED`、`SUBAGENT_ERROR`                                 |
| ネイティブの `CapabilityEvent`       | 元の `kind` を使う `CUSTOM`                                                               |
| 他の型に該当しない公開観測データ     | `a13n.harness.lifecycle` や `a13n.pydantic_ai.final_result` など、名前空間付きの `CUSTOM` |

`TOOL_CALL_END` は引数のストリーミング終了を示します。実行結果は `TOOL_CALL_RESULT` または終了イベントで通知されます。結果と保留中の呼び出し ID は[終了イベント](api-reference.md#terminal-events)を参照してください。

### コンテンツと大きなカスタムイベント

カスタムペイロードは、元の観測データの意味を保ちます。ファイル編集は変更前後のデータ、コンパクションの要約は要約データ、シェルの観測データはステータスを持ちます。それぞれに合った形式で表示します。コンパクションの要約はチェックポイントの公開より先に届く場合があります。「チェックポイントを保存しました」と表示するのは、ホストが完了結果を受理し、永続化した後です。

入力の観測データでは `value.event` にロールとメッセージ ID が入り、表示用メタデータは最上位に置かれます。通常の表示では `display: false` の内容を非表示にします。ツール結果にはテキスト、画像、音声、動画、文書の要素が順に並ぶことがあります。公開用の変換ではバイナリペイロードを省き、ツールが添付した補足メディアはモデルにのみ渡します。詳しくは[入力メタデータとメディア](api-reference.md#input-metadata-and-media)を参照してください。

48 KiB を超える CUSTOM イベントは `a13n.stream.fragment` フレームに分割されます。購読ごとにアセンブラーを用意し、シリアライズ済みの CUSTOM エンベロープを完全な形で渡します。

```python
from a13n_stream_protocol import CustomEventAssembler

assembler = CustomEventAssembler()

# payload is a complete serialized CUSTOM event from this subscription.
complete = assembler.accept(payload)
if complete is not None:
    render_custom(complete["name"], complete["value"])
```

イベントは再構成が完了してから解釈します。拒否されたフラグメントや欠落を通知するには `assembler.gap` を確認し、新しい購読を始めるたびにアセンブラーを初期化します。最終フレームが届かない場合は、ホスト側の切断処理またはタイムアウトで扱います。[分割の例](api-reference.md#fragment-a-complete-custom-event)ではオフラインでの分割・再構成と各種上限を確認できます。

## ホスト側のプロセッサーを適用する

ホスト側でイベントを除外したり、変更可能なコンテンツフィールドを編集したりするには、同期プロセッサーを渡します。次の例では診断用の観測データを除外し、テキストの差分の先頭と末尾にあるヌル文字を取り除きます。

```python
from typing import Any

from ag_ui.core import Event
from ag_ui.core.events import CustomEvent, TextMessageContentEvent
from a13n_harness import HarnessStreamEvent
from a13n_stream_protocol import HarnessAguiStreamObserver


def process_event(
    source: HarnessStreamEvent[Any],
    event: Event,
) -> Event | None:
    del source
    if isinstance(event, CustomEvent) and event.name == "a13n.harness.diagnostic":
        return None
    if isinstance(event, TextMessageContentEvent):
        return event.model_copy(update={"delta": event.delta.strip("\x00")})
    return event


observer = HarnessAguiStreamObserver(processor=process_event, retain_events=False)
```

オブザーバーは分割前にプロセッサーを適用し、置換されたイベントをすべて検証します。イベント ID、ソースとの対応、構造は維持します。書き換え可能なフィールドは[置換の制約](api-reference.md#processor-replacement-limits)を参照してください。CUSTOM の内容を非表示にする場合は、イベント全体を除外します。

プロセッサーは、入力と変化しないホスト設定だけで結果が決まる純粋関数にします。同じソースをリプレイしたときは同じイベントが生成される必要があります。保存や配信は `observe()` が戻った後、プロセッサーの外で行います。こうすると、置換後のイベントが無効でも、今回のソース項目が途中までコミットされることはありません。

## 蓄積したスナップショットを読む

デバッグやプロセス内での調査には、既定の `retain_events=True` でオブザーバーを作成します。現在のイベント数を取得し、その時点までの範囲をバッチ単位で読み取ります。

```python
stop = observer.event_count
for start in range(0, stop, 100):
    events = observer.snapshot(start=start, stop=min(start + 100, stop))
    inspect_batch(events)
```

返されるイベントは独立したコピーです。コピーを変更してもオブザーバーには影響しません。ジャーナルはメモリ上で上限なく増加し、インデックスはリストの先頭から 0 始まりです。通信の再接続カーソルは、ホストの通信エンベロープに保持します。

`retain_events=False` でも `observe()` は同じ変換済みイベントを返しますが、`event_count` は 0 のままで、`snapshot()` は `AguiObservationError` を送出します。トークンイベントを一つずつ保持せずに表示内容を蓄積するには、[DisplayFold のチェックポイント](replay.md#restore-a-compact-display-checkpoint)を使います。
