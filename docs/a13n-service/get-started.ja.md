---
title: Docker Compose で Service をセルフホストする
sidebarTitle: クイックスタート
description: Docker Compose で a13n Service をローカルにデプロイします。管理者アカウントを作成し、LLM プロバイダーを接続して、Console で最初のエージェントを実行します。
---

このガイドでは、空のディレクトリから始めて、Console でエージェントと会話するまでを説明します。Docker と Docker Compose、`curl`、モデルプロバイダーの API キーを用意してください。公開済みのイメージを使うため、Python や Node.js のインストール、ソースからのビルドは不要です。モデルの呼び出しにはお使いのプロバイダーアカウントが使われ、料金が発生する場合があります。

すでに Service を利用できる場合は、[Console を使う](use-platform.md)か、[アプリケーションを連携する](connect-application.md)を参照してください。

## Docker Compose で起動する

ターミナルで次のコマンドを実行します。ディレクトリを作成し、Compose ファイルをダウンロードして、スタックが正常に動作するまで待機します。

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

準備状態のレスポンスに `"status":"ready"` が含まれることを確認します。<http://127.0.0.1:8080> を開くと Console を使えます。起動に失敗した場合は、先に[トラブルシューティング](#troubleshooting)を参照してください。

このスタックでは、Service、Console、PostgreSQL、Redis が動作します。公開先は上記のループバックアドレスに限られます。ホストの Docker ソケットをマウントするため、Service にはホスト上の Docker を操作する権限が付与されます。その Docker Engine に接続できると、Service はワークスペースごとに Docker プロバイダーと実行環境テンプレート `Linux Sandbox` を用意します。ここで試す最初の会話ではモデルだけを使うため、サンドボックスは不要です。

