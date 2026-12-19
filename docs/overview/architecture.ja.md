---
title: プラットフォームのアーキテクチャと責務の境界
sidebarTitle: アーキテクチャの詳細
description: Harness、Stream Protocol、実行環境、Envd、Harness UI、Service の階層構造と、永続状態の管理主体、複数レイヤーでの障害復旧を解説します。
---

ここでは Agent Foundation の内部構造を解説します。コンポーネントは一方向に依存し、永続化される情報にはそれぞれ正本となるストアがあります。7 層の復旧処理により、一時的な障害、コンテキストの上限超過、ワーカーのクラッシュに対処しながら、状態の整合性を保ち、副作用の重複を防ぎます。

## コンポーネントは下位レイヤーにだけ依存する

Agent Foundation の対話型ワークベンチと分散ランタイムは、いずれも共通の実行エンジン（`a13n-harness`）を組み込みます。依存関係は下位レイヤーへの一方向です。`a13n-harness` は `a13n-harness-ui` と `a13n-service` から独立しており、データベース接続や特定のデプロイ構成を前提としません。

```mermaid
flowchart TB
    subgraph Hosts["ホストと製品インターフェース"]
        Service["Service（control + worker）<br/>マルチテナント RBAC、Inbox、リース、S3/PG"]
        HUI["Harness UI（HarnessUiApp）<br/>ローカル YAML、SQLite WAL、TUI と WebUI"]
        CustomHost["独自の Python アプリケーション"]
    end

    subgraph Core["プロセス内のエージェント実行エンジン"]
        Harness["Harness（ExecutableAgent）<br/>AgentDefinition、RunBindings、AgentContext、HarnessState"]
        Protocol["Stream Protocol<br/>HarnessEvent を AG-UI に変換・再生"]
        EnvExec["実行環境の操作<br/>EnvironmentConnector と EnvironmentExecution"]
    end

    subgraph Sandbox["実行バックエンドと通信プロトコル"]
        Native["ネイティブアダプター<br/>Direct Local、Docker exec、クラウド SDK"]
        EIP["a13n-envd-client（EIP 1.0）<br/>ControlFrame の JSON-RPC + バイナリの DataFrame"]
        Envd["a13n-envd（Rust デーモン）<br/>OS 名前空間、Seatbelt、MXC、microVM、Egress Broker"]
    end

    Service & HUI & CustomHost --> Harness
    Service & HUI --> Protocol
    Harness --> EnvExec
    EnvExec --> Native & EIP
    EIP --> Envd

    class Service,HUI,Harness,Protocol,EnvExec,EIP,Envd a13n
    class CustomHost app
    class Native ext
```

| レイヤー                     | コンポーネント                                                               | 保たれる性質                                                                                                                                                                       |
| ---------------------------- | ---------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **実行ループ**               | [Harness](../a13n-harness/architecture.md)                                   | メモリ内で完結します。変更不能な `AgentDefinition`、その実行用の `RunBindings`、必要に応じて `HarnessState` を受け取り、最終結果を 1 つ返します。                                  |
| **イベントの変換**           | [Stream Protocol](../a13n-stream-protocol/index.md)                          | 状態を持たずに `HarnessEvent` を標準の AG-UI フレーム（`TEXT_MESSAGE_*`、`TOOL_CALL_*`、`STATE_SNAPSHOT`）へ変換します。                                                           |
| **サンドボックスランタイム** | [実行環境](../environments/index.md) と [Envd](../a13n-envd/architecture.md) | **実行先のライフサイクル**（VM やコンテナの作成・停止）と、**Run ごとの実行**（ネイティブまたは EIP 経由の `connector.open()`）を分離します。                                      |
| **ローカルホスト**           | [Harness UI](../a13n-harness-ui/architecture.md)                             | 1 人の所有者が管理するローカルワークベンチです。手で編集できる YAML・Markdown、SQLite WAL で管理するメタデータの最新位置、内容でアドレス指定するチェックポイントを組み合わせます。 |
| **マネージド基盤**           | [Service](../a13n-service/architecture.md)                                   | マルチテナントの分散ランタイムです。ステートレスな `control` の API と、リースに基づいて `worker` が行う試行を分離し、PostgreSQL、S3、Redis で支えます。                           |

