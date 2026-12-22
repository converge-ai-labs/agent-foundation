---
title: Python EIP クライアント
description: Python の a13n-envd-client を使い、Envd デバイスへの接続、EIP Session の確立、ファイルやプロセス出力のストリーミング、生成済み RPC メソッドの呼び出しを行います。
---

`a13n-envd-client` は、Environment プロバイダーや EIP を直接使う信頼済みの連携を実装するときに使います。デバイスとの接続、Session のスコープ、プロトコル操作を扱います。エージェントアプリケーションでは、これらの操作を Harness 向けに提供する [Environment プロバイダー](../environments/index.md)から始めます。

Envd のインストールと起動、認証情報の提供、ターゲット状態の保持はホストが行います。リバース WebSocket では接続の受け入れと認証もホストが担当します。トランスポートが利用可能になった時点で、低レベルクライアントが処理を引き継ぎます。

## インストール

Python 3.13 以上を使います。

```console
uv add a13n-envd-client
```

カスタムイメージやリモートエンドポイントでは、クライアントとネイティブデーモンのリリースをそろえます。ソースの例を動かす場合は、リポジトリのロックファイルと、それに対応するソースからビルドしたデーモンを使います。

初期化時に、クライアントとデーモンは対応機能を交換します。相互運用性は、通信に使うスキーマとデーモンが通知するメソッドで決まります。クライアントは、生成された Python 名前空間 `eip.v1` とバイナリデータフレームプロファイル `1` を使います。EIP `1.0` はソーススキーマを識別する値で、接続時のネゴシエーションや比較には使いません。Linux で `sandbox.mode: filesystem` を使うには、実行先が Landlock ABI 3 以上に対応している必要があります。

## 起動済みの HTTP デーモンに接続する

稼働中の HTTP デーモンを用意し、`ENVD_ENDPOINT` にルートオリジン（例：`https://sandbox.example:8080`）を設定します。クライアントが `/eip/control` を自動で付加します。`ENVD_CREDENTIAL` にはホストが発行した認証情報、`ENVD_DEVICE_ID` には接続先として期待する識別子を設定して、次を実行します。

```python
import asyncio
import os

from a13n_envd_client import EIPDeviceConnection, HttpTransport
from a13n_envd_client.eip.v1 import SessionConfiguration


async def main() -> None:
    transport = HttpTransport(
        endpoint=os.environ["ENVD_ENDPOINT"],
        credential=os.environ["ENVD_CREDENTIAL"],
    )
    device = await EIPDeviceConnection.initialize(
        transport, expected_device_id=os.environ["ENVD_DEVICE_ID"],
    )
    async with device:
        info = await device.describe()  # Discovery does not open a Session.
        print(info.device_id, info.default_working_directory)
        async with await device.open_session(
            configuration=SessionConfiguration(
                working_directory=info.default_working_directory,
            ),
            required_methods=("file.read_text",),
        ) as session:
            print(session.session_id, session.descriptor.working_directory)



if __name__ == "__main__":
    asyncio.run(main())
```

この例は、デバイスの初期化、既定のディレクトリの取得、そのディレクトリでの Session の確立を行います。初期化では識別子を検証し、Session を開かずにデバイスの記述子を読み取ります。`open_session()` は作業ディレクトリが固定された独立スコープを作成し、準備完了を確認してから戻ります。

内側のコンテキストを抜けると、その Session が閉じます。デバイスのコンテキストを抜けると、所有する Session とトランスポートを閉じます。外部のデーモンとデバイス上のファイルは引き続き、管理元のホストから利用できます。

## トランスポートを選ぶ

ホストが用意した接続方式に合わせて選びます。

