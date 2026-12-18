---
title: 公開 API とペイロードのリファレンス
sidebarTitle: API とペイロード
description: Stream Protocol のオブザーバー、表示チェックポイントの生成、AG-UI カスタムイベントのスキーマ、プロセッサーの置換ルールをまとめたリファレンスです。
---

コンシューマーを実装する際に参照してください。実行できる例は[クイックスタート](getting-started.md)、統合の手順やチェックポイントの扱いは[イベントとプロセッサー](events.md)および[リプレイと復旧](replay.md)を参照してください。

## 公開シンボル

次のシンボルは `a13n_stream_protocol` からインポートできます。

| 名前                         | 用途                                                                                      |
| ---------------------------- | ----------------------------------------------------------------------------------------- |
| `HarnessAguiObserver`        | 単一の Run だけを含むソースを変換                                                         |
| `HarnessAguiStreamObserver`  | 一つのルートストリームと帰属先が明示されたインラインの子 Run を変換                       |
| `AguiEventProcessor`         | 同期コールバック `(source, event) -> event or None` の型を指定                            |
| `AguiObservationError`       | 無効な観測、対応付け、リプレイ、置換を処理                                                |
| `AUTHORED_INPUT_EVENT_NAMES` | ユーザーが送った入力とステアリング入力を選択                                              |
| `ContentMetadata`            | 表示、ソース、メディア、アプリケーションのメタデータを参照                                |
| `tool_result_content`        | メディア I/O を行わず、公開されたツール結果をテキストまたは順序付きのコンテンツ要素に変換 |
| `fragment_custom_event`      | サイズ上限を超えた CUSTOM イベントを分割                                                  |
| `CustomEventAssembler`       | 順序付きのフレームから完全な CUSTOM イベントを再構成                                      |
| `__version__`                | インストール済みディストリビューションのバージョンを参照                                  |

どちらのオブザーバークラスも `processor=None` と `retain_events=True` を受け取ります。

| メンバー                               | 動作                                                                               |
| -------------------------------------- | ---------------------------------------------------------------------------------- |
| `observe(item)`                        | 今回変換したイベントを独立したタプルとして返します。                               |
| `event_count`                          | プロセッサーを通過して保持されたフレームを数えます。                               |
| `snapshot(*, start=0, stop=None)`      | 半開区間 `[start, stop)` のフレームのコピーを取得します。                          |
| `await resume(history)`                | 先頭からの有限な非同期ソース履歴を使って、新しいオブザーバーの状態を再構築します。 |
| `export()`                             | イベントのジャーナルを除き、変換の再開情報のコピーを取得します。                   |
| `restore(continuation, processor=...)` | 保存済みの変換状態から、イベントを保持しないオブザーバーを作成します。             |
| `thread_id`、`run_id`                  | 確定したソースの ID を参照します。初期値は `None` です。                           |

### 表示 API

`DisplayFold`、`DisplaySnapshot`、`DisplayContinuation`、`Item`、`StreamPosition` は `a13n_stream_protocol.display` からインポートします。

| 操作                                                                    | 結果                                                                    |
| ----------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| `DisplayFold(run_id, *, attempt=0, full_content=False, processor=None)` | イベントを変換して表示内容を蓄積するインスタンスを作成します。          |
| `fold.events(source)`                                                   | ネイティブのソース項目をシリアライズ済みの AG-UI イベントに変換します。 |
| `fold.fold(events, source=None)`                                        | イベントを取り込み、シーケンス番号と項目の差分を返します。              |
| `fold.export()`                                                         | 全項目と再開情報のコピーを取得します。                                  |
| `DisplayFold.restore(snapshot, processor=None)`                         | チェックポイントを復元します。                                          |
| `fold.capture_delta()`                                                  | 前回の取得以降に変化した項目と現在の再開情報のコピーを取得します。      |
| `fold.export_continuation()`                                            | 解析状態だけのコピーを取得します。                                      |

