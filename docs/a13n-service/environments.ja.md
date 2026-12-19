---
title: 実行環境
description: Service で Docker、Kubernetes、E2B、Daytona、Modal、Vercel、Sprites のサンドボックスを用意し、プロバイダーを直接指定するかテンプレートを使ってインスタンスを作成する方法を説明します。アイドル時のポリシーの管理や、永続ワークスペースをスレッドにマウントする手順も紹介します。
---

タスクでファイル操作、シェルコマンドの実行、デスクトップ操作が必要な場合は、エージェントに実行環境を割り当てます。

実行環境の設定には、次の 4 つの要素が関わります。

| 要素                 | 設定内容                                                             | 役割                                                             |
| -------------------- | -------------------------------------------------------------------- | ---------------------------------------------------------------- |
| プロバイダー         | Docker エンジン、Kubernetes クラスター、クラウドアカウントのいずれか | Service がその基盤上でインスタンスを作成できるようにします       |
| テンプレート         | イメージ、CPU・メモリ、環境変数、アイドル時の停止・削除ポリシー      | インスタンスの割り当てに使うレシピを再利用できます（任意）       |
| インスタンス         | 稼働中、停止中、または予約済みのサンドボックス                       | ワークスペースのファイル、プロセス、適用中のポリシーを保持します |
| スレッドへのマウント | インスタンス、マウント名、ディレクトリ、権限                         | 実行（Run）時にインスタンスを使えるようにします                  |

