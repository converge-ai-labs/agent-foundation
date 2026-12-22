---
title: SDK y CLI de Service
description: Instala los SDK de Service 1.0.0 para Python, TypeScript, Go y Rust. Ejecuta agentes, recibe resultados en streaming, ejecuta herramientas del cliente y sube archivos.
---

Usa un SDK oficial para llamar a un agente gestionado desde tu aplicación. Service ejecuta el agente y guarda la conversación. Los ejemplos de esta página usan la versión `1.0.0` de Service y del SDK.

## Elige un cliente

Instala el SDK en el proyecto de tu aplicación. En Python necesitas la versión 3.13 o posterior; en Go, la 1.25 o posterior. En un proyecto nuevo de Go, ejecuta `go mod init example.com/my-app` antes de `go get`. En Rust, agrega las dependencias a `Cargo.toml`.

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

## Conéctate a tu despliegue

Abre **Connect to app** en Console para [encontrar tu agente y crear una clave de API del espacio de trabajo](connect-application.md#set-up-credentials). Define estos valores en el entorno donde se ejecuta tu aplicación:

| Variable           | Valor                                                                                                    |
| ------------------ | -------------------------------------------------------------------------------------------------------- |
| `A13N_SERVICE_URL` | URL base del despliegue, por ejemplo `https://service.example.com`, sin `/api/v1`.                       |
| `A13N_API_KEY`     | Clave de API del espacio de trabajo. Pásala a tu backend mediante su gestor de secretos.                 |
| `A13N_AGENT`       | ID de un agente que ya existe en el espacio de trabajo de la clave. El código de ejemplo lee este valor. |

La clave selecciona su espacio de trabajo. Las aplicaciones en el navegador pueden usar una [sesión autenticada con selección del espacio de trabajo y protección CSRF](http.md#authentication). Mantén las claves de API del espacio de trabajo en el servidor.

## Invoca un agente

Envía un mensaje y examina la ejecución guardada. En Go, pega el ejemplo dentro de `func main()` e importa `context`, `fmt`, `log`, `os` y `a13n "github.com/converge-ai-labs/a13n-sdk-go"`. Ejecuta el ejemplo de TypeScript como un módulo ES en Node.js.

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

Comprueba el estado de la ejecución antes de usar su salida. `completed` indica que el resultado final está listo; `waiting` requiere una [aprobación o una respuesta de una herramienta del cliente](connect-application.md#handle-a-waiting-result); `failed` y `cancelled` dan por terminada la ejecución. Guarda el ID del hilo para enviar mensajes de seguimiento y el ID de la ejecución para encontrarla en Console.

### Recibe la salida en streaming y consulta un recurso

Usa el streaming para ver la salida en directo y consulta la ejecución final para obtener la salida guardada. Las colecciones de recursos también ofrecen acceso tipado a los datos de Service. Por ejemplo, dentro del contexto del cliente de Python:

```python
agent = client.agents(os.environ["A13N_AGENT"])
async with agent.stream("Write a short greeting.") as stream:
    async for chunk in stream.text_stream:
        print(chunk, end="", flush=True)
    run = await stream.result()
thread = await client.threads(run.thread_id).get()
print("\n", thread.id, run.status)
```

| SDK        | Ver la salida en directo y obtener la ejecución guardada      | Consultar un hilo existente                       |
| ---------- | ------------------------------------------------------------- | ------------------------------------------------- |
| Python     | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(thread_id).get()`           |
| TypeScript | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(threadId).get()`            |
| Go         | `agent.Stream(ctx, a13n.Text(prompt))` → `stream.Result(ctx)` | `client.Threads.Handle(threadID).Get(ctx)`        |
| Rust       | `agent.stream(prompt).await?` → `stream.result().await?`      | `client.threads().handle(thread_id).get().await?` |

Al cerrar la vista previa, dejas de observar la salida en tu cliente. Para detener la ejecución remota, [cancela la ejecución](agents-and-runs.md#cancel-fork-and-archive).

## Ejecuta herramientas del cliente

Declara cada [herramienta del cliente](agent-configuration.md#client-tools-and-questions) en la configuración del agente y habilita explícitamente su ejecución local desde tu aplicación. El SDK invoca los manejadores registrados y sigue la ejecución que sucede a la anterior. Por ejemplo, con una herramienta bloqueante `format_title` que recibe una cadena llamada `title`:

```python
run = await agent.run_tools(
    "Use format_title to format 'welcome home'.",
    tools={"format_title": lambda title: title.title()},
)
```

Los métodos correspondientes en TypeScript, Go y Rust son `runTools`, `RunTools` y `run_tools`. Si solo llamas a `run` o `stream`, tu aplicación se encarga de gestionar las herramientas. Para herramientas asíncronas, usa las [ejecuciones de herramientas que conserva el hilo](execution-options.md#retained-tool-executions).

## Sube un archivo

La función auxiliar de subida crea un recurso del espacio de trabajo que puedes enviar con un mensaje. Por ejemplo, con `notes.txt` en el directorio de trabajo:

```python
asset = await client.assets.upload("notes.txt")
run = await agent.run(["Summarize these notes.", asset])
```

En TypeScript, pasa los bytes y el nombre del archivo a `client.assets.upload(bytes, { filename: "notes.txt" })`. En Go, pasa un `a13n.UploadFile` a `client.Assets.Upload(ctx, file)`. En Rust, usa `client.assets().upload("notes.txt").await?`. Para subir archivos necesitas permiso de escritura en el espacio de trabajo. Consulta [Recursos de archivo](files-and-webhooks.md#assets) para conocer el flujo de trabajo por HTTP.

## Comprueba la compatibilidad entre versiones

Los SDK y la CLI remota se publican de forma independiente de Service. Al actualizar, compara el contrato de Service para el que se diseñó el SDK con la versión de tu despliegue y usa la guía de la versión del SDK que instales.

- Guías de integración con los SDK 1.0.0: [Python](https://github.com/converge-ai-labs/a13n-sdk-python/blob/release/a13n/python/1.0.0/docs/README.md), [TypeScript](https://github.com/converge-ai-labs/a13n-sdk-typescript/blob/release/a13n/typescript/1.0.0/docs/README.md), [Go](https://github.com/converge-ai-labs/a13n-sdk-go/blob/v1.0.0/docs/README.md) y [Rust](https://github.com/converge-ai-labs/a13n-sdk-rust/blob/release/a13n/rust/1.0.0/docs/README.md).
- Para usar la CLI en scripts de shell, descarga [`a13n-service-cli` 1.0.0](https://github.com/converge-ai-labs/a13n-sdk-rust/releases/tag/release/a13n-service-cli-v1.0.0) para tu plataforma, verifica el archivo con `SHA256SUMS` y coloca el ejecutable extraído en un directorio de `PATH`. Comprueba la instalación con `a13n-service-cli --help`. El comando `a13n-service` administra el servidor.
- Para una integración directa, consulta las [convenciones HTTP](http.md) y la [referencia de la API](api-reference/index.md).
