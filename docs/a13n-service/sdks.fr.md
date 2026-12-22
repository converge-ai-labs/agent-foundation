---
title: SDK et CLI de Service
description: Installez les SDK de Service 1.0.0 pour Python, TypeScript, Go et Rust. Appelez des agents, recevez les résultats en flux, exécutez des outils clients et téléversez des fichiers.
---

Utilisez un SDK officiel pour appeler un agent managé depuis votre application. Service exécute l’agent et enregistre la conversation. Ces exemples ciblent la version `1.0.0` de Service et des SDK.

## Choisir un client

Installez le SDK dans le projet de votre application. Python nécessite la version 3.13 ou ultérieure, et Go la version 1.25 ou ultérieure. Dans un nouveau projet Go, exécutez `go mod init example.com/my-app` avant `go get`. Pour Rust, ajoutez les dépendances à `Cargo.toml`.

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

## Se connecter au déploiement

Ouvrez **Connect to app** dans Console pour [trouver votre agent et créer une clé API d’espace de travail](connect-application.md#set-up-credentials). Définissez ces valeurs dans l’environnement où votre application s’exécute :

| Variable           | Valeur                                                                                                |
| ------------------ | ----------------------------------------------------------------------------------------------------- |
| `A13N_SERVICE_URL` | URL de base du déploiement, par exemple `https://service.example.com`, sans `/api/v1`.                |
| `A13N_API_KEY`     | Clé API d’espace de travail transmise à votre backend par son gestionnaire de secrets.                |
| `A13N_AGENT`       | Identifiant d’un agent existant dans l’espace de travail de la clé. Les exemples lisent cette valeur. |

La clé détermine l’espace de travail. Les applications qui s’exécutent dans le navigateur peuvent utiliser une [session de connexion avec sélection de l’espace de travail et protection CSRF](http.md#authentication). Conservez les clés API d’espace de travail côté serveur.

## Appeler un agent

Envoyez un message et examinez l’exécution enregistrée. En Go, placez l’exemple dans `func main()` et importez `context`, `fmt`, `log`, `os` et `a13n "github.com/converge-ai-labs/a13n-sdk-go"`. Exécutez l’exemple TypeScript en tant que module ES dans Node.js.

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

Vérifiez l’état de l’exécution avant d’utiliser sa sortie. L’état `completed` indique que le résultat final est disponible. L’état `waiting` exige une [approbation ou une réponse d’outil client](connect-application.md#handle-a-waiting-result). Les états `failed` et `cancelled` mettent fin à l’exécution. Conservez l’identifiant du fil pour les échanges suivants et celui de l’exécution pour la retrouver dans Console.

### Afficher la sortie en direct et lire une ressource

Affichez un aperçu en direct à partir du flux, puis lisez l’exécution terminée pour récupérer sa sortie enregistrée. Les collections de ressources donnent aussi un accès typé aux données de Service. Par exemple, dans le gestionnaire de contexte du client Python :

```python
agent = client.agents(os.environ["A13N_AGENT"])
async with agent.stream("Write a short greeting.") as stream:
    async for chunk in stream.text_stream:
        print(chunk, end="", flush=True)
    run = await stream.result()
thread = await client.threads(run.thread_id).get()
print("\n", thread.id, run.status)
```

| SDK        | Ouvrir un aperçu, puis récupérer l’exécution enregistrée      | Lire un fil existant                              |
| ---------- | ------------------------------------------------------------- | ------------------------------------------------- |
| Python     | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(thread_id).get()`           |
| TypeScript | `agent.stream(prompt)` → `await stream.result()`              | `await client.threads(threadId).get()`            |
| Go         | `agent.Stream(ctx, a13n.Text(prompt))` → `stream.Result(ctx)` | `client.Threads.Handle(threadID).Get(ctx)`        |
| Rust       | `agent.stream(prompt).await?` → `stream.result().await?`      | `client.threads().handle(thread_id).get().await?` |

Fermer l’aperçu met fin au suivi local. Pour arrêter le travail à distance, [annulez l’exécution](agents-and-runs.md#cancel-fork-and-archive).

## Exécuter des outils clients

Déclarez chaque [outil client](agent-configuration.md#client-tools-and-questions) dans la configuration de l’agent, puis activez explicitement son exécution locale depuis votre application. Le SDK appelle les gestionnaires enregistrés et suit l’exécution qui prend le relais. Voici un exemple avec l’outil bloquant `format_title`, qui prend une chaîne nommée `title` :

```python
run = await agent.run_tools(
    "Use format_title to format 'welcome home'.",
    tools={"format_title": lambda title: title.title()},
)
```

Les méthodes correspondantes en TypeScript, Go et Rust sont `runTools`, `RunTools` et `run_tools`. Avec `run` ou `stream`, c’est votre application qui gère les appels d’outils. Pour les outils asynchrones, utilisez les [exécutions d’outils conservées dans le fil](execution-options.md#retained-tool-executions).

## Téléverser un fichier

La fonction de téléversement crée une ressource dans l’espace de travail que vous pouvez joindre à un message. Par exemple, si `notes.txt` se trouve dans le répertoire de travail :

```python
asset = await client.assets.upload("notes.txt")
run = await agent.run(["Summarize these notes.", asset])
```

En TypeScript, transmettez les octets et le nom du fichier à `client.assets.upload(bytes, { filename: "notes.txt" })`. En Go, transmettez un `a13n.UploadFile` à `client.Assets.Upload(ctx, file)`. En Rust, utilisez `client.assets().upload("notes.txt").await?`. Le téléversement nécessite un droit d’écriture dans l’espace de travail. Consultez [Ressources](files-and-webhooks.md#assets) pour connaître les étapes des appels HTTP sous-jacents.

## Gérer les versions séparément

Les SDK et la CLI distante ont leurs propres versions, indépendantes de celles de Service. Avant une mise à niveau, comparez le contrat Service ciblé par le SDK à la version de votre déploiement. Suivez le guide de la version du SDK que vous installez.

- Guides d’intégration des SDK 1.0.0 : [Python](https://github.com/converge-ai-labs/a13n-sdk-python/blob/release/a13n/python/1.0.0/docs/README.md), [TypeScript](https://github.com/converge-ai-labs/a13n-sdk-typescript/blob/release/a13n/typescript/1.0.0/docs/README.md), [Go](https://github.com/converge-ai-labs/a13n-sdk-go/blob/v1.0.0/docs/README.md) et [Rust](https://github.com/converge-ai-labs/a13n-sdk-rust/blob/release/a13n/rust/1.0.0/docs/README.md).
- Pour vos scripts shell, téléchargez [`a13n-service-cli` 1.0.0](https://github.com/converge-ai-labs/a13n-sdk-rust/releases/tag/release/a13n-service-cli-v1.0.0) pour votre plateforme. Vérifiez l’archive avec `SHA256SUMS`, puis placez l’exécutable extrait dans un répertoire du `PATH`. Vérifiez l’installation avec `a13n-service-cli --help`. La commande `a13n-service` sert à exploiter le serveur.
- Pour une intégration directe, consultez les [conventions HTTP](http.md) et la [référence de l’API](api-reference/index.md).
