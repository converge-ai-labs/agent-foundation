---
title: MCP e ACP para agentes em produção
description: Conecte um servidor MCP em Python via stdio ou Streamable HTTP, rastreie nomes de ferramentas e credenciais OAuth e hospede um agente de programação com o Agent Client Protocol.
date: '2026-12-18'
authors: [a13n team]
---

Um desenvolvedor pede a um agente de programação que explique por que um build falhou. O agente precisa do log do build, da árvore de código-fonte e de uma forma de executar um teste. Você quer trocar de agente no mês que vem sem precisar reemitir as credenciais do sistema de build para cada CLI. Onde implementar a integração?

Exponha a consulta de builds por meio de um servidor **Model Context Protocol (MCP)**. Deixe o host se conectar ao agente de programação pelo **Agent Client Protocol (ACP)**. A diferença está em quem decide o próximo passo. Uma ferramenta MCP atende a uma solicitação específica. Um agente ACP recebe um prompt, escolhe os próximos passos e informa o progresso ao cliente. O mesmo processo pode atuar como agente ACP e cliente MCP.

## Comece com uma chamada de ferramenta que você possa observar

Um servidor MCP pode expor ferramentas para executar operações e recursos para o cliente ler dados por URI. Um relatório de testes com URI conhecida se encaixa no modelo de recursos. Já a busca pelo relatório de um commit específico exige um argumento e rende uma boa ferramenta. Veja quais interfaces o cliente expõe ao modelo: um host que faz a ponte com ferramentas do tipo função precisa de uma função de consulta que possa chamar.

Veja um servidor MCP simples em Python. Os dados de teste incluem dois builds para você conferir se o cliente enviou o commit certo, mesmo que o mesmo usuário possa ver os dois.

```python title="builds.py"
from fastmcp import FastMCP

server = FastMCP("builds")
reports = {"c17": "build 81: passed", "c18": "build 82: test_export failed"}


@server.tool
def search(commit: str) -> str:
    """Find the build report for an exact commit identifier."""
    return reports.get(commit, "No matching build")


if __name__ == "__main__":
    server.run(transport="stdio", show_banner=False)
```

Com o FastMCP instalado, configure o [cliente MCP do Harness UI](/docs/a13n-harness-ui/mcp/) para iniciar o script. Use caminhos absolutos para o interpretador desse ambiente e para o arquivo salvo. O host inicia o subprocesso e troca mensagens do protocolo pela entrada e pela saída padrão.

```yaml title="mcp/builds.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-builds
name: Build reports
transport:
  command: /absolute/path/to/python
  arguments: [/absolute/path/to/builds.py]
expose_roots: false
tools: [search]
```

Selecione `mcp-builds` nas configurações da conversa. Peça o build de `c18` e inspecione a chamada da ferramenta e o resultado. O que importa é confirmar que a entrada foi `c18` e a resposta foi `build 82: test_export failed`. Peça também um commit desconhecido. Se o modelo usar o build mais recente no lugar do que não encontrou, pode dar um diagnóstico plausível para o código errado.

## Acompanhe o nome da descoberta ao encaminhamento da chamada

Agora conecte um sistema de acompanhamento de issues. Os dois servidores publicam `search`. Na etapa de descoberta, o cliente pode listar as ferramentas de cada servidor com `tools/list`. O host precisa distinguir os dois nomes idênticos para que a escolha seja clara e encaminhar `tools/call` ao servidor certo.

No exemplo acima, o Harness UI usa estes nomes em pontos diferentes:

| Onde configurar a ferramenta          | Nome                    | O que seleciona                              |
| ------------------------------------- | ----------------------- | -------------------------------------------- |
| `tools` do servidor                   | `search`                | O nome original no servidor de builds        |
| `tools` do agente, com prefixo padrão | `builds_search`         | O nome apresentado ao modelo                 |
| Regra de permissão da ferramenta      | `mcp/mcp-builds/search` | O servidor e a operação que a regra autoriza |

Personalizar `tool_prefix` muda o nome que o modelo vê. Um grupo do Tool Search chamado `builds` substitui o prefixo automático. A lista de ferramentas permitidas do agente passa a usar `builds__search`. Se uma ferramenta sumir após o reagrupamento, compare a lista do servidor, a lista de ferramentas permitidas do agente e a regra de permissão, nessa ordem. O prefixo elimina a ambiguidade. As permissões determinam se a chamada pode prosseguir.

## Migre a conexão para Streamable HTTP

