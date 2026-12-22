---
title: Service-SDKs und CLI
description: Installiere die Service-SDKs 1.0.0 für Python, TypeScript, Go und Rust. Führe Agenten aus, streame Ergebnisse, stelle Client-Tools bereit und lade Dateien hoch.
---

Mit einem offiziellen SDK rufst du einen verwalteten Agenten aus deiner Anwendung auf. Service führt den Agenten aus und speichert den Gesprächsverlauf. Die Beispiele auf dieser Seite sind für Service und SDKs in Version `1.0.0` geschrieben.

## Client auswählen

Installiere das SDK im Projekt deiner Anwendung. Du brauchst Python 3.13 oder neuer bzw. Go 1.25 oder neuer. Führe in einem neuen Go-Projekt vor `go get` den Befehl `go mod init example.com/my-app` aus. Füge die Rust-Abhängigkeiten zu `Cargo.toml` hinzu.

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

## Mit deiner Instanz verbinden

Öffne in Console **Connect to app**, um [deinen Agenten zu finden und einen Workspace-API-Schlüssel zu erstellen](connect-application.md#set-up-credentials). Setze diese Umgebungsvariablen dort, wo deine Anwendung läuft:

| Variable           | Wert                                                                                          |
| ------------------ | --------------------------------------------------------------------------------------------- |
| `A13N_SERVICE_URL` | Basis-URL der Instanz, etwa `https://service.example.com`, ohne `/api/v1`.                    |
| `A13N_API_KEY`     | Workspace-API-Schlüssel. Übergib ihn dem Backend über dessen Secret-Manager.                  |
| `A13N_AGENT`       | ID eines vorhandenen Agenten im Workspace des Schlüssels. Der Beispielcode liest diesen Wert. |

Der Schlüssel bestimmt, welcher Workspace verwendet wird. Browser-Anwendungen können eine [Anmeldesitzung mit Workspace-Auswahl und CSRF-Schutz](http.md#authentication) nutzen. Lass Workspace-API-Schlüssel auf dem Server.

## Agenten aufrufen

Sende eine Nachricht und prüfe den gespeicherten Run. Füge das Go-Beispiel in `func main()` ein und importiere `context`, `fmt`, `log`, `os` und `a13n "github.com/converge-ai-labs/a13n-sdk-go"`. Führe das TypeScript-Beispiel als ES-Modul unter Node.js aus.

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

Prüfe den Run-Status, bevor du die Ausgabe weiterverarbeitest: Bei `completed` steht das fertige Ergebnis zur Verfügung. Bei `waiting` fehlt noch eine [Freigabe oder die Antwort eines Client-Tools](connect-application.md#handle-a-waiting-result). Bei `failed` und `cancelled` ist die Ausführung beendet. Speichere die Thread-ID für weitere Nachrichten und die Run-ID, um die Ausführung in Console wiederzufinden.

### Ausgabe streamen und Ressourcen lesen

Nutze Streaming für eine Live-Vorschau und rufe den fertigen Run für die gespeicherte Ausgabe ab. Die Ressourcen-Sammlungen bieten außerdem typisierten Zugriff auf Service-Daten. Im Python-Client-Kontext sieht das so aus:

```python
agent = client.agents(os.environ["A13N_AGENT"])
async with agent.stream("Write a short greeting.") as stream:
    async for chunk in stream.text_stream:
        print(chunk, end="", flush=True)
    run = await stream.result()
thread = await client.threads(run.thread_id).get()
print("\n", thread.id, run.status)
```

| SDK        | Vorschau öffnen und anschließend den gespeicherten Run abrufen | Vorhandenen Thread lesen                          |
| ---------- | -------------------------------------------------------------- | ------------------------------------------------- |
| Python     | `agent.stream(prompt)` → `await stream.result()`               | `await client.threads(thread_id).get()`           |
| TypeScript | `agent.stream(prompt)` → `await stream.result()`               | `await client.threads(threadId).get()`            |
| Go         | `agent.Stream(ctx, a13n.Text(prompt))` → `stream.Result(ctx)`  | `client.Threads.Handle(threadID).Get(ctx)`        |
| Rust       | `agent.stream(prompt).await?` → `stream.result().await?`       | `client.threads().handle(thread_id).get().await?` |

Wenn du die Vorschau schließt, endet die lokale Beobachtung. Um auch die Ausführung auf dem Server zu stoppen, [brich den Run ab](agents-and-runs.md#cancel-fork-and-archive).

## Client-Tools ausführen

Deklariere jedes [Client-Tool](agent-configuration.md#client-tools-and-questions) in der Agentenkonfiguration und aktiviere die lokale Ausführung ausdrücklich in deiner Anwendung. Das SDK ruft die registrierten Handler auf und verfolgt den Folge-Run. Hier ein Beispiel für ein blockierendes Tool `format_title`, das einen String namens `title` entgegennimmt:

```python
run = await agent.run_tools(
    "Use format_title to format 'welcome home'.",
    tools={"format_title": lambda title: title.title()},
)
```

Die entsprechenden Methoden in TypeScript, Go und Rust heißen `runTools`, `RunTools` und `run_tools`. Bei einem einfachen `run` oder `stream` verarbeitet deine Anwendung die Tool-Aufrufe selbst. Für asynchrone Tools nutzt du die [gespeicherten Tool-Ausführungen des Threads](execution-options.md#retained-tool-executions).

## Datei hochladen

Die Upload-Methode erstellt ein Workspace-Asset, das du mit einer Nachricht übergeben kannst. Beispiel mit `notes.txt` im Arbeitsverzeichnis:

```python
asset = await client.assets.upload("notes.txt")
run = await agent.run(["Summarize these notes.", asset])
```

In TypeScript übergibst du die Dateidaten und den Namen an `client.assets.upload(bytes, { filename: "notes.txt" })`. In Go übergibst du eine `a13n.UploadFile` an `client.Assets.Upload(ctx, file)`. In Rust verwendest du `client.assets().upload("notes.txt").await?`. Zum Hochladen brauchst du Schreibzugriff im Workspace. Der Abschnitt [Assets](files-and-webhooks.md#assets) beschreibt den Ablauf über HTTP.

## Passende Versionen auswählen

Die SDKs und die Remote-CLI haben einen eigenen Releasezyklus. Vergleiche beim Upgrade den Service-Vertrag, für den das SDK ausgelegt ist, mit der Version deiner Instanz. Nutze die Anleitung für das SDK-Release, das du installierst.

- SDK-Anleitungen für 1.0.0: [Python](https://github.com/converge-ai-labs/a13n-sdk-python/blob/release/a13n/python/1.0.0/docs/README.md), [TypeScript](https://github.com/converge-ai-labs/a13n-sdk-typescript/blob/release/a13n/typescript/1.0.0/docs/README.md), [Go](https://github.com/converge-ai-labs/a13n-sdk-go/blob/v1.0.0/docs/README.md) und [Rust](https://github.com/converge-ai-labs/a13n-sdk-rust/blob/release/a13n/rust/1.0.0/docs/README.md).
- Für Shell-Skripte lädst du [`a13n-service-cli` 1.0.0](https://github.com/converge-ai-labs/a13n-sdk-rust/releases/tag/release/a13n-service-cli-v1.0.0) für deine Plattform herunter. Prüfe das Archiv mit `SHA256SUMS` und lege die entpackte ausführbare Datei in einem Verzeichnis im `PATH` ab. Prüfe die Installation mit `a13n-service-cli --help`. Mit `a13n-service` betreibst du den Server.
- Für die direkte Integration siehe [HTTP-Konventionen](http.md) und [API-Referenz](api-reference/index.md).
