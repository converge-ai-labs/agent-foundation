---
title: ワークスペースのプロビジョニングを設定する
description: Service でワークスペースを作成するたびに、Docker または Kubernetes の既定のサンドボックステンプレートと設定済みのリソースを自動でプロビジョニングします。
---

この手順では、ワークスペースに Local または Docker の既定の実行リソースを作成します。自動プロビジョニングは `all` ロールでのみ動作します。コントロールとワーカーを分けたデプロイでは、リソースを明示的に設定します。Docker のプロビジョニングを有効にする前に Docker Engine へのアクセスを設定し、リソースの作成後は実際に環境を起動して確認してください。

## ワークスペースのプロビジョニング

Local と Docker のプロバイダーおよびテンプレートが自動で作成されるのは、`all` ロールの場合のみです。汎用設定ではどちらも無効です。付属の Docker ソケットを使う Compose 構成では、Docker を有効にし、Local は無効のままにします。コントロールとワーカーを分けたデプロイでは、実行リソースを明示的に設定します。

Docker を初期化するには、`environments.docker_host` またはプロセスの Docker 環境変数を通じて、Service プロセスが対象の Docker Engine にアクセスできるようにします。CLI をインストールするだけでは Engine にアクセスできません。アクセスを設定したら、次のように有効にします。

```toml
[provisioning.docker]
enabled = true
```

既定のテンプレートでは、Service がレビュー済みのサンドボックスイメージと `pull_policy = "if_missing"` を使います。プロビジョニングでは、ワークスペースの作成時に既定のプロバイダーとテンプレートのメタデータを登録します。イメージの取得とコンテナの起動は環境インスタンスの起動時に行われます。イメージを取得するのは、インスタンスが必要としたときです。後から設定を変えても既存のテンプレートは上書きされません。既存のテンプレートは Console または API で編集してください。既存のインスタンスは、それまでのイメージを使い続けます。

チェックアウトしたリポジトリで、ローカルビルドしたイメージを使う手順は次のとおりです。

1. リポジトリのルートで `make image-sandbox` を実行します。
2. 次の上書き設定を同じルートディレクトリに `compose.local.yaml` として保存します。

```yaml
services:
  service:
    environment:
      A13N_PROVISIONING__DOCKER: '{"enabled":true,"image":"a13n-sandbox:local","pull_policy":"never"}'
```

3. 両方のファイルを指定してスタックを起動します。

```sh
docker compose -f deploy/docker/compose/a13n-service.yaml -f compose.local.yaml up -d --wait
```

TOML でデプロイを直接設定する場合は、同じ `image` と `pull_policy` フィールドを `[provisioning.docker]` に指定します。レジストリのイメージには `if_missing` を使ってください。環境変数で上書きすると、JSON オブジェクト全体が置き換わります。以前の簡易設定 `A13N_DOCKER_ENVIRONMENT_IMAGE` は現在読み込まれません。

開発環境に限り、Local 実行を有効にできます。その場合は、ルートを絶対パスで明示します。

```toml
[provisioning.local]
enabled = true
root = "/srv/a13n/environments"
```

Local は分離なしでワーカーホスト上で直接実行します。無効にしてもディレクトリとリソースは残りますが、それ以降は Local で実行できません。Docker のプロビジョニングを無効にしても、手動で設定した Docker プロバイダーは引き続き使えます。再試行と所有権の扱いについては、[ワークスペースのプロビジョニング](environments.md#workspace-provisioning)を参照してください。
