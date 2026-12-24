---
title: Harness UI のトレース
sidebarTitle: トレース
description: Harness UI の OpenTelemetry トレースとメトリクスを Logfire、Langfuse、ローカルの OTLP コレクターへ送り、プロンプト、ツールのスパン、トークン使用量を確認します。
---

トレースを使うと、Run のどこに時間がかかったか、どの Model とツールを使ったか、継続データの保存が成功したかを確認できます。トレースはデフォルトで無効です。[最初の会話](setup.md)が動作することを確認し、OTLP/HTTP コレクターを用意してください。または後述のリポジトリのローカル開発手順を使えます。

## OTLP の自動エクスポートを有効にする

1. **`none` でエクスポートを確認します。** Bash 互換のターミナルでコレクターの URL と認証情報を設定します。Langfuse または Logfire を使う場合は、後述のエンドポイントとヘッダーを指定してください。

   ```bash
   export A13N_HARNESS_TRACE_LEVEL=verbose
   export A13N_HARNESS_TRACE_CONTENT=none
   export A13N_HARNESS_METRICS=off
   export OTEL_SERVICE_NAME=a13n-harness-ui
   export OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local
   export OTEL_TRACES_EXPORTER=otlp
   export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
   export OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector.example
   export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_COLLECTOR_CREDENTIAL'
   ```

   `a13n-harness-ui` または `a13n-harness-ui webui` を起動し、短いテストメッセージを送ります。コレクターで `harness_ui.root`、`harness.run`、モデルのスパンを確認します。`none` では所要時間と ID が表示され、プロンプトや応答の本文は省略されます。

2. **`standard` で内容を確認します。** エクスポートポリシーで会話履歴とツールの内容の送信が許可されている場合は、`export A13N_HARNESS_TRACE_CONTENT=standard` を実行し、Harness UI を再起動して新しいメッセージを送ります。新しいトレースでモデルのメッセージとツールの結果を確認します。

環境変数は CLI、WebUI、組み込み App の**起動前**に設定します。`OTEL_EXPORTER_OTLP_ENDPOINT` にはベース URL を指定します。トレース専用の `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` には `/v1/traces` まで含めてください。バックエンドを切り替える際は、競合する `OTEL_EXPORTER_OTLP_TRACES_*` の上書き設定を解除します。

ホスト側にプロバイダーがない場合、App は専用の OTLP/HTTP トレーサープロバイダーを作成します。自動セットアップは `OTEL_TRACES_EXPORTER=otlp` または `none` と、`http/protobuf` に対応します。OTel 標準のリソース、サンプリング、バッチ処理、TLS、タイムアウトの設定が適用されます。`OTEL_SDK_DISABLED=true` で SDK の自動セットアップを無効にします。メトリクスには別途メータープロバイダーを設定してください。

App が自動設定するエクスポーターは gzip を使い、1 リクエストあたり非圧縮の protobuf を最大 16 MiB に制限します。コレクターやプロキシでより小さな上限が必要な場合は、`A13N_OTLP_TRACES_MAX_REQUEST_BYTES` にバイト数を指定してください。圧縮方式は `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` または `OTEL_EXPORTER_OTLP_COMPRESSION` で上書きできます。

