---
title: プロバイダーカタログを拡張する
sidebarTitle: プロバイダープラグイン
description: 独自の環境実行アダプターや管理ドライバーを、Harness、Harness UI、Service 向けの Python エントリーポイントプラグインとして配布する方法です。
---

ホストでプロバイダーカタログを組み立てる場合や、独自のプロバイダーを実装する場合は、このガイドを参照してください。組み込みランタイムの設定については、[プロバイダーとランタイム](providers.md)を参照してください。

## プロバイダーカタログとプラグイン

`ProviderCatalog` にはホストでサポートする定義だけを登録します。同じ不変のカタログを、モデル、Web、コネクター、メモリ、環境の各領域で利用できます。

エントリーポイント `acme` と環境タイプ `acme_sandbox` を公開するプラグインをインストールしたら、必要な組み込みプロバイダーと一緒に読み込みます。

```python
from a13n_harness.providers.catalog import ProviderCatalog
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.providers.plugins import load_provider_plugins

plugins = load_provider_plugins(("acme",))
catalog = ProviderCatalog(
    (
        *select_builtin_environment_providers(("direct_local", "docker")),
        *(item for plugin in plugins for item in plugin.manifest.environment),
    )
)
definition = catalog.require("acme_sandbox")
```

ローダーがインポートするのは、名前を指定したエントリーポイントだけです。指定が空なら、インストール済みのメタデータは走査しません。ローダーは配布パッケージ、バージョン、インポート元を報告し、重複、不正、未登録、または複数候補のある名前を拒否します。カタログでもプロバイダータイプの重複を拒否するため、プラグインが組み込み定義を上書きすることはありません。プラグインのコードを変更したら、ホストを再起動してください。

独自のプラグインを公開するには、配布パッケージの `pyproject.toml` に次のエントリーポイントを追加します。

```toml
[project.entry-points."a13n_harness.providers.plugins"]
acme = "acme_agent_environment:manifest"
```

`acme_agent_environment` で、あらかじめ定義した `ACME_SANDBOX` を含むマニフェストをエクスポートします。

```python
from a13n_harness.providers.plugins import ProviderManifest

manifest = ProviderManifest(api_version=1, environment=(ACME_SANDBOX,))
```

次の順序で環境定義を組み立てます。

1. 変更しない `type`、表示名、必要に応じて HTTPS のセットアップリンクを決めます。
2. アカウント設定、認証情報、ターゲットのレシピには、それぞれ別のモデルを定義します。
3. 実行メタデータを指定します。管理用には Service の `EnvironmentManagementDefinition` を別途組み立てます。
4. 固定ターゲットを指す `EnvironmentConnector` を返す純粋な `connector_factory` を実装します。必ず渡されるキーワード引数 `session_recovery` を `None` の場合も含めて受け取ります。ネイティブの実装は、この引数を受け取りますがセッションヒントは生成しません。
5. `open()` は呼び出しごとに、固有の `execution_id` と操作を備えた、すぐ使える新しい `EnvironmentExecution` を返します。
6. 正式な状態を変更せずにターゲット参照を検証します。作成、起動、置換、更新、破棄は実行の開閉や確認の外に置き、管理側に任せます。

実行可能な[プロバイダープラグインのサンプル](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)と[共通のプラグイン契約](../a13n-harness/plugins.md#provider-plugins)を参照してください。組み込みプロバイダーでの管理、状態を使った再接続、破棄まで試すには、[プロバイダーの例](examples.md)を参照してください。
