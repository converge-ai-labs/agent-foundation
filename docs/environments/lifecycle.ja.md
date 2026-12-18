---
title: ライフサイクルと状態
description: ターゲットのプロビジョニングを担う EnvironmentProvider、固定ターゲットを記述する EnvironmentConnector、実行ごとの EnvironmentExecution の使い分けを説明します。
---

複数の実行でワークスペースを再利用するには、ターゲットを個々の実行から分けて管理します。ホストはターゲットを作成または起動し、その参照を保存します。Harness はそのターゲットに対して実行を開き、処理が終了すると閉じます。

## 三つのオブジェクト

| オブジェクト           | 役割                                                                                                           |
| ---------------------- | -------------------------------------------------------------------------------------------------------------- |
| `EnvironmentProvider`  | アカウント単位の Service クライアントを使い、ターゲットを作成、起動、確認、停止、更新、破棄する                |
| `EnvironmentConnector` | 繰り返し使う一つの固定ターゲットを記述する。組み立て時にクライアントを取得しない                               |
| `EnvironmentExecution` | `await connector.open()` の後、専用のクライアント、ハンドル、`execution_id` を使って対応する操作にアクセスする |

コネクターは複数の実行で再利用し、所有者ごとに別の実行を開きます。実行を開くと、すでに準備されたターゲットへ直接接続します。保存済みのターゲットが失われた場合は、ホストのライフサイクル管理で状態を照合するか、代わりのターゲットを用意します。

実行を閉じると、バックエンドに応じてリソースを解放します。ネイティブの Docker と E2B は観測を切り離し、Direct Local は自身が所有するプロセスを後処理し、Envd はセッションのリソースを後処理します。管理クライアントを閉じると、そのクライアントが解放されます。実行やランタイムを閉じるとローカルの接続ハンドルが解放され、背後のターゲットは次回に備えて維持されます。

## 実行前にターゲットを管理して状態を公開する

管理対象のターゲットには次の手順を使います。

1. ホストの並行制御ポリシーに従ってライフサイクル操作の実行権を確保し、現在の状態を読み込みます。
2. 選択済みのターゲットがなければ作成し、残っていればそのターゲットを起動します。
3. 結果の状態を公開します。失敗が起きた場合は、それまでに観測された状態も反映します。
4. 公開済みの状態から固定ターゲット用のコネクターを組み立て、実行に渡します。

