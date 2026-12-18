---
title: Testes de aplicações com Harness
sidebarTitle: Testes
description: Escreva testes unitários e de integração rápidos e determinísticos para agentes do Harness com FunctionModel, TestModel e três níveis de validação de ambientes.
---

Comece com três testes rápidos offline: retornar uma resposta, restaurar uma thread salva e consumir um fluxo de eventos. Depois, teste ferramentas, ambientes e plugins conforme a necessidade. Modelos determinísticos mantêm a suíte reproduzível sem depender de credenciais de rede.

## Escreva a suíte offline básica com `FunctionModel`

Instale as dependências de desenvolvimento (`uv sync --locked --package a13n-harness --group dev`), salve `test_agent.py` e execute `uv run python -m pytest -q test_agent.py`:

```python title="test_agent.py"
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent, HarnessState
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turns = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turns}"


def build_agent():
    return HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )


async def test_agent_returns_expected_output() -> None:
    result = await build_agent().run("First turn")
    assert result.output_or_raise() == "turn-1"
    assert result.state is not None


async def test_saved_state_resumes_a_rebuilt_agent(tmp_path: Path) -> None:
    first = await build_agent().run("First turn")
    assert first.state is not None
    checkpoint = tmp_path / "thread.json"
    checkpoint.write_text(first.state.model_dump_json(), encoding="utf-8")

    restored = HarnessState.model_validate_json(checkpoint.read_text(encoding="utf-8"))
    second = await build_agent().run("Second turn", previous_state=restored)

    assert second.output_or_raise() == "turn-2"
    assert second.thread_id == first.thread_id and second.run_id != first.run_id


async def test_stream_delivers_a_terminal_result() -> None:
    terminal = None
    async with build_agent().stream("First turn") as stream:
        async for item in stream:
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None and terminal.output_or_raise() == "turn-1"
```

Como as requisições do Harness ao modelo usam streaming, passe sempre `FunctionModel(stream_function=...)`, que produz partes de `str` ou `DeltaToolCalls` (veja [Ferramentas e dependências](tools-and-dependencies.md)). Teste também o fluxo real do Host para gravar e carregar checkpoints. Turnos cancelados ou com falha devem preservar o último checkpoint gravado. Verifique ainda se o consumidor pode sair antes do fim dentro de `async with executable.stream(...)`.

## Verifique capacidades, prefixos de prompts e vínculos

- **Estabilidade do prefixo do prompt:** quando uma capacidade transformar as mensagens do modelo, teste várias etapas (uma chamada de ferramenta seguida de uma resposta final). Confirme que a sequência de mensagens da primeira requisição corresponde ao prefixo de mesmo comprimento da segunda e que fica gravada no histórico canônico. Isso preserva o cache de prompts do provedor.
- **Definição e permissões da execução:** inclua as instruções e ferramentas estáticas na construção do executável e forneça as dependências específicas da requisição em um novo `RunBindings` (veja [Ferramentas e dependências](tools-and-dependencies.md#supply-a-live-application-dependency)). Verifique tanto o esquema visível para o modelo quanto os casos em que a política nega acesso.
- **Plugins instalados:** teste a descoberta de pontos de entrada em um ambiente virtual isolado, com seu pacote instalado (veja [`examples/plugins`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)).

## Teste ambientes em três níveis e mantenha um teste básico

Escolha o nível mais simples que verifica o contrato do ambiente:

| Nível                     | Configuração                                             | O que verificar                                                  |
| ------------------------- | -------------------------------------------------------- | ---------------------------------------------------------------- |
| Unitário                  | Interfaces ou dependências tipadas simuladas do ambiente | Argumentos, valores retornados, políticas e erros                |
| Integração local          | Direct Local com `tmp_path`                              | Operações reais com arquivos e processos e liberação de recursos |
| Integração com isolamento | Daemon Envd local (`make local-envd-test`)               | Negociação EIP, isolamento, ciclo de vida e recuperação          |

Mantenha separados da suíte offline padrão os testes do daemon e um teste básico opcional com um provedor real, que verifique esquemas de saída tipados e invariantes. Veja exemplos completos em [`examples/agent-app/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app/tests) e [`packages/a13n-harness/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/packages/a13n-harness/tests).
