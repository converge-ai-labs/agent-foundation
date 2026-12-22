---
title: Service SDKs and CLI
description: Install the Service 1.0.0 SDKs for Python, TypeScript, Go, and Rust. Run agents, stream results, execute client tools, and upload files.
---

Use an official SDK to call a managed agent from your application. Service executes the agent and saves the conversation. The examples on this page target Service and SDK version `1.0.0`.

## Choose a client

Install the SDK in your application project. Python requires 3.13 or newer; Go requires 1.25 or newer. In a new Go project, run `go mod init example.com/my-app` before `go get`. Add the Rust dependencies to `Cargo.toml`.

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

## Connect to your deployment

Open **Connect to app** in Console to [find your agent and create a workspace API key](connect-application.md#set-up-credentials). Set these values in the environment where your app runs:

| Variable           | Value                                                                              |
| ------------------ | ---------------------------------------------------------------------------------- |
| `A13N_SERVICE_URL` | Deployment base URL, for example `https://service.example.com`, without `/api/v1`. |
| `A13N_API_KEY`     | Workspace API key, supplied to your backend through its secret manager.            |
| `A13N_AGENT`       | Existing agent ID in the key's workspace; the example code reads this value.       |

The key selects its workspace. Browser applications can use a [login session with workspace selection and CSRF](http.md#authentication); keep workspace API keys on the server.

## Invoke an agent

Send a message and inspect the saved run. In Go, paste the example into `func main()` and import `context`, `fmt`, `log`, `os`, and `a13n "github.com/converge-ai-labs/a13n-sdk-go"`. Run the TypeScript example as an ES module on Node.js.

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

Check the run status before using its output: `completed` has the finished result; `waiting` needs an [approval or client-tool response](connect-application.md#handle-a-waiting-result); `failed` and `cancelled` end the execution. Save the thread ID for follow-ups and the run ID to find the execution in Console.

### Stream output and read a resource

Use streaming for a live preview and read the final run for its saved output. Resource collections also provide typed access to Service data. For example, inside the Python client context:

```python
agent = client.agents(os.environ["A13N_AGENT"])
async with agent.stream("Write a short greeting.") as stream:
    async for chunk in stream.text_stream:
        print(chunk, end="", flush=True)
    run = await stream.result()
thread = await client.threads(run.thread_id).get()
print("\n", thread.id, run.status)
```

| SDK        | Open a preview, then get the saved run                        | Read an existing thread                           |
| ---------- | ------------------------------------------------------------- | ------------------------------------------------- |
| Python     | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(thread_id).get()`           |
| TypeScript | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(threadId).get()`            |
| Go         | `agent.Stream(ctx, a13n.Text(prompt))` → `stream.Result(ctx)` | `client.Threads.Handle(threadID).Get(ctx)`        |
| Rust       | `agent.stream(prompt).await?` → `stream.result().await?`      | `client.threads().handle(thread_id).get().await?` |

Closing a preview ends local observation. To stop the remote execution, [cancel the run](agents-and-runs.md#cancel-fork-and-archive).

## Run client tools

Declare each [client tool](agent-configuration.md#client-tools-and-questions) in the agent configuration, then explicitly opt into local execution from your application. The SDK dispatches the registered handlers and follows the successor run. For example, with a blocking `format_title` tool that takes a string named `title`:

```python
run = await agent.run_tools(
    "Use format_title to format 'welcome home'.",
    tools={"format_title": lambda title: title.title()},
)
```

The corresponding methods in TypeScript, Go, and Rust are `runTools`, `RunTools`, and `run_tools`. A plain `run` or `stream` leaves tool handling to the application. For asynchronous tools, use the [thread's retained tool executions](execution-options.md#retained-tool-executions).

## Upload a file

The upload helper creates a workspace asset that you can pass with a message. For example, with `notes.txt` in the working directory:

```python
asset = await client.assets.upload("notes.txt")
run = await agent.run(["Summarize these notes.", asset])
```

In TypeScript, pass bytes and a filename to `client.assets.upload(bytes, { filename: "notes.txt" })`. In Go, pass an `a13n.UploadFile` to `client.Assets.Upload(ctx, file)`. In Rust, use `client.assets().upload("notes.txt").await?`. Uploading requires workspace write access. See [Assets](files-and-webhooks.md#assets) for the underlying HTTP workflow.

## Keep version ownership clear

SDKs and the remote CLI release independently of Service. When upgrading, compare the SDK's target Service contract with your deployment version and use the guide for the SDK release you install.

- SDK application guides for 1.0.0: [Python](https://github.com/converge-ai-labs/a13n-sdk-python/blob/release/a13n/python/1.0.0/docs/README.md), [TypeScript](https://github.com/converge-ai-labs/a13n-sdk-typescript/blob/release/a13n/typescript/1.0.0/docs/README.md), [Go](https://github.com/converge-ai-labs/a13n-sdk-go/blob/v1.0.0/docs/README.md), and [Rust](https://github.com/converge-ai-labs/a13n-sdk-rust/blob/release/a13n/rust/1.0.0/docs/README.md).
- For shell scripts, download [`a13n-service-cli` 1.0.0](https://github.com/converge-ai-labs/a13n-sdk-rust/releases/tag/release/a13n-service-cli-v1.0.0) for your platform, verify the archive against `SHA256SUMS`, and put the extracted binary on your `PATH`. Run `a13n-service-cli --help` to check the installation. The `a13n-service` command operates the server.
- For direct integration, see [HTTP conventions](http.md) and the [API reference](api-reference/index.md).
