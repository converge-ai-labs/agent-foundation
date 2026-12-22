---
title: Service 多语言 SDK 与远程 CLI
description: 安装 Service 1.0.0 的 Python、TypeScript、Go 和 Rust SDK，调用智能体、流式读取结果、执行客户端工具和上传文件。
---

通过官方 SDK 在应用中调用托管智能体。Service 负责执行智能体并保存对话。本页示例适用于 Service 和各语言 SDK 的 `1.0.0` 版本。

## 选择客户端

在应用项目中安装对应的 SDK。Python 需要 3.13 或更高版本，Go 需要 1.25 或更高版本。新建 Go 项目时，先运行 `go mod init example.com/my-app`，再运行 `go get`。使用 Rust 时，将下列依赖加入 `Cargo.toml`。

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

## 连接部署

在 Console 中打开 **Connect to app**，[获取智能体 ID 并创建工作区 API 密钥](connect-application.md#set-up-credentials)。在应用的运行环境中设置以下变量：

| 变量               | 取值                                                                 |
| ------------------ | -------------------------------------------------------------------- |
| `A13N_SERVICE_URL` | 部署的基础 URL，例如 `https://service.example.com`，不含 `/api/v1`。 |
| `A13N_API_KEY`     | 工作区 API 密钥，通过密钥管理服务提供给后端。                        |
| `A13N_AGENT`       | 该密钥所属工作区中已有的智能体 ID；示例代码会读取此值。              |

API 密钥已绑定工作区。浏览器应用可使用[登录会话，并按规则选择工作区、处理 CSRF](http.md#authentication)。将工作区 API 密钥保留在服务端。

## 调用智能体

发送消息并查看已保存的运行结果。将 Go 示例放入 `func main()`，导入 `context`、`fmt`、`log`、`os` 和 `a13n "github.com/converge-ai-labs/a13n-sdk-go"`。在 Node.js 中以 ES 模块运行 TypeScript 示例。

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

使用输出前先检查运行状态：`completed` 表示结果已完成；`waiting` 表示需要[审批或客户端工具响应](connect-application.md#handle-a-waiting-result)；`failed` 和 `cancelled` 表示执行已结束。保存线程 ID 以便后续追问，并保留运行 ID 以便在 Console 中定位该次执行。

### 流式预览与读取资源

通过流实时预览文本，再从最终运行记录读取已保存的输出。SDK 的资源集合也提供了类型化的读取接口。以 Python 为例，在客户端的上下文中执行：

```python
agent = client.agents(os.environ["A13N_AGENT"])
async with agent.stream("Write a short greeting.") as stream:
    async for chunk in stream.text_stream:
        print(chunk, end="", flush=True)
    run = await stream.result()
thread = await client.threads(run.thread_id).get()
print("\n", thread.id, run.status)
```

| SDK        | 打开预览流并读取最终运行记录                                  | 读取已有线程                                      |
| ---------- | ------------------------------------------------------------- | ------------------------------------------------- |
| Python     | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(thread_id).get()`           |
| TypeScript | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(threadId).get()`            |
| Go         | `agent.Stream(ctx, a13n.Text(prompt))` → `stream.Result(ctx)` | `client.Threads.Handle(threadID).Get(ctx)`        |
| Rust       | `agent.stream(prompt).await?` → `stream.result().await?`      | `client.threads().handle(thread_id).get().await?` |

关闭预览流会结束本地观察。要停止远端执行，请[取消运行](agents-and-runs.md#cancel-fork-and-archive)。

## 执行客户端工具

先在智能体配置中声明[客户端工具](agent-configuration.md#client-tools-and-questions)，再由应用显式启用本地工具执行。SDK 调用已注册的处理函数，并跟进后续运行。例如，声明一个名为 `format_title` 的阻塞式工具，接收字符串参数 `title`：

```python
run = await agent.run_tools(
    "Use format_title to format 'welcome home'.",
    tools={"format_title": lambda title: title.title()},
)
```

TypeScript、Go 和 Rust 中对应的方法分别是 `runTools`、`RunTools` 和 `run_tools`。直接调用 `run` 或 `stream` 时，应用自行处理工具请求。异步工具请使用[线程中保留的工具执行记录](execution-options.md#retained-tool-executions)。

## 上传文件

上传方法会创建工作区资产，可将资产随消息一起发送。例如，当前目录中有 `notes.txt` 时：

```python
asset = await client.assets.upload("notes.txt")
run = await agent.run(["Summarize these notes.", asset])
```

在 TypeScript 中，将字节和文件名传给 `client.assets.upload(bytes, { filename: "notes.txt" })`。在 Go 中，将 `a13n.UploadFile` 传给 `client.Assets.Upload(ctx, file)`。在 Rust 中，调用 `client.assets().upload("notes.txt").await?`。上传需要工作区写权限。底层 HTTP 流程见[资产](files-and-webhooks.md#assets)。

## 确认版本兼容性

SDK 和远程 CLI 独立于 Service 发布。升级前，请对照 SDK 所支持的 Service 协议版本和实际部署的版本，并查阅所安装 SDK 版本的指南。

- SDK 1.0.0 应用指南：[Python](https://github.com/converge-ai-labs/a13n-sdk-python/blob/release/a13n/python/1.0.0/docs/README.md)、[TypeScript](https://github.com/converge-ai-labs/a13n-sdk-typescript/blob/release/a13n/typescript/1.0.0/docs/README.md)、[Go](https://github.com/converge-ai-labs/a13n-sdk-go/blob/v1.0.0/docs/README.md)和 [Rust](https://github.com/converge-ai-labs/a13n-sdk-rust/blob/release/a13n/rust/1.0.0/docs/README.md)。
- 编写 shell 脚本时，下载适合当前平台的 [`a13n-service-cli` 1.0.0](https://github.com/converge-ai-labs/a13n-sdk-rust/releases/tag/release/a13n-service-cli-v1.0.0)，用 `SHA256SUMS` 校验压缩包，把解压后的可执行文件放到 `PATH` 中的目录，再运行 `a13n-service-cli --help` 检查安装结果。`a13n-service` 命令用于运维服务端。
- 直接调用 HTTP 时，参阅 [HTTP 约定](http.md)和 [API 参考](api-reference/index.md)。
