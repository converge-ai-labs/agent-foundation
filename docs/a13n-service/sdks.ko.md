---
title: Service SDK 및 CLI
description: Python, TypeScript, Go, Rust용 Service 1.0.0 SDK를 설치합니다. 에이전트 실행, 결과 스트리밍, 클라이언트 도구 실행 및 파일 업로드 방법을 설명합니다.
---

공식 SDK를 사용해 애플리케이션에서 매니지드 에이전트를 호출합니다. Service가 에이전트를 실행하고 대화를 저장합니다. 이 페이지의 예제는 Service와 SDK의 `1.0.0` 버전을 기준으로 합니다.

## 클라이언트 선택

애플리케이션 프로젝트에 SDK를 설치합니다. Python은 3.13 이상, Go는 1.25 이상이 필요합니다. 새 Go 프로젝트에서는 `go get`을 실행하기 전에 `go mod init example.com/my-app`을 실행합니다. Rust의 경우 `Cargo.toml`에 의존성을 추가합니다.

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

## 배포에 연결

Console에서 **Connect to app**을 열어 [에이전트를 찾고 워크스페이스 API 키를 생성](connect-application.md#set-up-credentials)합니다. 앱이 실행되는 환경에 다음 값을 설정합니다.

| 변수               | 값                                                                                                   |
| ------------------ | ---------------------------------------------------------------------------------------------------- |
| `A13N_SERVICE_URL` | 배포 기본 URL입니다. 예를 들어 `https://service.example.com`을 사용하며 `/api/v1`은 붙이지 않습니다. |
| `A13N_API_KEY`     | 워크스페이스 API 키입니다. 비밀 관리 시스템을 통해 백엔드에 전달합니다.                              |
| `A13N_AGENT`       | 키가 속한 워크스페이스에 이미 있는 에이전트의 ID입니다. 예제 코드는 이 값을 읽습니다.                |

접근할 워크스페이스는 키에 따라 결정됩니다. 브라우저 애플리케이션은 [워크스페이스 선택과 CSRF 보호를 지원하는 로그인 세션](http.md#authentication)을 사용할 수 있습니다. 워크스페이스 API 키는 서버에 보관합니다.

## 에이전트 호출

메시지를 보내고 저장된 실행을 확인합니다. Go에서는 예제를 `func main()`에 붙여 넣고 `context`, `fmt`, `log`, `os`, `a13n "github.com/converge-ai-labs/a13n-sdk-go"`를 가져옵니다. TypeScript 예제는 Node.js에서 ES 모듈로 실행합니다.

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

출력을 사용하기 전에 실행 상태를 확인합니다. `completed`이면 최종 결과를 사용할 수 있고, `waiting`이면 [승인 또는 클라이언트 도구 응답](connect-application.md#handle-a-waiting-result)이 필요합니다. `failed`와 `cancelled`는 실행이 종료된 상태입니다. 후속 메시지에 사용할 스레드 ID와 Console에서 실행을 찾는 데 사용할 실행 ID를 저장합니다.

### 출력 스트리밍 및 리소스 조회

스트리밍으로 출력을 실시간 미리 보고, 완료된 실행을 조회해 저장된 출력을 읽습니다. 리소스 컬렉션으로 Service 데이터에 타입이 지정된 형태로 접근할 수도 있습니다. 예를 들어 Python 클라이언트의 컨텍스트 안에서 다음과 같이 사용합니다.

```python
agent = client.agents(os.environ["A13N_AGENT"])
async with agent.stream("Write a short greeting.") as stream:
    async for chunk in stream.text_stream:
        print(chunk, end="", flush=True)
    run = await stream.result()
thread = await client.threads(run.thread_id).get()
print("\n", thread.id, run.status)
```

| SDK        | 미리보기를 연 뒤 저장된 실행 가져오기                         | 기존 스레드 조회                                  |
| ---------- | ------------------------------------------------------------- | ------------------------------------------------- |
| Python     | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(thread_id).get()`           |
| TypeScript | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(threadId).get()`            |
| Go         | `agent.Stream(ctx, a13n.Text(prompt))` → `stream.Result(ctx)` | `client.Threads.Handle(threadID).Get(ctx)`        |
| Rust       | `agent.stream(prompt).await?` → `stream.result().await?`      | `client.threads().handle(thread_id).get().await?` |

미리보기를 닫으면 로컬 관찰만 끝납니다. 원격 실행을 중지하려면 [실행을 취소](agents-and-runs.md#cancel-fork-and-archive)합니다.

## 클라이언트 도구 실행

에이전트 구성에 [클라이언트 도구](agent-configuration.md#client-tools-and-questions)를 각각 선언한 뒤, 애플리케이션에서 로컬 실행을 명시적으로 활성화합니다. SDK는 등록된 핸들러를 호출하고 후속 실행을 추적합니다. 예를 들어 `title`이라는 문자열 인수를 받는 블로킹 도구 `format_title`은 다음과 같이 사용합니다.

```python
run = await agent.run_tools(
    "Use format_title to format 'welcome home'.",
    tools={"format_title": lambda title: title.title()},
)
```

TypeScript, Go, Rust에 해당하는 메서드는 각각 `runTools`, `RunTools`, `run_tools`입니다. 일반 `run`이나 `stream`을 사용하면 애플리케이션이 도구를 직접 처리합니다. 비동기 도구는 [스레드에 보존되는 도구 실행](execution-options.md#retained-tool-executions)을 사용합니다.

## 파일 업로드

업로드 헬퍼는 메시지와 함께 전달할 수 있는 워크스페이스 에셋을 생성합니다. 예를 들어 작업 디렉터리에 `notes.txt`가 있으면 다음과 같이 사용합니다.

```python
asset = await client.assets.upload("notes.txt")
run = await agent.run(["Summarize these notes.", asset])
```

TypeScript에서는 `client.assets.upload(bytes, { filename: "notes.txt" })`에 바이트와 파일 이름을 전달합니다. Go에서는 `client.Assets.Upload(ctx, file)`에 `a13n.UploadFile`을 전달합니다. Rust에서는 `client.assets().upload("notes.txt").await?`를 사용합니다. 업로드에는 워크스페이스 쓰기 권한이 필요합니다. 내부 HTTP 요청 흐름은 [에셋](files-and-webhooks.md#assets)을 참고합니다.

## 버전 호환성 확인

SDK와 원격 CLI는 Service와 별도로 릴리스됩니다. 업그레이드할 때는 SDK가 대상으로 삼는 Service 계약을 배포 버전과 비교하고, 설치하는 SDK 버전의 가이드를 따릅니다.

- 1.0.0용 SDK 애플리케이션 가이드: [Python](https://github.com/converge-ai-labs/a13n-sdk-python/blob/release/a13n/python/1.0.0/docs/README.md), [TypeScript](https://github.com/converge-ai-labs/a13n-sdk-typescript/blob/release/a13n/typescript/1.0.0/docs/README.md), [Go](https://github.com/converge-ai-labs/a13n-sdk-go/blob/v1.0.0/docs/README.md), [Rust](https://github.com/converge-ai-labs/a13n-sdk-rust/blob/release/a13n/rust/1.0.0/docs/README.md).
- 셸 스크립트에서 사용하려면 플랫폼에 맞는 [`a13n-service-cli` 1.0.0](https://github.com/converge-ai-labs/a13n-sdk-rust/releases/tag/release/a13n-service-cli-v1.0.0)을 다운로드하고 `SHA256SUMS`로 압축 파일을 검증합니다. 압축을 푼 실행 파일을 `PATH`에 있는 디렉터리에 넣고 `a13n-service-cli --help`로 설치를 확인합니다. `a13n-service` 명령은 서버 운영에 사용합니다.
- 직접 연동하려면 [HTTP 규칙](http.md)과 [API 레퍼런스](api-reference/index.md)를 참고합니다.
