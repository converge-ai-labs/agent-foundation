---
title: Intégrer l’application Harness UI
sidebarTitle: Intégrer l’application Python
description: Importez et pilotez l’application Python Harness UI pour créer des interfaces ou des scripts d’automatisation qui partagent une configuration et des Threads SQLite.
---

Utilisez `HarnessUiApp` si votre application Python a besoin des configurations YAML, des Threads SQLite, de la préparation des pièces jointes et des commandes de Run de Harness UI. Intégrez [Harness directement](../a13n-harness/hosting.md) si votre application gère sa propre configuration et son stockage, ou choisissez [Service](../a13n-service/index.md) pour une exécution managée qu’un worker peut reprendre.

Utilisez [ACP](agent-client-protocol.md) pour lancer Harness UI en tant que sous-processus depuis un éditeur ou une application écrite dans un autre langage.

## Ouvrir l’application, soumettre une requête et attendre

Installez `a13n-harness-ui` dans l’environnement Python de votre application, terminez la [configuration](setup.md), puis exécutez `a13n-harness-ui config path` pour repérer le fichier racine `a13n-harness-ui.yaml`. Enregistrez `embedded_chat.py` :

```python title="embedded_chat.py"
import argparse
import asyncio
from pathlib import Path

from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.settings_loader import load_harness_ui_settings


async def run_once(configuration_file: Path, prompt: str, thread_id: str | None):
    source = await load_harness_ui_settings(configuration_file)
    if source.candidate_error is not None:
        raise source.candidate_error

    async with open_harness_ui_app(
        source.settings,
        configuration_path=source.path,
    ) as app:
        if thread_id is None:
            thread = await app.create_thread(title="Embedded conversation")
            thread_id = thread.thread_id
        else:
            await app.get_thread(thread_id)

        print(f"Thread: {thread_id}")
        receipt = await app.submit_thread(thread_id=thread_id, prompt=prompt)
        operation = await app.wait_root_operation(receipt.receipt_id)
        print(operation.model_dump_json(indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--thread")
    parser.add_argument("prompt")
    args = parser.parse_args()
    asyncio.run(run_once(args.config, args.prompt, args.thread))
```

Exécutez un premier tour, puis poursuivez dans le même Thread :

```bash
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml "Reply with one short sentence."
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml --thread THREAD_ID "Explain your previous answer."
```

Passez `data_root=Path(...)` à `load_harness_ui_settings(...)` pour isoler le stockage. Passez `host_mode="webui"` à `open_harness_ui_app(...)` pour activer les fonctions collaboratives du mode navigateur sans démarrer de [serveur HTTP](http-api.md).

## Suivre les reçus, le pilotage et les outils conservés

`submit_thread()` renvoie un `RootRunReceipt(receipt_id, thread_id, submitted_at)` propre au processus. Consultez séparément les trois volets du résultat d’opération (`execution`, `continuation` et `environment`) :

| Tâche                                                   | Méthode de `HarnessUiApp`                                                                                             |
| ------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Consulter, attendre, piloter ou annuler un Run          | `get_root_operation`, `wait_root_operation`, `active_root_operation`, `steer_root_operation`, `cancel_root_operation` |
| Consulter ou annuler les exécutions d’outils conservées | `tool_executions(thread_id, offset=0, limit=20)`, `cancel_tool_execution(thread_id, execution_id)`                    |
| Créer, lister ou lire les Threads                       | `create_thread` (`NewThreadDefaults`), `get_thread`, `list_threads`, `get_thread_transcript`                          |
| Modifier les métadonnées ou les sélections d’un Thread  | `update_thread_metadata`, `update_thread_configuration`, `patch_thread_configuration`                                 |
| Piloter les sous-agents délégués                        | `query_child_executions`, `wait_child_executions`, `steer_child_execution`, `cancel_child_execution`                  |

Les hôtes de confiance peuvent aussi conserver les métadonnées métier et les en-têtes de requête par Thread entre les redémarrages, en dehors de l’historique :

```python
from a13n_harness_ui.external_context import ExternalContext

await app.set_thread_external_context(
    thread_id=thread_id,
    context=ExternalContext(metadata={"tenant": "acme"}, headers={"x-trace-id": "trace-123"}),
)
```

## Traiter toutes les décisions en attente

Lorsqu’une opération est suspendue (`status == "suspended"`), traitez en une fois toutes les questions, approbations et demandes de résultat d’outil externe en attente :

1. Appelez `await app.thread_decisions(thread_id=...)` et lisez `expected_continuation_id`.
2. Construisez un `DecisionResponseBatch` (`a13n_harness_ui.surfaces`) avec une `QuestionResponse`, une `ApprovalDecision` ou un `ExternalToolResult` pour chaque élément. Une approbation omise est refusée ; un appel externe omis échoue.
3. Soumettez le lot avec `await app.respond_decisions(thread_id=..., response=...)` (ou la méthode de plus bas niveau `respond_thread()`), puis attendez le résultat associé au reçu.

