---
title: ブラウザー
description: マネージドのクラウドブラウザーやコンテナー内の Chromium を Service エージェントに接続し、Console からライブ画面を表示してログイン操作を引き継ぎます。
---

Web サイトの閲覧、JavaScript のレンダリング、フォーム入力、スクリーンショットの取得、ログイン操作の引き継ぎが必要なタスクには、エージェントに `browser` を追加します。ブラウザーは[環境](environments.md)とは独立して管理します。

## ブラウザーバックエンドを選ぶ

| 選択肢                                                                       | 停止・再開時のプロファイル保持 | Console のライブビューと操作の引き継ぎ | ファイルのアップロード・ダウンロード |
| ---------------------------------------------------------------------------- | ------------------------------ | -------------------------------------- | ------------------------------------ |
| **Kubernetes**（`ghcr.io/converge-ai-labs/a13n-browser`）                    | 可（停止時に PVC を保持）      | 可                                     | 不可                                 |
| **Docker** / **Native**（Linux 上の Service ホスト）                         | 可                             | 可                                     | 可（`browser_files`）                |
| **クラウド**（`browserbase`、`kernel`、`browser_use`、`cloudflare`）         | 不可（一時セッション）         | 不可                                   | 不可                                 |
| **外部 CDP**（`ws://` または `wss://` のブラウザーデバッガーエンドポイント） | 外部で管理                     | 不可                                   | 不可                                 |

## Console で使い始める

1. エージェントのリビジョンで `browser` ツールセットを有効にし、[ツールの権限](agent-configuration.md#tool-permissions)を設定します。
2. **Providers → Browser providers**でクラウド、Docker、Kubernetes、Native のいずれかのプロバイダーを追加し、**Browsers** でブラウザーを作成します。外部 CDP の URL は **Browsers** から直接接続できます。
3. スレッドの **Browser** パネルを開いてブラウザーを選択し、タブのアクセス範囲を指定して保存します。`thread` はこのスレッドのタブ、`global` は既存のタブや共有タブです。
4. Kubernetes、Docker、Native のブラウザーでは、必要なときに **Take control** をクリックすると、ライブビューでログインや手動操作ができます。作業が済んだら **Return control**（**Hand back to agent**）をクリックします。

ビューアーがサイズ変更に対応している場合は、操作を引き継いで **Display** を開きます。パネルの大きさに合わせたり、デスクトップの解像度を指定したり、選択中のページの CSS ビューポートを調整したりできます。ビューアーのズームはローカル表示だけに適用されます。プリセットが Chromium の上限を超える場合、ビューアーには実際に設定できたサイズが表示されます。古いイメージから作成して保持している Docker ブラウザーのデスクトップサイズは固定です。

## セルフホストおよびクラウドのプロバイダーを設定する

### Kubernetes

[Helm で Kubernetes ブラウザーを有効にする](configuration.md#kubernetes-browsers)手順を済ませ、Console で Kubernetes ブラウザープロバイダーを作成します（`cluster: "in-cluster"` を指定し、Helm が出力した名前空間を使います）。CDP と VNC はクラスター内に閉じ、`NetworkPolicy` でアウトバウンド通信を制限します。ブラウザーのレシピに `width` と `height` を設定すると、デスクトップの初期サイズを指定できます。

### Docker と Native

`control` と `worker` がブラウザーのルートディレクトリと Docker Engine を共有する Linux ホストで、`service.toml` を設定します。Service をコンテナーで実行する場合は、ホストネットワークを使います。

```toml
[browsers]
root = "/var/lib/a13n/browsers"
docker_host = "unix:///var/run/docker.sock"
```

`POST /api/v1/browser-providers` でプロバイダーを作成します（`type: "docker"`、`browserbase`、`kernel`、`browser_use`、`cloudflare` のいずれかを指定し、対応する `config` と `credential.api_key` を渡します）。

## API でブラウザーを確保・接続し、スレッドに関連付ける

1. **マネージドブラウザーを作成する：** `POST /api/v1/browsers` に `{"provider_id": "...", "name": "Ops browser", "recipe": {}}` を渡します。既存のブラウザーレベルの `ws(s)://` デバッガーに接続する場合は、`POST /api/v1/browsers/attach` に `{"name": "...", "cdp_url": "...", "headers": {}}` を渡します。
2. **スレッドに関連付ける：** 新しいスレッドでは、`POST /api/v1/threads` に順序付きの `browser_bindings` 配列を渡します。既存のスレッドでは `GET /api/v1/threads/{thread_id}/browsers` で取得した `ETag` を `If-Match` に設定し、同じパスに `PUT` を送ります。先頭の項目がデフォルトです。関連付けを解除するには、`items` を `[]` に置き換えます。

```json
{
  "items": [
    {
      "browser_id": "browser_0123456789abcdef01234567",
      "tab_access": "thread",
      "preparation": "first_use"
    }
  ]
}
```

外部 CDP では、稼働中の特定のブラウザーインスタンス 1 つに接続します。エンドポイントの URL とヘッダーはシークレットです。パスとクエリを含む完全なブラウザーレベルの WebSocket URL を接続 API に渡してください。同じ URL を再利用できても、同じインスタンスが稼働し続けているとは限りません。たとえば、[Cloudbrowser の接続ドキュメント](https://cloudbrowser.tv/docs/connections)では、一時停止から再開した後に同じ URL で再接続する手順を説明していますが、再開したブラウザーが返す CDP ターゲット ID は変わることがあります。外部の管理者がインスタンスを置き換えた場合は、新しいブラウザーとして登録し、明示的に関連付け直します。URL やタイトルで照合してタブの選択を復元しないでください。外部ブラウザーとの接続を解除すると、Service からのアクセスがなくなります。外部ブラウザーは停止しません。

- **ライフサイクル（`If-Match` 必須）：** `POST /api/v1/browsers/{id}/prepare`、`/stop`（プロファイルを保持したままセルフホストのランタイムを一時停止）、`/release`（マネージドブラウザーとプロファイルを破棄、または外部 CDP の登録を解除）を使います。セルフホストの場合は `stop_after_seconds` / `delete_after_seconds`、クラウドの場合は `idle_seconds`（デフォルトは `1800`）を設定します。
- **API で操作を引き継ぐ：** `POST /api/v1/browsers/{id}/takeover` → `/viewer` → `/renew` → `/handback` の順に使います。リースの範囲は `service.toml` の `[control] browser_control_*` で設定します。
