---
title: EIP のワイヤープロトコル、サンドボックスワーカー、エグレスブローカー
sidebarTitle: アーキテクチャ詳解
description: a13n-envd と EIP 1.0 の内部構造を解説します。制御とバイナリデータの分離、操作の再送、ディスク出力のページング、OS サンドボックス、カーネル経由の HTTPS 認証情報注入を扱います。
---

Rust 製デーモンの `a13n-envd` と Python クライアントの `a13n-envd-client` は、stdio、HTTPS、リバース WebSocket トンネルを使って、ファイル操作、プロセス実行、デスクトップ GUI 操作を行います。このページでは、再送時に一貫した結果を返す仕組み、OS カーネルによる分離、ワーカーにシークレットを渡さずに HTTPS 通信を行う仕組みを解説します。設定と使い方は、[実行境界](isolation.md)、[Session のエグレス制御](egress.md)、[Python クライアントリファレンス](python-client.md)を参照してください。

## Device と Session、EIP 1.0 の制御フレームとデータフレーム

EIP は、`device_id` と再起動のたびに増加する `generation` で識別される 1 つの `a13n-envd` プロセスを **Device** として扱います。1 つの Device 上に、`session_id` と `owner_epoch` で識別される独立した **Session** を複数多重化します。

```mermaid
flowchart LR
    subgraph Client["a13n-envd-client（Python）"]
        Coord["RequestCoordinator<br/>読み取りは単一、受付数に上限"]
        Sess["EIPSession（eip_session + eip_owner_epoch）"]
    end

    subgraph Wire["トランスポート（stdio / HTTPS / リバース WS）"]
        Control["ControlFrame: JSON-RPC 2.0"]
        Data["DataFrame: バイナリチャンク"]
    end

    subgraph Daemon["a13n-envd（Rust）"]
        Router["Device ルーターと Session 台帳"]
        Worker["分離された Session ワーカー<br/>（ファイル、シェル、Computer Use）"]
        Spool["ディスク上の出力スプール"]
    end

    Sess --> Coord --> Control & Data --> Router
    Router --> Worker --> Spool

    class Coord,Sess,Router,Worker a13n

    class Control,Data ext
    class Spool store
```

1. **制御とデータの多重化:** `ControlFrame` は、サイズに上限のある JSON-RPC 2.0 のリクエストとレスポンスを運びます。バッチには対応していません。大きなファイルの読み取りやアップロード、デスクトップのスクリーンショットには、バイナリの `DataFrame` ストリームを使います。これにより、Base64 でデータ量が約 33% 増えることや、巨大な JSON 用にヒープ領域を確保することを避けられます。
2. **世代とエポックによる排除:** `session.open` は `expected_device_id` と `expected_generation` を照合します。再起動後のデーモンは、この照合により古い状態のアタッチを拒否します。`session.attach` で再接続すると `owner_epoch` が増加し、置き換えられたクライアント接続から遅れて届くパケットは直ちに拒否されます。

## 操作台帳と 3 つの再送クラス

Session のすべての操作には `EIPCallContext(operation_id, timeout_ms)` が付与されます。Envd は `(protocol, method, canonical_params)` のハッシュを計算します。再接続したクライアントは、次の 3 つの再送規則に従って、実行中または完了済みの状態変更操作の結果を一意に確認できます。

