---
title: App プラグインで Service を拡張する
description: 信頼できる Python 製の App プラグインをパッケージ化してインストールし、Service に独自の API、Console ページ、データベーステーブル、Harness プラグイン、メトリクスを追加します。
---

App プラグインを使うと、Service の認証、ワークスペース、エージェントのランタイムを活用しながら、業務固有の API（`/api/v1/apps/<app_id>/...`）、組織単位のバックグラウンド定期処理、Harness プラグインファクトリ、PostgreSQL テーブル、Console の UI ページを追加できます。

> [!IMPORTANT]
> App プラグインは、Service と同じプロセス内で Service の権限を使って動作します。すべての `control` と `worker`（または `all`）のプロセスに同じバージョンのパッケージをインストールし、App ごとに組織単位で有効にします。

## App のひな型を作成してローカルで実行する

[App プラグインテンプレート](https://github.com/converge-ai-labs/agent-foundation/tree/template/app-plugin)から独立したプロジェクトを生成し、ローカルのスタックを起動します。

```bash
uvx cookiecutter gh:converge-ai-labs/agent-foundation --checkout template/app-plugin
cd my-service-app
make dev
```

`make dev` は PostgreSQL と Redis を起動し、マイグレーションを実行してから、ホットリロードを有効にして Service を起動します。Service はオブジェクトをローカルの `.a13n-dev/objects` に保存し、ローカル組織を初めて作成するときに App を自動で有効にします。その後は Console の **Settings → Organization → App plugins** で App の有効・無効を切り替えられます。実装例の全体は [`examples/service-app-plugin`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/service-app-plugin)を参照してください。

## App の定義を登録する

引数を取らないファクトリを `a13n_service.app_plugins` に公開します。エントリーポイント名は `AppDefinition.app_id` と一致させます。

```toml title="pyproject.toml"
[project.entry-points."a13n_service.app_plugins"]
"acme.reports" = "acme_reports.app:definition"
```

```python title="acme_reports/app.py"
from a13n_service.app_definitions import AppDefinition
from a13n_service.tenancy.app_plugins import app_router
from a13n_service.tenancy.requests import Actor, WorkspaceId

router = app_router("acme.reports")


@router.get(
    "/summary",
    name="get_acme_report_summary",
    openapi_extra={"x-a13n-mcp": True, "x-a13n-mcp-effect": "read"},
)
async def summary(actor: Actor, workspace_id: WorkspaceId) -> dict[str, str]:
    return {"workspace_id": workspace_id, "requested_by": actor.id}


def definition() -> AppDefinition:
    return AppDefinition(app_id="acme.reports", name="Reports", routers=(router,))
```

- **`factory_keys`：** App が所有する Harness プラグインファクトリを宣言します。例えば `factory_keys=frozenset({"acme.audit"})` と指定します。ファクトリは `a13n_harness.plugins` に登録します（[プラグインと拡張機能](../a13n-harness/plugins.md#publish-a-plugin-factory)を参照）。
- **`OrganizationSweep` と `startup`：** プロセスごとのリソースには `startup(runtime, stack)` を使い、App が有効な組織で複数レプリカが動いても安全にバックグラウンド定期処理を行うには `OrganizationSweep` を使います。

## プロセス内 App SDK と実行確定通知を使う

`a13n_service.app_sdk` をインポートすると、Service 標準のスレッドやスケジュール、App が所有するエグレス認証情報を、業務テーブルと同じトランザクションで管理できます。

- **スレッドとメッセージ送信：** App の行をロックする前に `threads.prepare_admission(session, runtime, workspace_id, principal_id, app_id=...)` を呼び出します。その後、`run` 権限を持つワークスペースのサービスアカウントで `threads.create_thread_in_transaction` または `threads.submit_message_in_transaction` を呼び出します。ルートスレッドと、その実行環境を共有する子孫スレッドを更新するには、`threads.update_thread_resources` を使います。
- **App が所有するエグレス認証情報：** トークンは `egress.create_app_credential`、`rotate_app_credential`、`revoke_app_credential` で管理します。App の状態と一緒にコミットするには、それぞれの `*_in_transaction` 版を使います。稼働中のセッションにはコミット後に通知されます。
- **スレッドのエグレスバインディング：** 実行環境を共有するアイドル状態のスレッドのサブツリーに対して、`set_secrets`（`egress.SecretReference`）または `remove_envs` を指定して `threads.update_app_egress_secrets` を呼び出します。既存の通信先と他の所有者のシークレットはそのまま維持されます。未設定のバインディングを初期化する場合は、`initial_destinations` を渡します。例えば `a13n_envd_client.eip.v1` の `AllowlistDestinations(mode="allowlist", hosts=("api.example.com",))` を指定します。
- **実行確定通知：** `AppDefinition(run_seals=(...,))` に `RunSealSubscription(callback, timeout=5)` を登録します。デフォルトでは、実行が `completed`、`failed`、`cancelled` のいずれかで終了すると通知が送られます。`waiting` も対象にするには、`RunSealSubscription` に `statuses=frozenset({"completed", "failed", "cancelled", "waiting"})` を渡します。通知は届かないことも、重複して届くこともあります。`OrganizationSweep` で永続化された状態を照合し、差分を反映してください。

## 業務データを永続化する

`AppDatabase` で App の PostgreSQL テーブルとマイグレーションを管理します。ネイティブリソースの ID は App テーブルの値として保存します。このメモは Workspace ID をインデックス付きの文字列として保存します。

```python title="acme_reports/models.py"
from a13n_service.app_database import AppDatabase
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

database = AppDatabase("acme.reports", migrations="acme_reports:migrations")


class Base(DeclarativeBase):
    metadata = database.metadata


class Note(Base):
    __tablename__ = database.name("notes")
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[str] = mapped_column(index=True)
    body: Mapped[str]
```

`app_router` はハンドラーを呼ぶ前に、Workspace の `read` 権限と組織での App の有効化を確認します。メモを追加する前に `write` 権限を明示的に確認し、App のクエリは認可済みの Workspace に限定します。読み取りには `short_session`、書き込みには `transaction` を使います。どちらも `a13n_service.app_sdk` からインポートできます。

```python title="acme_reports/app.py (continued)"
from a13n_service.app_sdk import require_workspace_access, transaction
from a13n_service.tenancy.requests import CurrentRuntime
from pydantic import BaseModel

from .models import Note, database


class NoteCreate(BaseModel):
    body: str


@router.post("/notes", name="create_acme_note", status_code=204)
async def create_note(note: NoteCreate, actor: Actor, workspace_id: WorkspaceId, runtime: CurrentRuntime) -> None:
    async with transaction(runtime.storage) as session:
        await require_workspace_access(session, actor, workspace_id, "write")
        session.add(Note(workspace_id=workspace_id, body=note.body))
```

`AppDefinition` に `database=database` を渡したら、検証用の PostgreSQL の URL を指定してマイグレーションを作成・検証します。

```bash
a13n-service apps db init --app acme.reports
a13n-service apps db revision --app acme.reports -m "create notes" --scratch-url "$APP_TEST_POSTGRES_URL"
a13n-service apps db check --app acme.reports --scratch-url "$APP_TEST_POSTGRES_URL"
```

`worker` レプリカの起動前に、`control`、`all`、または `a13n-service migrate` が Core とインストール済み App のスキーマを更新します。

ネイティブ ORM との結合や外部キーは、必要に応じて追加できます。`AppDatabase.reference(...)` を使うと、参照先テーブルのマイグレーションを引き受けずにネイティブ外部キーを解決できます。ネイティブテーブルは SDK の互換性契約の対象外です。App をテストした Service のバージョンを固定し、両方のアップグレードを調整して、対象スキーマでマイグレーション履歴とアップグレード手順を検証します。

## Console ページを追加する

`@a13n/console` をバンドルの対象外にしてフロントエンドの ESM エントリーをバンドルし、`AppContribution` をデフォルトエクスポートに指定します。続いて `AppDefinition` に `Frontend` を設定します。

```tsx
import { React, bridgeVersion, useApp, useQuery } from "@a13n/console";
import type { AppContribution } from "@a13n/console";

function ReportsPage() {
  const app = useApp();
  const summary = useQuery({
    queryKey: app.queryKey("summary"),
    queryFn: async ({ signal }) => (await app.request("/summary", { signal })).json(),
  });
  return <div>{summary.data?.workspace_id}</div>;
}

export default {
  bridge: bridgeVersion,
  pages: [{ id: "reports", label: { en: "Reports", "zh-CN": "报告" }, component: ReportsPage }],
} satisfies AppContribution;
```

```python
from a13n_service.app_plugins import Frontend

frontend = Frontend(
    package="acme_reports", directory="static", entry="index.js", styles=("index.css",)
)
```

エディターでの補完と `make typecheck` に使う TypeScript の型宣言を、次のコマンドでエクスポートします。

```bash
python -m a13n_service.console_sdk frontend/.console-sdk/index.d.ts
```

## カスタムメトリクスを出力する

`opentelemetry-api` を使って、App 専用のプレフィックスで業務メトリクスを出力します。Service は `/metrics` エンドポイントで、ホストのメトリクスと一緒に公開します。

```python
from opentelemetry import metrics

meter = metrics.get_meter("acme.reports")
previews = meter.create_counter("acme.reports.previews", description="Report previews completed")
```

属性値の種類が増えすぎないようにします。ワークスペース、ユーザー、実行の ID、加工していない URL、シークレットはメトリクスのラベルに含めないでください。

## App をデプロイして有効にする

1. すべての `control` と `worker` の環境に、同じバージョンの App の wheel をインストールします。自動マイグレーションを無効にしている場合は、`a13n-service migrate` を実行します。
2. 必要に応じて、初回のブートストラップ時に `service.toml` で App を有効にできます。

```toml
[plugins]
bootstrap_enabled_apps = ["acme.reports"]
```

3. インストール済みの App を組織ごとに有効または無効にするには、**Settings → Organization → App plugins** または API を使います。API では組織の ETag を `GET` で取得し、`If-Match` と `{"enabled": true}` を指定して `PUT /api/v1/organizations/{org_id}/app-plugins/acme.reports` を呼び出します。受け付け済みの実行では、その時点で有効だった App のスナップショットが完了まで保持されます。
