---
title: プロバイダーとランタイムの設定
sidebarTitle: プロバイダーとランタイム
description: Local Envd や Docker のホスト側ランタイムの設定、共有デーモンプールの管理、ランタイムの後処理とターゲットの破棄の違いを説明します。
---

プロバイダーは三つの要素で設定します。レシピがターゲットを記述し、アカウント設定と認証情報がバックエンドへのアクセスを設定し、ランタイムが共有クライアントを保持します。まず[バックエンドを選ぶ](index.md#choose-a-backend)を参照し、該当する手順に進んでください。独自のアダプターを追加する場合は[プロバイダープラグイン](provider-plugins.md)を参照してください。

## 組み込みプロバイダー

[バックエンドの選択表](index.md#choose-a-backend)で、バックエンドと実行方式（ネイティブまたは Envd）を選びます。作成、停止、再開、削除はターゲット管理の役割です。このページでは、ホストが所有するランタイムクライアントを扱います。クラウドのアカウント、デスクトップの準備、バックエンドの制限については[クラウドプロバイダー](cloud-providers.md)、カタログの拡張については[プロバイダープラグイン](provider-plugins.md)を参照してください。

共有デバイスのランタイムは、借り手が使い終わるまで開いておきます。各 Envd 実行は、固定の作業ディレクトリを持つ独立したセッションを開きます。セッションが実行リソースを所有し、テナントの認可とコンテナの割り当ては引き続きホストが行います。サンドボックスや制御された外向き通信をデプロイする前に、[最新の前提条件を確認し、イメージを検証してください](../a13n-envd/egress.md#verify-a-sandbox-image)。

## Local Envd ランタイム

互換性のある `a13n-envd` バイナリをインストールしてから、ホストが所有するランタイムを構築します。

```python
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)

runtime = LocalEnvdProviderRuntime(
    executable=resolve_a13n_envd_executable(),
    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(),
)
```

リゾルバーは、明示的なパス、`A13N_ENVD_EXECUTABLE`、`PATH` 上のプラットフォーム用 `a13n-envd` 実行ファイルの順で確認します。環境変数はホストプロセスに設定してください。ライブラリは `.env` の読み込み、バイナリのインストール、Direct Local へのフォールバックを行いません。

Local Envd のコネクターに `runtime` を渡します。最初の取得時に共有デバイスが一つ起動し、デーモンとクライアントの厳密な互換性が検証されます。実行を開くたびに独立したセッションが割り当てられます。使用後に実行を閉じ、ホストの終了時に `await runtime.close()` を呼び出してください。

取得前に、起動時のサンドボックスと外向き通信の設定を選びます。Envd は、ホストのアカウント、コンテナ、VM が定める外側の境界の内側で、これらの設定を適用します。ランタイムの構築時に OS の分離機能の検査は行いません。[Local Envd の例](examples.md#local-envd)を試すか、`make local-envd-test` で実際にプロバイダーを通る経路を検証してください。

## Docker ランタイム

管理対象の Docker ターゲットを使う手順は次のとおりです。

1. `DockerConnectionConfiguration.docker_host` に、ホストからアクセスできる Engine を設定します。再接続にも同じ Engine へのアクセスが必要です。Service の [Compose デプロイ](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose)では、非 root プロセスからソケットにアクセスする設定を確認できます。
2. 実行方式を選びます。`DockerRecipe` の既定値は `execution="native"`（Docker exec）です。イメージの Envd デーモンを使う場合は `execution="envd_http"` に設定します。
3. [既定のイメージ](../a13n-service/environments.md#docker-image-versions)を確認します。Service の安定版と RC 版では、`DockerRecipe` は既定で `ghcr.io/converge-ai-labs/a13n-sandbox:1.0.0` を使います。Service のソースビルドと開発版、Harness の `DockerEnvironmentConfiguration` では、既定のタグは `:dev` です。
4. リソース制限と、必要に応じてホストのバインドマウントを追加します。マウントの `source` パスは Engine が動くマシン上に存在する必要があります。`read_only` は既定で true です。Docker の名前付きボリュームには対応していません。`/workspace` とコマンドの非公開メタデータは、コンテナ自身のファイルシステムに置いてください。
5. ターゲットを作成して状態を保存し、コネクターを開きます。イメージタグをプルしたり再ビルドしたりしても、既存コンテナは置き換わりません。

既定の `pull_policy="if_missing"` では、ローカルにないイメージだけをプルします。`"never"` でイメージがなければ `environment_image_missing` が返ります。特定のイメージを厳密に指定する必要がある場合は、不変のダイジェストを使います。ネイティブ実行のユーザーは、レシピの明示的な `user`、`ai.a13n.environment.user`、イメージの USER の順で選ばれます。標準のサンドボックスイメージは UID/GID 1000 を選びます。

独自のネイティブイメージには、Linux、Python 3.10 以降、設定したシェル、書き込み可能な `/workspace` と `/tmp/a13n` が必要です。Git の無視設定を調べるクエリには Git が必要です。`init_script` は新しいコンテナで実行され、初期化に失敗しても自動で再実行されません。ヘルパーへのリクエストタイムアウトは、通常のシェル実行時間とは別です。通常の変数は `environment` に置き、レシピのフィールドにはシークレットを入れないでください。`memory_gb` は十進単位の GB、`cpus` はコア数です。`disable_network=true` で Docker の `none` ネットワークを選びます。ターゲットを破棄しても、外部からバインドマウントしたデータは残ります。

HTTP EIP では、接続の `envd_http` に、ワーカーから到達できるホストとバインドアドレスを設定します。Service はイメージのエントリーポイントを維持し、コンテナのポート 8888 を Docker が割り当てるホストポートに公開します。互換性のある Envd イメージを使い、ネットワークを有効にしてください。実行時のユーザーはイメージ側で指定するため、この方式ではレシピの `user` による上書きは拒否されます。`desktop: true` を追加すると、デスクトップの観測と入力が可能になるまで準備完了を待ちます。平文 HTTP にはループバック、または明示的に信頼したプライベート接続が必要です。コンソールでの手順は [Docker デスクトップを作成する](../a13n-service/computer-use.md#create-a-docker-desktop)を参照してください。

ヘッドレスの Envd には、デプロイに対応する公式サンドボックスの `-slim` タグを選び、`execution="envd_http"` と `desktop=false` を設定します。管理のブートストラップと認証情報の読み取りには POSIX シェルと基本ユーティリティだけが必要です。ネイティブ Docker でのファイル操作にはコンテナ内の Python も必要です。

独自のベースを使うには、互換性を明示したラッパーイメージをビルドします。互換 Envd バイナリと共通の `a13n-sandbox-entrypoint` をインストールし、セッション用ユーザーと書き込み可能なワークスペースを準備して、Dockerfile にラッパーとデーモンのコマンドを指定します。Service は宣言されたエントリーポイントとコマンドでイメージを root として起動するため、Envd はイメージに組み込んでおく必要があります。バイナリのアーキテクチャとユーザー空間の要件を満たしてください。たとえば glibc 用のバイナリには glibc のユーザー空間を用意します。デスクトップ用のラッパーには、デスクトップランチャーと依存関係も含めます。

組み込み先のホストが所有する Engine クライアントを借りることもできます。

```python
import docker
from a13n_harness.providers.environment.docker.runtime import DockerProviderRuntime, DockerSDKEngine

engine = DockerSDKEngine(docker.from_env())
runtime = DockerProviderRuntime(engine=engine)
# Construct and use Environment instances with this runtime, then:
# await engine.close()
```

借用する Engine クライアントは、利用側が使い終わるまで開いたままにし、ホスト終了時に閉じます。レジストリ認証、認証情報ヘルパー、ミラー、プロキシは Docker クライアントの設定を使います。

ネイティブ実行はイメージのエントリーポイントを上書きし、Docker init を有効にして、実行の間もコンテナを稼働させます。ツールの相対パスは `/workspace` を基準とし、絶対パスはコンテナ内を指します。Harness はこれに集約マウントのプレフィックスを追加します。実行を閉じるとローカルの観測リソースは解放されますが、コンテナとバックグラウンドプロセスは残ります。再接続には保存済みのコンテナを使います。コンテナが存在しないと確定した場合は、管理側で明示的に対処します。一時的なネットワーク障害で状態確認が失敗した場合は、ターゲットが破棄されたと判断する前に状態を再確認してください。

ネイティブ Docker は、ファイル、シェル、プロセス制御、出力の観測を提供します。ポートとコンピューター操作には `envd_http` が必要です。既存のネイティブレシピを変更してもデーモンはインストールされません。HTTP EIP ではセッションを閉じてもデスクトップは残ります。ターゲットを停止・起動するとファイルは残りますが、GUI の状態は作り直されます。起動方法と権限は、[管理対象デスクトップイメージの契約](../a13n-envd/sandbox.md#managed-docker-desktop-in-service)を参照してください。

## クラウドプロバイダー

[クラウドプロバイダーの設定と制限](cloud-providers.md#cloud-providers)を参照してください。

### 再接続とライフサイクル

[クラウドプロバイダーの設定と制限](cloud-providers.md#reconnection-and-lifecycle)を参照してください。

### E2B ランタイム

[クラウドプロバイダーの設定と制限](cloud-providers.md#e2b-runtime)を参照してください。

### E2B デスクトップの準備

[クラウドプロバイダーの設定と制限](cloud-providers.md#e2b-desktop-preparation)を参照してください。

### Daytona

[クラウドプロバイダーの設定と制限](cloud-providers.md#daytona)を参照してください。

### Modal

[クラウドプロバイダーの設定と制限](cloud-providers.md#modal)を参照してください。

### Vercel Sandbox

[クラウドプロバイダーの設定と制限](cloud-providers.md#vercel-sandbox)を参照してください。

### Fly.io Sprites

[クラウドプロバイダーの設定と制限](cloud-providers.md#flyio-sprites)を参照してください。

### boxd

[クラウドプロバイダーの設定と制限](cloud-providers.md#boxd)を参照してください。

### kosa8

[クラウドプロバイダーの設定と制限](cloud-providers.md#kosa8)を参照してください。

### 組み込み先での設定

[クラウドプロバイダーの設定と制限](cloud-providers.md#embedded-configuration)を参照してください。

### クラウドでの検証

[クラウドプロバイダーの設定と制限](cloud-providers.md#cloud-validation)を参照してください。

## プロバイダーカタログとプラグイン

信頼できるプラグインを選んだり公開したりする手順は、[プロバイダーカタログとプラグイン](provider-plugins.md#provider-catalog-and-plugins)を参照してください。
