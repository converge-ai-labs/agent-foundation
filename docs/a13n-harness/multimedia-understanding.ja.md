---
title: マルチメディアの理解
description: Harness で画像、音声、動画、メディアの URL を、モデルへのネイティブなマルチモーダル入力や専門のメディア解析エージェントで調べます。
---

エージェントは `view(file_path, instructions=...)` でワークスペースのメディアファイルを調べ、`read_media_url(url, instructions=None, media_type=None)` で直接アクセスできる HTTP(S) のメディアリソースを調べます。

| 設定                                                       | 処理経路                                                 |
| ---------------------------------------------------------- | -------------------------------------------------------- |
| `AgentSpec.model_characteristics` にモダリティを宣言済み   | 元のバイト列を `BinaryContent` としてモデルに直接送信    |
| モダリティは未宣言で、フォールバックプロバイダーは設定済み | 専用のフォールバックモデルまたは独自のプロバイダーで解析 |
| どちらも未設定                                             | `media_understanding_unavailable` を返す                 |

## モデルが直接扱える入力を宣言する

使用中のモデルとトランスポートがネイティブに対応するバイナリ入力のモダリティだけを宣言します。

```python
from a13n_harness import AgentSpec, HarnessModelCharacteristics, ModelCapability

agent_spec = AgentSpec(
    model="google-cloud:gemini-3.5-flash",
    model_characteristics=HarnessModelCharacteristics(
        capabilities=frozenset({
            ModelCapability.IMAGE_UNDERSTANDING,
            ModelCapability.VIDEO_UNDERSTANDING,
            ModelCapability.AUDIO_UNDERSTANDING,
        })
    ),
)
```

## フォールバック用のメディア理解モデルを設定する

主モデルがテキスト専用の場合や、対象のモダリティに対応していない場合は、環境変数か実行ごとの `RunBindings` でフォールバックモデルを指定します。

| モダリティ | モデル経路の環境変数                     | 任意の `ModelSettings` の JSON を指定する環境変数 |
| ---------- | ---------------------------------------- | ------------------------------------------------- |
| 画像       | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL` | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL_SETTINGS` |
| 動画       | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL` | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL_SETTINGS` |
| 音声       | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL` | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL_SETTINGS` |

解決済みのモデルや、`supports(kind)` と `async understand(request, *, usage=None)` を実装する独自プロバイダーを `RunBindings` に渡すこともできます。

```python
from a13n_harness import RunBindings
from a13n_harness.toolsets import AgentMediaUnderstandingProvider

provider = AgentMediaUnderstandingProvider(
    models={"audio": audio_model, "image": image_model},
    model_ids={"audio": "audio-default", "image": "image-default"},
    model_settings={"audio": {"temperature": 0.1}},
)
bindings = RunBindings.embedded(file_media_understanding=provider)
```

## 上限と利用量の記録

- **上限:** 画像は 100 MiB まで（既定では準備した画像やセグメントごとに base64 で 5 MiB）、音声と動画は 16 MiB までです。`read_media_url` は、最初の URL と最大 5 回のリダイレクト先を `RunConfiguration.allowed_hosts` に照らして確認します。
- **利用量と権限:** 補助呼び出しの利用量は `files.media_understanding`（`filesystem.view`）、`media.url_understanding`（権限 ID は `media.read_video_url`）に記録されます。
