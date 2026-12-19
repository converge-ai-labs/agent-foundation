---
title: 委任と CodeAct
description: サブエージェントで複数のエージェントの処理を分担する方法と、CodeAct の Python 制御フローで外部ツールを並行して呼び出す方法です。
---

**委任**を使うと、専門的な役割に別のプロンプトコンテキストやモデルを割り当てられます。**CodeAct** を使うと、制限付きの Python でループやフィルタリング、`asyncio.gather` によるツールの並行呼び出しを組み合わせ、追加のモデル往復を省けます。

| 要件                                               | 仕組み                                             |
| -------------------------------------------------- | -------------------------------------------------- |
| 役割の分離、専任のレビュアーや専門エージェント     | インラインの `SubagentCapability`（`delegate`）    |
| 親のターンが終わった後も子がバックグラウンドで作業 | [非同期のサブエージェント](#asynchronous-children) |
| ループ、フィルタリング、ツールの並行呼び出し       | `CodeActCapability`（`run_code`、`run_program`）   |

## インラインで委任する

子の `AgentDefinition` を宣言し、`SubagentCapability` と `SubagentDefinition` で親に追加します。

```python title="delegation_demo.py"
import os
from a13n_harness import AgentDefinition, AgentSpec, HarnessBuilder, SubagentDefinition
from a13n_harness.capabilities import SubagentCapability

reviewer = AgentDefinition(
    agent=AgentSpec(
        model=os.environ["HARNESS_MODEL"],
        instructions="Analyze the plan and report concrete architectural risks.",
    ),
    output_type=str,
    definition_id="plan-reviewer-v1",
)

parent = HarnessBuilder().build(
    AgentDefinition(
        agent=AgentSpec(
            model=os.environ["HARNESS_MODEL"],
            instructions="Delegate deep reviews to 'reviewer', then synthesize.",
        ),
        output_type=str,
        definition_id="coordinator-v1",
        capabilities=(SubagentCapability(),),
        subagents=(
            SubagentDefinition(
                name="reviewer",
                description="Reviews plans for architectural and security risks.",
                agent=reviewer,
            ),
        ),
    )
)
```

親は `delegate(subagent="reviewer", prompt=...)` で子スレッドを開始し、`resume_subagent(execution_id=..., prompt=...)` で同じ子スレッドを継続します。子スレッドの系譜は親の `HarnessState` に永続化されます。

## CodeAct

`CodeActCapability` を有効にし、対象のツールセットを `CodeActPolicyToolset` でラップすると、モデルは `run_code` や `run_program` の中でそれらを非同期 Python 関数として呼び出せます。

```python title="codeact_demo.py"
import os
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import CodeActCapability, CodeActConfig
from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
from pydantic_ai.capabilities import Capability
from pydantic_ai.toolsets import FunctionToolset


def double(value: int) -> int:
    return value * 2


math_tools = Capability(
    id="math-tools",
    toolsets=[
        CodeActPolicyToolset(
            wrapped=FunctionToolset([double], id="math-functions"),
            policy=CodeActToolPolicy(tools={"double": True}),
            reject_unknown_tools=True,
        )
    ],
)

calculator = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=str,
    capabilities=(
        math_tools,
        CodeActCapability(CodeActConfig(max_tool_calls=32, max_concurrency=8, timeout_seconds=60)),
    ),
)
```

モデルは `run_code` 内で `await asyncio.gather(double(value=10), double(value=20))` を使って呼び出しを並行処理し、`run_program` でワークスペース内の `.codeact.py` スクリプトを実行できます。`await store(key, value)`、`await load(key)`、`await forget(key)` を使うと、ターンをまたいで JSON の値を `HarnessState` に保持できます。

### 構造化出力を直接送信する

`CodeActConfig(allow_final_output=True)` を設定すると、CodeAct が同じモデルとの往復の中で構造化出力を送信できます。たとえばエージェントに Pydantic の出力モデルを設定します。

```python
import os

from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import CodeActCapability, CodeActConfig
from pydantic import BaseModel


class Answer(BaseModel):
    total: int


calculator = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=Answer,
    capabilities=(CodeActCapability(CodeActConfig(allow_final_output=True)),),
)
```

リアルタイムではない実行で構造化出力を使うと、CodeAct のカタログに `run_code` と `run_program` で使える出力関数が列挙されます。このエージェントでは、モデルはコード片の末尾で `final_result(total=6 * 7)` を呼び出せます。呼び出した時点でコード片は終了し、引数が検証に渡されます。スキーマや出力バリデーターが結果を拒否した場合、Pydantic AI は標準の出力再試行の仕組みでモデルにフィードバックを返します。通常の `output_type=str` とリアルタイム実行の動作は変わりません。

## 非同期のサブエージェント

親のターンが終わった後も子の実行を続けるには、ホスト側の `SubagentOperator` を渡します。

```python
capability = SubagentCapability(async_enabled=True, operator=host_operator)
```

これにより、`delegate`、`subagent_info`、`wait_subagent`、`steer_subagent`、`cancel_subagent`、`resume_subagent` が公開されます。

### ホストが管理するフィードバック

組み込みのインラインの子は単独では一時停止できないため、`RunBindings.deferred_tools_supported=False` が設定されます。非同期の `SubagentOperator` を使う場合、入力や承認が必要になった子は `suspended` に遷移し、自身の `HarnessState` を保存します。ホストがユーザーからのフィードバックを受け取った後、`DeferredToolResume` で再開します。