既定のプレビューではテキスト、引数、結果の各フィールドを 262,144 文字までに制限し、切り詰めたことを記録します。大きな観測データではイベント名だけを記録します。`full_content=True` で表示内容全体を保持できます。保持される会話のサイズは項目の数と大きさに応じて増えます。[チェックポイントの手順](replay.md#restore-a-compact-display-checkpoint)に従って、表示内容、再開情報、続きの選択位置を一緒に管理します。

## 完全なカスタムイベントを分割する

分割と再構成をメモリ内で行う次の例で、コンシューマーがフレームを正しく処理できることを確認します。

```python
from ag_ui.core.events import CustomEvent
from a13n_stream_protocol import CustomEventAssembler, fragment_custom_event

original = CustomEvent(name="example.document", value={"text": "x" * 60_000})
frames = fragment_custom_event(original, identity="document-1")
assembler = CustomEventAssembler()
complete = None
for frame in frames:
    complete = assembler.accept(frame.model_dump(mode="json", by_alias=True))
assert complete is not None
assert complete["name"] == "example.document"
assert complete["value"] == original.value
assert not assembler.gap
```

`accept()` にはシリアライズ済みの完全な CUSTOM エンベロープを渡します。JSON を UTF-8 で表したときに 48 KiB 以下のイベントはそのまま使います。これを超えるイベントは `id`、`index`、`count`、文字列の `data` を持つ `a13n.stream.fragment` フレームに分割されます。フレームが交互に届く可能性があるイベントには異なる ID を付けます。

アセンブラーの既定の保留上限は 64 MiB、8 ID です。どちらも正の値を指定します。`accept()` は、再構成したイベントを返します。待機中または一連のフレームを拒否した場合は `None` を返します。不正なフラグメント、不整合、順序の乱れ、入れ子、上限超過があると `gap` が立ち、そのアセンブラーでは以降も立ったままになります。

新しい購読には新しいアセンブラーを作成します。チェックポイントから続行する場合は、`export()` と `restore(state)` で保留中のフラグメントを維持できます。`DisplayFold` のチェックポイントにもこの状態が含まれます。最終フレームが欠落しても受信の途絶だけでは判別できないため、通信の終了やタイムアウトはホストが処理します。

## 入力メタデータとメディア

入力のロールとメッセージ ID は CUSTOM の `value.event.role` と `value.event.message_id` から取得します。メタデータは最上位にあります。`ContentMetadata` の既定値は `display=True`、`source_id=None`、`media=False` です。`from_native()` は辞書を読み取り、他の入力型に対しては既定値を返します。アプリケーション独自の追加メタデータは表示用データとして保持されます。

通常の表示では `display=False` の内容を非表示にします。ユーザーとステアリングのテキストには `AUTHORED_INPUT_EVENT_NAMES` を使います。キャッシュマーカーには表示内容がありません。メディアの観測データには `a13n.input.media` と `media=True` を使います。

| ネイティブ入力           | 公開される記述子                                     |
| ------------------------ | ---------------------------------------------------- |
| バイナリデータ           | 種類、メディアタイプ、サイズ、`payload_omitted=True` |
| HTTP(S) のファイル URL   | URL と、取得できた場合はメディアタイプ               |
| 他の URL スキーム        | ペイロードを省略                                     |
| アップロード済みファイル | ファイル ID、プロバイダー名、メディアタイプ          |

参照の解決にはホストの現在のアクセスポリシーを適用します。表示用の変換処理はメディアを取得せず、ファイルへのアクセス権も付与しません。元のモデル入力を復元する必要がある場合は、アプリケーションで別途保存します。

## 終了イベント

終了結果に応じて UI の次の動作を選びます。

| イベント                                                  | 表示の処理                                                               |
| --------------------------------------------------------- | ------------------------------------------------------------------------ |
| `RUN_FINISHED`（成功）                                    | 完了結果と使用量を表示します。                                           |
| `RUN_FINISHED`、`outcome.type="interrupt"`                | 保留中の呼び出しや承認要求をホストの回答フローに提示します。             |
| `RUN_FINISHED`、`outcome.type="cancelled"`                | キャンセル済みと表示します。                                             |
| `RUN_ERROR`                                               | ユーザーに提示できるエラーコードとメッセージ、および使用量を表示します。 |
| `SUBAGENT_STARTED`、`SUBAGENT_FINISHED`、`SUBAGENT_ERROR` | 対応するインラインの子 Run の表示を更新します。                          |

中断の場合、`id` は回答対象の保留項目を識別します。`toolCallId` は会話履歴と照合するためのモデル側の呼び出し ID です。直接の呼び出しでは両者が同じ ID を使います。回答の妥当性はホストが判断します。JSON として安全に扱えない完了結果は省略し、`rawEvent` に `result_omitted` を記録します。

ソースのメタデータはスレッド、Run、シーケンス番号、発生時刻を保持します。終了時の表示イベントは UI の描画に用います。永続化と課金の正本はホストのデータベースにあるレコードです。

## プロセッサーによる置換の制約

プロセッサーは分割前の完全なイベントを受け取ります。イベントを除外する場合は `None` を返します。内容を変更する場合は、すべての構造フィールドを保ち、次のフィールドのいずれかを置き換えます。

| イベントの種類                         | 変更可能なフィールド |
| -------------------------------------- | -------------------- |
| テキストや推論の内容、ツール引数の差分 | `delta`              |
| 暗号化された推論                       | `encrypted_value`    |
| ツールの結果                           | `content`            |
| Run の完了                             | `result`             |
| Run のエラー                           | `message`            |
| CUSTOM と表にないイベント              | なし                 |

型、ID、タイムスタンプ、ライフサイクル、ソースとの対応は維持します。ポリシーに従って CUSTOM のペイロードを隠す場合は、イベント全体を除外します。ソース項目は検証が完了してからコミットされます。プロセッサーは決定的で副作用のないものにし、バッチの永続化や配信は `observe()` が戻ってから行います。
