---
title: モデル
description: Harness のモデルルーティング、実行ごとの動的なモデル解決、コンテキスト予算、画像入力ポリシー、ゲートウェイのセッションアフィニティを設定します。
---

アプリケーションの境界に合わせて、Harness がモデルを解決する方法を選びます。

| 要件                                                           | 設定                                                                                     |
| -------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| 固定のプロバイダー経路                                         | `AgentSpec(model="openai-responses:gpt-5")`                                              |
| 実体のあるネイティブクライアントまたはオフラインの `TestModel` | `HarnessBuilder().build(..., model=native_model)`（`AgentSpec.model=None`）              |
| 実行ごとにテナント、アカウント、OAuth 認証情報を選択           | `AgentSpec.model` に論理名を指定し、実行ごとに新しい `RunBindings.model_resolver` を渡す |
| エージェントグラフ全体で独自のゲートウェイファクトリーを共有   | `HarnessBuilder(gateway_provider_factory=...)` と `gateway@provider:model`               |

## モデルの選択

持ち運び可能な `HarnessState` に認証情報を含めず、`AgentSpec.model` には論理 ID を指定します。実行ごとにネイティブの Pydantic AI `Model` を解決します。

```python title="models_demo.py"
import asyncio
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from pydantic_ai.models.function import FunctionModel


async def respond(messages, info):
    yield "Route selected"


async def resolve(context, model_id):
    assert model_id == "logical:support"
    return FunctionModel(stream_function=respond)


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(model="logical:support"), output_type=str
    )
    result = await executable.run(
        "First question", bindings=RunBindings.embedded(model_resolver=resolve)
    )
    print(result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

ネイティブモデルを同期的に作成・補正するには `infer_model("openai-responses:gpt-5", provider_factory=..., patches=...)` を使います。モデルの公式コンテキスト特性は、`a13n_harness.model_catalog` の `get_official_model_catalog()` で確認できます。

## モデルの特性と設定用エイリアス

ローカルのコンテキスト予算は `AgentSpec.model_characteristics`（`HarnessModelCharacteristics`）、プロバイダーへのリクエストパラメーターは `AgentSpec.model_settings` で指定します。`resolve_model_characteristics` と `resolve_model_settings` で名前付きプリセットを解決することもできます。

```python
from a13n_harness import AgentSpec, HarnessModelCharacteristics
from a13n_harness.models import resolve_model_characteristics, resolve_model_settings
from pydantic_ai.settings import ModelSettings

model = "anthropic:claude-sonnet-5"
spec = AgentSpec(
    model=model,
    model_characteristics=resolve_model_characteristics(
        model,
        aliases=("anthropic:context-1m",),  # context-200k | context-400k | context-1m
        overrides=HarnessModelCharacteristics(compact_threshold=0.85),
    ),
    model_settings=resolve_model_settings(
        model,
        aliases=("anthropic:interleaved-thinking", "anthropic:max-output-128k"),
        overrides=ModelSettings(temperature=0.2),
    ),
)
```

### 画像入力ポリシー

`HarnessModelCharacteristics.image_input` に `ImageInputPolicy` を設定します。リクエスト時の画像処理を無効にするには `None` を指定します。[フィルター](context.md#filters)も参照してください。

| フィールド                                                              | 既定値                 | 意味                                                                     |
| ----------------------------------------------------------------------- | ---------------------- | ------------------------------------------------------------------------ |
| `support_gif`                                                           | `true`                 | GIF のバイナリを許可する（`false` では説明文に置き換える）               |
| `max_images` / `image_retention_ratio`                                  | `20` / `0.6`           | リクエストごとの最大画像数と、上限を超えたときに保持する割合             |
| `max_image_bytes` / `max_image_dimension`                               | `5242880` / `8000`     | 画像 1 枚あたりの base64 バイト数の上限（5 MiB）と、各辺の最大ピクセル数 |
| `split_large_images`（`image_split_max_height`、`image_split_overlap`） | `true`（`4096`、`50`） | 縦長の画像を圧縮前に分割する                                             |

## モデルリクエストのアフィニティ

ゲートウェイのセッションヘッダーと、`openai_prompt_cache_key` の自動挿入を設定します。自動挿入は `gpt-<digit>*` と `openai/gpt-<digit>*` のモデルでは既定で有効です。`A13N_HARNESS_MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED` でも切り替えられます。

```python
from a13n_harness import HarnessBuilder

builder = HarnessBuilder(
    session_affinity_header="x-litellm-session-id",
    openai_prompt_cache_key_enabled=True,
)
```

Harness は `thread_id` から決定的に生成した UUID v5 を、両方に設定します（`a13n_harness.model_affinity` の `derive_model_affinity_id`）。

## 外向き HTTP プロキシ

`create_model_http_client()` で構築した経路は `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY`、`NO_PROXY` を参照します。CIDR ブロックやドメインのサフィックスにも対応します。

## 外向き通信の TLS 検証

Harness が所有する HTTP クライアントは、既定で証明書とホスト名を検証します。ローカルで通信を捕捉してデバッグする場合に限り、起動前にホストプロセスの環境へ `A13N_OUTBOUND_TLS_VERIFY=false` を設定します。
