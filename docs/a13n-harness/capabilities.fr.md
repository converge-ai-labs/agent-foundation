---
title: Fonctionnalités modulaires
description: Assemblez les fonctionnalités d’un agent Harness, des outils de fichiers et de recherche web à la revue shell, à l’état de travail et à la détection des boucles, ou créez vos propres Capabilities.
---

Une **Capability** ajoute une fonctionnalité à un Agent : outils, consignes, contexte, mémoire ou points d’extension du cycle de vie. Assemblez ces fonctionnalités à la construction de l’exécutable, puis fournissez les clients propres à chaque requête via `RunBindings`.

## Ajouter une fonctionnalité personnalisée

Enregistrez l’exemple dans `capability_demo.py`, puis lancez `uv run python capability_demo.py` :

```python title="capability_demo.py"
import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

from a13n_harness import AgentContext, AgentSpec, HarnessBuilder, RunBindings
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


@dataclass(kw_only=True)
class PolicyInstructionsCapability(AbstractCapability[AgentContext]):
    instructions: str
    id: str | None = "policy-instructions"

    @classmethod
    def get_serialization_name(cls) -> str:
        return "policy_instructions"

    def get_instructions(self) -> str:
        return self.instructions


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del messages, info
    yield "Capability instructions received."


executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=respond),
    capabilities=(PolicyInstructionsCapability(instructions="Explain assumptions."),),
)


async def main() -> None:
    result = await executable.run("Check the setup.", bindings=RunBindings.embedded())
    print(result.output_or_raise())


asyncio.run(main())
```

## Sources de composition

| Source                   | Comment l’intégrer                                                               |
| ------------------------ | -------------------------------------------------------------------------------- |
| Application Python       | `HarnessBuilder.build(..., capabilities=...)`                                    |
| `AgentSpec` portable     | `AgentSpec.capabilities` (définitions sérialisées des fonctionnalités intégrées) |
| Plugin Harness activé    | Renvoyez les instances depuis `plugin.get_capabilities()`                        |
| MCP propre à l’exécution | `RunBindings.capabilities` (composition MCP)                                     |

Passez les clients des fonctionnalités, comme `web`, `document_converter`, `skill_selection` et `task_state`, dans les champs typés correspondants de `RunBindings`.

## Fonctionnalités intégrées

| Catégorie                   | Capabilities                                                                    | Guide                                               |
| --------------------------- | ------------------------------------------------------------------------------- | --------------------------------------------------- |
| Environnements et fichiers  | `DynamicEnvironmentCapability`, `FileContextCapability`                         | [Environnements](environments.md)                   |
| Contexte et état de travail | `RuntimeContextCapability`, `WorkingStateCapability`, `CompactionCapability`    | [Contexte et état de travail](context.md)           |
| Délégation et CodeAct       | `SubagentCapability`, `CodeActCapability`                                       | [Délégation et CodeAct](delegation-and-codeact.md)  |
| Compétences et mémoire      | `SkillsCapability`, `FileMemoryCapability`, `RecordMemoryCapability`            | [Compétences](skills.md), [Mémoire](memory.md)      |
| Web et MCP                  | `WebCapability`, `ToolSearchCapability`                                         | [MCP](mcp.md), [Recherche d’outils](tool-search.md) |
| Sécurité et contrôle        | `LoopDetectionCapability`, `ShellReviewCapability`, `UserInteractionCapability` | [Intervention humaine](human-in-the-loop.md)        |

## Détecter les boucles d’actions répétées

Ajoutez `LoopDetectionCapability` pour repérer les appels d’outils répétés, les résultats identiques, les alternances ou les répétitions de texte :

- `action="nudge"` (par défaut) : demande au modèle de changer d’approche.
- `action="error"` : fait immédiatement échouer l’exécution si une boucle est détectée.
- Pour les boucles d’interrogation légitimes, relevez les seuils ou définissez `repeated_call_threshold=None` ou `repeated_result_threshold=None`.

## Réutiliser les médias originaux depuis un stockage d’objets

Connectez un stockage d’objets pour capturer une seule fois les résultats d’outils volumineux et les médias binaires. Passez ensuite des références compactes d’un tour à l’autre pour éviter de dupliquer les données base64 dans l’historique du fil.

### Transport par référence d’objet

Activez le transport par référence d’objet pour certains outils avec les règles `object_ref_tools` (noms exacts ou motif générique `*`). À l’exécution, Harness reconvertit les références en chaînes base64 après vérification des permissions et des approbations. L’historique et les cartes d’approbation restent ainsi légers.

Pour la configuration de l’hôte, consultez [Harness UI](../a13n-harness-ui/configuration.md#object-store) et [Service](../a13n-service/agent-configuration.md#reuse-media-between-tools).