| 再送クラス          | 主なメソッド                                                                                                                       | `operation_id` が重複したときのデーモンの動作                                                                                                              |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ledger_external`   | `initialize`、`device.*`、`session.open`、`session.attach`、`session.close`、`egress.update`                                       | `generation`、`owner_epoch`、または `expected_revision` による比較と更新（CAS）で、Session 台帳の外で管理します。                                          |
| `active_only`       | `file.read_text`、`file.list`、`file.search`、`process.wait`、`output.read`、`computer.observe`、`computer.a11y_*`                 | 実行中の重複呼び出しには `operation_in_progress` を返し、`operation.cancel` を受け付けます。完了済みのレスポンスページは保持しません。                     |
| `terminal_evidence` | `file.write_text`、`file.patch_text`、`shell.exec`、`process.start`、`process.kill`、`computer.click`、`computer.{ax,uia,atspi}_*` | 操作を実行前に登録し、最終的な結果またはエラーの証跡を保持します。ダイジェストが一致すれば保存した証跡を返し、異なれば再実行せずに `conflict` を返します。 |

デーモンは、コマンドの標準出力と標準エラーを、特定のネットワークソケットから独立した容量制限付きのディスクバッファーに保存します。`EIPOutputReader` は `output.read` でバイト列をページ単位で読み取り、オフセットが連続していること、バイト数のカウンターが減少しないこと、プレビューの先頭部分が変化しないことを確認します。証跡の破損を検出すると、`EIPProtocolError` で Session の利用を停止します。

## プラットフォーム別の OS サンドボックスと microVM による分離

`session.open` を呼び出すと、デーモンの起動時に定められた上限の範囲内で、変更できない `ExecutionBoundary` が設定されます。境界は、決定的な SHA-256 ハッシュ値 `policy_digest` とともに報告されます。

| バックエンド（`boundary.backend`） | OS / モード                   | 適用の仕組みと権限の保証                                                                                                                                                                                     |
| ---------------------------------- | ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `linux_bubblewrap`                 | Linux `sandbox: restricted`   | マウント、PID、IPC の名前空間を使い、正規化した `grants` と読み取り専用の最小限の `/usr` ランタイムのみを公開します。ケーパビリティを破棄し、`no_new_privs` を設定します（`privilege_gain_blocked: true`）。 |
| `linux_managed`                    | Linux `egress: controlled`    | 機密パスを事前にマスクしたシステムツリーから、専用のマウント、PID、IPC、ネットワーク名前空間にワーカーを複製します。ネイティブの `sudo` を使う場合も、`seccomp` とケーパビリティの制限を維持します。         |
| `macos_seatbelt`                   | macOS `sandbox: restricted`   | `sandbox-exec` で正規化したパスのルールを適用します（`privilege_gain_blocked: false`）。アクセスを許可したパスの上位ディレクトリは変わらないことが前提です。                                                 |
| `windows_mxc`                      | Windows `sandbox: restricted` | ネイティブの Microsoft eXecution Container（MXC）の Process Security Environment と、クローズ時にプロセスを終了する Job オブジェクトを使い、アクセス許可に用いるハンドルを安定させます。                     |
| `boxlite` / `microsandbox`         | Linux `isolation: {mode: vm}` | Session ごとに専用の Linux microVM を起動します。ゲストは `0:0` の root で動作し、ループバック上の RPC にワンタイムトークンを使ってホストのデーモンと通信します。                                            |

Linux のコマンドが root から非 root の UID に切り替わる場合、Envd のスーパーバイザーは、配下のプロセスが `sudo` を実行しても POSIX プロセスグループ全体を終了して回収できるだけのシグナル送信権限を保持します。Windows で Session を閉じるときは、Job のクローズに伴って所属プロセスがすべて終了してから、ワーカーの状態を削除します。

## ワーカー外部のエグレス制御ブローカー

Linux で `egress_mode: "controlled"` を有効にすると、実際の API 認証情報は、ワーカーの外で動作する特権ブローカー内にだけ保持されます。Linux 6.1.2 以降と `unshare`、`ip`、`nft`、`seccomp`、`pidfds` が必要です。

```mermaid
sequenceDiagram
    participant Host as 信頼済みの呼び出し元
    participant Broker as Envd の root ブローカー（シークレットと CA をメモリ内に保持）
    participant Worker as Session ワーカー（専用 netns とマスク済み FS）
    participant Upstream as 許可された HTTPS ホスト（443）

    Host->>Broker: session.open (GH_TOKEN="<real-secret>", inject_hosts=["api.github.com"])
    Broker->>Broker: .a13n/config/broker のパスをマスクし、代替値 a13n_7d4e9c2a_GH_TOKEN を生成
    Broker->>Worker: GH_TOKEN=a13n_7d4e9c2a_GH_TOKEN と Session の CA バンドルを渡して起動
    Worker->>Broker: curl https://api.github.com（カーネルと nftables による透過的なルーティング）
    Broker->>Broker: プライベート、ループバック、メタデータ用の IP を拒否し、許可リストと inject_hosts を照合
    Broker->>Upstream: Authorization ヘッダーを実際の値に置換し、TLS 443 でリクエスト
    Upstream-->>Broker: HTTP/1.1 のレスポンスヘッダーとボディのチャンク
    Broker->>Broker: チャンク境界をまたいでシークレットと一致するバイト列をマスク
    Broker-->>Worker: マスク済みのレスポンスストリーム
```

1. **複製前のマスキングと変更できないランタイム:** Envd は Session を受け付ける前に、ブローカーのバイナリと CA 関連ファイルのスナップショットを専用マウントに作成します。テンプレートツリー上のデーモン設定、トランスポートのトークン、`.a13n` ディレクトリをマスクします。これにより、`sandbox: disabled` 内で root として実行する処理も、上位ディレクトリの名前を変えてマスクされた内容を参照することはできません。`seccomp` は、`raw`、`packet`、`VSOCK`、`io_uring` を使ったソケット経路の迂回を遮断します。
2. **HTTPS ヘッダー限定の置換とストリーミングマスキング:** カーネルのルーティングが、`HTTP_PROXY` などの環境変数に依存せずにワーカーの IPv4 トラフィックをブローカーへ転送します。DNS 解決時に、プライベート、ループバック、リンクローカル、クラウドのメタデータ用 IP アドレスを拒否し、検証済みの公開 IP に接続先を固定します。`inject_hosts` に一致する宛先への HTTPS（`443`）リクエストに限り、**ヘッダー値**に含まれる代替値をシークレットに置き換えます。ポート `80` では、代替値を含むヘッダーのあるリクエストを拒否します。レスポンスのヘッダー、ボディ、トレーラーはチャンク境界をまたいで検査し、そのまま返されたシークレットをマスクします。
3. **停止不要の CAS ローテーション（`egress.update`）:** `expected_revision` を指定してシークレットを更新すると、ブローカーのメモリ内の対応表が更新され、**代替値の文字列は変わりません**。Session 内ですでに実行中のプロセスも、次の HTTPS 呼び出しから更新後のトークンで認証できます。シークレットを削除すると対応する代替値が無効になり、以後その値を含むヘッダーが拒否されます。
