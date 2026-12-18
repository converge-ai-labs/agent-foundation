---
title: クラウドプロバイダーの設定と制限
sidebarTitle: クラウドプロバイダー
description: E2B、Daytona、Modal、Vercel、Sprites、boxd、kosa8 のクラウドサンドボックスで、ネイティブ実行や Envd 経由の実行、独自のデスクトップイメージを設定します。
---

[環境の概要](index.md#choose-a-backend)でクラウドバックエンドを選び、[設定](configuration.md)に従って入力を管理します。返されたターゲットの参照は、[ライフサイクル](lifecycle.md)に従って永続化してください。

## クラウドプロバイダー

Daytona と Modal は Envd 経由で実行します。E2B、Vercel、Sprites はネイティブの Files & Shell と Envd の両方に対応し、boxd と kosa8 はネイティブの Files & Shell のみを提供します。API キーは認証情報ストアに保管し、レシピや保存済みの `EnvironmentState` にはシークレットを含めないでください。

| プロバイダー   | バックエンド設定                                                                 | 認証情報のフィールド          | よく使うレシピ設定                                                                                                    |
| -------------- | -------------------------------------------------------------------------------- | ----------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| E2B            | `domain`、任意の `api_url`                                                       | `api_key`                     | `template`、`execution`、`preparation`、`desktop`、`user`、`root`、`allow_internet_access`、`timeout_seconds`         |
| Daytona        | `organization_id`、`target`（既定値 `us`）                                       | `api_key`                     | `snapshot`（`"auto"` またはスナップショット名）、`desktop`、`desktop_assistance`                                      |
| Modal          | 任意の `workspace`、`app_name`（`a13n-sandboxes`）、`environment_name`（`main`） | `token_id`、`token_secret`    | `image`（`"auto"` またはイメージ ID）、`desktop`、`desktop_assistance`、`cpu`、`memory`（MiB）、`timeout_seconds`     |
| Vercel Sandbox | `team_id`、`project_id`                                                          | `api_key`（アクセストークン） | `execution`、`snapshot`（`"auto"` または ID）、`desktop`、`runtime`、`vcpus`、`timeout_seconds`                       |
| Fly.io Sprites | `organization`                                                                   | `api_key`（Sprites トークン） | `region`、`execution`、`desktop`                                                                                      |
| boxd           | `region`（`fra` または `nyc`）、任意の `organization`                            | `api_key`                     | `size`（`1x4`〜`8x32`）、`volumes`、`from_snapshot`、`auto_suspend_timeout_seconds`、`auto_hibernate_timeout_seconds` |
| kosa8          | なし                                                                             | `api_key`                     | 任意の `region`（`us` または `us-ash1`）、`size`（`2x4`〜`16x32`）、`image`、`disk_gb`、`docker`、`ttl_seconds`       |

### 再接続とライフサイクル

管理側でターゲットを作成または起動し、返された `EnvironmentState` をエージェントの実行前に永続化します。実行ごとに固定ターゲット用のコネクターで接続し、使い終わったら管理側で停止または破棄します。

| プロバイダー   | 停止・再開時の動作                                                                         | メモリの保持 | 有効期限と延長                                                                                      |
| -------------- | ------------------------------------------------------------------------------------------ | ------------ | --------------------------------------------------------------------------------------------------- |
| E2B            | 標準の一時停止と再開でディスクを保持                                                       | あり         | サンドボックス全体の TTL を更新可能（`timeout_seconds`、既定値 `3600`）                             |
| Daytona        | 標準の停止と起動に対応（アーカイブ済みのサンドボックスも対象）                             | 保証なし     | 自動削除を無効化し、組織で強制される固定 TTL がないことが必要                                       |
| Modal          | 停止時にファイルシステムのスナップショットを作成し、`start()` で新しいサンドボックスを作成 | なし         | 実行時の TTL は最大 24 時間。スナップショットに有効期限はなく、再開・破棄時に削除                   |
| Vercel Sandbox | 名前付きサンドボックスの標準の停止と再開でディスクを保持                                   | なし         | セッションのタイムアウトは総時間の上限まで延長できる。停止時のスナップショットに有効期限なし        |
| Fly.io Sprites | 明示的な `stop()` はない。アイドル状態に応じて自動でスリープし、実行時に復帰               | 保証なし     | スリープしても永続ディスクは残る。利用終了時は明示的に破棄する                                      |
| boxd           | 標準の休止状態と復帰でディスクと RAM を保持                                                | あり         | 固定の有効期限なし。任意の `auto_hibernate_timeout_seconds` により、明示的に `start()` するまで休止 |
| kosa8          | 標準のスリープと復帰でディスクとメモリを保持                                               | あり         | アイドル時のスリープは無効。任意の `ttl_seconds` を指定すると期限後にサンドボックスを削除           |

### E2B ランタイム

独自にビルドせずネイティブの Files & Shell（`/home/user`、`/usr/bin/python3`）を使うには `template: "base"` を指定します。作成から自動削除までを試すには `cd examples/environment-provider && uv run python -m a13n_environment_example.e2b` を実行します。

```python
import os
from a13n_service.providers.environments.e2b.definition import E2B

recipe = {"template": "base", "timeout_seconds": 300}
async with await E2B.open_provider(
    configuration={"domain": "e2b.dev"}, credential={"api_key": os.environ["E2B_API_KEY"]}
) as provider:
    state = await provider.create(recipe, environment_id="env-example", operation_id="op-create")
    await state_store.publish(environment_key, state)
    connector = E2B.execution.execution_connector(
        E2B.execution_environment(recipe),
        credential={"api_key": os.environ["E2B_API_KEY"]},
        environment_id="env-example",
        state=state,
    )
result = await executable.run("Inspect the sandbox", environment=PreparedSource(connector))
```

ネイティブの E2B では、サンドボックスの TTL とは別に観測バッファを制限します（`max_active_observations=128`、`max_observation_bytes=1 MiB`、`max_retained_output_bytes=128 MiB`、`request_timeout_seconds=30`）。デスクトップなしでヘッドレスの Envd を使うには、glibc 2.39 以降のテンプレート（Debian 13 / Ubuntu 24.04 以降）と `{"template": "your-base", "execution": "envd_http", "preparation": "headless", "timeout_seconds": 1200}`（`>= 960` 秒）を使います。

### E2B デスクトップの準備

Service で **Automatic desktop**（`{"template": "auto", "execution": "envd_http", "desktop": true, "desktop_assistance": true}`）を有効にすると、非公開のデスクトップテンプレートを自動でビルドして再利用します。Linux `amd64` の Envd バイナリから独自のテンプレートを作ることもできます。

```bash
cd examples/environment-provider && uv sync --locked
uv run python desktop_template.py my-envd-desktop --binary /absolute/path/to/linux-amd64/a13n-envd
```

ファイル、シェル、[コンピューター操作](../a13n-envd/computer-use.md)は `/workspace` で EIP 経由で実行されます。人による画面の閲覧と操作の引き継ぎはデスクトップスーパーバイザーが制御し、その権限を取り消せます。

### Daytona

Daytona で組織の既定リージョンを設定し、Sandbox と Snapshot の権限がある API キーを用意します。`snapshot: "auto"`（2 vCPU、4 GiB RAM、10 GiB ディスク）を使うと、ヘッドレスまたはデスクトップの Envd を自動で準備できます。実行に必要な権限だけを持つキーを使うには、独自のスナップショットを先にビルドします。

```bash
uv run --with daytona==0.225.0 python examples/environment-provider/daytona_desktop_snapshot.py \
  my-envd --region us --binary /absolute/path/to/linux-amd64/a13n-envd
```

エージェントの操作は `/workspace` でポート `8888` の EIP を使います。人によるデスクトップ操作の支援は、ポート `6081` の署名付き短期ルートを使います。

### Modal

`token_id` と `token_secret` を指定し、`image` を省略するか `"auto"` にします。ヘッドレスなら `desktop=false`、コンピューター操作と人の支援を使うなら `desktop=true`（2 CPU / 4096 MiB）を指定します。Modal と Daytona の自動ビルドでは、任意でダイジェストに固定した `base_image`（glibc >= 2.39、UID/GID 1000 は未使用）も指定できます。あらかじめ Envd をインストールした独自のイメージは、次のようにビルドします。

```sh
uv run --locked python examples/environment-provider/modal_desktop_image.py \
  --app a13n-sandbox-dev --binary /path/to/linux-amd64/a13n-envd
```

生成された `"image": "im-..."` を、`"envd_management": "preinstalled"`、`"startup_command": ["a13n-sandbox-entrypoint", "a13n-sandbox-desktop", "a13n-envd", "supervise"]` と合わせて指定します。EIP は `/workspace`（UID/GID 1000）で動作し、ビューアーのポート `6081` とは別の TLS ポート `8888` を使います。

### Vercel Sandbox

ネイティブの Files & Shell には `execution: "native"`（`/vercel/sandbox`）を使います。`/workspace`（UID/GID 1001）で Envd を用意するには `{"execution": "envd_http", "snapshot": "auto", "desktop": false, "timeout_seconds": 2700}` を使います。コンピューター操作と人によるアクセスには `desktop: true` を指定します。`uv run --locked python examples/environment-provider/vercel_desktop_snapshot.py --binary /path/to/linux-amd64/a13n-envd` で独自のスナップショットを先にビルドし、`"envd_management": "preinstalled"` とバックグラウンドで動かす `startup_command` を渡すこともできます。

### Fly.io Sprites

Sprites でネイティブ実行を選ぶと、既定の作業場所は `/home/sprite` です。`execution="envd_http"`（`desktop=false`）を指定すると、ヘッドレスの Envd がインストールされます。Service でデスクトップを有効にすると、[Sprites のデスクトップを自動で用意](../a13n-service/computer-use.md#automatic-sprites-desktops)できます。Sprites はアイドル状態になると自動でスリープし、実行時に復帰するため、`stop()` は呼び出しません。

### boxd

各環境には、`/home/boxd` を作業場所とする独立した [boxd](https://boxd.sh?ref=agent-foundation) VM が割り当てられます。`pip install a13n-harness[boxd]` でインストールし、`boxd auth keys create <name>` で API キーを作成します。`stop()` はディスク、メモリ、プロセスを保持したまま休止状態にし、`start()` で復帰します。

### kosa8

[kosa8](https://kosa8.com) のダッシュボードで、サンドボックスを稼働させる組織の API キーを作成します。プロバイダーは追加の依存関係なしで kosa8 Cloud REST API を利用します。各環境にはマイクロ VM が割り当てられ、既定のルートは `/workspace` です。レシピの `region` に `us` または `us-ash1` を指定すると新規インスタンスの配置先を選べます。省略すると組織の既定値を使います。

`size` は `2x4`、`4x8`、`8x16`、`16x32`（vCPU × GiB）から選びます。`image` を省略すると、そのサイズに対応し `python3` を含む Ubuntu テンプレート `universal-<size>` を使います。独自のイメージを使う場合、`python` と `shell` にイメージ内の実行ファイルを指定します。準備状況のチェックでは、設定された Python を確認します。`disk_gb` と `docker: true` には明示的なイメージ指定が必要です。Docker を使うにはイメージ内に `dockerd` も必要です。

`stop()` はメモリ、ディスク、プロセスを保持したままサンドボックスをスリープさせ、`start()` はこれを復帰させます。アイドル時のスリープは無効です。新しい実行の接続時にサンドボックスがスリープ中なら、接続を拒否します。すでに接続を開いていた場合は、後からスリープしたサンドボックスをファイルまたはシェルの呼び出しで復帰させることができます。`ttl_seconds` を設定すると、指定した秒数が経過した後に kosa8 がサンドボックスを削除します。Service は期限を延長しません。

### 組み込み先での設定

Python の組み込み先ホストから直接接続するには、`select_builtin_environment_providers` と永続化済みの `EnvironmentState` を使います。

```python
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers

(DAYTONA,) = select_builtin_environment_providers(("daytona",))
connector = DAYTONA.execution_connector(
    {"snapshot": "my-envd"},
    configuration={"organization_id": "your-organization"},
    credential={"api_key": api_key},
    environment_id="env-workspace",
    state=saved_state,
)
async with await connector.open() as execution:
    assert execution.operations.files is not None
    listing = await execution.operations.files.list("/", max_results=20)
```

### クラウドでの検証

通常はアダプターのオフライン単体テストを実行します。実際のクラウドで確認するには、対象プロバイダーに限定した認証情報を使って明示的に実行します。この検証は課金対象のサンドボックスを割り当て、終了時に削除します。

```sh
A13N_TEST_CLOUD_PROVIDERS=daytona make test \
  PYTHON_TEST_DIRS=packages/a13n-service/tests/environment_providers/test_cloud_live.py
```

ベンダーの SDK ドキュメント：[E2B](https://e2b.dev/docs)、[Daytona](https://www.daytona.io/docs/en/python-sdk/async/async-sandbox/)、[Modal](https://modal.com/docs/guide/sandbox-snapshots)、[Vercel Sandbox](https://github.com/vercel/sandbox)、[Sprites](https://docs.sprites.dev/api/dev-latest/exec/)、[boxd](https://docs.boxd.sh/reference/python-sdk?ref=agent-foundation)、[kosa8](https://docs.kosa8.com/guides/cloud/)。