Pour les formulaires MCP et les confirmations d’URL pendant un Run actif, ouvrez l’application avec `mcp_input_enabled=True`. Interrogez `mcp_input_requests(thread_id)` ou observez `ThreadWatch.snapshot.mcp_inputs`, puis transmettez un `McpInputResponse` (`accept`, `decline` ou `cancel`) à `respond_mcp_input(thread_id, request_id, response)`. Gérez les sessions MCP conservées avec `mcp_status(thread_id)` et `close_mcp_integration(thread_id, server_id)` (voir [MCP](mcp.md#connection-lifetime-and-protocol)).

## Préparer des pièces jointes, suivre les flux et enregistrer des intégrations

Préparez les fichiers à joindre à un Thread (jusqu’à 8 fichiers, 10 Mio chacun et 20 Mio au total), puis référencez leurs identifiants dans la requête :

```python
from a13n_harness_ui.thread_files import AttachmentUpload

attachment = await app.stage_thread_attachment(
    thread_id=thread_id,
    upload=AttachmentUpload(
        name="notes.txt",
        data=b"The release needs a setup guide and a smoke test.",
        media_type="text/plain",
    ),
)
receipt = await app.submit_thread(
    thread_id=thread_id,
    prompt="Summarize the attached notes.",
    attachment_ids=(attachment.attachment_id,),
)
```

Pour actualiser l’interface sans perdre de transition, utilisez `async with app.watch_thread(root_thread_id=...) as watch:`. L’abonnement précède la capture de `watch.snapshot`, ce qui permet de consommer `watch.events` dans le bon ordre. `live_events` et `summary_events` prennent en charge la reconnexion avec un curseur.

Passez `HarnessUiIntegrations` à `open_harness_ui_app(..., integrations=...)` pour enregistrer des [connecteurs](connectors.md#develop-a-trusted-connector) de confiance, des capacités d’hôte, des fournisseurs d’environnements et des [plugins](extensions-and-mcp.md). Consultez le [guide de traçage](observation.md) pour OpenTelemetry. Pour isoler les tests, utilisez un `data_root` temporaire, désactivez `pricing_auto_update` et définissez `A13N_OFFICIAL_MODELS_AUTO_UPDATE=0`.

## Développer un fournisseur de Models OAuth

Placez `AcmeProvider` dans `acme_provider.py`. Cet exemple exécutable du SDK utilise une autorisation factice et un modèle déterministe. Il permet d’essayer la configuration et la sélection de modèles dans Harness UI sans service en amont. Remplacez les méthodes de connexion par appareil et de renouvellement par vos requêtes OAuth via `ctx.http_client`, puis renvoyez votre Model Pydantic AI natif depuis `build_model`. Utilisez `ctx.bearer_auth()` avec le client fourni pour l’authentification Bearer.

```python
from a13n_harness_ui.model_providers import (
    AuthorizedAccount, BuildModelContext, DeviceChallenge,
    ModelProviderDeclaration, ModelProviderPlugin, OAuthContext, PluginModelSuggestion,
)
from pydantic_ai.models.test import TestModel


class AcmeProvider(ModelProviderPlugin):
    def declaration(self) -> ModelProviderDeclaration:
        return ModelProviderDeclaration(
            provider_key="acme-cloud",
            display_name="Acme Cloud",
            login_methods=("device",),
            allowed_origins=("https://models.acme.example",),
            models=(PluginModelSuggestion(model_id="demo", label="Acme Demo"),),
            default_model="demo",
        )

    async def start_device_login(self, ctx: OAuthContext) -> DeviceChallenge:
        return DeviceChallenge(
            verification_url="https://models.acme.example/activate",
            user_code="DEMO-1234", expires_in=60, poll_interval=2, state={},
        )

    async def poll_device_login(
        self, ctx: OAuthContext, challenge: DeviceChallenge
    ) -> AuthorizedAccount | None:
        return AuthorizedAccount(
            upstream_account_id="demo-user", credentials={"access_token": "demo-token"}
        )

    async def refresh_credentials(
        self, ctx: OAuthContext, current: AuthorizedAccount
    ) -> AuthorizedAccount:
        return current

    def build_model(self, ctx: BuildModelContext) -> TestModel:
        return TestModel(custom_output_text="Hello from Acme")
```

Choisissez un mode d’enregistrement. Pour distribuer le plugin, ajoutez cette entrée au fichier `pyproject.toml` du paquet, installez-le aux côtés de Harness UI et redémarrez toute instance ouverte :

```toml
[project.entry-points."a13n_harness_ui.model_providers"]
acme-cloud = "acme_provider:AcmeProvider"
```

```bash
uv tool install a13n-harness-ui --with acme-provider
a13n-harness-ui extensions
a13n-harness-ui login acme-cloud
a13n-harness-ui auth status acme-cloud
```

Dans une application intégrée, enregistrez directement la même classe :

```python
from a13n_harness_ui.app import HarnessUiIntegrations, open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings
from acme_provider import AcmeProvider

app_context = open_harness_ui_app(
    HarnessUiSettings(),
    integrations=HarnessUiIntegrations(model_providers=(AcmeProvider(),)),
)
```

Les deux modes d’enregistrement rendent Acme Cloud accessible dans l’assistant de configuration et dans **Settings → Models**. Le plugin exécute du Python de confiance dans le processus Harness UI. Gardez l’import, l’instanciation et les déclarations exempts d’entrées-sorties. Utilisez `configuration_model` pour les paramètres non secrets. Pour un callback via le navigateur ou collé manuellement, déclarez `LoopbackCallbackSpec` et construisez l’URL d’autorisation avec la redirection, le PKCE et l’état fournis.
