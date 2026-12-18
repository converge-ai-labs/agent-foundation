---
title: 環境を監視する
description: Console でサンドボックスの CPU、メモリ、ディスク、ネットワーク使用状況をグラフで確認し、Prometheus や VictoriaMetrics に接続して環境のテレメトリを蓄積します。
---

環境の監視では、エージェントの実行とは独立して、Envd ターゲット上の CPU、メモリ、ネットワーク、ディスクの使用状況を確認できます。まずは **Local Cache**（ローカルキャッシュ）を使うと、メトリクス用のデータベースなしでグラフを表示できます。履歴を永続化する必要があれば、外部バックエンドを追加します。Service 自体の稼働状況や実行の使用量については、[Service の監視](monitoring.md)を参照してください。

## 環境をデータソースに関連付けて確認する

管理権限のある環境、対応する Envd ターゲット、監視を有効にした Service デプロイが必要です。ローカルキャッシュは、外部 HTTP ターゲットと、マネージド Docker/E2B の `envd_http` ターゲットに対応しています。ターゲットを起動し、Envd のサンプラーを有効にしておきます。

1. Console で環境を開きます。**Monitoring** の下にある **Configure** を選択します。
2. **Metrics data source** に **Local Cache** を選び、**Save selection** を選択します。新しいマネージド Docker/E2B の `envd_http` 環境では、作成前にデータソースを選択すると、Service が 10 秒間隔のサンプラーを有効にします。
3. サンプリングが無効な既存ターゲットでは、運用担当者に[Envd サンプラー](../a13n-envd/configuration.md#system-information-and-resource-monitoring)の有効化を依頼します。データソースの選択や既存環境の起動では、デーモンの設定は変わりません。
4. ターゲットでサンプルが生成されるのを待って、**Open dashboard** を選択します。直近の期間を選び、**Query details** でデータの鮮度と実際の取得範囲を確認します。通常のワークロードを実行して、リソース使用量の変化を確認します。

ローカルキャッシュは、環境の所有権を持つ Service プロセスのメモリにサンプルを保持します。Redis がレプリカ間の所有権とクエリを調整します。プロセスの再起動や所有権の変更で履歴が失われることがあります。再起動や所有権の変更をまたいで履歴を保持するには、外部バックエンドを使います。

HTTP でも直近 15 分間のデータを確認できます。`A13N_SERVICE_URL` に Service のオリジン、`A13N_API_KEY` に読み取り権限を持つワークスペースキー、`ENVIRONMENT_ID` に選択した環境の ID を設定します。プライベート環境では、所有者または管理者の権限も必要です。次のシェルの例では、`curl` と `date` が出力する Unix 時刻（秒）を使います。

```sh
END=$(date +%s)
START=$((END - 900))
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  --data "{\"metric\":\"system_memory_used_bytes\",\"history\":\"temporary\",\"start\":$START,\"end\":$END,\"step\":60}" \
  "${A13N_SERVICE_URL%/}/api/v1/environments/$ENVIRONMENT_ID/metrics/query"
```

ローカルキャッシュでは `observation.status` と `history.series` を確認します。関連付けの保存後に新しいサンプルとグラフのデータ点が表示されれば、テレメトリの収集は動作しています。グラフが空のままなら、まず選択したデータソース、ターゲットの準備状態、サンプラーを確認します。プル型のデータソースでは `GET /api/v1/environments/{environment_id}/metrics/collector` と、コレクターが報告するターゲットの状態も確認します。

API クライアントでは、環境の作成時に `metrics_data_source_id` を設定するか、環境の ETag を `If-Match` に指定して `PUT /api/v1/environments/{environment_id}/metrics-binding` を使います。関連付けの解除には、データソース ID に `null` を指定します。外部ターゲットでカスタムデータソースを選択する場合や、カスタムの識別ラベルを使う場合は、管理者の承認が必要です。

マネージド環境の作成時には、起動時に使ったデータソースのバージョンと収集モードが `metrics_application` に記録されます。`applied_at` はその設定で作成したことを示します。データを取り込めているかは受信側で確認してください。すでにサンプリングを行っているターゲットでは、後からプロキシ型やプル型を選択して稼働中の収集方法を変更できます。ネイティブエクスポーターを変更するには、ターゲットの設定変更または置き換えが必要です。データソースの関連付けを解除したり無効にしたりしても、すでに注入された認証情報はそのエクスポーターを廃止するか設定し直すまでターゲットに残ります。

## Console でダッシュボードを使う

**Environments → Metrics** を開き、環境または監視デバイスを選択します。ターゲットの選択画面では、名前、ID、`region=west` のようなラベルで検索でき、種類、状態、データソースのフィルターも組み合わせられます。

期間ボタンから、直近の期間、絶対日時、自動更新を選べます。グラフ上をドラッグすると拡大でき、**Back to live** を選択するとリアルタイムの更新が再開します。グラフ上にカーソルを合わせると同じ時点の値を比較でき、凡例をクリックすると系列が非表示になります。系列が 5 つ以上のパネルでは、系列の検索も使えます。

組み込みの **Environment overview** やカスタムダッシュボードを調整するには、次の手順を実行します。

1. **Edit dashboard** を選択して、パネルを追加または編集します。
2. 型付きの環境・デバイスメトリクスを選択します。管理者はデータソースを選んで PromQL を直接入力することもできます。ローカルキャッシュは型付きメトリクスにのみ対応しています。
3. **Run queries** を選択し、結果を確認してから **Apply panel** を選択します。単位、時系列または統計値の表示形式、パネルのサイズを設定します。
4. パネルをドラッグして配置し、**Save dashboard** を選択すると、レイアウトを共有できます。**Discard** で下書きを破棄します。**Restore defaults** を選択すると、組み込みのレイアウトが下書きに反映され、保存できる状態になります。

ダッシュボードを編集するには、ワークスペースの書き込み権限が必要です。アプリ内で別のページに移動しても、ダッシュボードごとの下書きは保持されます。ページの再読み込みやサインアウトの前には保存してください。他のユーザーが先に保存しても、明示的に再読み込みするまでは下書きを利用できます。

グラフは約 600 ステップ分の評価を要求し、パネルごとに最大 32 系列を表示します。**Query details** で切り詰めの有無、保持期間、取得範囲を確認し、大きなクエリは範囲を絞ります。更新に失敗すると、直前の結果がラベル付きでエラーとともに表示されることがあります。観測値が欠けている箇所では、グラフの線が途切れます。ダッシュボードのレイアウトは永続的に保存され、ローカルキャッシュのサンプルは一時的に保持されます。

## データソースを選ぶ

<span id="confirm-a-deployment-preset"></span> <span id="bootstrap-an-optional-collector"></span> <span id="vmagent"></span> <span id="grafana-alloy"></span> <span id="reconciliation-and-retirement"></span> <span id="connect-a-reverse-device"></span> <span id="query-and-size-temporary-history"></span>

- [環境コレクターを運用する](environment-collectors.md)
