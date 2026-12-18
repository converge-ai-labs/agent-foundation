---
title: ライブ会話
description: Harness で音声とテキストのリアルタイム双方向会話を行い、その場でツールの実行や承認を行って、持ち運び可能な状態から会話を継続します。
---

ライブ実行では、ユーザーの発話、モデルの応答、ツールの実行を行う間、双方向のセッションを開いたままにします。デバイスの録音と再生はアプリケーションが担当し、Harness はエージェントのツール、権限、コンテキスト、プラグイン、持ち運び可能な状態を提供します。

| 連携方式                                                             | API                        | アプリケーションの役割                                    |
| -------------------------------------------------------------------- | -------------------------- | --------------------------------------------------------- |
| ネイティブのリアルタイムモデルに Harness のツールを呼び出させる      | `ExecutableAgent.live()`   | モデル、音声・テキスト入力、プレーヤーを用意する          |
| サブスクリプションの音声機能をホスト管理のエージェント処理に接続する | `CodexLiveModel.connect()` | WebRTC ピアを用意し、委任されたタスクの受け付けを判断する |

ブラウザーでマイクを使える既成の UI については、[Harness UI のライブモード](../a13n-harness-ui/live-mode.md)を参照してください。

## ライブ実行を開く

音声デバイスを組み込む前に、テキストを一往復させて、接続のライフサイクルと状態のエクスポートを確認します。`OPENAI_API_KEY` と `OPENAI_REALTIME_MODEL` を設定し、`live_demo.py` を保存して `uv run --locked python live_demo.py` を実行します。

```python
import asyncio
import os

from a13n_harness import (
    AgentDefinition, AgentSpec, HarnessBuilder, HarnessEvent,
    HarnessRunResultEvent, HarnessState,
)
from pydantic_ai.messages import PartEndEvent, RealtimeTurnCompleteEvent, SpeechPart
from pydantic_ai.realtime.openai import OpenAIRealtimeModel


async def exchange(agent, model, prompt, previous_state=None):
    async with asyncio.timeout(60), agent.live(
        model=model, previous_state=previous_state,
    ) as live:
        await live.send(prompt, respond=True)
        async for item in live:
            if isinstance(item, HarnessEvent):
                event = item.event
                if isinstance(event, PartEndEvent) and isinstance(event.part, SpeechPart):
                    print(event.part.transcript or "")
                if isinstance(event, RealtimeTurnCompleteEvent):
                    await live.close()
            elif isinstance(item, HarnessRunResultEvent):
                assert item.result.status == "completed", item.result.failure
                assert item.result.output is None
        return await live.export_state()


async def main():
    agent = HarnessBuilder().build(
        AgentDefinition(output_type=str, agent=AgentSpec(instructions="Answer briefly."))
    )
    model = OpenAIRealtimeModel(os.environ["OPENAI_REALTIME_MODEL"])
    state = await exchange(agent, model, "Say hello.")
    restored = HarnessState.model_validate_json(state.model_dump_json())
    print(restored.thread_id)


if __name__ == "__main__":
    asyncio.run(main())
```

ネイティブの `RealtimeModel` を `live()` に明示的に渡します。ライブ実行ごとに新しいコンテキストと環境ハンドルがバインドされます。`uv run --locked python dev/harness/live_smoke.py --model YOUR_REALTIME_MODEL` でも、ツールの呼び出しや音声出力を最後まで受け取れることを確認できます。

## 音声を送信して割り込みに対応する

全二重の音声通話には、次の三つのタスクを並行して実行します。

1. モデルの音声プロファイルに合う PCM チャンクを `live.send_audio(bytes_or_async_iterable)` に渡します。
2. `async for item in live` で文字起こし、ツールイベント、終了時の `HarnessRunResultEvent` を受け取ります。
3. `live.stream_audio()` の音声をプレーヤーに送ります。意味内容を伝えるイベントには生の音声バイト列が含まれません。エクスポートする履歴の `audio_retention` は既定で `"transcript_only"` で、`"input_audio"`、`"output_audio"`、`"all"` も指定できます。

対応しているモデルでターンの区切りを手動で制御する場合は、`commit_audio()`、`clear_audio()`、`create_response()` を呼び出します。ユーザーが発話に割り込んだ場合は、ローカルの再生を止め、次のいずれかで割り込みを通知します。

| 呼び出し                      | 意味                                                                               |
| ----------------------------- | ---------------------------------------------------------------------------------- |
| `interrupt(played_ms=...)`    | 実際に再生した位置（ミリ秒）までに切り詰める                                       |
| `interrupt(played_bytes=...)` | 再生済みの PCM バイトの累計で切り詰める（`stream_audio` の読み取り側は一つに限定） |
| `interrupt()`                 | 再生位置での切り詰めを行わず、現在の生成を取り消す                                 |

## ツール、セッション内の承認、継続、利用量

ネイティブのツールスキーマは接続を開くときに公開されます。音声ソケットを開いたまま、慎重な判断が必要な呼び出しの承認や、外部ツールの結果を渡すには、エージェントの Capability または `RunBindings` に `HandleDeferredToolCalls` を登録します。保留中の呼び出しを、稼働中の接続内で解決できます。Harness は初期コンテキストをセッションの指示に組み込み、ツール呼び出し後に更新済みのコンテキストを追加します。

ライブ中のツール更新に対応するモデルでは、`load_capability` が保留されていたツールをセッション途中で追加し、その結果にも更新済みのコンテキストが含まれます。ツールセットが固定のモデルでは、ツールを提供する Capability が接続開始時に未読み込みなら、その Capability は拒否されます。

正常終了には `close()`、中断には `cancel()` を呼び出します。`HarnessRunResultEvent` まで読み取りを続け、`await live.export_state()` の結果を永続化します。発話はメッセージに格納されるため、`result.output` は常に `None` です。新しい接続で同じスレッドを継続するには、`agent.live(...)` に `previous_state=restored` を渡します。

呼び出し元ごとの利用量は `live.usage` または終了時の `UsageSnapshot` で読み取ります（`model_usage_coverage="responses_only"`。セッション単位でのみ課金される文字起こしや通話時間の料金は含みません）。低レベルの診断には `live.native_usage` を使います。ライブモードで `RunBindings.model_call_check` を指定すると拒否されます（`live_model_check_unsupported`）。

## Codex の音声機能に接続する

サブスクリプションの音声機能から、既存のホストのエージェントワークフローへタスクを委任するには、`CodexLiveModel`（`a13n_harness.models.codex_live`）を使います。

1. `OpenAICodexCredentialSource`（[モデルの認証](model-authentication.md)）と、任意の `CodexLiveVoice`（既定値 `"cove"`）を指定して `CodexLiveModel` を構築します。
2. メディアピアで WebRTC のオファーを生成し、`async with model.connect(offer_sdp, instructions=..., on_answer=..., initial_items=...) as session:` に入ります。`on_answer` で `answer_sdp` を適用し、ピアの接続を待ってから戻ります。
3. `session.events()` を読み取り、`SessionReady`、`Transcript(role, text, final)`、`Delegation(item_id, text, context)` をそれぞれ適切な処理に振り分けます。
4. ユーザーに提示する結果は `await session.append_speech(text, delegation_id=...)`、進捗は `await session.append_status(...)` で返します。非公開の推論内容は送らないでください。
