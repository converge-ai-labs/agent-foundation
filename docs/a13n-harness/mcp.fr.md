---
title: Outils MCP
description: Connectez des serveurs Model Context Protocol (MCP) aux agents Harness, réutilisez les clients FastMCP gérés par l’hôte et injectez des en-têtes d’identité propres à chaque exécution avec ContextualMCP.
---

Connectez un agent à des outils externes au moyen d’une capacité MCP :

| Besoin                                                                                            | Capacité ou utilitaire                                  |
| ------------------------------------------------------------------------------------------------- | ------------------------------------------------------- |
| URL fixe, commande stdio, serveur dans le même processus ou `MCPToolset`                          | `pydantic_ai.capabilities.MCP`                          |
| Serveur HTTP(S) qui requiert des en-têtes d’identité ou de métadonnées propres à chaque exécution | `a13n_harness.mcp.ContextualMCP`                        |
| Nombre limité de tentatives au démarrage ou serveurs facultatifs (`on_error="skip"`)              | `a13n_harness.mcp.MCPServer`                            |
| Configuration YAML prête à l’emploi dans l’atelier interactif                                     | [Serveurs MCP de Harness UI](../a13n-harness-ui/mcp.md) |

## Réutiliser un client FastMCP géré par l’hôte

Ouvrez un `Client` dans un gestionnaire de contexte et gardez-le ouvert pour plusieurs exécutions. À chaque exécution, transmettez une nouvelle projection `MCPToolset` via `RunBindings` :

```python title="mcp_demo.py"
import asyncio
from fastmcp import Client, FastMCP
from pydantic_ai.capabilities import MCP
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings

server = FastMCP("calculator")


@server.tool
def add(a: int, b: int) -> int:
    return a + b


async def respond(messages, info: AgentInfo):
    if isinstance(messages[-1], ModelRequest):
        for part in messages[-1].parts:
            if isinstance(part, ToolReturnPart):
                yield f"Result: {part.content}"
                return
    yield {0: DeltaToolCall(name=info.function_tools[0].name, json_args='{"a": 3, "b": 5}')}


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=respond)
    )
    async with Client(server, mode="auto") as client:
        for prompt in ("Add 3 and 5", "Add them again"):
            projection = MCPToolset(client, id="calculator")
            bindings = RunBindings.embedded(capabilities=(MCP(id="calculator", local=projection),))
            result = await executable.run(prompt, bindings=bindings)
            print(result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

Réservez chaque client partagé à une seule identité et à un seul jeu d’en-têtes. Les points de contrôle conservent uniquement l’historique de la conversation : fournissez les connexions MCP actives à chaque exécution.

## Configuration déclarative de `MCP` et modes d’exécution

Déclarez un serveur à URL fixe dans `AgentSpec`, ou passez `MCP(...)` à `HarnessBuilder().build(..., capabilities=...)` :

```python
from a13n_harness import AgentSpec

agent_spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "url": "https://mcp.example.com/mcp",
            "id": "knowledge",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

| Mode             | Paramètres                 | Comportement                                                                      |
| ---------------- | -------------------------- | --------------------------------------------------------------------------------- |
| Local par défaut | `native=False, local=None` | Harness effectue les appels MCP localement via HTTP ou stdio                      |
| Local uniquement | `native=False, local=True` | Impose l’exécution locale, nécessaire aux vérifications `allowed_hosts`           |
| Automatique      | `native=True, local=None`  | Privilégie le MCP natif du fournisseur, avec repli sur le mode local              |
| Natif uniquement | `native=True, local=False` | Confie obligatoirement au fournisseur du modèle les appels au serveur MCP distant |

## Injecter des en-têtes par exécution avec `ContextualMCP`

Utilisez `ContextualMCP` lorsqu’un serveur HTTP(S) a besoin d’en-têtes issus de l’`AgentContext` ou de l’`AgentIdentityRef` de l’exécution en cours :

