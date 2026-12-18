---
title: リモート Envd に接続する
sidebarTitle: リモート Envd
description: Envd が稼働している物理マシン、VM、コンテナを、HTTP(S) の直接接続またはリバース WebSocket トンネルでホストに接続します。
---

運用者が管理するマシンで `a13n-envd` が稼働していれば、次のいずれかの向きで接続できます。

- **`http_envd`:** ホストから既存の HTTP(S) Envd デーモンに接続します。
- **`websocket_envd`:** Envd からホストの WebSocket リスナーに発信します。NAT やファイアウォールの内側からも使えます。

どちらも接続専用のプロバイダーです。実行を閉じるとセッションの接続が切れますが、リモートマシンとワークスペースのファイルは残ります。

## 既存の HTTP デーモンに接続する

デーモンの HTTPS ベースオリジン（またはループバック上の HTTP）、想定する `device_id`、Bearer トークンを組み込みの `http_envd` プロバイダーに渡し、[`PreparedSource`](../a13n-harness/environments.md#supply-a-source) でラップします。

```python
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers

(http_envd,) = select_builtin_environment_providers(("http_envd",))
connector = http_envd.execution_connector(
    {"working_directory": "/work/project"},
    configuration={"endpoint": "https://envd.example.com"},
    credential={"token": token_from_your_secret_store},
    environment_id="env-my-project",
    state=EnvironmentState(
        provider_key=http_envd.type,
        state_version="1",
        state={"device_id": "env-remote-machine"},
    ),
)
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

リモートエンドポイントでは TLS の検証を有効にしてください。独自の CA は `HttpEnvdProviderRuntime.verify` で設定できます。

## リバース WebSocket を受け付けるホストを組み込む

サーバープロセスで `WebSocketEnvdConnections` レジストリを管理し、受信した `eip.v1` アップグレードを認証して、`websocket_envd` のコネクターを構築します。

```python
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.providers.environment.remote_envd.configuration import WebSocketEnvdConnectionConfiguration
from a13n_harness.providers.environment.remote_envd.websocket import WebSocketEnvdProviderRuntime

# 1. Inside your authenticated WebSocket route handler:
# await connections.attach(trusted_registration.device_id, connection)

# 2. Build a connector targeting the attached device_id:
(websocket_envd,) = select_builtin_environment_providers(("websocket_envd",))
connector = websocket_envd.execution_connector(
    {"working_directory": "/work/project"},
    environment_id="env-my-project",
    state=EnvironmentState(
        provider_key=websocket_envd.type,
        state_version="1",
        state={"device_id": "env-remote-machine"},
    ),
    runtime=WebSocketEnvdProviderRuntime(
        connections, WebSocketEnvdConnectionConfiguration(connection_timeout=30)
    ),
)
```

## セッションの外向き通信と認証情報の参照

互換性のある Linux 版 Envd で外向き通信を制御し、ホスト側のシークレットをプレースホルダーとして渡すには、コネクターのレシピに `session` ポリシーを指定します。ゲスト VM での分離を選ぶ場合は `session.isolation` を設定します。

```python
recipe = {
    "working_directory": "/work/project",
    "session": {
        "egress_mode": "controlled",
        "egress": {
            "destinations": {"mode": "allowlist", "hosts": ["api.github.com"]},
            "secrets": [{
                "env": "GH_TOKEN",
                "source": {"kind": "environment", "name": "HOST_GITHUB_TOKEN"},
                "inject_hosts": ["api.github.com"],
            }],
        },
    },
}
```

デーモンの前提条件は、[セッションの外向き通信を制御する](../a13n-envd/egress.md)と[実行の分離](../a13n-envd/isolation.md)を参照してください。

## 状態、並行処理、復旧

- **`EnvironmentState`** は持ち運び可能な `device_id` を保存します。URL やシークレットは含みません。
- **`EnvdSessionRecovery`**（`a13n_harness.environment.session_recovery`）は、ホスト内だけで使う `EnvdSessionState` のチェックポイントを保存します。連続する実行は同じデーモン世代に保持されたセッションへ再接続でき、結果が不明なコマンドを再実行せずに済みます。

## Harness UI や Service に接続する

- **Harness UI:** `a13n-envd connect` で[Envd を接続して承認](../a13n-harness-ui/environments-and-projects.md#connect-and-approve-envd)し、[デバイスのバインディングを追加](../a13n-harness-ui/environments-and-projects.md#add-device-bindings)して割り当てます。[コマンドの有効化](../a13n-envd/configuration.md#enable-commands)、[保存済みのインスタンスとホストの管理](../a13n-envd/configuration.md#saved-instances-and-hosts)、[デバイスの失効](../a13n-harness-ui/environments-and-projects.md#revoke-a-device)も行えます。
- **Service:** [クライアントコンピューターを接続する](../a13n-service/environments.md#connect-a-client-computer)の手順で外向き接続をペアリングするか、[外部ターゲットを登録する](../a13n-service/environments.md#register-an-external-target)の手順で HTTP デーモンを登録します。
