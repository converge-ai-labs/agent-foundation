---
title: 人の判断を取り入れるツール
sidebarTitle: 人による介入
description: ask_user_question で Python エージェントの実行を一時停止し、アプリケーションで選択フォームを表示して、質問に対応する回答で再開します。
---

`UserInteractionCapability` は、エージェントに `ask_user_question` ツールを追加します。人に構造化された選択肢を提示すると、現在の実行は `status == "suspended"` で正常に閉じます。回答を受け取ったら `DeferredToolResume` で新しい実行を開始して処理を再開します。

## `ask_user_question` で一時停止して再開する

`question_demo.py` として保存し、`uv run python question_demo.py` を実行します。

```python title="question_demo.py"
import asyncio
import json
from a13n_harness import AgentSpec, DeferredToolResume, HarnessBuilder, RunBindings
from a13n_harness.capabilities import AskUserQuestionRequest, UserInteractionCapability
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

question = {
    "questions": [{
        "question": "Which scope should be used?",
        "header": "Scope",
        "options": [
            {"label": "Focused", "description": "Change only the selected component."},
            {"label": "Broad", "description": "Change the whole repository."},
        ],
        "multiSelect": False,
    }]
}


async def respond(messages, info):
    returns = [
        p for m in messages if isinstance(m, ModelRequest)
        for p in m.parts if isinstance(p, ToolReturnPart)
    ]
    if not returns:
        yield {0: DeltaToolCall(name="ask_user_question", json_args=json.dumps(question), tool_call_id="q-1")}
    else:
        yield "Proceeding with the focused scope."


executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=respond),
    capabilities=(UserInteractionCapability(),),
)


async def main() -> None:
    first = await executable.run("Clarify the scope.", bindings=RunBindings.embedded())
    assert first.status == "suspended" and first.state is not None and first.deferred is not None
    call = first.deferred.calls[0].target_call
    pending = AskUserQuestionRequest.model_validate(call.args_as_dict())

    answer = {"answers": {pending.questions[0].question: "Focused"}}
    second = await executable.run(
        bindings=RunBindings.embedded(),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(
            first.deferred,
            first.deferred.build_results(calls={call.tool_call_id: answer}),
        ),
    )
    print(second.output_or_raise())


asyncio.run(main())
```

入力待ちで一時停止できない実行では `RunBindings.deferred_tools_supported=False` を設定します。静的に承認が必要なツールもモデルに公開する前に除外するには、`RunBindings(unattended=True)` を指定します。[無人実行](managed-tools.md#unattended-runs)を参照してください。

## リクエストと回答のスキーマ

### リクエスト（`AskUserQuestionRequest`）

| フィールド    | 型     | 制約                                                       |
| ------------- | ------ | ---------------------------------------------------------- |
| `questions`   | 配列   | 質問オブジェクト 1〜4 件                                   |
| `question`    | 文字列 | 1〜8,192 文字。呼び出し内で一意                            |
| `header`      | 文字列 | 1〜12 文字                                                 |
| `options`     | 配列   | 質問ごとに `{label, description}` オブジェクト 2〜4 件     |
| `multiSelect` | 真偽値 | 省略可能（既定は `false`。`by_alias=True` でシリアライズ） |

### 回答（`UserQuestionAnswers`）

`answers` のキーには、`questions[i].question` と一致する正規化済みの `question` 文字列をそのまま使います。値には選んだ選択肢の `label`、`multiSelect` が `true` の場合はラベルの配列、または自由記述の文字列を指定します。トップレベルの `response` も、単独または `answers` と併せて指定できます。

```json
{
  "answers": {
    "Which scope should be used?": "Focused",
    "Which outputs do you need?": ["Code", "Docs"]
  }
}
```

ユーザーが回答を拒否したりタイムアウトしたりした場合は、モデルにその結果が伝わるように、明示的なツール失敗を返します。組み込みの Harness では `ToolFailed`、Service では `"status": "failed"` を使います。

## Service で待機中の実行を再開する

Service では、`Idempotency-Key` を付けた `POST /api/v1/runs/{run_id}/resume` に、保留中のすべての `approvals` と `calls` に対する回答を送ります。

```json
{
  "approvals": {},
  "calls": {
    "q-1": {
      "status": "returned",
      "value": {
        "answers": {
          "Which scope should be used?": "Focused"
        }
      }
    }
  }
}
```

クライアント側の一連の手順は、[Service の待機中の実行](../a13n-service/agents-and-runs.md#resume-a-waiting-run)と [SDK ガイド](../a13n-service/sdks.md)を参照してください。
