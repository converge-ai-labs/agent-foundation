---
title: Harness UI App を組み込む
sidebarTitle: Python App の組み込み
description: Harness UI の Python App をインポートして操作し、共通の設定と SQLite のスレッドを利用したフロントエンドや自動化スクリプトを作ります。
---

Python アプリで Harness UI の YAML 設定、SQLite のスレッド、一時登録した添付ファイル、Run の制御を使うには、`HarnessUiApp` を利用します。アプリ自身が設定とストレージを管理するなら [Harness を直接利用](../a13n-harness/hosting.md)し、ワーカー間で復旧できるマネージド実行には [Service](../a13n-service/index.md) を選びます。

エディターや別言語のアプリから Harness UI をサブプロセスとして起動するには [ACP](agent-client-protocol.md) を使います。

## App を開き、入力を送信して結果を待つ

アプリの Python 環境に `a13n-harness-ui` をインストールし、[セットアップ](setup.md)を完了します。`a13n-harness-ui config path` でルートの `a13n-harness-ui.yaml` を探し、以下を `embedded_chat.py` として保存します。

```python title="embedded_chat.py"
import argparse
import asyncio
from pathlib import Path

from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.settings_loader import load_harness_ui_settings


async def run_once(configuration_file: Path, prompt: str, thread_id: str | None):
    source = await load_harness_ui_settings(configuration_file)
    if source.candidate_error is not None:
        raise source.candidate_error

    async with open_harness_ui_app(
        source.settings,
        configuration_path=source.path,
    ) as app:
        if thread_id is None:
            thread = await app.create_thread(title="Embedded conversation")
            thread_id = thread.thread_id
        else:
            await app.get_thread(thread_id)

        print(f"Thread: {thread_id}")
        receipt = await app.submit_thread(thread_id=thread_id, prompt=prompt)
        operation = await app.wait_root_operation(receipt.receipt_id)
        print(operation.model_dump_json(indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--thread")
    parser.add_argument("prompt")
    args = parser.parse_args()
    asyncio.run(run_once(args.config, args.prompt, args.thread))
```

最初のターンを実行し、同じスレッドで会話を続けます。

```bash
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml "Reply with one short sentence."
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml --thread THREAD_ID "Explain your previous answer."
```

ストレージを分離するには `load_harness_ui_settings(...)` に `data_root=Path(...)` を渡します。[HTTP リスナー](http-api.md)を起動せずにブラウザーモードの共同作業機能を有効にするには、`open_harness_ui_app(...)` に `host_mode="webui"` を渡してください。

## 実行レシート・追加指示・保持中のツールを扱う

`submit_thread()` はプロセス内で有効な `RootRunReceipt(receipt_id, thread_id, submitted_at)` を返します。操作結果の `execution`、`continuation`、`environment` の 3 項目をそれぞれ確認してください。

| 操作                                   | `HarnessUiApp` のメソッド                                                                                             |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Run の確認、待機、追加指示、キャンセル | `get_root_operation`、`wait_root_operation`、`active_root_operation`、`steer_root_operation`、`cancel_root_operation` |
| 保持中のツールの確認・キャンセル       | `tool_executions(thread_id, offset=0, limit=20)`、`cancel_tool_execution(thread_id, execution_id)`                    |
| スレッドの作成・一覧表示・取得         | `create_thread`（`NewThreadDefaults`）、`get_thread`、`list_threads`、`get_thread_transcript`                         |
| スレッドのメタデータや選択の編集       | `update_thread_metadata`、`update_thread_configuration`、`patch_thread_configuration`                                 |
| 委任したサブエージェントの制御         | `query_child_executions`、`wait_child_executions`、`steer_child_execution`、`cancel_child_execution`                  |

信頼済みのホストは、会話履歴に混ぜることなく、スレッドごとの業務メタデータとリクエストヘッダーを再起動後も保持できます。

```python
from a13n_harness_ui.external_context import ExternalContext

await app.set_thread_external_context(
    thread_id=thread_id,
    context=ExternalContext(metadata={"tenant": "acme"}, headers={"x-trace-id": "trace-123"}),
)
```

## 保留中の項目すべてに応答する

操作が一時停止したら（`status == "suspended"`）、保留中の質問、ツール実行の承認、外部ツールの呼び出しにまとめて応答します。

1. `await app.thread_decisions(thread_id=...)` を呼び出し、`expected_continuation_id` を読み取ります。
2. 保留中の項目ごとの `QuestionResponse`、`ApprovalDecision`、`ExternalToolResult` を入れた `DecisionResponseBatch`（`a13n_harness_ui.surfaces`）を組み立てます。省略した承認は拒否とみなされ、省略した外部呼び出しは失敗します。
3. `await app.respond_decisions(thread_id=..., response=...)`（または低レベルの `respond_thread()`）で応答し、返されたレシートを使って結果を待ちます。