Quando vários hosts precisarem do mesmo índice de builds, ofereça a consulta em um endpoint MCP remoto via Streamable HTTP. Quem opera o servidor passa a cuidar do processo e do acesso dele aos dados de build. O host cuida da conexão do cliente. Em um aplicativo que incorpora o [Harness](/docs/a13n-harness/), a declaração em Python a seguir seleciona `search` em um endpoint existente:

```python
from a13n_harness import AgentSpec

spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "id": "builds",
            "url": "https://builds.example.com/mcp",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

Aqui, `local` indica **quem faz a chamada**. O Harness executa o cliente localmente e envia a solicitação a um servidor remoto. Se a identidade variar a cada execução, o [ContextualMCP](/docs/a13n-harness/mcp/) pode gerar cabeçalhos a partir do contexto ativo. Reutilize um cliente aberto apenas entre execuções com a mesma identidade e os mesmos cabeçalhos. Teste duas contas com um build que só uma delas pode ler. Faça as solicitações nas duas ordens possíveis. Assim você detecta se o cache do cliente usa apenas a URL como chave.

### Separe os dois sentidos da comunicação MCP no Service

Para um agente que roda no [Service](/docs/a13n-service/), registre o servidor de builds como uma [conexão de saída](/docs/a13n-service/tools/). Conforme o suporte do servidor, escolha o fluxo OAuth de código de autorização para obter consentimento pelo navegador ou o de credenciais do cliente para acesso entre máquinas. O Service criptografa as credenciais e os tokens da conexão. Use `mcp_headers` para metadados não sigilosos associados à thread. Vincule a conexão via `connection_tools`, defina as permissões e ative `tool_search` se o agente precisar carregar schemas sob demanda.

No sentido inverso, o cliente MCP de um operador pode consultar o [próprio Service](/docs/a13n-service/mcp/) em `/api/v1/mcp/` com uma chave de API do workspace. Essa chave autoriza operações no Service. A autorização OAuth da conexão de builds dá acesso ao sistema de build. Trocar a chave do workspace não resolve o problema de uma autorização expirada no sistema de build.

## Deixe o agente de programação conduzir a investigação

No [Harness UI](/docs/a13n-harness-ui/), adicione um [agente ACP externo](/docs/a13n-harness-ui/agents-and-subagents/). O Harness UI atua como cliente: abre uma sessão, envia o prompt e exibe as atualizações. O runtime externo pode decidir comparar `c17` com `c18`, examinar o diff e ajustar o comando para rodar só os testes relevantes. Se um editor iniciar `a13n-harness-ui acp`, [os papéis se invertem](/docs/a13n-harness-ui/agent-client-protocol/): o editor é o cliente e o Harness UI disponibiliza o agente.

Os dois protocolos se encontram na ponte MCP `harness-host`. Durante a configuração da sessão, o agente externo pode descobrir as ferramentas que o host preparou. Uma chamada pela ponte exige um prompt ativo. O host verifica se a ferramenta está disponível na execução atual e solicita as aprovações necessárias antes de executá-la. Por isso, um catálogo salvo em cache durante a configuração pode conter o nome de uma ferramenta que a próxima execução não poderá chamar.

Há um segundo caminho a considerar. Um executável ACP iniciado localmente roda no host em modo Full Control e herda o ambiente dele, exceto as variáveis privadas da ponte. Uma CLI com shell ou credenciais próprias pode agir fora da ponte. Rode apenas executáveis confiáveis nesse host, mantenha os segredos do sistema de build fora do ambiente herdado e confira [onde os comandos de fato são executados](/blog/pt-BR/where-agents-run-their-commands/) antes de conceder acesso.

## Teste os limites da integração mudando um lado de cada vez

Mantenha o servidor de builds e troque de agente de programação. Peça aos dois que diagnostiquem a falha de `c18`. Compare o commit passado como argumento, a identidade de quem fez a chamada e o ID do build retornado. Os agentes podem escolher sequências de testes diferentes. Em seguida, mantenha o mesmo agente e revogue o acesso ao build. Verifique se a próxima consulta com essa identidade falha e se o agente informa quais evidências faltam. Esses dois testes mostram quais partes da investigação você pode mudar de forma independente.

[Como escolher entre MCP, Agent Skills e ACP (em inglês)](/blog/mcp-vs-skills-vs-acp/) compara as fronteiras dos dois protocolos com o procedimento definido em `SKILL.md`.
