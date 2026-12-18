---
title: 実行環境
sidebarTitle: 概要
description: AIエージェント向けの共通実行インターフェースとサンドボックスです。ローカルパス、コンテナ、クラウドサンドボックスでファイルやシェルコマンド、デスクトップを操作できます。
---

**Environments** は、ファイルシステム、OS プロセス、デスクトップ GUI を、実行先によらず共通のインターフェースで扱えるようにします。アプリケーションやエージェントは、ローカルディレクトリ、Docker コンテナ、クラウドの microVM のいずれでも同じ API を使います。

Environments は `a13n-harness` に含まれており、LLM を使わずに Python ライブラリとして単独で利用できます。

## はじめに

[実行環境のクイックスタート](getting-started.md)では、ワークスペースを開いてファイルを読み書きし、使い終わったリソースを解放します。その後は目的に合わせて次のガイドに進んでください。

| やりたいこと                                           | ガイド                                                                                   |
| :----------------------------------------------------- | :--------------------------------------------------------------------------------------- |
| **実行先を選ぶ**                                       | [バックエンドを選ぶ](#choose-a-backend)（ローカル、Docker、E2B、クラウドサンドボックス） |
| **実行時の認証情報やオプションを設定する**             | [プロバイダーの設定](configuration.md)                                                   |
| **コマンドを実行し、出力ストリームを確認する**         | [コマンドとプロセス](commands.md)                                                        |
| **ファイルを確認・検索し、読み取り範囲を制限する**     | [操作](operations.md)                                                                    |
| **実行先のライフサイクルを管理し、再接続する**         | [ライフサイクルと状態](lifecycle.md)                                                     |
| **既存のデーモンに EIP で接続する**                    | [リモート Envd](remote-envd.md)                                                          |
| **実行環境の操作をエージェントのツールとして公開する** | [Harness との連携](../a13n-harness/environments.md)                                      |

## バックエンドを選ぶ

Environments には 2 通りの実行方式があります。

- **ネイティブ実行：** バックエンド固有のファイル API とシェル API を使います（`direct_local`、`docker`、`e2b`、`vercel`、`sprites`、`boxd`、`kosa8`）。
- **Envd 実行：** Environment Interaction Protocol（EIP）で `a13n-envd` に接続します。OS のサンドボックス、アウトバウンド通信制御、Computer Use（デスクトップ操作）、リアルタイムのテレメトリを利用できます。

| プロバイダー     | 実行方式          | バックエンドの仕組み                                                     |
| ---------------- | ----------------- | ------------------------------------------------------------------------ |
| `direct_local`   | ネイティブ        | ホストプロセスの実行ユーザーとして既存のローカルパスにアクセスします。   |
| `local_envd`     | Envd              | ホストが起動したネイティブの `a13n-envd` デーモンに stdio で接続します。 |
| `docker`         | ネイティブ / Envd | 管理対象の Docker コンテナ内で実行します。                               |
| `e2b`            | ネイティブ / Envd | 分離された E2B クラウドサンドボックス内で実行します。                    |
| `daytona`        | Envd              | Daytona のクラウドサンドボックス内で実行します。                         |
| `modal`          | Envd              | サーバーレスの Modal サンドボックス内で実行します。                      |
| `vercel`         | ネイティブ / Envd | Vercel Sandbox 内で実行します。                                          |
| `sprites`        | ネイティブ / Envd | Fly.io Sprite 内で実行します。                                           |
| `boxd`           | ネイティブ        | 分離された boxd VM 内で実行します。                                      |
| `kosa8`          | ネイティブ        | kosa8 の microVM サンドボックス内で実行します。                          |
| `http_envd`      | Envd              | リモートで稼働中の Envd デーモンに HTTP(S) で接続します。                |
| `websocket_envd` | Envd              | WebSocket のリバーストンネル経由で Envd デーモンに接続します。           |

## 管理・接続・実行の流れ

```mermaid
flowchart TB
    Host["ホストが実行先を準備（ローカルパス / コンテナ / クラウド VM）"] --> Connector["EnvironmentConnector を組み立てる"]
    Connector --> Exec["connector.open() で実行を開く"]
    Exec --> Ops["ファイル、シェル、デスクトップを操作"]
    Ops --> Close["実行を閉じる"]
    Close --> Target["実行先は再利用できるように保持"]

    class Host app
    class Connector,Exec,Ops,Close a13n
    class Target store
```

1. **実行先を準備します。** ホストがディレクトリ、コンテナ、クラウドサンドボックスを作成するか、登録済みのデバイスを選びます。
2. **コネクターを組み立てます。** `EnvironmentConnector` は、ネットワーク I/O を行わずに接続先を記述します。
3. **実行を開きます。** `await connector.open()` が、操作可能な `EnvironmentExecution` のハンドルを返します。閉じると実行用のリソースが解放され、実行先自体は残ります。

## Harness と組み合わせる

`ensure_ready()` で `EnvironmentConnector` を返す `EnvironmentSource` を用意します（[ソースを渡す](../a13n-harness/environments.md#supply-a-source)を参照）。必要に応じて `EnvironmentMount` でアクセス可能なパスを制限し、`HarnessBuilder` に `DynamicEnvironmentCapability` を追加します。

```python
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=model,
    capabilities=(
        DynamicEnvironmentCapability(
            DynamicEnvironmentConfiguration(files_enabled=True, shell_enabled=True)
        ),
    ),
)
# Pass environment=source when calling await executable.run("...", environment=source)
```

## Local Envd を使う

ローカルの処理で OS 固有の分離機能、アウトバウンド通信制御、Computer Use を利用する場合は、ホストが管理する `LocalEnvdProviderRuntime` を組み立てます（[プロバイダーとランタイム](providers.md#local-envd-runtime)を参照）。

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

## 実行先を保持し、状態を管理する

実行先の作成や起動後は、プロバイダーから返された `EnvironmentState` をホスト側の並行処理の制御下で永続化します。次回の実行では、保存した状態からコネクターを組み立て直します。セッションが終わったら、実行先を明示的に停止または削除してください。マネージドテンプレートやライフサイクルの管理については、[Service の実行環境](../a13n-service/environments.md)を参照してください。