実行中の Run で MCP のインラインフォームや URL 確認を扱うには、`mcp_input_enabled=True` で App を開き、`mcp_input_requests(thread_id)` を定期的に確認するか、`ThreadWatch.snapshot.mcp_inputs` を監視します。`McpInputResponse`（`accept`、`decline`、`cancel`）を `respond_mcp_input(thread_id, request_id, response)` に送って回答します。保持中の MCP セッションは `mcp_status(thread_id)` と `close_mcp_integration(thread_id, server_id)` で管理できます（[MCP](mcp.md#connection-lifetime-and-protocol)）。

## 添付の事前登録・ストリームの監視・連携機能の登録

添付するファイルをスレッドに事前登録し（最大 8 ファイル、1 ファイルにつき 10 MiB、合計 20 MiB まで）、入力を送信する際にその ID を参照します。

```python
from a13n_harness_ui.thread_files import AttachmentUpload

attachment = await app.stage_thread_attachment(
    thread_id=thread_id,
    upload=AttachmentUpload(
        name="notes.txt",
        data=b"The release needs a setup guide and a smoke test.",
        media_type="text/plain",
    ),
)
receipt = await app.submit_thread(
    thread_id=thread_id,
    prompt="Summarize the attached notes.",
    attachment_ids=(attachment.attachment_id,),
)
```

状態遷移を取りこぼさず UI に反映するには、`async with app.watch_thread(root_thread_id=...) as watch:` を使います。`watch.snapshot` を取得する前に購読を開始するため、`watch.events` から状態遷移を漏れなく取得できます。`live_events` と `summary_events` は、カーソルを使った再接続に対応します。

`open_harness_ui_app(..., integrations=...)` に `HarnessUiIntegrations` を渡すと、信頼済みの [Connector](connectors.md#develop-a-trusted-connector)、ホストの Capability、Environment プロバイダー、[プラグイン](extensions-and-mcp.md)を登録できます。OpenTelemetry との連携には[トレース](observation.md)を参照してください。テストを分離するには、一時的な `data_root` を使い、`pricing_auto_update` を無効にし、`A13N_OFFICIAL_MODELS_AUTO_UPDATE=0` を設定します。

## OAuth Model プロバイダーを開発する

`AcmeProvider` を `acme_provider.py` に保存します。この実行可能な SDK の例では、擬似的な認可グラントと、入力に対して決まった結果を返すモデルを使用します。上流サービスに接続せずに Harness UI のセットアップとモデル選択を確認できます。実装時はデバイス認可と更新のメソッドを `ctx.http_client` 経由の OAuth リクエストに置き換え、`build_model` からネイティブの Pydantic AI Model を返してください。Bearer 認証には、渡されたクライアントと `ctx.bearer_auth()` を使います。

```python
from a13n_harness_ui.model_providers import (
    AuthorizedAccount, BuildModelContext, DeviceChallenge,
    ModelProviderDeclaration, ModelProviderPlugin, OAuthContext, PluginModelSuggestion,
)
from pydantic_ai.models.test import TestModel


class AcmeProvider(ModelProviderPlugin):
    def declaration(self) -> ModelProviderDeclaration:
        return ModelProviderDeclaration(
            provider_key="acme-cloud",
            display_name="Acme Cloud",
            login_methods=("device",),
            allowed_origins=("https://models.acme.example",),
            models=(PluginModelSuggestion(model_id="demo", label="Acme Demo"),),
            default_model="demo",
        )

    async def start_device_login(self, ctx: OAuthContext) -> DeviceChallenge:
        return DeviceChallenge(
            verification_url="https://models.acme.example/activate",
            user_code="DEMO-1234", expires_in=60, poll_interval=2, state={},
        )

    async def poll_device_login(
        self, ctx: OAuthContext, challenge: DeviceChallenge
    ) -> AuthorizedAccount | None:
        return AuthorizedAccount(
            upstream_account_id="demo-user", credentials={"access_token": "demo-token"}
        )

    async def refresh_credentials(
        self, ctx: OAuthContext, current: AuthorizedAccount
    ) -> AuthorizedAccount:
        return current

    def build_model(self, ctx: BuildModelContext) -> TestModel:
        return TestModel(custom_output_text="Hello from Acme")
```

登録方法を一つ選びます。プラグインを配布する場合は、プラグインパッケージの `pyproject.toml` に以下のエントリーを加え、Harness UI と同じ環境にインストールして、起動中のアプリを再起動します。

```toml
[project.entry-points."a13n_harness_ui.model_providers"]
acme-cloud = "acme_provider:AcmeProvider"
```

```bash
uv tool install a13n-harness-ui --with acme-provider
a13n-harness-ui extensions
a13n-harness-ui login acme-cloud
a13n-harness-ui auth status acme-cloud
```

組み込みアプリでは、同じクラスを直接登録します。

```python
from a13n_harness_ui.app import HarnessUiIntegrations, open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings
from acme_provider import AcmeProvider

app_context = open_harness_ui_app(
    HarnessUiSettings(),
    integrations=HarnessUiIntegrations(model_providers=(AcmeProvider(),)),
)
```

どちらの登録方法でも、セットアップと **Settings → Models** に Acme Cloud が表示されます。プラグインは Harness UI のプロセス内で信頼済みの Python コードとして動作します。インポート、インスタンス化、宣言では I/O を行わないでください。機密情報を含まない設定には `configuration_model` を使います。ブラウザーや URL の貼り付けによるコールバックを使う場合は、`LoopbackCallbackSpec` を宣言し、渡されたリダイレクト先、PKCE、state から認可 URL を組み立てます。
