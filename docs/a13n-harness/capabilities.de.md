---
title: Capabilities
description: Kombiniere modulare Agent-Funktionen in Harness, darunter Datei-Tools, Websuche, Shell-Prüfung, Arbeitszustand, Schleifenerkennung und eigene Capabilities.
---

Eine **Capability** erweitert einen Agent um Tools, Anweisungen, Kontext, Speicher oder Lebenszyklus-Hooks. Kombiniere Capabilities beim Erstellen des Executables und übergib anfragebezogene Clients über `RunBindings`.

## Eigene Capability hinzufügen

Speichere das Beispiel als `capability_demo.py` und führe `uv run python capability_demo.py` aus:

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

## Quellen für Capabilities

| Quelle                     | Anbindung                                                                             |
| -------------------------- | ------------------------------------------------------------------------------------- |
| Python-Anwendung           | `HarnessBuilder.build(..., capabilities=...)`                                         |
| Portables `AgentSpec`      | `AgentSpec.capabilities` (serialisierte Spezifikationen für integrierte Capabilities) |
| Aktiviertes Harness-Plugin | Gib Instanzen aus `plugin.get_capabilities()` zurück.                                 |
| MCP pro Run                | `RunBindings.capabilities` (MCP-Komposition)                                          |

Übergib Clients für einzelne Funktionen wie `web`, `document_converter`, `skill_selection` und `task_state` über ihre eigenen typisierten `RunBindings`-Felder.

## Integrierte Capabilities

| Kategorie                         | Capabilities                                                                    | Anleitung                                           |
| --------------------------------- | ------------------------------------------------------------------------------- | --------------------------------------------------- |
| Ausführungsumgebungen und Dateien | `DynamicEnvironmentCapability`, `FileContextCapability`                         | [Ausführungsumgebungen](environments.md)            |
| Kontext und Arbeitszustand        | `RuntimeContextCapability`, `WorkingStateCapability`, `CompactionCapability`    | [Kontext und Arbeitszustand](context.md)            |
| Delegation und CodeAct            | `SubagentCapability`, `CodeActCapability`                                       | [Delegation und CodeAct](delegation-and-codeact.md) |
| Skills und Speicher               | `SkillsCapability`, `FileMemoryCapability`, `RecordMemoryCapability`            | [Skills](skills.md), [Speicher](memory.md)          |
| Web und MCP                       | `WebCapability`, `ToolSearchCapability`                                         | [MCP](mcp.md), [Tool-Suche](tool-search.md)         |
| Sicherheit und Steuerung          | `LoopDetectionCapability`, `ShellReviewCapability`, `UserInteractionCapability` | [Menschliche Freigaben](human-in-the-loop.md)       |

## Sich wiederholende Aktionen erkennen

Füge `LoopDetectionCapability` hinzu, um wiederholte Tool-Aufrufe, identische Ergebnisse, wechselnde Muster oder wiederholte Texte zu erkennen:

- `action="nudge"` (Standard): Fordert das Model auf, anders vorzugehen.
- `action="error"`: Beendet den Run bei erkannter Schleife sofort mit einem Fehler.
- Erhöhe für legitime Polling-Schleifen die Schwellenwerte oder setze `repeated_call_threshold=None` bzw. `repeated_result_threshold=None`.

## Originalmedien mit Object Store wiederverwenden

Binde einen Object Store an, um große Tool-Ausgaben und binäre Medien einmalig zu erfassen. Übergib zwischen Turns kompakte Referenzen, damit sich Base64-Payloads nicht im Gesprächsverlauf wiederholen.

### Object Reference Transport

Aktiviere Object Reference Transport für bestimmte Tools über die Auswahlregeln von `object_ref_tools` (exakte Tool-Namen oder `*` als Platzhalter). Nach Rechte- und Freigabeprüfung löst Harness Objektreferenzen erst zur Ausführungszeit wieder in Base64-Strings auf. So bleiben Verlauf und Freigabekarten kompakt.

Die Host-Konfiguration findest du unter [Harness UI](../a13n-harness-ui/configuration.md#object-store) und [Service](../a13n-service/agent-configuration.md#reuse-media-between-tools).