## 情報ごとに正本を一つに絞る

分散型のエージェントシステムで、ターンが完了したかどうかをキャッシュ、イベントストリーム、テレメトリ基盤からも独自に判定すると、トランザクションストアとの間で食い違いが起きます。Agent Foundation では、**情報ごとに管理主体を一つに絞ります**。

```mermaid
flowchart LR
    Accept["1. ホストが入力を受理<br/>（Inbox / 受付通知）"] --> Attempt["2. Harness で実行<br/>（プロセス内の試行）"]
    Attempt --> Candidate["3. HarnessState の候補<br/>（メモリ内の出力と状態）"]
    Candidate --> Commit["4. ホストがチェックポイントを確定<br/>（PG の参照 / SQLite の最新位置）"]
    Commit --> Deliver["5. 外部に配信<br/>（Outbox / Webhook / クライアント）"]
    Attempt -. "未確定のフレーム" .-> Stream["ライブストリーム（Redis / WS）"]
    Attempt -. "スパンとメトリクス" .-> OTel["OpenTelemetry"]

    class Accept,Commit store
    class Attempt,Candidate a13n
    class Deliver,Stream,OTel ext
```

1. **受理と取り込みは別々に記録します。** Service の `inbox_entries` への書き込みや Harness UI の `RootRunReceipt` の発行は、ホストが入力を受け付けた記録です。モデルがその入力を会話履歴に取り込んだ時点は、確定済みの実行チェックポイントに記録されます。
2. **チェックポイントの確定で履歴が進みます。** `ExecutableAgent.run()` は `HarnessRunResult` と `HarnessState` の候補をメモリ上に生成します。ホストがフェンシング付きの書き込みでチェックポイントへの参照を確定すると、会話が進みます。
3. **ライブストリームは低遅延のプレビュー向けです。** ブラウザーの WebSocket と Service の Redis を利用した SSE（`GET /api/v1/sessions/{id}/stream`）は、描画をすばやく更新するために使います。再接続時やワーカーのクラッシュ後は、クライアントが PostgreSQL や SQLite の確定済み状態を参照して表示を整合させます。
4. **使用量は専用の台帳に記録します。** OpenTelemetry のスパンはサンプリングで間引かれたり、コレクターの処理が追いつかず破棄されたりすることがあります。トークン消費量と送信時点の単価は、Service の `usage_records` や Harness の `UsageSnapshot` が専用の経路で記録します。

## 状態を 3 つのライフサイクルに分け、設定を固定する

どのホストでも、状態を 3 つのライフサイクルに分けます。認証情報と接続中のソケットは実行中のメモリに保持し、その間に設定が編集されても、進行中の実行には影響しないようにします。

| ライフサイクル                | Harness の構成要素              | Harness UI での扱い                                        | Service での扱い                                                                        |
| ----------------------------- | ------------------------------- | ---------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| **1. 組み立て時の定義**       | `AgentDefinition` / `AgentSpec` | 受理済みの YAML 設定世代と、解決済みの実行スナップショット | 番号付きの変更不能な `agent_revisions` と `skill_revisions`                             |
| **2. 実行中のアクセス権限**   | `RunBindings`（`AgentContext`） | 実行ごとに解決した認証情報、MCP 接続、マウント             | ワーカーがリースを取得した `Attempt` と、復号したプロバイダー・エグレス用のシークレット |
| **3. 引き継ぎ可能な継続状態** | `HarnessState`（JSON バイト列） | SQLite が参照する変更不能なチェックポイントファイル        | `runs.checkpoint` が参照する zstd 圧縮済みの S3 オブジェクト                            |

Service が実行を受理するとき、または Harness UI が操作を開始するときに、選択されたリビジョン ID、実行ポリシー、`RunConfiguration`（`allowed_hosts`、拡張機能）を**固定**します。エージェントのプロンプトや既定のモデルを変更すると、以降の実行に反映されます。進行中の実行は固定されたスナップショットに従い、一貫した設定のまま完了します。