| トランスポート                                | 渡すもの                                                                  | 管理範囲と制約                                                                                         |
| --------------------------------------------- | ------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `StdioTransport(reader, writer, process=...)` | 親プロセスが所有する asyncio ストリーム                                   | 信頼済みのパイプ上に EIP の制御フレームとバイナリフレームを多重化します。                              |
| `StdioTransport.from_process(process)`        | すでに起動済みで、stdin と stdout をパイプに接続した asyncio サブプロセス | 起動ポリシー、必要なランタイムディレクトリ、stderr の読み出し、実行の封じ込めはホストが担当します。    |
| `HttpTransport(endpoint, credential, ...)`    | デーモンのベース URL と接続用の認証情報                                   | 認証付きリクエストと未加工の転送ストリームを使います。内部 HTTP 接続プールはクライアントが管理します。 |
| `AcceptedWebSocketTransport(connection, ...)` | すでに受け入れて認証済みの `WebSocketConnection`                          | `eip.v1` の交渉が済んでいる必要があります。待ち受け、接続、アップグレード時の認証はホストが行います。  |

HTTP と標準入出力では、制御リクエストと応答の上限（`max_request_bytes`、`max_response_bytes`）が既定でそれぞれ 16 MiB です。`AcceptedWebSocketTransport` ではそれぞれ 1 MiB です。`max_transfer_frame_bytes` の既定値は 3 方式とも 1 MiB です。正の値を指定してください。交渉によって記述子が示す上限まで引き下げられる場合があります。メソッドの利用可否は別に確認します。

### HTTP のオプション

| オプション                                | 既定値                     | 意味                                                                                                                     |
| ----------------------------------------- | -------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `verify`                                  | `True`                     | TLS を検証します。SSL コンテキストまたは CA のパスを指定でき、`False` を明示すると証明書とホスト名の検証を無効にします。 |
| `request_timeout`                         | `30.0` 秒                  | 接続とリクエストのタイムアウトです。制御応答を読み取る時間枠には操作のタイムアウトも反映されます。                       |
| `allow_plaintext_private_link`            | `False`                    | 対応するプロバイダーのプライベートリンクで平文 HTTP を明示的に許可します。                                               |
| `max_request_bytes`、`max_response_bytes` | それぞれ `16777216` バイト | 制御リクエストと応答の上限です。                                                                                         |
| `max_transfer_frame_bytes`                | `1048576` バイト           | 転送フレームの上限です。                                                                                                 |

HTTPS 接続では `httpx2` 経由で `HTTPS_PROXY`、`ALL_PROXY`、`NO_PROXY` と、それらの小文字の変数が適用されます。運用者が指定するプロキシは信頼済みのルーティング基盤として扱います。平文のループバックと対応するプロバイダーのプライベートリンクには直接接続し、認証情報を指定の接続経路から外に出しません。リダイレクトは無効です。

TLS は `verify` で設定します。このトランスポートの信頼ルートは `SSL_CERT_FILE` と `SSL_CERT_DIR` では指定できません。`normalize_http_endpoint()` は接続せずに同じ URL ポリシーを確認します。許可されるオリジン、TLS、認証情報の管理元については[リモート Envd](../environments/remote-envd.md)を参照してください。

受け入れ済み WebSocket 用のアダプターを実装するには、`subprotocol` と非同期の `send`、`recv`、`close`、`wait_closed` を用意します。トランスポートに渡す前に認証します。フレームワークの切断は `EOFError` または `OSError` に変換し、`wait_closed` ではトランスポートの `recv` ループが使うメッセージを消費しないようにします。

## デバイスと Session の管理範囲

デバイスとの `EIPDeviceConnection` は一つにまとめ、その Session を利用するアダプターが動作している間は接続を維持します。初期化時にトランスポートと `expected_device_id` を指定します。`expected_device_id=None` は、初回接続で明示的にデバイスを登録するときにだけ使います。返された識別子を記録し、以後の接続時に照合してください。

初期化時にはクライアント名とバージョン、`initialization_timeout=10.0`、`request_timeout=None`、Session ごとの `max_in_flight=32` も指定できます。デバイスのメソッドでは、情報の検出と処理の実行が分かれています。