[リポジトリの Compose ファイル](https://github.com/converge-ai-labs/agent-foundation/blob/main/deploy/docker/compose/a13n-service.yaml)は公開イメージの `latest` タグを使います。各リリースの配布ファイルでは、そのリリースのバージョンに固定されています。リポジトリをチェックアウトしている場合は、`make compose-up` でも同じスタックを起動でき、Console の URL が表示されます。

## 管理者アカウントを登録する

1. Console を開き、メールアドレスと **8 文字以上**のパスワードで登録します。既定の管理者アカウントはありません。
2. 自動でサインインしたら、新しく作成された組織とワークスペースで作業を続けます。
3. 次回も使えるように認証情報を保管してください。再起動してもアカウントとデータは保持されます。他のユーザーは[招待](identity.md#invitations)を受けて参加します。

最初に登録したユーザーが管理者になります。セットアップ中は、このローカルスタックへのアクセスをループバックに限定してください。Console を開く前に他のユーザーがアクセスできるデプロイでは、公開前に[運用者向けのコマンドで初期化](#initialize-a-shared-deployment)してください。

## モデルを追加する

1. **Models → Add model** を開きます。接続済みのプロバイダーがなければ接続フォームが直接開きます。すでに接続先がある場合は、**Connect a new provider** を選びます。
2. OpenAI や Anthropic などのプロバイダー種別を選び、API キーを入力して **Connect provider** を選びます。
3. カタログからモデルを選ぶか、**Custom model** を選んで接続先のモデル ID を入力します。
4. モデルに名前を付け、接続先のモデル ID と API を確認して、**Add model** を選びます。OpenAI 互換サーバーの場合は、**OpenAI Chat Completions** など、そのサーバーがサポートする API を選びます。

お使いのプロバイダーアカウントで利用できるモデルを選んでください。既定ではアウトバウンドリクエストに HTTPS が必要です。平文 HTTP のサーバーを使う場合は、先に[アウトバウンドリクエスト設定](configuration.md#outbound-requests)でサーバーのオリジンを完全一致で許可します。対応するプロバイダー種別は[モデル](models.md)を参照してください。

## エージェントを作成して試す

1. **Agents → Create manually** を開きます。
2. 名前を `Project notes` にし、先ほどのモデルを選び、次の指示を入力します。`Turn project notes into two concrete next steps. Keep the answer brief.`
3. **Create agent** を選びます。Console は初期設定を変更不可のリビジョンとして **Versions** に保存します。
4. **Try agent** を選び、次のメッセージを送ります。`Draft ready; review pending; release planned for Friday. What should I do next?`
5. 応答を待ち、追加で次のメッセージを送ります。`Make the first step more specific.`

これで、エージェントと会話履歴を保持するスレッドが保存されました。応答の文面はモデルによって変わります。最初の応答がメモの内容に沿っているか、追加の応答が直前までの文脈を踏まえているかを確認してください。この手順で必要なのはモデルと指示だけです。作業に応じて、ツール、実行環境、メモリを追加できます。

[Console を使う](use-platform.md)では、スレッドを再開する方法、会話の分岐を作る方法、質問や承認リクエストに対応する方法を説明します。

## API を使う

エージェントのメニューから **Connect to app** を選びます。Service URL とエージェント ID をコピーします。[アプリケーションを連携する](connect-application.md)に沿って、ワークスペースの API キーを作成し、SDK または HTTP でメッセージを送信して、その実行を Console で確認します。

## スタックを停止・再開・リセットする

`a13n-service.yaml` があるディレクトリで、次のコマンドを実行します。

```sh
# Stop containers and keep the data volumes.
docker compose -f a13n-service.yaml down

# Start again with the same accounts, conversations, credentials, and files.
docker compose -f a13n-service.yaml up -d --wait
```

再開時は同じ Compose プロジェクトとボリュームを使います。アップグレードする場合は、対象のリリースを決めてから、[Compose のバックアップとアップグレード手順](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#backups-and-upgrades)に従います。

リセットする場合は、先に Service から[管理対象の実行環境を削除](environments.md#stop-rename-and-delete)します。実行環境のコンテナは Compose スタックの外部にあり、Service が削除するには管理レコードが必要です。その後、`docker compose -f a13n-service.yaml down --volumes` を実行すると、**スタックのデータがすべて完全に削除**されます。次回起動時は、管理者アカウントを改めて登録します。

## トラブルシューティング

| 症状                                                     | 対処                                                                                                                                                                                                                              |
| -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ポート 8080 が使用中                                     | `A13N_PORT=8081 docker compose -f a13n-service.yaml up -d --wait` で起動し、<http://127.0.0.1:8081> を開きます。次回以降も同じポート設定を使います。                                                                              |
| 起動が完了しない                                         | `docker compose -f a13n-service.yaml ps -a` と `docker compose -f a13n-service.yaml logs service` で状況を確認します。Service がリクエストを受け付けるには、マイグレーションが完了して準備状態になる必要があります。              |
| 準備状態のレスポンスに `"degraded":["redis"]` が含まれる | Redis コンテナと接続を確認します。Service は準備状態を維持しますが、Redis による高速化機能は縮退しています。                                                                                                                      |
| Console にサインインを求められる                         | デプロイは初期化済みです。登録済みのアカウントを使ってください。再起動しても初期化は取り消されません。                                                                                                                            |
| モデルから応答がない                                     | プロバイダーのキー、接続先のモデル ID、選択した API、アカウントのアクセス権を確認します。平文 HTTP のエンドポイントを使っている場合は、その[オリジンが明示的に許可されているか](configuration.md#outbound-requests)を確認します。 |

## Service をデプロイする

共有環境にデプロイする場合は、Service を公開する前に公開 URL とアクセス設定を済ませます。[必要なインフラ](configuration.md#required-infrastructure)に従って、PostgreSQL、Redis、共有オブジェクトストレージ、暗号化キーを用意します。

環境に合ったデプロイガイドを選んでください。

- [Docker Compose で単一ホストにデプロイする](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#single-host-deployment-with-native-docker)：1 台のマシンでスタックを動かし、そのマシンの Docker Engine で実行環境を動かします。
- [Helm で Kubernetes にデプロイする](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes)：コントロールとワーカーを別々の Deployment として動かし、Job でマイグレーションを実行します。ガイドには、ローカルの kind クラスター向けの設定値も含まれています。

Service は、Python パッケージ `a13n-service`、`linux/amd64` と `linux/arm64` 向けのイメージ `ghcr.io/converge-ai-labs/a13n-service`、Helm Chart `oci://ghcr.io/converge-ai-labs/charts/a13n-service` として配布されます。選んだガイドに沿って作業を進め、`/readyz` が準備完了を返すことを確認します。

## 共有環境を初期化する

未初期化のデプロイに他のユーザーがアクセスできるようにする前に、`bootstrap` で管理者を作成します。上記の Compose スタックの場合は、Service の起動後に、Compose の YAML ファイルがあるディレクトリで次を実行します。

```sh
docker compose -f a13n-service.yaml exec service \
  a13n-service --config /app/service.toml bootstrap --email admin@example.com
docker compose -f a13n-service.yaml restart service
```

`admin@example.com` を自分のメールアドレスに置き換えます。コマンドはパスワードの入力を求め、組織、ワークスペース、ユーザーの ID を JSON で出力します。再起動すると、CLI での初期化で作成されたワークスペースの既定設定が準備されます。別のデプロイでは、設定済みの Service コンテナ内で同じ `a13n-service` コマンドを実行し、そのデプロイの運用ツールから次回の起動を行います。

設定した公開 URL でサインインし、[モデルを追加](#add-a-model)します。ブラウザーからの認証リクエストには Service の公開オリジンが使われます。公開 URL がループバックの場合は、`localhost` と `127.0.0.1` のどちらも使えます。