## 障害対応と復旧を担う 7 つのレイヤー

障害には、該当する境界を管理する最も内側のレイヤーで対処します。外部の状態が確定していないときは、状態を明示的に確認してから、副作用のあるツールを再度実行します。

| レイヤー（内側から順に）                      | 管理主体                         | 対処する障害                                                           | 仕組みと安全性                                                                                                                                                 |
| --------------------------------------------- | -------------------------------- | ---------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. HTTP 通信のリトライ**                    | プロバイダー SDK / `RetryConfig` | ストリーム確定前の TCP リセット、HTTP `429` / `502` / `503`            | ツールの実行前に、HTTP リクエスト単位で指数バックオフをかけます。                                                                                              |
| **2. プロバイダー向けの履歴修復**             | Harness の `SelfHealingModel`    | 不正な順序や対応相手のないツール呼び出しメッセージをプロバイダーが拒否 | 厳格な検証を行うプロバイダーでも処理を継続できるよう、リクエストごとに一度だけ決定的な手順で履歴を正規化します。                                               |
| **3. `ModelAttempt` 単位のリトライ**          | Harness の実行コーディネーター   | モデルの生成中にプロバイダーからのストリームが途切れる                 | 完了済みのツールは再実行せず、*同じ* Harness の実行内で `ModelRecoveryPolicy` の上限まで再試行します。                                                         |
| **4. コンテキスト上限超過からの復旧**         | Harness の `ContextRecovery`     | プロバイダーからの `context_length_exceeded`                           | 履歴を圧縮してから再試行します。`context_recovery_pending` が設定されている場合は、ホストがチェックポイントを確定します。                                      |
| **5. 応答が残っていないツール呼び出しの確認** | Harness の `tool_recovery`       | ツール呼び出しの実行中にクラッシュ                                     | 新たに解決した権限で `idempotency="read_only"` のツールだけを再実行します。副作用のある呼び出しは中断済みとして扱い、モデルが先に状態を調べます。              |
| **6. EIP の操作とセッションの復旧**           | `a13n-envd` とクライアント       | ホストとサンドボックスのデーモン間の一時的な通信断                     | `terminal_evidence` の通知から `operation_id` を使って完了結果を再生します。`session.attach` が `owner_epoch` を進め、古いクライアントからの操作を遮断します。 |
| **7. 別の分散ワーカーへの引き継ぎ**           | Service の `control` と `worker` | ワーカー Pod の OOM、ノードのプリエンプション、リース期限切れ          | 確定済みの最新 `runs.checkpoint` と未取り込みの Inbox エントリーを使い、別のワーカーにリース付きの `Attempt` を割り当てます。                                  |

## コンポーネント別の詳細

各サブシステムの内部構造については、次のガイドを参照してください。

- **[Harness 実行エンジン](../a13n-harness/architecture.md)：** ストリームの遅延準備、`ModelAttempt` の調整、即時のステアリングとホストが保持するツール実行の関係、プロンプトキャッシュのプレフィックスの安定性、再デコードなしの `HarnessState` シリアライズ。
- **[Harness UI の App とストレージ](../a13n-harness-ui/architecture.md)：** 5 層のローカル永続化、SQLite WAL を守る POSIX アドバイザリロック、スレッドが保持する最新位置と変更不能な実行構成、CRDT を使った共同編集の下書き。
- **[Service の分散ランタイム](../a13n-service/architecture.md)：** `accept` → `claim` → `execute` → `seal` の状態遷移、リースによるフェンシング付きの S3 チェックポイント公開、所有者が管理する Outbox のガベージコレクション、単調増加する差分での使用量集計。
- **[Envd と EIP の通信プロトコル](../a13n-envd/architecture.md)：** JSON-RPC とバイナリデータに分かれたフレーム構造、操作の再生分類、OS のサンドボックスバックエンド（`bubblewrap`、`Seatbelt`、`MXC`、microVM）、カーネルを経由する HTTPS 通信へのシークレット挿入。