トレースが届かない場合は、エンドポイント、認証情報、シグナル別の上書き設定、サンプリング設定と[ローカルの診断情報](automation-and-troubleshooting.md#logs-updates-and-exit)を確認してください。応答が返ればモデルの実行を確認でき、トレースが観測できればエクスポートも確認できます。保存した会話はトレースの設定やバックエンドの保持期間とは独立して利用できます。

## Langfuse

リージョンのエンドポイントまたはセルフホスト環境の URL を使います。Bearer 認証では Langfuse のトークンとプロジェクト ID を指定します。

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Bearer%20YOUR_TOKEN,langfuse-project-id=YOUR_PROJECT_ID,x-langfuse-ingestion-version=4'
```

Basic 認証では次の行でヘッダーを置き換えます。`public-key:secret-key` を改行なしの Base64 にエンコードしてください。どちらの例も OTLP 経由で v4 のリアルタイム取り込みを使用します。

```bash
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Basic%20BASE64_PUBLIC_KEY_COLON_SECRET_KEY,x-langfuse-ingestion-version=4'
```

Langfuse で `session.id` に Thread ID を指定して検索します。各ターンに個別のトレースがあります。インラインの子 Run は親とセッションを共有します。非同期の子 Run は自身の Thread ID を `session.id` として、リンクされた新しいトレースを開始します。`root_thread_id` で絞り込むと、関連するトレースをまとめて確認できます。

## Logfire

トレースポリシーは維持し、エンドポイントとヘッダーを両方とも置き換えます。

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://logfire-us.pydantic.dev
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_LOGFIRE_WRITE_TOKEN'
```

プロジェクトの書き込みトークンとリージョンを使用します。EU のプロジェクトでは `https://logfire-eu.pydantic.dev` を使います。Harness はすでに Agent を計装しているので、重ねて `logfire.instrument_pydantic_ai()` を呼び出さないでください。

組み込み先のホストが Logfire または OTel プロバイダーをすでに管理している場合、そのプロバイダーを App に渡します。[組み込み](embedding.md)の非同期エントリーポイントで `settings` と `configuration_path` を読み込んだ後、次のコードを使います。

```python
from a13n_harness import HarnessInstrumentation, HarnessTraceContent
from a13n_harness_ui.app import open_harness_ui_app

instrumentation = HarnessInstrumentation(
    tracer_provider=provider,
    trace_content=HarnessTraceContent.NONE,
)
async with open_harness_ui_app(
    settings,
    configuration_path=configuration_path,
    instrumentation=instrumentation,
) as app:
    thread = await app.create_thread()
    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Say hello.")
    operation = await app.wait_root_operation(receipt.receipt_id)
    print(operation.status)
```

ここで `provider` はホストで設定済みのトレーサープロバイダーです。明示的な計装設定は環境変数による選択よりも優先されます。明示的な `None` は UI と Harness の観測を無効にします。デフォルトの選択では、`A13N_HARNESS_*` のポリシーで既存のグローバル OTel プロバイダーを利用できます。どちらの外部プロバイダーについても、エクスポートと終了処理はホストが担当します。App が外部プロバイダーを置き換えたり、エクスポーターを追加したりすることはありません。

UI と Harness のメタデータの付加は、どちらの利用方法でも動作します。個別に計装している SDK は組み込み先のホスト側で管理してください。旧 `HarnessUiSpanProcessor` は提供を終了しています。

## リポジトリでの開発

準備した[ソースのチェックアウト](installation.md#run-from-source)でローカルの Langfuse を起動し、スクリプトによる App のスモークテストを実行します。

```bash
make langfuse-up
make harness-ui-smoke
```

スモークテストはローカルのスクリプト化されたモデルを使い、スレッド ID と Run ID を出力します。Langfuse で 2 つのルートトレースと、それにリンクされた子トレースを確認してください。使い捨てのインスタンスは `var/harness-ui-smoke/<id>/` に残ります。実モデルの認証情報は不要です。

対話型の作業をトレースするには `make cli` を実行します。チェックアウト固有の設定とデータを使い、Git の追跡対象外の `dev/harness-ui/.env` を明示的に読み込みます。ランチャーは、その非公開ファイルが存在しない場合だけサンプルから作ります。実際の会話を扱う前に、収集内容のポリシーを確認してください。`CLI_ARGS` で通常の CLI オプションを渡し、`HARNESS_UI_ENV` で別の非公開の環境変数ファイルを選べます。

Harness 本体の開発手順では、別途 `dev/harness/.env` と `make harness-dev HARNESS_ARGS=summary` を使います。Harness のランチャーが `opentelemetry-instrument` でプロバイダーを初期化するのに対し、Harness UI のランチャーは App の自動セットアップを使います。

## デプロイメント環境

新しい観測データに `local` ラベルを付けるには `OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local` を設定します。開発用テンプレートにはこの値が含まれています。既存の非公開の環境変数ファイルでは他のリソース属性と合わせて設定し、App を再起動してください。シェルでエクスポートした値がファイルより優先されます。

このラベルはデプロイメントを表し、実行 Environment のプロファイルやマウント名には依存しません。既存のトレースのラベルは変わりません。外部プロバイダーを使う場合は、ホストでそのプロバイダーのデプロイメントリソースを設定します。

## ルートから実行内容をたどる

1. ルートの `harness_ui.root`、または子セグメントの `harness_ui.subagent` を開き、操作の状態、スレッド ID、Run ID を確認します。アプリケーションのスパンには実行に加え、準備と継続データの保存も含まれます。
2. `configuration` を展開し、取り込まれた Agent、Model、Capability、連携機能、Environment を確認します。この概要には上限があり、プロンプト、認証情報、エンドポイント、ファイルシステムのルートは含まれません。
3. `harness.run` とモデル・ツールのスパンをたどり、所要時間、復旧、使用量、費用を確認します。リクエスト単位のモデルフィールドには、Model リゾルバーによる変更が反映されます。
4. 委任した作業は `root_thread_id` で絞り込みます。`parent_thread_id`、`subagent_role`、`execution_id`、`segment_index` で子のセグメントを識別します。再開した子はスレッド ID・セッション ID を維持し、`resumed_from_execution_id` を追加したうえで別のトレースを開始します。

子をディスパッチする際の Link は、有効なライブトレースのコンテキストを結び付けます。永続化された実行の系譜はトレースコンテキストより長く残る場合があります。実行中の親のコンテキストが残っていなければ、再開した子は新しいトレースを開始します。通常のキャンセルはキャンセルとして記録され、スパンはエラー扱いになりません。

### ホスト側の処理段階とスキルの確認

| スパンまたはフィールド                  | 確認できること                                             |
| --------------------------------------- | ---------------------------------------------------------- |
| `harness_ui.prepare`                    | 設定、状態の読み込み、Environment の準備が成功したか       |
| `harness_ui.finalize`                   | Environment の終了処理と継続データの保存が成功したか       |
| `a13n.phase.step`                       | 準備または終了処理のどの段階で失敗したか                   |
| `a13n.ui.continuation.status`           | 次の Run に向けて継続データが選択されたか                  |
| 操作ルートと `harness.run` のスキル概要 | このスレッドでどのスキルが利用可能で、実際に読み込まれたか |

回答が表示されていてもアプリケーションの操作が失敗した場合は、タスクを再試行する前に終了処理を確認してください。Harness の Run が成功しても保存に失敗する場合があります。スパンが記録するのは `SKILL.md` を読み込んだ事実です。Agent が手順をどう適用したかは、後続のツール呼び出しと出力から確認してください。

## 収集する内容と制限

実際の会話をエクスポートする前に、収集内容のポリシーを選びます。

| `A13N_HARNESS_TRACE_CONTENT` | 収集する内容                                                                 |
| ---------------------------- | ---------------------------------------------------------------------------- |
| `none`                       | 構造に関する診断情報。通常の実行の本文は省略します                           |
| `standard`                   | 操作ルートの現在の送信内容と最終出力、およびネイティブのモデル・ツールの内容 |
| `full`                       | 標準の内容に加え、上流側のバイナリとリクエストのパラメーター                 |

操作ルートの入出力はそれぞれ最大 8 KiB です。値がない、または一部しかない場合は `a13n.input.capture` と `a13n.output.capture`、切り詰めのフラグを確認してください。ルートではネイティブメディアを説明する情報のみを記録し、バイナリ、全履歴、認証情報、生の例外、チェックポイント本体は複製しません。上流のモデル・ツールのスパンは独自の収集ルールに従うため、`none` でも例外、Agent の説明、メタデータ、ツールスキーマが含まれる場合があります。エクスポート方針を決める際は [Harness のトレース](../a13n-harness/observation.md)を参照してください。

App の停止時は、実行中の作業と連携リソースを閉じた後、待機時間の予算内で、イベントループの外から自身のエクスポーターに残ったデータの送信を試みます。エクスポートはベストエフォートです。作業を再開するときの正本は、ローカルストレージに保存したスレッドの状態です。