```python
from a13n_harness.mcp import (
    ContextualMCP,
    MCPContextHeaderBinding,
    MCPContextHeaders,
    MCPContextHeadersConfig,
)

mcp = ContextualMCP(
    "https://mcp.example.com/mcp",
    id="knowledge",
    native=False,
    local=True,
    headers={"X-Application": "support"},
    headers_factory=MCPContextHeaders(
        MCPContextHeadersConfig(
            headers={
                "X-Run-ID": MCPContextHeaderBinding("context.run_id"),
                "X-Thread-ID": MCPContextHeaderBinding("context.thread_id"),
                "X-User-ID": MCPContextHeaderBinding("identity.user_id"),
                "X-Request-Context": MCPContextHeaderBinding(
                    "context.metadata.request_context", required=False
                ),
            }
        )
    ),
)
```

Sélecteurs déclaratifs pris en charge : `identity.issuer`, `identity.subject`, `identity.<claim>`, `instance.agent_instance_id`, `instance.parent_agent_instance_id`, `instance.delegation_id`, `instance.actor`, `context.run_id`, `context.thread_id` et `context.metadata.<top-level-key>`. Les valeurs autres que les chaînes sont sérialisées en JSON compact, avec les clés triées.

Pour une logique personnalisée (par exemple pour récupérer de façon asynchrone le tenant ou un jeton de courte durée), passez à `headers_factory=` une fonction synchrone ou asynchrone de signature `(context: AgentContext) -> Mapping[str, str]`.

Pour annoncer des répertoires depuis le processus Harness, passez à `roots=` une liste d’URI `file://` ou un gestionnaire FastMCP Roots. La valeur par défaut (`None`) laisse Roots désactivé. Seul le client MCP local reçoit ces chemins ; le MCP natif du fournisseur n’y a pas accès.

## Isolation au démarrage et grands catalogues d’outils

- **Serveurs facultatifs et nouvelles tentatives d’initialisation :** encapsulez l’initialisation dans `MCPServer(id=..., prepare=..., on_error="skip")` avec `InitializationRetryClient`. Le client réessaie jusqu’à trois fois en cas d’erreur d’initialisation transitoire, avec des délais de 1 s et 2 s. Avec `skip`, seul le serveur en échec est écarté de l’exécution ; les autres outils restent actifs. Définissez `defer_loading=True` sur `MCPServer` pour laisser le modèle charger les outils du serveur à la demande via `load_capability`.
- **Recherche d’outils :** si un serveur propose de nombreux outils, passez directement l’instance locale `MCP` ou `ContextualMCP` comme [source de `ToolSearchGroup`](tool-search.md#group-a-run-bound-mcp-capability) (`native=False, local=True`). Les schémas se chargent à la demande et les en-têtes restent propres à chaque exécution.

## Autorité des instructions du serveur

Appelez `.with_authority("operator")`, `.with_authority("user")` ou `.with_authority("none")` sur une capacité `MCP`, `ContextualMCP` ou `MCPServer` avant de l’ajouter à l’agent. Par exemple, utilisez `MCP(...).with_authority("none")` pour transmettre le texte d’initialisation d’un serveur comme donnée de référence.

| Autorité                | Traitement des instructions du serveur par le modèle                                                                                       |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `operator` (par défaut) | Instructions système pour les connexions directes ; données renvoyées par la découverte pour les groupes Tool Search à chargement différé. |
| `user`                  | Contexte de niveau utilisateur, moins prioritaire que les instructions système.                                                            |
| `none`                  | Données de référence sans autorité d’instruction.                                                                                          |

Avec `user` ou `none`, le modèle lit le catalogue d’outils comme des données et appelle les outils via une passerelle de définitions locale (Definition Gate). L’outil cible conserve son identité et ses autorisations. Le MCP natif du fournisseur, les groupes explicites de Proxy Tool Search et les sessions Live exigent `operator`. Chaque appel réussi via la passerelle compte pour deux unités dans `tool_calls_limit`. L’approbation ne permet pas de modifier les arguments d’origine.
