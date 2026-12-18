---
title: Capacidades
description: Componha recursos modulares para agentes no Harness, como ferramentas de arquivos, busca na web, revisão de comandos, estado de trabalho, detecção de loops e capacidades personalizadas.
---

Uma **capacidade** acrescenta ao agente ferramentas, instruções, contexto, memória ou hooks de ciclo de vida. Componha as capacidades ao construir o executável e forneça os clientes específicos da requisição em `RunBindings`.

## Adicione uma capacidade personalizada

Salve como `capability_demo.py` e execute `uv run python capability_demo.py`:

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

## Fontes de composição

| Origem                       | Como adicionar                                                                   |
| ---------------------------- | -------------------------------------------------------------------------------- |
| Aplicação Python             | `HarnessBuilder.build(..., capabilities=...)`                                    |
| `AgentSpec` portável         | `AgentSpec.capabilities` (especificações serializadas de capacidades integradas) |
| Plugin do Harness habilitado | Retorne instâncias de `plugin.get_capabilities()`                                |
| MCP por execução             | `RunBindings.capabilities` (composição MCP)                                      |

Passe cada cliente (como `web`, `document_converter`, `skill_selection` e `task_state`) no campo tipado correspondente de `RunBindings`.

## Capacidades integradas

| Categoria                     | Capacidades                                                                     | Guia                                                  |
| ----------------------------- | ------------------------------------------------------------------------------- | ----------------------------------------------------- |
| Ambientes e arquivos          | `DynamicEnvironmentCapability`, `FileContextCapability`                         | [Ambientes](environments.md)                          |
| Contexto e estado de trabalho | `RuntimeContextCapability`, `WorkingStateCapability`, `CompactionCapability`    | [Contexto e estado de trabalho](context.md)           |
| Delegação e CodeAct           | `SubagentCapability`, `CodeActCapability`                                       | [Delegação e CodeAct](delegation-and-codeact.md)      |
| Skills e memória              | `SkillsCapability`, `FileMemoryCapability`, `RecordMemoryCapability`            | [Skills](skills.md), [Memória](memory.md)             |
| Web e MCP                     | `WebCapability`, `ToolSearchCapability`                                         | [MCP](mcp.md), [Busca de ferramentas](tool-search.md) |
| Segurança e controle          | `LoopDetectionCapability`, `ShellReviewCapability`, `UserInteractionCapability` | [Participação humana](human-in-the-loop.md)           |

## Detecte loops de ações repetidas

Adicione `LoopDetectionCapability` para detectar chamadas repetidas de ferramentas, resultados idênticos, padrões alternados ou texto repetido:

- `action="nudge"` (padrão): pede ao modelo que mude de estratégia.
- `action="error"`: encerra a execução com falha assim que detecta um loop.
- Para loops legítimos de consulta periódica, aumente os limites ou defina `repeated_call_threshold=None` / `repeated_result_threshold=None`.

## Reutilize a mídia original com o armazenamento de objetos

Conecte um armazenamento de objetos para guardar uma única vez resultados volumosos de ferramentas e mídia binária. Passe referências compactas entre turnos para evitar repetir payloads em base64 no histórico da conversa.

### Transporte por referência de objeto

Habilite o transporte por referência de objeto para ferramentas específicas com as regras de `object_ref_tools`, que aceitam nomes exatos ou o curinga `*`. Na execução, depois das verificações de permissão e aprovação, o Harness resolve as referências de volta para strings em base64. Assim, o histórico e os cartões de aprovação permanecem compactos.

Para configurar o Host, veja [Harness UI](../a13n-harness-ui/configuration.md#object-store) e [Service](../a13n-service/agent-configuration.md#reuse-media-between-tools).