マネージドインスタンスは、プロバイダーを直接指定して作成することも、保存済みのテンプレートから割り当てることもできます。すでに運用しているマシンは、[Envd からのアウトバウンド接続](#connect-a-client-computer)または [HTTP での直接接続](#register-an-external-target)で利用できます。

## ワークスペースのプロビジョニング

手動でリソースを作成する前に、**Environments → Templates** を確認してください。

- **Docker Compose のクイックスタート（Docker ソケットを使用）：** **Docker** プロバイダーと **Linux Sandbox** テンプレートが自動的に作成されます。テンプレートには Python、Node.js、Git、書き込み可能な `/workspace` が含まれます。
- **ソースからの開発（`make dev`）：** `var/dev/environments` 配下に **Local** プロバイダーと **Local Workspace** テンプレートが作成されます。処理は Service と同じ OS ユーザーの権限で直接実行され、隔離されません。

デフォルト設定をカスタマイズする場合や、ローカルでビルドしたイメージを使う場合は、[ワークスペースのプロビジョニング設定](workspace-provisioning.md#workspace-provisioning)を参照してください。

## プロバイダー

**Workspace settings → Providers → Environment** で実行環境のプロバイダーを追加します。ワークスペースの `write` 権限が必要です。

1. ランタイム（Docker、E2B、Daytona、Modal、Vercel、Sprites、boxd、kosa8、Local のいずれか）を選択し、認証情報を入力します。
2. プロバイダーを有効にしたまま保存します。
3. Docker の場合は **Test connection** をクリックし、Docker Engine にアクセスできることを確認します。

![Console のサンドボックスと実行環境プロバイダーのカタログ](../../.github/assets/console-sandbox-providers.webp)

Cloudflare Containers を使う場合は、**Cloudflare Containers** を選択し、アカウント ID と API トークンを入力して **Deploy provider** をクリックします。

- バックエンドごとの設定手順は[プロバイダーガイド](../environments/providers.md)、レシピの各フィールドは[設定リファレンス](../environments/configuration-reference.md)を参照してください。
- API クライアントでは、`/api/v1/environment-providers` でプロバイダーを管理し、`GET /api/v1/provider-types/environment` でスキーマを確認できます。
- リモートの Docker エンジンへの接続は、デプロイ先の[アウトバウンド通信ポリシー](configuration.md#outbound-requests)で許可されている必要があります。ホストのバインドマウントは `environments.docker_mount_roots` の範囲に制限されます。

## テンプレート

テンプレートを作成し、エージェントに割り当てます。

1. **Environments → Templates → Create template** を開き、名前（例：**Python sandbox**）を入力します。
2. プロバイダーを選択し、CPU・メモリの上限とアイドル時のポリシーを設定して保存します。
3. エージェントの設定を開き、**Files** と **Shell** を有効にします。**Default environment template** で作成したテンプレートを選択し、保存します。
4. 会話を開始し、エージェントに `hello.txt` への書き込みを依頼します。次のメッセージでそのファイルを読み出すように依頼し、内容が保持されていることを確認します。

スレッドに `workspace` マウントがない場合、Service はエージェントの `default_environment_template_id` で指定されたテンプレートからインスタンスを予約するか、`default_environment_id` で指定されたインスタンスを再利用します。初回利用時にインスタンスを準備します。

API でテンプレートを作成する例です。

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environment-templates" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Python sandbox","provider_id":"eprov_...",
       "config":{"recipe":{"cpus":2,"memory_gb":4},
                 "stop_after_seconds":1800,"delete_after_seconds":604800}}'
```

この設定では、インスタンスがアイドル状態になってから 30 分後に停止し、7 日後に削除されます。各タイマーは `null` を指定すると無効になります。テンプレートのアイドルポリシーを変更すると、そのポリシーを継承するインスタンスにも反映されます。`idle_policy` を明示的に上書きしたインスタンスは、独自のタイマー設定を維持します。テンプレートのレシピの変更は、新しく作成するインスタンスに適用されます。

### デフォルトの環境変数

コマンドで使うデフォルト値のうち、機密情報を含まないものをテンプレートの **Environment variables**（`config.recipe.environment`）に追加します。

```json
{"environment":{"APP_MODE":"agent","TOOL_ENDPOINT":"https://tools.example.com"}}
```

コマンドはこれらの値を継承します。[実行ポリシー](execution-options.md#execution-policy)で実行ごとに値を上書きできます。テンプレートの変数には閲覧可能な実行設定を指定し、シークレットは[エグレス用の認証情報](#https-credentials-in-commands)に保存してください。

### Docker イメージのバージョン

`recipe.image` を省略すると、Service はレビュー済みの `ghcr.io/converge-ai-labs/a13n-sandbox` イメージを使用します。

| Service のビルド                                                      | デフォルトのタグ |
| --------------------------------------------------------------------- | ---------------- |
| 安定版または RC 版                                                    | `0.12.0`         |
| ソースビルド（`0.0.0`、ローカルサフィックス付きも含む）または `.devN` | `dev`            |

別のイメージに固定するには、タグまたはダイジェストを明示的に指定します。イメージの取得は `pull_policy`（`if_missing` または `never`）で制御できます。既存のインスタンスは、再作成するまで作成時に決まったイメージを使い続けます。

## インスタンス

インスタンスの状態は **Environments → Instances** または `GET /api/v1/environments` で確認できます。

| ステータス             | 意味                                                                                   |
| ---------------------- | -------------------------------------------------------------------------------------- |
| `reserved`             | スレッドに割り当て済みです。初回利用時に起動します                                     |
| `creating`、`starting` | プロビジョニング中または再開中です                                                     |
| `ready`                | 実行に利用できます                                                                     |
| `stopping`、`stopped`  | ファイルを保持したまま一時停止します。次回の実行時または手動で起動したときに再開します |
| `deleting`、`deleted`  | 利用を終了したインスタンスです。別のインスタンスを選択してください                     |

プロバイダーが `environment_lost` を返し、対象がマネージドインスタンスの `workspace` マウントである場合、Service は次回の実行時に代替インスタンスを自動作成します。その際、元のインスタンスと同じテンプレートまたは作成時に受け付けたレシピを使います。アプリケーションで元のディスクが必要な場合は、セッションに `"auto_recreate_lost_environment": false` を設定してください。

### マネージド実行環境を予約する

インスタンスを事前に作成しておくと、状態を確認したり、複数のスレッドで共有したりできます。既存のテンプレートから割り当てる方法と、プロバイダーを直接指定して設定する方法があります。

#### テンプレートを使わずに直接作成する

Console で **Environments → Instances → Create environment → Configure directly** を開き、ランタイムとプロバイダーアカウントを選択します。リソースとアイドルポリシーの各項目を設定し、**Create environment** をクリックします。**Save as template** を有効にすると、同じ設定をテンプレートとして保存し、再利用できます。

API を使う場合は、プロバイダーの `write` 権限が必要です。

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Shared workbench","provider_id":"eprov_...",
       "recipe":{"cpus":2,"memory_gb":4},
       "idle_policy":{"stop_after_seconds":1800,"delete_after_seconds":null}}'
```

直接設定したインスタンスは、それぞれ独自のライフサイクルポリシーを持ちます。`idle_policy` と `reclamation` の両方を省略すると、Kubernetes のインスタンスには `reclamation` のデフォルト設定が適用されます。その他のプロバイダーでは `{"stop_after_seconds": 1800, "delete_after_seconds": null}` がデフォルトです。

#### テンプレートから作成する

保存済みのテンプレートからインスタンスを作成します。プロバイダーの `run` 権限が必要です。`idle_policy` を省略すると、テンプレートのタイマー設定を継承し、その後の変更も反映されます。`idle_policy` を指定すると、このインスタンスに限ってタイマー設定を上書きできます。

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"template_id":"envtpl_...","name":"Shared data",
       "idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}'
```

E2B テンプレートでは、**Create environment** で既存のボリュームを選択するか、リクエストに `"recipe_overrides":{"volume_mounts":{"/data":"project-123"}}` を指定します。各キーはサンドボックス内の絶対パスです。上書き設定を省略するとテンプレートのマウント設定を継承し、空のマップを渡すとマウント設定をクリアします。インスタンスが自動的に置き換えられても、選択した設定は引き継がれます。インスタンスを削除した後もファイルを使うには、新しいインスタンスに同じボリュームをマウントしてください。E2B アカウントで Volumes を有効にしておく必要があります。

Daytona テンプレートでは、**Create environment** で既存のボリュームを選択するか、作成リクエストに次の設定を含めます。利用可能な状態の Daytona ボリュームの ID と、サンドボックス内の絶対パスを指定してください。オプションの `subpath` を指定すると、ボリューム内の 1 つのフォルダーだけをマウントできます。`volumes` を省略するとテンプレートのマウント設定を継承し、`[]` を渡すとマウント設定をクリアします。インスタンスを置き換えても、選択した設定は引き継がれます。サンドボックスを削除した後にファイルを再び読み出すには、新しいサンドボックスに同じボリュームの同じサブパスをマウントします。

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "volume_id": "<daytona-volume-id>",
        "mount_path": "/data",
        "subpath": "projects/a"
      }
    ]
  }
}
```

Modal テンプレートでは、**Create environment** で既存のボリュームを名前で選択するか、次の上書き設定を送信します。プロバイダーは、設定済みの Modal 環境でボリューム名を検索します。`mount_path` はサンドボックス内のディレクトリです。ボリューム内の特定のディレクトリをマウントするには `sub_path` を、読み取り専用にするには `read_only: true` を指定します。`volumes` を省略するとテンプレートのマウント設定を継承し、`[]` を送信するとマウント設定をクリアします。インスタンスの再開時や自動置換時にも、選択した設定が使われます。削除後に保存済みのファイルを読み出すには、次のインスタンスに同じボリュームの同じサブディレクトリをマウントします。

```json
{
  "recipe_overrides": {
    "volumes": [
      { "volume_name": "project-files", "mount_path": "/data", "sub_path": "/projects/a" }
    ]
  }
}
```

boxd テンプレートでは、**Create environment** で既存のディスクを ID で選択するか、次の上書き設定を渡します。プロバイダーと同じリージョンにある、アタッチ可能な未使用のディスクを選んでください。各ディスクを同時にアタッチできるマシンは 1 台だけです。マシンを停止しても、ディスクはアタッチされたままです。マシンを削除した後にファイルを読み出すには、新しいインスタンスに同じディスクをマウントします。`volumes` を省略するとテンプレートのマウント設定を継承し、`[]` を渡すとマウント設定をクリアします。`from_snapshot` を指定したテンプレートでは、インスタンスの作成時にディスクをアタッチできません。

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "disk_id": "<boxd-disk-id>",
        "mount_path": "/home/boxd/data",
        "read_only": false
      }
    ]
  }
}
```

### 起動、停止、更新、削除

<span id="stop-rename-and-delete"></span>

`If-Match` に実行環境の現在の ETag を指定して送信します。`write` 権限が必要です。

| 操作                                                                                                                  | 効果                                                                                                               |
| --------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `PATCH /api/v1/environments/{id}` に `{"name":"New name"}` を指定                                                     | インスタンスの名前を変更します                                                                                     |
| `PATCH /api/v1/environments/{id}` に `{"idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}` を指定 | インスタンス固有のアイドルタイマーを設定します（各フィールドに `null` を指定すると、そのタイマーを無効にできます） |
| `PATCH /api/v1/environments/{id}` に `{"idle_policy":null}` を指定                                                    | テンプレートから作成したインスタンスで、テンプレートの設定とその後の変更を再び継承します                           |
| `PATCH /api/v1/environments/{id}` に `{"reclamation":{...}}` を指定                                                   | リソース回収ポリシーを使うインスタンスが利用可能または停止中のときに、回収タイマーを更新します                     |
| `POST /api/v1/environments/{id}/start`                                                                                | エージェントの実行を開始せずに、停止中のマネージドインスタンスを再開します                                         |
| `POST /api/v1/environments/{id}/stop`                                                                                 | 停止をサポートするマネージドインスタンスを、ファイルを保持したまま停止します                                       |
| `DELETE /api/v1/environments/{id}`                                                                                    | マネージドインスタンスを破棄するか、外部ターゲットの登録を解除します                                               |

インスタンスを削除する前に、進行中の実行を完了させ、スレッドからマウントを解除してください。Console では **Environments → Instances → Details → Effective retention policy** でアイドルポリシーを管理します。各行またはパネルのメニューから **Start**、**Stop**、**Delete** を選んで操作できます。

## スレッドに実行環境をマウントする

**スレッドの ETag** を使って、既存のインスタンスをスレッドに接続します。

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d "{\"name\":\"data\",\"environment_id\":\"$ENVIRONMENT\"}"
```

- `workspace` は `/workspace` にマウントされます。名前付きマウントの場合、たとえば `data` のマウント先は `/mnt/data` です。
- マウントを解除するには `DELETE /api/v1/threads/{thread_id}/environments/{name}` を使います。
- デフォルト（`lazy_environment: true`）では、予約済みまたは停止中のマウント先を初回利用時に準備します。実行前にすべてのマウント先を準備するには、`{"options":{"overrides":{"lazy_environment":false}}}` を渡します。
- `fresh_environments` を設定しない限り、フォークしたスレッドは元のスレッドとマウントを共有します。非同期の[サブエージェント](agent-configuration.md#subagents)は、呼び出し元との接続（エッジ）に設定された実行環境ポリシーに従います。

### プロジェクトディレクトリを指定してインスタンスを再利用する

Console で、新しいチャットの場合は **Reuse existing**、既存のチャットの場合は **Environments and memory → Add environment** を選択します。必要に応じて **Working directory**（API では `working_directory`）を設定してください。このディレクトリが相対パスの基準となり、シェルコマンドもここから実行されます。複数のスレッドで 1 つのインスタンスを共有し、スレッドごとに別のディレクトリを使用できます。ただし、OS のプロセス空間とファイルシステムは共通です。

## 今回の実行だけで使う環境を選択する

スレッドに保存したマウント設定を変更せずに、今回の実行に限ってプライマリマウントの `workspace` を上書きするには、`options.environment` に次のいずれかを指定します。

```json
{"mode":"fresh","template_id":"envtpl_..."}
```

```json
{"mode":"existing","environment_id":"env_..."}
```

`{"mode":"none"}` を指定するか **No primary environment** を選択すると、名前付きマウントを維持したまま、今回の実行では `workspace` を使わずに済みます。

## 手元のマシンを接続する

### クライアントコンピューターを接続する

手元のコンピューターから HTTPS/WSS で Control に接続できても、Service ワーカーからコンピューターに直接接続できない場合は、Envd からのアウトバウンド接続を使います。

**Console から接続する場合（推奨）：** **Environments → Instances → Connect my computer** を開き、[macOS ランチャー](../a13n-envd/installation.md#connect-this-computer-from-console)をインストールするか、表示されたコマンドをターミナルで実行します。確認コードを入力し、接続を承認します。

**CLI / API から接続する場合：** `a13n-envd connect-service` を実行します（[Service に接続する](../a13n-envd/configuration.md#connect-to-service)を参照）。次のように `POST /api/v1/client-environments?workspace_id=…` で事前登録することもできます。

```json
{
  "device_id": "dev-example",
  "name": "Laptop",
  "default_working_directory": "/Users/example/project",
  "permission_ceiling": {"operations": ["environment.file.list", "environment.file.read_text"]}
}
```

返された `token` を所有者だけが読み書きできるファイル（`0600`）に保存します。`A13N_ENVD_TRANSPORT=reverse_websocket`、`A13N_ENVD_REVERSE_WS_URL`、`A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE` を設定して Envd を起動してください。ワークスペースの `run` 権限を持つユーザーは、接続されたコンピューターを選択できます。接続を切るには、Envd を実行中のターミナルで `Ctrl+C` を押します。

### 外部ターゲットを登録する

Service ワーカーからコンピューターに HTTPS（ループバックの場合は HTTP も可）で直接接続できる場合は、次の手順で登録します。

1. 固定のデバイス ID とトークンを指定して [HTTP 対応の Envd デーモン](../environments/remote-envd.md#connect-to-an-existing-http-daemon)を起動します。
2. [アウトバウンド通信ポリシー](configuration.md#outbound-requests)でエンドポイントへの接続を許可します。
3. ワークスペースの `write` 権限で次のように登録します。

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"endpoint":"https://build-box.example.com:8443","token":"YOUR_ENVD_TOKEN","name":"Build box"}'
```

外部 HTTP ターゲットを利用できるのは、登録した認証主体だけです。トークンやエンドポイントの変更には、`PATCH /api/v1/environments/{id}` と `If-Match` を使います。

## 詳細設定

### Kubernetes サンドボックス

Kubernetes では各インスタンスを 1 つの Pod として実行し、指定したコンテナ内で Envd を起動します。

1. 運用担当者に `environments.kubernetes_clusters` の設定を依頼します。または、[Kubernetes の運用設定](configuration.md#kubernetes-environments)に従って Helm で機能を有効にします。
2. **Workspace settings → Providers → Environment** で Kubernetes プロバイダーを作成し、クラスタープロファイルと名前空間を選択して **Check connection** をクリックします。
3. レジストリへのプッシュまたは `kind load` による読み込みに先立ち、構成に合う `a13n-sandbox` イメージをビルドします。次の例ではビルドしたイメージをクラスターに読み込みます。

```sh
make image-sandbox SANDBOX_IMAGE=a13n-sandbox:local
kind load docker-image a13n-sandbox:local --name my-cluster
```

4. Console または API の `config` を使ってテンプレートを作成します。

```json
{
  "recipe": {
    "execution_container": "envd",
    "envd_launcher": "non_root",
    "connection": "direct",
    "pod_template": {
      "spec": {
        "restartPolicy": "Never",
        "containers": [{"name": "envd", "image": "a13n-sandbox:local"}]
      }
    }
  },
  "reclamation": {
    "idle_delete_seconds": 1800,
    "preparation_seconds": 600,
    "failed_retention_seconds": 3600
  }
}
```

- **起動モード（`envd_launcher`）：** `non_root`（デフォルト）は Pod Security の Restricted レベルに準拠します。UID/GID は 1000、エグレス設定は `inherit` で、デスクトップと sudo は使えません。`root` には、root でのコンテナ実行を許可する名前空間が必要です。
- **接続方法：** `direct` は Pod の IP アドレスに直接接続します。`port_forward` はローカルでのデバッグ用に `kubectl` を使って接続します。
- **ストレージと診断：** `recipe.storage` で永続ボリュームを追加できます。Pod のイベントとログは `GET /api/v1/environments/{id}/kubernetes/diagnostics` と `/kubernetes/logs` で確認できます。アイドル状態での削除を延期するには、`PUT /api/v1/environments/{id}/debug-hold` を使います。

### マネージドサンドボックスからの WebSocket アウトバウンド接続

Docker、E2B、Daytona、Modal、Sprites、Vercel のテンプレートで `execution: "envd_ws"` を設定すると、サンドボックス内の Envd から Control に接続でき、受信用の HTTP ポートを公開する必要がなくなります。`server.public_url` には、サンドボックスから到達でき、WebSocket 転送が有効な HTTPS オリジンを指定してください。スタンドアロン版 Console のデスクトッププレビューには `envd_http` が必要です。

### Envd のインストールとアップグレード

マネージドインスタンスのレシピでは、`envd_management` に次の値を指定できます。

| 値             | 管理の分担                                                                                                             |
| -------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `managed`      | Service が指定バージョンの Envd をインストールし、インスタンスの作成時、再開時、アップグレード時に Envd を再起動します |
| `preinstalled` | 利用者が Envd と起動コマンドを用意します。Service は Envd が利用可能かどうかだけを確認します                           |

自動セットアップと公式 Docker イメージでは `managed` が、カスタムのイメージ、テンプレート、スナップショットでは `preinstalled` がデフォルトです。マネージドインスタンスをアップグレードすると、使用中の Envd セッションとプロセスは終了します。アップグレードに失敗した場合は、**Retry preparation**（`POST /api/v1/environments/{id}/retry-creation`）で準備をやり直してください。

### コマンドで使う HTTPS 認証情報

実際のトークンを環境変数に公開せずに HTTPS リクエストにシークレットを挿入するには、ワークスペースで[エグレス用の認証情報](resources.md#egress-credentials)を作成し、セッション設定から参照します。

```json
{
  "egress_mode": "controlled",
  "egress": {
    "destinations": { "mode": "allowlist", "hosts": ["api.github.com"] },
    "secrets": [
      {
        "env": "GH_TOKEN",
        "credential_id": "ecred_your_credential_id",
        "inject_hosts": ["api.github.com"]
      }
    ]
  }
}
```

このポリシーは、エージェントの `default_session_configuration`、スレッドのバインディング（`PUT /api/v1/threads/{thread_id}/session-bindings/{environment_id}/{name}`）、または `options.environment.session_configuration` で適用します。Envd は `$GH_TOKEN` にプレースホルダーを設定し、`inject_hosts` に指定したホストに送る HTTPS ヘッダー内でのみ、実際のシークレットに置き換えます。

### Envd の設定

各テンプレートの **Envd settings** パネル（API では `recipe.envd`）で、デバイス単位・セッション単位の同時処理数の上限、ファイルや出力のサイズ、セッションのタイムアウトを調整できます。

```json
{
  "envd": {
    "limits": {
      "max_concurrent_file_transfers": 32
    },
    "idle_timeout_ms": 3600000
  }
}
```

設定はインスタンスの作成時に固定されます。テンプレートの変更を反映するには、新しいインスタンスを作成してください。

## Computer Use（デスクトップ操作）

<span id="create-a-docker-desktop"></span> <span id="automatic-vercel-desktops"></span> <span id="enable-observation-and-interaction"></span> <span id="computer-coordinate-mode"></span> <span id="desktop-access-prerequisites"></span> <span id="get-and-return-desktop-control"></span> <span id="upgrade-desktop-control"></span> <span id="automatic-sprites-desktops"></span>

- [デスクトップを操作する](computer-use.md)

### スレッドのマウント先でファイルを読み取り、編集する

ワークスペースで実行権限を持つクライアントは、`POST /api/v1/threads/{thread_id}/environments/{mount_name}/files` を呼び出せます。リクエストごとに、アクセス先として想定している `environment_id` を指定してください。パスは、マウント先の作業ディレクトリを基準とする相対パスです。たとえば、ルートの内容を一覧表示するには `{"action":"list","environment_id":"env_example","path":""}` を送信します。ディレクトリ一覧はページ単位で返され、各ページには通常のファイルとディレクトリに加えて、続きを取得するためのオフセットが含まれます。

返された `binding` はプロジェクトと一緒に保存し、以降の呼び出しで送信してください。`read` を使うと、ファイルの内容、デバイス上の絶対パス、SHA-256 によるリビジョンを取得できます。パスだけが必要な場合は `locate` を使います。読み取り時のエンコーディングには UTF-8 を指定でき、バイナリリソースには base64 を使えます。UTF-8 ファイルを置き換えるには、バインディング、リビジョン、新しい内容を指定して `write` を送信します。ファイルサイズの上限は 16 MiB です。

- **HTTP 409**（`conflict` で `error.details.reason` が `save_in_progress`）は、同じ実行環境の同じ絶対パスで別の保存処理が進行中であることを示します。Service はリクエストをキューに入れず、直ちに拒否します。先の保存処理が終わってから再試行してください。
- **HTTP 412**（`precondition_failed`）は、読み取り後にファイルが変更されたことを示します。最新のファイルを読み取り、自分の編集内容とすり合わせてから、新しいリビジョンと更新後の内容を送信してください。

リビジョンの確認から Envd がファイルをアトミックに置き換えるまでの間も、外部ツールは独立して書き込みを行えます。

このエンドポイントは、アクセス範囲をマウント先のディレクトリに限定し、コマンド実行を無効にした短時間の Envd セッションを開きます。HTTP またはリバース WebSocket 経由で利用可能な状態の Envd ターゲットと、マウント先のファイル操作権限が必要です。ネイティブ実行専用のプロバイダーや、VM 隔離などのカスタムセッションポリシーを設定したマウントへのリクエストは拒否されます。このエンドポイントがインスタンスを起動したり、モデルの実行を開始したりすることはありません。

### スレッドを使わずにペアリング済みのデバイスにアクセスする

デバイス登録の所有者は、`POST /api/v1/environments/{environment_id}/files` を呼び出せます。登録先のワークスペースで `run` 権限が必要です。`list`、`locate`、`read`、`write` のリクエストボディとレスポンスの形式は、スレッドのファイル操作と同じです。ボディの `environment_id` は URL の値と一致させてください。パスの基準は、登録済みのデフォルト作業ディレクトリです。書き込みには、スレッドのマウント経由で取得した値ではなく、このエンドポイントが返したバインディングとリビジョンを使います。認証情報をローテーションするとバインディングが無効になるため、再度一覧を取得するかファイルを読み取って、新しいバインディングを取得してください。

デバイスは専用の認証情報で接続され、利用可能な状態である必要があります。Service は各操作が登録済みの権限の上限を超えていないか確認し、デバイスが対応機能を宣言している場合は、その範囲内の操作かどうかも確認します。リクエストごとに、アクセス範囲をそのディレクトリに限定し、コマンド実行を無効にした Envd セッションが開きます。`write` 以外の操作では読み取り権限だけが付与されます。スレッド、マウント、実行（Run）は作成されません。