以下の非同期コードには `a13n-service`、Docker アカウントの設定、呼び出し元が用意する `state_store` と `executable` が必要です。`PreparedSource` は [Harness の環境ガイド](../a13n-harness/environments.md#supply-a-source)に示したホスト側のクラスです。状態の読み込み、管理、公開をホスト側で並行制御し、キャンセル時にも安全に公開できるようにします。ベンダーへの I/O はデータベーストランザクションの外で行います。操作 ID は例です。実際の運用では、照合中も元のライフサイクル操作の ID を維持してください。

```python
from a13n_service.providers.environments.docker.definition import DOCKER
from a13n_service.providers.environment.errors import observed_environment_state

recipe = {"image": "ghcr.io/converge-ai-labs/a13n-sandbox:dev"}
state = await state_store.load(environment_key)
async with await DOCKER.open_provider(configuration=account_configuration) as provider:
    try:
        if state is None:
            state = await provider.create(recipe, environment_id="env-workspace", operation_id="op-create")
        else:
            state = await provider.start(recipe, environment_id="env-workspace", state=state, operation_id="op-start")
    except BaseException as error:
        observed = observed_environment_state(error, state)
        await state_store.publish(environment_key, observed)
        raise
    await state_store.publish(environment_key, state)
    connector = DOCKER.execution.execution_connector(
        DOCKER.execution_environment(recipe), configuration=account_configuration,
        environment_id="env-workspace", state=state
    )

result = await executable.run("Continue the task", environment=PreparedSource(connector))
```

公開後のホストレコードが、再利用するターゲットを示します。`EnvironmentState` には、この認証情報を含まない参照を格納します。稼働中のクライアント、マウント権限、破棄する権限は格納しません。コネクターは切り離されたコピーを保持します。実行の終了後に保存すべき管理状態を、実行側が生成することはありません。`HarnessState.environment_states` はマウントの参照をまとめたものであり、正本は引き続きホストレコードです。

作成時にターゲットが割り当てられ、その後で準備確認に失敗することがあります。`EnvironmentManagementError` と `EnvironmentManagementCancelled` はその時点までに観測した状態を保持します。`observed_environment_state(error, previous)` は例外チェーンをたどって観測結果を返し、観測がなければ以前の参照を返します。確認済みの `None` は、参照が消去されたことを示します。ライフサイクル操作の実行権を解放する前に、ホストの条件付き更新ポリシーに沿って観測結果を公開してください。

## 明示的に破棄する

ホストがターゲットの利用終了を決めたら、その管理プロバイダーを使います。このコードは先ほどと同じホスト側の状態公開と並行制御を前提とします。

```python
async with await definition.open_provider(
    configuration=account_configuration, credential=current_credential
) as provider:
    try:
        await provider.destroy(recipe, environment_id="env-workspace", state=state, operation_id="op-destroy")
    except BaseException as error:
        await state_store.publish(environment_key, observed_environment_state(error, state))
        raise
    await state_store.publish(environment_key, None)
```

破棄または不在を確認してから保存済みの参照を消去します。結果が不明なら、調査のために既知の参照を保持します。破棄の対象は検証済みのリソースとプロバイダーが所有する関連データです。ホストのディレクトリ、バインド元、無関係なボリュームはそれぞれの所有者のもとに残ります。

## 管理と実行のメソッド

現在の段階に合う操作を選びます。

| メソッド                                                   | 結果または効果                                                       |
| ---------------------------------------------------------- | -------------------------------------------------------------------- |
| `definition.open_provider(...)`                            | アカウントの管理クライアントを取得。ターゲットは選択・変更しない     |
| `provider.create(recipe, ..., operation_id=...)`           | 新しいターゲットを作成するか、同じ割り当ての結果を照合する           |
| `provider.start(recipe, ..., state=..., operation_id=...)` | 参照されたターゲットを、その再開条件に従って起動する                 |
| `provider.inspect(recipe, ..., state=...)`                 | 読み取り専用で状態（`running`、`stopped`、`absent`）と参照を取得する |
| `provider.stop(...)` / `destroy(...)`                      | 対応する場合にライフサイクルを明示的に変更する                       |
| `provider.keepalive(...)`                                  | ホストがスケジュールする有効期間の更新                               |
| `definition.execution.execution_connector(...)`            | 検証済みの固定ターゲット用コネクター                                 |
| `connector.open()`                                         | 利用可能な新しい実行                                                 |
| `execution.check_ready(families)`                          | 現在の実行の読み取り専用チェック                                     |
| `execution.close()`                                        | 繰り返し呼び出せる実行の後処理                                       |

管理クライアントを閉じた後もコネクターは使えます。借用するランタイムには別のホスト側の所有者がいます。必要に応じてアカウント設定を渡し、借用時は認証情報を省略し、借り手が使い終わってからランタイムを閉じます。Local Envd にはこのホストランタイムが必要です。HTTP Envd と WebSocket Envd のプロバイダーは接続のみを行います。

## 失敗に対処する

エラーの内容を確認してから次の操作を決めます。管理とプロバイダーの境界では `EnvironmentProviderError`、操作では `EnvironmentError` を使います。ユーザーには `safe_projection()` の結果を提示し、完全な例外はローカルの診断用に保持します。

| 結果の確実性     | 次の手順                                                       |
| ---------------- | -------------------------------------------------------------- |
| `not_dispatched` | 入力やランタイムの条件を修正してから、再試行するか決める       |
| `known`          | 確認済みの結果に対応し、再試行できるかは別途確認する           |
| `unknown`        | 再試行する前に、元の操作とターゲットを確認するか状態を照合する |

コントロールプレーンの確認に失敗した場合、プロバイダーが再び応答するまではターゲットの状態を不明として扱います。再接続するには、新しい実行を明示的に開くか、Harness のマウントを置き換えます。新しい実行では、プロセス、出力、コンピューター操作にも新しい参照を使います。

Envd では、[ホストの復旧ヒント](remote-envd.md#state-concurrency-and-recovery)を使って、保持されているセッションに再接続できます。このヒントは持ち運び可能なターゲット状態とは別です。再接続で操作が再実行されたり、以前の実行の参照が復元されたりすることはありません。停止時の挙動、ファイルシステムの保持、有効期限の違いは、[プロバイダーの比較](cloud-providers.md#reconnection-and-lifecycle)を参照してください。
