---
title: サンドボックスイメージ
description: a13n-envd の公式コンテナイメージ（標準、スリム、デスクトップ、VM）を使い、ワークスペースをボリュームに永続化しながら非 root ユーザーとして実行します。
---

`ghcr.io/converge-ai-labs/a13n-sandbox` は `a13n-envd` を 3 種類のコンテナにパッケージ化しています。タグは `X.Y.Z` / `latest`、`-slim`、`-desktop` です。main のビルドには `dev*` を使います。

| バリアント | 内容                                                                                                | 主な用途                                                                |
| ---------- | --------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| `standard` | Envd、Python 3.13、uv、Node 24、pnpm、Git、C/C++ ツール、Chromium、`agent-browser`、スキル          | コード実行とブラウザー操作用の標準サンドボックス（`sandbox` 1000:1000） |
| `desktop`  | 標準のツール一式と、監視下で動く Xvfb および Openbox                                                | GUI を使う Computer Use（`execution="envd_http"`、`desktop=true`）      |
| `slim`     | Envd、最小限のシェルとユーティリティ、CA 証明書、tini。Python、Node、sudo、ブラウザーは含みません。 | 軽量のファイル・コマンド操作デーモン、カスタムベースイメージ            |

ローカルでイメージをビルドしてスモークテストを行うには、リポジトリのルートで `make image-sandbox`（`-slim`、`-desktop`）と `make image-check-sandbox` を実行します。

## 単体または Harness UI と組み合わせて実行する

- **ホストが管理する標準入出力（`-i` を指定し、`-t` は付けません）：**

```bash
docker volume create agent-workspace
docker run --rm -i \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest
```

- **Harness UI へのアウトバウンド接続：**

```bash
docker volume create agent-envd-state
docker volume create agent-workspace
docker run --rm --name agent-sandbox \
  --mount type=volume,source=agent-envd-state,target=/var/lib/a13n-envd \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest \
  a13n-envd connect https://host.example.com --host work
```

ペアリングの方法は [Harness UI への接続](configuration.md#connect-to-harness-ui)を参照してください。Service では[外部 HTTP ターゲットを登録](../environments/remote-envd.md#connect-to-the-service)します。

## Service でマネージド Docker デスクトップを使う

`a13n-sandbox:local-desktop` をビルドするか、公開済みの `-desktop` タグを使用します。設定は `execution="envd_http"` と `desktop=true` です。詳しくは [Service の Computer Use](../a13n-service/computer-use.md#create-a-docker-desktop)を参照してください。

- イメージは非公開の Bearer トークンを `/var/lib/a13n-envd/http-token`（`0600`）に書き込み、Xvfb、Openbox、コンテナのポート `8888` で待ち受ける Envd を監視します。
- 人間が操作を引き継ぐ機能を有効にする場合（`desktop_assistance: true`）は、ブラウザーからアクセスできる `desktop_viewer_url` をコンテナのポート `6081` にルーティングします。[デスクトップ操作](../a13n-service/computer-use.md#desktop-access-prerequisites)を参照してください。

## 既定値、スキル、設定の変更

- **実行ユーザーと sudo：** `tini` の下で root として起動し、コマンドやファイル操作は `sandbox`（`1000:1000`、`/workspace`）として実行します。標準とデスクトップのイメージではコンテナ内でパスワードなしの `sudo` が使えます。権限昇格をブロックするには `-e A13N_ENVD_ALLOW_SUDO=false` を渡します（`no_new_privs`）。
- **ワークスペースのスキル：** 起動時に `a13n-sandbox-init` が、同梱スキルのうち不足しているものを `/workspace/.agents/skills` に配置します。エントリーポイントを置き換える Native Docker プロバイダーの設定では、`init_script: a13n-sandbox-init` を指定してください。
- **制御付きエグレス：** [必要な名前空間の機能](egress.md)を備えた Linux ランタイムを用意して `A13N_ENVD_EGRESS_MODE=controlled` を設定し、`session.open` で `egress` ポリシーを渡します。
