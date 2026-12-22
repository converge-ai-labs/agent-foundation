---
title: Service の SDK と CLI
description: Service 1.0.0 向けの Python、TypeScript、Go、Rust SDK をインストールし、エージェントの実行、結果のストリーミング、クライアントツールの実行、ファイルのアップロードを行います。
---

アプリケーションからマネージドエージェントを呼び出すには、公式 SDK を使います。Service はエージェントを実行し、会話を保存します。このページの例は Service と SDK のバージョン `1.0.0` を対象としています。

## クライアントを選ぶ

アプリケーションのプロジェクトに SDK をインストールします。Python は 3.13 以降、Go は 1.25 以降が必要です。Go の新規プロジェクトでは、`go get` の前に `go mod init example.com/my-app` を実行します。Rust の依存関係は `Cargo.toml` に追加します。

```sh tab="Python"
python -m pip install 'a13n==1.0.0'
```

```sh tab="TypeScript"
npm install @converge.ai/a13n@1.0.0
```

```sh tab="Go"
go get github.com/converge-ai-labs/a13n-sdk-go@v1.0.0
```

```toml tab="Rust"
[dependencies]
a13n = "1.0"
tokio = { version = "1", features = ["macros", "rt-multi-thread"] }
```

## デプロイ先に接続する

