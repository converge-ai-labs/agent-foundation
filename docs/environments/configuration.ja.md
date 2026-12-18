---
title: プロバイダーを設定する
description: ローカル、コンテナ、クラウドの環境を用意して接続するために、プロバイダー設定、レシピ、認証情報を組み立てて検証する方法です。
---

まず[バックエンド](index.md#choose-a-backend)を選び、ターゲットへの入力、アカウント設定、認証情報を個別に用意します。

| 入力                                   | 内容                                     | 例                                                   |
| -------------------------------------- | ---------------------------------------- | ---------------------------------------------------- |
| ターゲット設定 (`environment_model`)   | ワークスペースと実行の設定               | ルートディレクトリ、コンテナのマウント、必須メソッド |
| アカウント設定 (`configuration_model`) | バックエンドの場所とアカウントの選択     | Docker Engine、E2B ドメイン、HTTP エンドポイント     |
| 認証情報 (`credential_model`)          | 現在有効なアクセス用シークレット         | API キー、HTTP EIP トークン                          |
| ランタイムの依存オブジェクト           | ホストが所有する稼働中の接続やランタイム | 共有の Local Envd デバイス                           |
| `EnvironmentState`                     | 選択したターゲットへの保存済み参照       | コンテナまたはサンドボックスの識別情報               |

`definition.execution_connector(recipe, configuration=..., credential=..., state=...)` を呼び出して入力を検証し、コネクターを組み立てます。実行リソースが必要になったら `open()` を呼び出します。ホストが所有する接続を借りる場合は、アカウント設定と `runtime=...` を渡し、`credential` を省略します。

管理対象ターゲットの作成・起動には別の手順を使います。`management.open_provider(configuration=..., credential=...)` で管理クライアントを取得します。詳しくは[ライフサイクルと状態](lifecycle.md)を参照してください。次回の接続に備えてターゲットの状態は保存し、稼働中のクライアントはメモリに保持します。既存の Envd セッションを継続するには、別途[セッション復旧ヒント](remote-envd.md#state-concurrency-and-recovery)を使います。

以下では、バックエンドごとの設定を説明します。スキーマ、既定値、数値の上限や下限は、[自動生成されたフィールドリファレンス](configuration-reference.md)を参照してください。

## ホストからの外向き接続

HTTP プロキシを使うには、ホストプロセスの環境に `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY`、`NO_PROXY` を設定します。小文字の変数名にも対応しています。これらはホストが所有する HTTP 接続の経路を指定します。デバイス上で動くコマンドについては、[セッションの外向き通信](../a13n-envd/egress.md)を別途設定します。

TLS 検証は有効にしたまま、非公開 HTTPS エンドポイントには信頼できる CA を使ってください。ホストが所有する HTTP クライアントを生成する前に `A13N_OUTBOUND_TLS_VERIFY=false` を設定すると、証明書とホスト名の検証が無効になります。既存のクライアント、外部から渡されたクライアント、ベンダー SDK、WebSocket トランスポートは、それぞれの TLS 設定を使います。エンドポイントと CA の指定方法は[リモート Envd](remote-envd.md#connect-to-an-existing-http-daemon)を参照してください。

## Direct Local

1. [クイックスタート](getting-started.md)に沿って、`root.path` にはホスト上に存在するディレクトリの絶対パスを設定します。
2. 既定のファイル操作専用設定を使うか、[コマンドの例](commands.md)に従って許可する実行ファイルを追加します。
3. シェル構文を使うには、一意の ID、実行ファイルの絶対パス、必要に応じた固定引数、`posix` または `powershell` の方言を指定したシェルプロファイルを追加します。対応する POSIX シェルでログインモードを使う場合は明示的に有効化します。PowerShell のプロファイルはログインモードに対応していません。
4. 環境変数へのアクセスを選びます。`inherit_environment` の既定値は false です。`allowed_environment_keys` が空なら、明示的な設定・解除はすべて拒否されます。許可するキーを列挙するか、すべてのキーを許可する `None` を指定します。

ルート設定では書き込みが許可されます。Harness で参照専用のマウントとして公開するには、マウントの権限上限に書き込み操作を含めないでください。Direct Local はホストのアカウントで動作し、OS サンドボックスはありません。状態を持たないため、コネクターには `state=None` を使います。

プロバイダーのリソース制限は、ファイル値、同時プロセス数、コマンドの実経過時間、保持する出力に適用されます。ツールの表示上限とは別に設定されます。既定値は[フィールドリファレンス](configuration-reference.md)で確認できます。

## Local Envd

Local Envd は二つのレベルで設定します。

1. **デバイスを起動する。** ホストランタイムに `LocalEnvdLaunchConfiguration` を渡し、実行 ID、ファイルシステムのサンドボックス、ネットワークモード、既定ディレクトリ、実行ファイルのルート、シェルプロファイル、リソース制限を指定します。実行ファイルのルートとシェルプロファイルの初期値は空です。利用できる分離機能は[ホストの境界](../a13n-envd/isolation.md)によって決まります。
2. **セッションとディレクトリビューを選ぶ。** `LocalEnvdEnvironmentConfiguration.session` に作業ディレクトリ、サンドボックス、`egress_mode`、`egress`、ライフサイクル、コマンド選択などの起動ポリシーを設定します。外側の `working_directory` がディレクトリビューを選び、`required_methods` と `expected_boundary` が実行を検証します。ホスト側でセッションの所有者を共有すると、複数のビューで一つのセッションを借りられます。ファイルシステムポリシーはワーカーがアクセスできる範囲を決め、ビューの作業ディレクトリは操作の開始位置だけを指定します。

作業ディレクトリを省略すると、デバイスの既定値が使われます。実行時の選択内容を永続化するホストでは、作業を受け付ける前にディレクトリを明示的に解決します。出力制限には整合性が必要です。プレビューは各ストリームの上限内に収め、各セッションでは両方のストリームの容量を確保し、セッションのスプールはデバイスの割り当て内に収めます。

共有の `LocalEnvdProviderRuntime` は、借りている実行がすべて閉じるまで維持します。その後、別途閉じるか、非同期コンテキストを抜けます。実行を閉じると借用が解放されます。共有セッションの所有者は最後の借用が解放されたときに切り離し、復旧用の状態を保持します。Local Envd はライブラリの呼び出し元と Harness UI から利用できます。Service では提供していません。

## Docker

ターゲット設定、イメージの要件、共有の Engine クライアントについては [Docker ランタイム](providers.md#docker-runtime)を参照してください。フィールドリファレンスでは、`DockerRecipe` がターゲットを管理し、`DockerEnvironmentConfiguration` が選択済みのターゲットへの接続を設定します。

## クラウドプロバイダー

アカウント設定、認証情報、ランタイムの違い、デスクトップの準備については[クラウドプロバイダー](cloud-providers.md)を参照してください。[フィールドリファレンス](configuration-reference.md#cloud-providers)では、固定ターゲットに接続する Harness の入力と、自動でイメージやスナップショットを準備できる Service の管理レシピを分けて記載しています。コネクターを組み立てるだけでは、課金対象のターゲットは作成されません。

### E2B

セットアップとバックエンドの制限は [E2B](cloud-providers.md#e2b-runtime) を参照してください。

### Daytona

セットアップとバックエンドの制限は [Daytona](cloud-providers.md#daytona) を参照してください。

### Modal

セットアップとバックエンドの制限は [Modal](cloud-providers.md#modal) を参照してください。

### Vercel Sandbox

セットアップとバックエンドの制限は [Vercel Sandbox](cloud-providers.md#vercel-sandbox) を参照してください。

### Fly.io Sprites

セットアップとバックエンドの制限は [Fly.io Sprites](cloud-providers.md#flyio-sprites) を参照してください。

### boxd

セットアップとバックエンドの制限は [boxd](cloud-providers.md#boxd) を参照してください。

### kosa8

セットアップとバックエンドの制限は [kosa8](cloud-providers.md#kosa8) を参照してください。

## HTTP / WebSocket で接続するリモート Envd

1. 外部で管理されるデバイスを登録または選択します。デバイスは `RemoteEnvdStateData.device_id` で識別します。
2. `RemoteEnvdEnvironmentConfiguration.session` に起動ポリシーを設定します。任意で `egress_mode` と参照専用の `egress` を指定できます。ディレクトリビュー用の外側の `working_directory`、`required_methods`、必要に応じて `expected_boundary` を設定します。セッションに付与する権限は、デーモンのデプロイ時に設定した上限内に収めます。
3. トランスポートを設定します。HTTP では `endpoint` と、それとは別に `HttpEnvdCredential` を使います。WebSocket ではホストの認証済みコネクターやランタイムを使います。
4. 実行を開いてセッションを取得し、使用後に閉じます。ターゲットのプロビジョニング、停止、破棄、稼働維持は、引き続き外部の所有者が担当します。

HTTP の既定値は初期化タイムアウト 10 秒、リクエストタイムアウト 30 秒、処理中リクエストの上限 32 件です。暗号化しないプライベート接続には明示的な許可が必要です。WebSocket の接続タイムアウトは既定で 10 秒です。接続とプロトコルの設定はホストランタイムが所有します。これらはプロバイダーのタイムアウトであり、低レベルクライアントの既定値とは別です。

トランスポートの設定は[リモート Envd](remote-envd.md)、セッションを直接操作する方法は [Python EIP クライアント](../a13n-envd/python-client.md)を参照してください。