- `descriptor` はキャッシュ済みのデバイス情報を参照し、`describe()` は情報を再取得します。どちらからもシステム情報、パスの形式、既定のディレクトリ、ディレクトリ検出の可否を確認できます。
- `metrics()` は、`device.metrics` が公開されていれば直近のサンプルをキャッシュから読み取ります。Session を開いたり収集を開始したりする操作ではなく、初回収集が完了するまでは `sample` が `None` です。[監視とサンプルの仕様](monitoring.md#system-information-and-resource-monitoring)を参照してください。
- `list_directories(DirectoryListParams(...))` は、絶対パス、オフセット、件数の上限、期待するデバイス ID と世代を指定し、ディレクトリの 1 階層分を一覧表示します。Session は開きません。
- `open_session(configuration=None, required_methods=(), readiness_timeout=10.0)` は新しい Session を作成します。構成を省略するとクライアントが空の構成を送信し、起動時の既定値を継承します。`SessionConfiguration` でデプロイの許可範囲内の作業ディレクトリ、サンドボックス、エグレスモード、ライフサイクル、コマンドの可否を選びます。実効モードが制御付きの場合は `configuration.egress` を渡します。継承と拒否のモードはこのフィールドを受け付けません。`required_methods` はデーモンが各メソッドを公開しているかを確認します。実際の権限は実行境界に従います。
- `attach_session(descriptor, owner_epoch=None)` は同一デバイス世代で期限内に、指定した既存の Session を引き継ぎます。既定のエポックは保存済み記述子のエポックに 1 を足した値です。複数の担当が並行して復旧し得るホストでは、実行ロックの下で新しいエポックを割り当てて永続化します。操作や転送はリプレイや再開の対象になりません。
- `close()` はローカルで所有する Session を閉じた後、物理接続を閉じます。

Session は生成済みの `client`、転送、コマンド、出力、レシートの名前空間を所有します。識別子、世代、作業ディレクトリは固定です。どの接続方式でも複数の Session が並行して動作できます。操作 ID が同じでも、異なる Session では別の記録を参照します。

Session の調査には `EIPSession.describe()` と `readiness(timeout=10.0)` を使います。リソース操作には `open_reader()`、`open_writer()`、`open_output()`、`observe_computer()` が使えます。Session が開いている間、クライアントはキープアライブを続けます。`close()` と `abort()` は同じ接続内の他の Session と借用中のトランスポートを維持します。`abort()` は上限時間内でクローズを試みるため、結果が不明な操作は引き続き照合が必要です。

`SessionLifecyclePolicy(idle_timeout_ms=3600000, max_lifetime_ms=None)` を `SessionConfiguration.lifecycle` に渡すと、Session の固定の保持ポリシーを選べます。デバイスの既定値はアイドル 1 時間で、最大有効期間はありません。`EIPSession.detach()` はキープアライブを停止し、接続を解放してアイドル期限を更新します。その間もネイティブコマンド、出力、操作記録は保持されます。後で接続し直す場合は切断前に記述子を保存します。明示的に閉じるとこれらのリソースは破棄されます。デーモンの再起動後や、Session の期限切れ後は以前のリソースを利用できません。

`process.start` の応答が不明な場合は、生成済みの `process_resolve_start` を `ProcessResolveStartParams(context=..., target_operation_id=...)` とともに使います。コマンドを再実行せず、元の起動処理を照会できます。照会に成功すると元のハンドルとレシート、現在のプロセスの状態が返ります。判断に必要な記録がなければ結果は不明のままです。

記述子の更新によってメソッドや上限が絞り込まれる場合があります。準備未完了の応答や Session 内のプロトコルエラーがあれば、その Session は以後の操作を拒否します。通信路の破損や切断は、接続上のすべてのローカルスコープを終了させます。

## バイナリファイルを読み書きする

**デバイスのファイルシステムの名前空間**で絶対パスを渡します（POSIX の `/work/report.txt` や、Windows の `/C:/work/report.txt`、`/UNC/server/share/report.txt` など）。マウントのエイリアスと仮想パスは上位の Harness Environment レイヤーが扱います。作業ディレクトリはパスの既定値であり、アクセス範囲は実行アカウントと設定した境界で決まります。

必要なメソッドとファイルシステムへのアクセスを備えた Session で準備完了を確認したら、次のようにファイルを読み書きできます。

```python
from a13n_envd_client.eip.v1 import EIPPath

path = EIPPath(path="/work/report.txt")

async with session.open_writer(path, mode="upsert") as writer:
    await writer.write(b"Hello from EIP\n")
    committed = await writer.commit()

async with session.open_reader(path) as reader:
    async for chunk in reader:
        print(chunk.decode("utf-8"), end="")
    completion = reader.completion
```

この例では ASCII のバイト列を書き込みます。任意の UTF-8 ストリームではチャンクが文字の途中で区切られることがあるため、インクリメンタルデコーダーを使います。大きなデータは上限のある出力先にストリーミングし、使用メモリを一定の範囲に抑えます。

### リーダー

`open_reader(path, byte_range=None, transfer_timeout_ms=None)` は、一度だけ入れる `EIPFileReader` コンテキストを返します。転送をアタッチし、オフセットとダイジェストを検証し、型付きの完了記録を伴ってリーダーを閉じます。オープンの結果は `opened`、その操作のコンテキストは `open_context` で確認します。終端の状態が確認できると `completion` を参照できます。

### ライター

`open_writer(path, mode=..., executable=None, transfer_timeout_ms=None)` は、一度だけ入れるステージング用の `EIPFileWriter` コンテキストを返します。生成済みの `FileWriteMode` か、その文字列値を渡します。`write()` は bytes、bytearray、memoryview を受け取り、転送上限を適用し、合意済みのフレームサイズに合わせてチャンクを分割します。

> [!IMPORTANT]
> ファイルを公開するには `await writer.commit()` を呼び出します。コミットが成功する前にコンテキストを抜けると、ステージングしたデータは破棄されます。コミットではストリームを確定し、SHA-256 とバイト数を検証してからデーモンのコミット操作を呼び出します。

操作の記録は `opened`、`transferred_bytes`、`open_context`、`commit_context`、コミット後の `result` で確認できます。復旧が必要になり得る場合はコミットの操作 ID を保持します。送信済みのコミットはローカルでタイムアウトした後に完了する場合があり、中断要求への応答で進行中や完了済みと報告されることがあります。

## 保持されたプロセス出力を読む

`open_output(reference, start_offset=0, observed=None)` は、実行中のプロセスのハンドルなしで保持出力を読み取れます。参照には生成済みの型または文字列を渡せます。`observed` には、同じ参照に対して以前取得した `OutputInfo` を渡せます。

```python
reader = session.open_output(output_reference)
while not reader.eof:
    page = await reader.read_page(wait_ms=1000)
    consume_bytes(page.data)
    # Persist offsets only under the Host's own output-retention policy.
```

この例では、アプリケーションの `output_reference` と `consume_bytes` を渡します。各 `EIPOutputPage` は `start_offset`、`next_offset`、`data`、`output`、`eof` を含みます。リーダーからは参照、オフセット、直近の出力情報、EOF 状態を参照できます。非同期イテレーションは空でないチャンクを返し、各ページを 1 秒ずつ待ちます。

リーダーは参照の一致、オフセットの連続性、カウンターと完了状態が後戻りしないこと、プレビューの既読部分が不変であること、終端のバイト数を検証します。記録が無効な場合は、プロトコルエラーとして以降その Session の操作を拒否します。EOF は出力元の完了と、保持範囲の末尾への到達を示します。生成されたすべてのバイトが保持されたかは、`OutputInfo.content_complete` と生成・保持バイト数のカウンターで確認します。

## ディスプレイをストリーミングする

画面ストリーミング用の両方のメソッドを公開する Session で、`session.open_screen_stream()` を使います。既定ではプライマリディスプレイを選びます。他のディスプレイは `target_id` で指定します。`ScreenFrame` を反復処理すると、各フレームの `jpeg` バイト列、`width`、`height`、`sequence`、`captured_at_ms` が得られます。コンテキストを抜けるとキャプチャが停止し、リーダーが解放されます。

```python
async with session.open_screen_stream(max_dimension=1280, min_interval_ms=1000) as stream:
    async for frame in stream:
        print(frame.sequence, frame.width, frame.height)
```

既定では、定期的な更新の間に内容が変化しなかったキャプチャは配信しません。全キャプチャを配信するには `diff_skip=False` を指定します。

## タイムアウト、キャンセル、レシート

論理操作ごとに `EIPCallContext` を指定します。操作 ID は 1～128 文字で、JSON-RPC のリクエスト ID とは別です。任意の `timeout_ms` は正の uint64 です。メソッドのレシートやリプレイの規則に従って操作を照合するときは、同じ操作 ID を使います。

`timeout_ms` を明示すると操作の時間上限が決まります。ローカルでの受付には固有の期限があり、応答待ちには操作の時間上限にコーディネーターの猶予時間を加えた時間を使います。リクエストタイムアウトが未設定の場合、猶予は 30 秒です。たとえば 60 秒の操作なら応答を 90 秒まで待てます。操作の時間上限がない場合は、設定済みのリクエストタイムアウトが適用されます。初期化と準備完了の確認にはそれぞれの期限が適用されます。

キャンセル、接続の切断、ローカルでのタイムアウト後に状態変更の操作を送信済みなら、まずその結果を調べます。`receipt.get`、メソッドの規則と記録の保持期間が許すリプレイ、またはネイティブ状態の調査を使います。クライアントは結果が不明な操作を自動で再試行しません。`operation.cancel` は終了を要求するため、対象リソースを照会して最終状態を確認してください。

カスタムトランスポートには、デバイスの唯一のリーダー、応答の対応付け、上限付きの受付を担当する `RequestCoordinator` と、スコープ内の操作と転送を担当する `SessionRequester` を使います。呼び出し元が待機を中止しても、送信済みリクエストは応答またはトランスポートの終端イベントまで対応付けと容量を保持します。呼び出し元のキャンセル後も、共有の標準入出力への書き込みは継続します。通常の統合では、これらのプリミティブを使う `EIPSession` と生成済みクライアントを利用します。

## エラーリファレンス

例外の型と付随情報から、ローカル状態の問題、接続の障害、リクエストに対するデーモンのエラーを区別します。

| 例外                      | 意味と確認できる情報                                                   |
| ------------------------- | ---------------------------------------------------------------------- |
| `EIPClientError`          | クライアントエラーの基底型                                             |
| `EIPProtocolError`        | フレーミング、対応付け、またはプロトコル上の記録が無効                 |
| `EIPTransportError`       | 有効な対応応答を受け取る前に通信が失敗                                 |
| `EIPTransportClosedError` | 通信路が閉じた状態。処理中のリクエストが残っている場合もあります。     |
| `EIPConnectionError`      | 接続または通信の失敗。再試行前に操作レシートを確認します。             |
| `EIPRequestTimeoutError`  | ローカルの待機期限切れ。`dispatched` を確認します。                    |
| `EIPMethodError`          | リクエストに対応する有効な EIP エラー。型付きの `error` を確認します。 |
| `EIPSessionStateError`    | ローカルの Session やヘルパーの状態が無効、またはメソッドが利用不可    |
| `EIPTransferError`        | 転送のリセットまたは失敗。`status` と `offset` が付くことがあります。  |

カスタムトランスポートは `EIPTransport` を実装し、`EIPTransportFrame` を通じて `ControlFrame` または生成済みバイナリの `DataFrame` を交換します。フレーミング、サイズ上限、シリアライズ、ライフサイクルの仕様を守ってください。プロビジョニングは引き続きホストが担当します。

## 生成済みメソッドのリファレンス

パラメータと結果のモデル、列挙型、コーデック、`EIP_PROTOCOL_VERSION`、低レベルの `EIPClient` は `a13n_envd_client.eip.v1` からインポートします。以下の表は同モジュールの `METHODS` メタデータに対応します。通信形式の定義は IDL とジェネレーターが管理します。スキーマを変更する場合は、IDL のソースを更新し、クライアントモジュールを再生成します。

メソッドを呼ぶ前に初期化済みの記述子を確認します。生成済みの Python メソッドが存在することと、対象のデーモンがそのメソッドを公開していることは別々に確認します。

以下のネイティブアクセシビリティの読み取り操作には、`active_only` のリプレイが適用されます。状態を変更するネイティブ操作には、型付きパラメータと `AccessibilityMutationResult` を持つ、それぞれ固有の `computer.ax_*`、`computer.uia_*`、`computer.atspi_*` メソッドを使います。これらのリプレイクラスはすべて `terminal_evidence` です。生成済みの `METHODS` には、AX 19 件、UIA 32 件、AT-SPI 30 件の状態変更メソッドを含む、すべての操作が列挙されています。呼び出す前に交渉で確定したメソッド一覧を確認してください。

| EIP メソッド                   | Python メソッド                | パラメータ                        | 結果                              | リプレイクラス      |
| ------------------------------ | ------------------------------ | --------------------------------- | --------------------------------- | ------------------- |
| `browser.describe`             | `browser_describe`             | `BrowserDescribeParams`           | `BrowserState`                    | `ledger_external`   |
| `browser.open_cdp`             | `browser_open_cdp`             | `BrowserOpenCdpParams`            | `BrowserState`                    | `ledger_external`   |
| `browser.prepare`              | `browser_prepare`              | `BrowserPrepareParams`            | `BrowserState`                    | `ledger_external`   |
| `browser.stop`                 | `browser_stop`                 | `BrowserStopParams`               | `BrowserState`                    | `ledger_external`   |
| `computer.a11y_describe`       | `computer_a11y_describe`       | `ComputerA11yDescribeParams`      | `AccessibilityDescription`        | `active_only`       |
| `computer.a11y_find`           | `computer_a11y_find`           | `ComputerA11yFindParams`          | `AccessibilityTree`               | `active_only`       |
| `computer.a11y_inspect`        | `computer_a11y_inspect`        | `ComputerA11yInspectParams`       | `AccessibilityTree`               | `active_only`       |
| `computer.a11y_range`          | `computer_a11y_range`          | `ComputerA11yRangeParams`         | `AccessibilityRangeResult`        | `active_only`       |
| `computer.a11y_range_read`     | `computer_a11y_range_read`     | `ComputerA11yRangeReadParams`     | `AccessibilityRangeResult`        | `active_only`       |
| `computer.a11y_read`           | `computer_a11y_read`           | `ComputerA11yReadParams`          | `AccessibilityContent`            | `active_only`       |
| `computer.a11y_roots`          | `computer_a11y_roots`          | `ComputerA11yRootsParams`         | `AccessibilityTree`               | `active_only`       |
| `computer.read_clipboard`      | `computer_read_clipboard`      | `ComputerReadClipboardParams`     | `ComputerReadClipboardResult`     | `active_only`       |
| `computer.write_clipboard`     | `computer_write_clipboard`     | `ComputerWriteClipboardParams`    | `ComputerWriteClipboardResult`    | `terminal_evidence` |
| `computer.describe`            | `computer_describe`            | `ComputerDescribeParams`          | `ComputerDescribeResult`          | `active_only`       |
| `computer.observe`             | `computer_observe`             | `ComputerObserveParams`           | `ComputerObserveResult`           | `active_only`       |
| `computer.zoom`                | `computer_zoom`                | `ComputerZoomParams`              | `ComputerZoomResult`              | `active_only`       |
| `computer.close_observation`   | `computer_close_observation`   | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`       |
| `computer.open_screen_stream`  | `computer_open_screen_stream`  | `ComputerOpenScreenStreamParams`  | `ComputerOpenScreenStreamResult`  | `active_only`       |
| `computer.close_screen_stream` | `computer_close_screen_stream` | `ComputerCloseScreenStreamParams` | `ComputerCloseScreenStreamResult` | `active_only`       |
| `computer.click`               | `computer_click`               | `ComputerClickParams`             | `ComputerActionResult`            | `terminal_evidence` |
| `computer.move`                | `computer_move`                | `ComputerMoveParams`              | `ComputerActionResult`            | `terminal_evidence` |
| `computer.drag`                | `computer_drag`                | `ComputerDragParams`              | `ComputerActionResult`            | `terminal_evidence` |
| `computer.scroll`              | `computer_scroll`              | `ComputerScrollParams`            | `ComputerActionResult`            | `terminal_evidence` |
| `computer.type_text`           | `computer_type_text`           | `ComputerTypeTextParams`          | `ComputerActionResult`            | `terminal_evidence` |
| `computer.press_keys`          | `computer_press_keys`          | `ComputerPressKeysParams`         | `ComputerActionResult`            | `terminal_evidence` |
| `device.describe`              | `device_describe`              | `DeviceDescribeParams`            | `DeviceDescribeResult`            | `ledger_external`   |
| `device.metrics`               | `device_metrics`               | `DeviceMetricsParams`             | `DeviceMetricsResult`             | `ledger_external`   |
| `directory.list`               | `directory_list`               | `DirectoryListParams`             | `DirectoryListResult`             | `ledger_external`   |
| `egress.update`                | `egress_update`                | `EgressUpdateParams`              | `EgressUpdateResult`              | `ledger_external`   |
| `environment.describe`         | `environment_describe`         | `EnvironmentDescribeParams`       | `EnvironmentDescribeResult`       | `active_only`       |
| `environment.readiness`        | `environment_readiness`        | `EnvironmentReadinessParams`      | `EnvironmentReadinessResult`      | `active_only`       |
| `file.abort_writer`            | `file_abort_writer`            | `FileWriterAbortParams`           | `FileWriterAbortResult`           | `active_only`       |
| `file.close_reader`            | `file_close_reader`            | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`       |
| `file.commit_writer`           | `file_commit_writer`           | `FileWriterCommitParams`          | `FileWriterCommitResult`          | `terminal_evidence` |
| `file.copy`                    | `file_copy`                    | `FileCopyParams`                  | `FileCopyResult`                  | `terminal_evidence` |
| `file.discover_documents`      | `file_discover_documents`      | `FileDiscoverDocumentsParams`     | `FileDiscoverDocumentsResult`     | `active_only`       |
| `file.find`                    | `file_find`                    | `FileFindParams`                  | `FileFindResult`                  | `active_only`       |
| `file.list`                    | `file_list`                    | `FileListParams`                  | `FileListResult`                  | `active_only`       |
| `file.mkdir`                   | `file_mkdir`                   | `FileMkdirParams`                 | `FileMkdirResult`                 | `terminal_evidence` |
| `file.move`                    | `file_move`                    | `FileMoveParams`                  | `FileMoveResult`                  | `terminal_evidence` |
| `file.open_reader`             | `file_open_reader`             | `FileReaderOpenParams`            | `FileReaderOpenResult`            | `active_only`       |
| `file.open_writer`             | `file_open_writer`             | `FileWriterOpenParams`            | `FileWriterOpenResult`            | `active_only`       |
| `file.patch_text`              | `file_patch_text`              | `FilePatchTextParams`             | `FilePatchTextResult`             | `terminal_evidence` |
| `file.read_text`               | `file_read_text`               | `FileReadTextParams`              | `FileReadTextResult`              | `active_only`       |
| `file.remove`                  | `file_remove`                  | `FileRemoveParams`                | `FileRemoveResult`                | `terminal_evidence` |
| `file.search`                  | `file_search`                  | `FileSearchParams`                | `FileSearchResult`                | `active_only`       |
| `file.stat`                    | `file_stat`                    | `FileStatParams`                  | `FileStatResult`                  | `active_only`       |
| `file.tree`                    | `file_tree`                    | `FileTreeParams`                  | `FileTreeResult`                  | `active_only`       |
| `file.write_text`              | `file_write_text`              | `FileWriteTextParams`             | `FileWriteTextResult`             | `terminal_evidence` |
| `initialize`                   | `initialize`                   | `InitializeParams`                | `InitializeResult`                | `ledger_external`   |
| `operation.cancel`             | `operation_cancel`             | `OperationCancelParams`           | `OperationCancelResult`           | `active_only`       |
| `output.read`                  | `output_read`                  | `OutputReadParams`                | `OutputReadResult`                | `active_only`       |
| `output.release`               | `output_release`               | `OutputReleaseParams`             | `OutputReleaseResult`             | `terminal_evidence` |
| `port.inspect`                 | `port_inspect`                 | `PortInspectParams`               | `PortInspectResult`               | `active_only`       |
| `port.wait`                    | `port_wait`                    | `PortWaitParams`                  | `PortWaitResult`                  | `active_only`       |
| `process.close_stdin`          | `process_close_stdin`          | `ProcessCloseStdinParams`         | `ProcessCloseStdinResult`         | `terminal_evidence` |
| `process.inspect`              | `process_inspect`              | `ProcessInspectParams`            | `ProcessInspectResult`            | `active_only`       |
| `process.kill`                 | `process_kill`                 | `ProcessKillParams`               | `ProcessKillResult`               | `terminal_evidence` |
| `process.release`              | `process_release`              | `ProcessReleaseParams`            | `ProcessReleaseResult`            | `terminal_evidence` |
| `process.resolve_start`        | `process_resolve_start`        | `ProcessResolveStartParams`       | `ProcessStartResult`              | `active_only`       |
| `process.signal`               | `process_signal`               | `ProcessSignalParams`             | `ProcessSignalResult`             | `terminal_evidence` |
| `process.start`                | `process_start`                | `ProcessStartParams`              | `ProcessStartResult`              | `terminal_evidence` |
| `process.wait`                 | `process_wait`                 | `ProcessWaitParams`               | `ProcessWaitResult`               | `active_only`       |
| `process.write_stdin`          | `process_write_stdin`          | `ProcessWriteStdinParams`         | `ProcessWriteStdinResult`         | `terminal_evidence` |
| `receipt.get`                  | `receipt_get`                  | `ReceiptGetParams`                | `ReceiptGetResult`                | `active_only`       |
| `session.attach`               | `session_attach`               | `SessionAttachParams`             | `SessionOpenResult`               | `ledger_external`   |
| `session.close`                | `session_close`                | `SessionCloseParams`              | `SessionCloseResult`              | `ledger_external`   |
| `session.detach`               | `session_detach`               | `SessionDetachParams`             | `SessionDetachResult`             | `ledger_external`   |
| `session.keepalive`            | `session_keepalive`            | `SessionKeepaliveParams`          | `SessionKeepaliveResult`          | `ledger_external`   |
| `session.open`                 | `session_open`                 | `SessionOpenParams`               | `SessionOpenResult`               | `ledger_external`   |
| `shell.exec`                   | `shell_exec`                   | `ShellExecParams`                 | `ShellExecResult`                 | `terminal_evidence` |

フィールドと検証時の制約を正確に確認するには、リクエストモデルのスキーマを参照します。

```python
from a13n_envd_client.eip.v1 import FileReadTextParams, METHODS

schema = FileReadTextParams.model_json_schema()
assert "context" in schema["properties"]
assert "file.read_text" in METHODS
```

[EIP の仕様](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-envd)では結果、レシートの保持期間、転送の完全性、互換性を定義しています。結果が不明な状態変更を復旧する場合は、仕様のリプレイルールに従います。新しい操作 ID は新規の処理を意味します。

## 検証と上位 API の選択

リポジトリのチェックアウトから、プロトコルのテストデータを使うクライアントテストを実行します。

```console
uv run --locked pytest packages/a13n-envd-client/tests
```

これらのテストはフレーミング、Session、エラー、転送、出力が対象です。ネイティブのクリーンアップとデーモンの利用可否は Envd の統合チェックで確認し、外側のサンドボックスはホストで設定します。ホストがプロセスの起動とランタイムの設定を管理する場合は [Local Envd](index.md#try-local-envd)、アプリケーションのツールを作る場合は [Environment の操作](../environments/operations.md)を参照してください。
