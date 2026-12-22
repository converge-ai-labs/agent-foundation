---
title: SDKs e CLI do Service
description: Instale os SDKs do Service 1.0.0 para Python, TypeScript, Go e Rust. Execute agentes, acompanhe resultados em tempo real, execute ferramentas no cliente e envie arquivos.
---

Use um SDK oficial para chamar um agente gerenciado a partir da sua aplicação. O Service executa o agente e salva a conversa. Os exemplos desta página usam a versão `1.0.0` do Service e dos SDKs.

## Escolha um cliente

Instale o SDK no projeto da sua aplicação. Use Python 3.13 ou superior ou Go 1.25 ou superior, conforme o SDK escolhido. Em um projeto Go novo, execute `go mod init example.com/my-app` antes de `go get`. Para Rust, adicione as dependências a `Cargo.toml`.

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

## Conecte-se à sua implantação

No Console, abra **Connect to app** para [localizar seu agente e criar uma chave de API do workspace](connect-application.md#set-up-credentials). Defina estas variáveis no ambiente em que a aplicação é executada:

| Variável           | Valor                                                                                   |
| ------------------ | --------------------------------------------------------------------------------------- |
| `A13N_SERVICE_URL` | URL base da implantação, como `https://service.example.com`, sem `/api/v1`.             |
| `A13N_API_KEY`     | Chave de API do workspace, fornecida ao seu backend pelo gerenciador de segredos.       |
| `A13N_AGENT`       | ID de um agente que já existe no workspace da chave. O código de exemplo lê esse valor. |

A chave determina o workspace usado. Aplicações que rodam no navegador podem usar uma [sessão autenticada com seleção de workspace e proteção CSRF](http.md#authentication). Mantenha as chaves de API do workspace no servidor.

## Chame um agente

Envie uma mensagem e consulte a execução salva. Em Go, cole o exemplo em `func main()` e importe `context`, `fmt`, `log`, `os` e `a13n "github.com/converge-ai-labs/a13n-sdk-go"`. Execute o exemplo em TypeScript como módulo ES no Node.js.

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

Confira o status da execução antes de usar o resultado: `completed` indica que o resultado final está disponível; `waiting` requer uma [aprovação ou resposta de uma ferramenta do cliente](connect-application.md#handle-a-waiting-result); `failed` e `cancelled` indicam que a execução terminou. Guarde o ID da thread para continuar a conversa e o ID da execução para localizá-la no Console.

### Acompanhe a saída em tempo real e consulte um recurso

Use o streaming para acompanhar a saída conforme ela chega. Para obter o resultado salvo, consulte a execução final. As coleções de recursos também oferecem acesso tipado aos dados do Service. Por exemplo, no contexto do cliente Python:

```python
agent = client.agents(os.environ["A13N_AGENT"])
async with agent.stream("Write a short greeting.") as stream:
    async for chunk in stream.text_stream:
        print(chunk, end="", flush=True)
    run = await stream.result()
thread = await client.threads(run.thread_id).get()
print("\n", thread.id, run.status)
```

| SDK        | Acompanhe a saída e obtenha a execução salva                  | Consulte uma thread existente                     |
| ---------- | ------------------------------------------------------------- | ------------------------------------------------- |
| Python     | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(thread_id).get()`           |
| TypeScript | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(threadId).get()`            |
| Go         | `agent.Stream(ctx, a13n.Text(prompt))` → `stream.Result(ctx)` | `client.Threads.Handle(threadID).Get(ctx)`        |
| Rust       | `agent.stream(prompt).await?` → `stream.result().await?`      | `client.threads().handle(thread_id).get().await?` |

Ao fechar o stream, você encerra o acompanhamento no cliente. Para interromper a execução remota, [cancele a execução](agents-and-runs.md#cancel-fork-and-archive).

## Execute ferramentas no cliente

Declare cada [ferramenta do cliente](agent-configuration.md#client-tools-and-questions) na configuração do agente e habilite explicitamente a execução local na sua aplicação. O SDK chama as funções registradas e acompanha a execução sucessora. Por exemplo, para uma ferramenta bloqueante `format_title` que recebe uma string chamada `title`:

```python
run = await agent.run_tools(
    "Use format_title to format 'welcome home'.",
    tools={"format_title": lambda title: title.title()},
)
```

Em TypeScript, Go e Rust, os métodos correspondentes são `runTools`, `RunTools` e `run_tools`. Ao chamar `run` ou `stream` diretamente, a aplicação trata as chamadas de ferramentas. Para ferramentas assíncronas, use as [execuções de ferramentas retidas na thread](execution-options.md#retained-tool-executions).

## Envie um arquivo

O método de upload cria um recurso de arquivo (asset) no workspace que você pode enviar com uma mensagem. Por exemplo, com `notes.txt` no diretório de trabalho:

```python
asset = await client.assets.upload("notes.txt")
run = await agent.run(["Summarize these notes.", asset])
```

Em TypeScript, passe os bytes e o nome do arquivo para `client.assets.upload(bytes, { filename: "notes.txt" })`. Em Go, passe um `a13n.UploadFile` para `client.Assets.Upload(ctx, file)`. Em Rust, use `client.assets().upload("notes.txt").await?`. O upload exige acesso de escrita no workspace. Consulte [Assets](files-and-webhooks.md#assets) para ver o fluxo HTTP correspondente.

## Verifique a compatibilidade entre versões

Os SDKs e a CLI remota têm ciclos de lançamento independentes do Service. Ao atualizar, compare o contrato do Service esperado pelo SDK com a versão da sua implantação e siga o guia da versão do SDK que você instalou.

- Guias de integração dos SDKs na versão 1.0.0: [Python](https://github.com/converge-ai-labs/a13n-sdk-python/blob/release/a13n/python/1.0.0/docs/README.md), [TypeScript](https://github.com/converge-ai-labs/a13n-sdk-typescript/blob/release/a13n/typescript/1.0.0/docs/README.md), [Go](https://github.com/converge-ai-labs/a13n-sdk-go/blob/v1.0.0/docs/README.md) e [Rust](https://github.com/converge-ai-labs/a13n-sdk-rust/blob/release/a13n/rust/1.0.0/docs/README.md).
- Para usar a CLI em scripts de shell, baixe o [`a13n-service-cli` 1.0.0](https://github.com/converge-ai-labs/a13n-sdk-rust/releases/tag/release/a13n-service-cli-v1.0.0) para sua plataforma, verifique o arquivo com `SHA256SUMS` e coloque o executável extraído em um diretório do `PATH`. Confira a instalação com `a13n-service-cli --help`. Use o comando `a13n-service` para operar o servidor.
- Para integrar diretamente, consulte as [convenções HTTP](http.md) e a [referência da API](api-reference/index.md).
