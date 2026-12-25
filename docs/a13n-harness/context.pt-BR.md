---
title: Contexto e estado de trabalho
description: Injete contexto dinâmico da execução e do workspace, mantenha notas e listas de tarefas entre turnos e compacte históricos longos de conversa.
---

As capacidades de contexto enriquecem cada requisição ao modelo. O estado de trabalho mantém tarefas e notas estruturadas entre turnos, e a compactação mantém as conversas longas dentro da janela de contexto do modelo.

## Escolha o mecanismo adequado

| Necessidade                                               | Mecanismo                                                                |
| --------------------------------------------------------- | ------------------------------------------------------------------------ |
| Hora atual, consumo ou metadados da execução              | `RuntimeContextCapability`                                               |
| Estrutura do workspace ou `AGENTS.md` do projeto          | `WorkspaceOutlineCapability` e `FileContextCapability`                   |
| Tarefas e notas entre turnos                              | [Estado de trabalho](#working-state) (`WorkingStateCapability`)          |
| Histórico mais curto em threads de longa duração          | `CompactionCapability`, `HandoffCapability` ou `executable.compact(...)` |
| Recuperação após exceder o limite de contexto do provedor | Recuperação de contexto (habilitada por padrão)                          |
| Conhecimento durável compartilhado entre threads          | [Memória em arquivos ou registros](memory.md)                            |

## Injeção de contexto integrada e personalizada

Adicione as capacidades integradas de contexto do workspace em `HarnessBuilder` ou implemente `AbstractModelContextCapability`. Use `request.history.matches_latest(block)` para anexar blocos estáticos somente quando mudarem:

```python
from a13n_harness.capabilities import (
    FileContextCapability,
    RuntimeContextCapability,
    WorkspaceOutlineCapability,
)
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextPlacement,
    ModelContextProjection,
)


class WorkspaceGuide(AbstractModelContextCapability):
    async def wrap_model_context(self, ctx, request, handler):
        projection = await handler(request)
        block = ModelContextBlock(
            source_id="example.guide",
            key="workspace",
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content="Workspace guidance: run focused tests before committing.",
        )
        if request.history.matches_latest(block):
            return projection
        return ModelContextProjection(blocks=(*projection.blocks, block))
```

`FileContextCapability` carrega o `AGENTS.md` da raiz do workspace uma vez por execução lógica. Também identifica pontos de entrada `AGENTS.md` e `.agents/skills` nos subdiretórios imediatos.

## Estado de trabalho

`WorkingStateCapability` guarda notas estruturadas e listas de tarefas em `HarnessState`. Elas sobrevivem a turnos, checkpoints e compactações sem aumentar o histórico bruto de mensagens. Use [Memória](memory.md) para compartilhar informações entre threads independentes.

## Configuração de execução e regras de host

Passe `RunConfiguration` em `RunBindings` para compartilhar configurações de extensão e uma lista de hosts HTTP(S) permitidos entre ferramentas e plugins:

Os Runs do SDK usam `private_network_access="deny"` por padrão e só se conectam diretamente a endereços públicos. Para Ollama, um servidor de desenvolvimento ou um endpoint MCP local, passe `RunBindings(configuration=RunConfiguration(private_network_access="allow_local"))`. `allowed_hosts` se aplica de forma independente; endereços conhecidos de metadados de nuvem continuam bloqueados em conexões diretas.

### Regras de host e expressões regulares

`allowed_hosts=None` permite todos os hosts; um conjunto vazio bloqueia todos. Cada entrada deve corresponder ao nome completo e normalizado do host (`re.fullmatch`), como um nome exato ou um padrão `regex:`:

```python
from a13n_harness import RunBindings, RunConfiguration

configuration = RunConfiguration(
    allowed_hosts={
        "api.vendor.example",
        r"regex:(api|docs)\.example\.com",
        r"regex:(?:[a-z0-9-]+\.)*assets\.example\.com",
    },
    extensions={"example.reader": {"images": True}},
)
bindings = RunBindings.embedded(configuration=configuration)
```

## Filtros

Filtros de requisição transformam as chamadas ao modelo sem alterar o histórico salvo:

- **Filtro após inatividade:** após uma pausa, encurta strings muito grandes em resultados antigos de ferramentas já consumidos, com exceção de leituras de `SKILL.md`.
- **Filtro de preparação de imagens:** aplica os limites de `model_characteristics.image_input` (quantidade, proporção de retenção, máximo de bytes em base64 e política para GIFs).

## Compacte threads longas

Escolha entre compactação automática durante a execução, transferência de contexto solicitada pelo agente ou compactação iniciada pelo Host entre execuções:

```python
from a13n_harness.capabilities import (
    CompactionCapability,
    CompactionPolicy,
    HandoffCapability,
)

# 1. Automatic compaction during a Run (defaults to 90% of context_window_tokens):
compaction = CompactionCapability(CompactionPolicy(trigger_tokens=100_000))

# 2. Agent-called summarize tool:
handoff = HandoffCapability()

# 3. Host-triggered out-of-band compaction on a settled checkpoint between Runs:
# compacted = await executable.compact(previous_state=saved_state)
```

Para sugerir um resumo antes de uma nova tarefa, passe `RunBindings.embedded(task_summary_reminder="initial_input")`. O padrão de `HandoffConfiguration.new_task_summary_reminder_threshold` é `0.50` da janela de contexto do modelo. Defina `None` para desativar o lembrete inicial para aquele agente. `summary_reminder_tokens` controla separadamente os lembretes após resultados de ferramentas. `include_summary_reminder=False` desativa os dois tipos de lembrete.

Depois de resumir o histórico, o Harness preserva as notas e tarefas atuais no `HarnessState` compactado e emite `CompactionSummaryEvent`. Hosts que fazem compactação em segundo plano, fora da execução, também podem passar `compaction_result` junto com `previous_state` a `run()` ou `stream()`.
