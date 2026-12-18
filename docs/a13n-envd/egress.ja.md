---
title: Session のエグレス制御
description: Envd で Session ごとにアウトバウンド通信先のドメインを制限します。ローカルのエグレスプロキシが HTTPS リクエストに認証情報を注入するため、コマンドにシークレットを渡さずに認証情報をローテーションできます。
---

エグレス制御を有効にすると、Linux の Session から許可済みの上流ホストに接続できます。コマンドの環境に渡すのは、実際のシークレットを含まない代替値（センチネル値）だけです。ワーカーの外で動く Envd のブローカーが接続先を確認し、許可されたポート `443` の HTTPS リクエストヘッダーにシークレットを注入します。レスポンスにシークレットと完全に一致する値が含まれていれば、ブローカーがマスキングします。

Linux 6.1.2 以降の環境で、デーモンのエグレス制御を有効にします。設定には `A13N_ENVD_EGRESS_MODE=controlled`、`--egress-mode controlled`、または JSON 設定を使います。名前空間を操作する root 権限に加え、`seccomp`、`pidfds`、`/usr/bin/unshare`、`/usr/sbin/ip`、`/usr/sbin/nft`、`/usr/bin/ldd` が必要です（[サンドボックスイメージ](sandbox.md)に同梱されています）。

```json
{
  "full_control": true,
  "default_working_directory": "/workspace",
  "egress": {"mode": "controlled"}
}
```

## エグレス制御付きの Session を開き、認証情報を注入する

`session.open` で `egress_mode: "controlled"` を指定し、`egress` ポリシーを明示します。

```json
{
  "expected_device_id": "device-example",
  "expected_generation": 123,
  "required_methods": [],
  "configuration": {
    "working_directory": "/workspace",
    "egress_mode": "controlled",
    "egress": {
      "destinations": {"mode": "allowlist", "hosts": ["api.github.com"]},
      "secrets": [
        {
          "env": "GH_TOKEN",
          "value": "<real token supplied by the trusted caller>",
          "inject_hosts": ["api.github.com"]
        }
      ]
    }
  }
}
```

コマンドは `$GH_TOKEN` でセンチネル値を受け取ります（`{"env": "GH_TOKEN", "sentinel": "a13n_...", "inject_hosts": ["api.github.com"]}`）。カーネルがすべての通信をブローカーにルーティングするため、`HTTP_PROXY` などの環境変数は不要です。

```bash
curl https://api.github.com/user -H "Authorization: Bearer $GH_TOKEN"
# Under sudo, preserve Session CA bundle variables if needed:
sudo --preserve-env=SSL_CERT_FILE,CURL_CA_BUNDLE curl https://api.github.com/
```

```mermaid
flowchart TB
    Caller["信頼済みの呼び出し元"] -->|"シークレットを渡して session.open"| Envd["Envd"]
    subgraph Session["エグレス制御付き Session"]
        Command["コマンド: GH_TOKEN にはセンチネル値が入る"]
    end
    Envd --> Command
    Command -->|"カーネルが全通信をルーティング"| Broker["Envd ブローカー"]
    Broker -->|"許可済みホスト: HTTPS ヘッダーにシークレットを注入"| Upstream["api.github.com"]
    Broker -->|"許可リストにない、または非公開のアドレス"| Refused["接続を拒否"]
```

Envd はシステムと Session の CA をまとめたバンドルのパスを、`SSL_CERT_FILE`、`REQUESTS_CA_BUNDLE`、`CURL_CA_BUNDLE`、`NODE_EXTRA_CA_CERTS` に設定します。ブローカーが仲介する HTTPS（`443`）は HTTP/1.1 に対応しています。ポート `80` では、センチネル値を含むヘッダーを受け付けず、シークレットも注入しません。

## 接続先ポリシーと稼働中のローテーション

| `destinations` ポリシー                              | アウトバウンド通信の扱い                                                                                                                                                                            |
| ---------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `{"mode": "public"}`                                 | 公開 DNS ホスト名への接続を許可します。シークレットを注入する接続先は引き続き `inject_hosts` で制限します                                                                                           |
| `{"mode": "allowlist", "hosts": []}`                 | 外部ネットワークへのアクセスをすべて拒否します                                                                                                                                                      |
| `{"mode": "allowlist", "hosts": ["api.github.com"]}` | リストに明示された DNS ホスト名またはパブリック IP アドレスに完全一致する接続先だけを許可します。ワイルドカードは使えません。プライベート、ループバック、メタデータ用の IP アドレスは常に拒否します |

`egress.update` を使うと、Session を再起動せずに、シークレットのローテーションや許可ホストの更新をアトミックに適用できます。ローテーションでは既存のセンチネル値が変わらないため、実行中のプロセスも次の HTTPS リクエストから新しい認証情報を使えます。

```json
{
  "jsonrpc": "2.0",
  "id": 7,
  "eip_session": "session-example",
  "method": "egress.update",
  "params": {
    "expected_revision": 1,
    "destinations": {"mode": "allowlist", "hosts": ["api.github.com", "example.com"]},
    "set_secrets": [
      {"env": "GH_TOKEN", "value": "<replacement token>", "inject_hosts": ["api.github.com"]}
    ],
    "remove_secrets": []
  }
}
```

## ファイル、ソケット、ライフサイクル

コマンドとファイル操作は Session 専用のワーカーを共有します。ワーカーを複製する前に、デーモンの設定、トランスポートの認証情報、ブローカーの状態をマスクします。`sandbox.mode: disabled`（OS 標準の `sudo` が使える場合）と `sandbox.mode: restricted` のどちらでも、名前空間やマウントの境界からの逸脱、raw／packet ソケット、ネットワーク管理ケーパビリティ、`io_uring` による制御の迂回を防ぎます。エグレス制御は、外部の特権デーモンが動いておらず、Docker やプロキシのソケットをマウントしていない使い捨てのサンドボックスで使ってください。Session を閉じるか有効期限が切れると、ワーカーの通信が停止し、メモリ内のシークレットが消去されます。

## サンドボックスイメージを検証する

独自の Linux サンドボックスイメージは、使い捨てのコンテナでリポジトリの EIP 統合テストを実行して検証します。各プロバイダーでの過去の検証結果は、[クラウドでの検証記録](egress-validation.md)を参照してください。

```bash
python3 crates/a13n-envd/tests/egress_linux.py /path/to/a13n-envd
python3 crates/a13n-envd/tests/execution_linux.py /path/to/a13n-envd --controlled
```
