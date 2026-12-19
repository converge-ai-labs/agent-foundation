---
title: 入力と出力
description: Pydantic や JSON Schema で出力を検証し、マルチモーダルなバイナリ入力を渡す方法、環境に入った後でプロンプトを生成する方法、実行ステータスの処理を説明します。
---

エージェントの構築時に出力形式を宣言し、実行ごとにテキストまたはマルチモーダル入力を渡します。結果を公開する前に、実行の終了ステータスを確認して処理を分岐します。

## 型付き出力または JSON Schema で検証した出力を返す

次のオフラインサンプルを `output_example.py` として保存し、`uv run python output_example.py` を実行します。

```python
import asyncio

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic import BaseModel, Field
from pydantic_ai.models.test import TestModel


class ReviewSummary(BaseModel):
    summary: str
    files_checked: int = Field(ge=0)


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(instructions="Return a bounded review summary."),
        output_type=ReviewSummary,
        model=TestModel(
            custom_output_args={"summary": "No findings", "files_checked": 3}
        ),
    )
    result = await executable.run("Review the supplied changes.")
    output = result.output_or_raise()
    print(output.model_dump_json())  # {"summary":"No findings","files_checked":3}


if __name__ == "__main__":
    asyncio.run(main())
```

構築時に、`output_type` と `AgentSpec.output_schema` のいずれか一方を選びます。

- **Python の型または `OutputSpec`（`output_type=ReviewSummary` または `output_type=str`）:** 検証済みの Python インスタンスを返します。
- **構成で指定した JSON Schema（`AgentSpec(output_schema=...)` と `output_type=None`）:** 出力を検証し、`dict[str, JsonValue]` を返します。

## すべての終了ステータスに対応する

スクリプトは `result.output_or_raise()` または `result.raise_for_status()` を呼び出せます。対話型のホストでは、`result.status` に応じて明示的に処理を分岐してください。

```python
result = await executable.run("Complete the task")

if result.status == "completed":
    output = result.output_or_raise()
elif result.status == "suspended":
    pending = result.deferred  # Save result.state and resume via DeferredToolResume
elif result.status == "failed":
    failure = result.failure
else:
    pass  # "cancelled": discard partial text as a business result
```

チェックポイントの永続化（`result.all_messages()` / `result.new_messages()`）については[状態と再開](state-and-resume.md)、`async with executable.stream(...)` については[エージェントと実行](agents-and-runs.md#stream-events)、AG-UI イベントへの変換については [Stream Protocol](../a13n-stream-protocol/index.md) を参照してください。

## マルチモーダル入力を渡す、または環境に入ってから入力を生成する

文字列をそのまま渡せます。画像などのメディアを扱えるモデルでは、テキストと `BinaryContent` を組み合わせられます。エージェントがワークスペース内のファイルを選ぶ場合は、[マルチメディアの理解](multimedia-understanding.md)を参照してください。

```python
from pathlib import Path
from pydantic_ai import BinaryContent

result = await executable.run(
    [
        "Describe this screenshot.",
        BinaryContent(data=Path("screenshot.png").read_bytes(), media_type="image/png"),
    ]
)
```

環境に入った後の状態や、割り当てられた `run_id` に応じてプロンプトを作る場合は、`input_factory` を渡します。

```python
from a13n_harness import RunPreparationContext


async def make_input(preparation: RunPreparationContext) -> str:
    return f"Return the review summary for Run {preparation.run_id}."


result = await executable.run(input_factory=make_input)
```