Console で **Connect to app** を開き、[エージェントを確認し、ワークスペースの API キーを作成](connect-application.md#set-up-credentials)します。アプリケーションを実行する環境に次の値を設定します。

| 変数               | 値                                                                                              |
| ------------------ | ----------------------------------------------------------------------------------------------- |
| `A13N_SERVICE_URL` | デプロイ先のベース URL。例えば `https://service.example.com` を指定し、`/api/v1` は含めません。 |
| `A13N_API_KEY`     | ワークスペースの API キー。シークレットマネージャーを通じてバックエンドに渡します。             |
| `A13N_AGENT`       | キーが属するワークスペース内の既存エージェントの ID。サンプルコードはこの値を読み込みます。     |

API キーにひも付いたワークスペースが選択されます。ブラウザーアプリケーションでは、[ワークスペースの選択と CSRF 保護を備えたログインセッション](http.md#authentication)を使えます。ワークスペースの API キーはサーバー側で管理してください。

## エージェントを呼び出す

メッセージを送信し、保存された実行を確認します。Go の例は `func main()` に貼り付け、`context`、`fmt`、`log`、`os`、`a13n "github.com/converge-ai-labs/a13n-sdk-go"` をインポートします。TypeScript の例は、Node.js で ES モジュールとして実行します。

```python tab="Python"
import asyncio
import os
from a13n import Client

async def main():
    async with Client() as client:
        run = await client.agents(os.environ["A13N_AGENT"]).run("Say hello.")
        print(run.status, run.text)

asyncio.run(main())
```

```ts tab="TypeScript"
import { Client } from "@converge.ai/a13n";

const client = new Client();
try {
  const run = await client.agents(process.env.A13N_AGENT!).run("Say hello.");
  console.log(run.status, run.text);
} finally {
  client.close();
}
```

```go tab="Go"
client, err := a13n.NewClient()
if err != nil {
    log.Fatal(err)
}
run, err := client.Agents.Handle(os.Getenv("A13N_AGENT")).Run(context.Background(), a13n.Text("Say hello."))
if err != nil {
    log.Fatal(err)
}
text, _ := run.Text()
fmt.Println(run.Status, text)
```

```rust tab="Rust"
#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let client = a13n::Client::from_env()?;
    let agent = client.agents().handle(std::env::var("A13N_AGENT")?);
    let run = agent.run("Say hello.").await?;
    if let Some(text) = run.text() {
        println!("{text}");
    }
    Ok(())
}
```

出力を使う前に、実行のステータスを確認します。`completed` には完了した結果が含まれます。`waiting` の場合は、[承認の判断またはクライアントツールの応答](connect-application.md#handle-a-waiting-result)が必要です。`failed` と `cancelled` は実行の終了を示します。会話を続けるためにスレッド ID を、Console で実行を探すために実行 ID を保存します。

### 出力をストリーミングしてリソースを読み取る

リアルタイムのプレビューにはストリーミングを使い、保存された出力は最終的な実行から取得します。リソースのコレクションを使うと、Service のデータに型付きでアクセスできます。例えば、Python クライアントのコンテキスト内で次のように呼び出します。

```python
agent = client.agents(os.environ["A13N_AGENT"])
async with agent.stream("Write a short greeting.") as stream:
    async for chunk in stream.text_stream:
        print(chunk, end="", flush=True)
    run = await stream.result()
thread = await client.threads(run.thread_id).get()
print("\n", thread.id, run.status)
```

| SDK        | プレビューを開いてから、保存済みの実行を取得                  | 既存のスレッドを取得                              |
| ---------- | ------------------------------------------------------------- | ------------------------------------------------- |
| Python     | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(thread_id).get()`           |
| TypeScript | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(threadId).get()`            |
| Go         | `agent.Stream(ctx, a13n.Text(prompt))` → `stream.Result(ctx)` | `client.Threads.Handle(threadID).Get(ctx)`        |
| Rust       | `agent.stream(prompt).await?` → `stream.result().await?`      | `client.threads().handle(thread_id).get().await?` |

プレビューを閉じると、クライアント側での監視が終了します。リモートでの実行を止めるには、[実行をキャンセル](agents-and-runs.md#cancel-fork-and-archive)します。

## クライアントツールを実行する

各[クライアントツール](agent-configuration.md#client-tools-and-questions)をエージェントの設定に宣言し、アプリケーション側でローカル実行を明示的に有効にします。SDK は登録済みのハンドラーを呼び出し、後続の実行を追跡します。例えば、`title` という文字列引数を取るブロッキングツール `format_title` は次のように使います。

```python
run = await agent.run_tools(
    "Use format_title to format 'welcome home'.",
    tools={"format_title": lambda title: title.title()},
)
```

対応するメソッドは、TypeScript では `runTools`、Go では `RunTools`、Rust では `run_tools` です。通常の `run` や `stream` では、ツールの処理はアプリケーションが担当します。非同期ツールには、[スレッドに保持されるツール実行](execution-options.md#retained-tool-executions)を使います。

## ファイルをアップロードする

アップロードヘルパーは、メッセージと一緒に渡せるワークスペースのアセットを作成します。例えば、作業ディレクトリに `notes.txt` がある場合は次のようにします。

```python
asset = await client.assets.upload("notes.txt")
run = await agent.run(["Summarize these notes.", asset])
```

TypeScript では、`client.assets.upload(bytes, { filename: "notes.txt" })` にバイト列とファイル名を渡します。Go では `client.Assets.Upload(ctx, file)` に `a13n.UploadFile` を渡します。Rust では `client.assets().upload("notes.txt").await?` を使います。アップロードには、ワークスペースへの書き込み権限が必要です。内部で使われる HTTP の手順については、[アセット](files-and-webhooks.md#assets)を参照してください。

## バージョンの対応関係を確認する

SDK とリモート CLI は Service とは別にリリースされます。アップグレード時には、SDK が対象とする Service の API 仕様とデプロイ先のバージョンを照合し、インストールする SDK のリリースに対応したガイドを使ってください。

- バージョン 1.0.0 の SDK アプリケーションガイド：[Python](https://github.com/converge-ai-labs/a13n-sdk-python/blob/release/a13n/python/1.0.0/docs/README.md)、[TypeScript](https://github.com/converge-ai-labs/a13n-sdk-typescript/blob/release/a13n/typescript/1.0.0/docs/README.md)、[Go](https://github.com/converge-ai-labs/a13n-sdk-go/blob/v1.0.0/docs/README.md)、[Rust](https://github.com/converge-ai-labs/a13n-sdk-rust/blob/release/a13n/rust/1.0.0/docs/README.md)。
- シェルスクリプトで使うには、環境に合う [`a13n-service-cli` 1.0.0](https://github.com/converge-ai-labs/a13n-sdk-rust/releases/tag/release/a13n-service-cli-v1.0.0) をダウンロードし、`SHA256SUMS` でアーカイブを検証します。展開した実行ファイルを `PATH` の通ったディレクトリに置き、`a13n-service-cli --help` で動作を確認します。`a13n-service` コマンドはサーバーの運用に使います。
- 直接連携する場合は、[HTTP の規約](http.md)と [API リファレンス](api-reference/index.md)を参照してください。
