---
title: Ferramentas e conexões
description: Anexe recursos integrados, conecte servidores remotos de Model Context Protocol (MCP), configure autorização OAuth e habilite descoberta dinâmica de ferramentas.
---

Os agentes no Service interagem com ambientes, a web e sistemas externos por meio de **conjuntos de ferramentas integrados** (`built-in toolsets`), **ferramentas de plataforma** e **Conexões** (servidores MCP remotos e conectores SaaS da Composio).

## Conjuntos de ferramentas integrados

Inspecione os conjuntos de ferramentas e esquemas disponíveis via `GET /api/v1/toolsets` e habilite-os por revisão de agente:

| Conjunto   | Capacidade                                                             | Pré-requisito                                                |
| ---------- | ---------------------------------------------------------------------- | ------------------------------------------------------------ |
| `files`    | Inspecionar, buscar, ler e editar arquivos do workspace                | [Ambiente](environments.md) montado (ativo por padrão)       |
| `shell`    | Executar comandos e gerenciar processos                                | [Ambiente](environments.md) montado (ativo por padrão)       |
| `computer` | Captura de tela do desktop, ponteiro/teclado e acessibilidade          | Template de sandbox com suporte a desktop                    |
| `web`      | `search`, `scrape`, `fetch` e `download`                               | Provedor nativo do modelo ou provedor Web para search/scrape |
| `memory`   | Ler e atualizar Memory Spaces anexados                                 | [Memória](memory.md) anexada                                 |
| `assets`   | Publicar arquivos do ambiente no repositório de assets do workspace    | Habilitado na revisão do agente                              |
| `browser`  | Automatizar um [Navegador](browsers.md) Chromium gerenciado ou anexado | Vínculo de navegador na thread                               |

## Ferramentas de plataforma

Habilite grupos granulares de plataforma em **Tools → Platform tools** (`agents`, `models`, `connections`, `skills`, `environment_templates`, `schedules`, `providers`, `execution`) para que um agente possa inspecionar ou gerenciar recursos do workspace dentro das permissões do chamador (leituras usam `allow` por padrão; alterações solicitam aprovação).

Em **Advanced → Tool availability**, **Platform tools** controla a descoberta para todos os conjuntos de ferramentas de plataforma selecionados. Com **Discover tools on demand → Group by source**, cada conjunto com ferramentas habilitadas recebe seu próprio grupo de descoberta. Escolha **Custom groups** para combinar conjuntos relacionados, como Agents e Models. Na API, defina `tool_search.groups.<name>.platform_groups` com as chaves dos conjuntos, como `["agents", "models"]`.

O Agent Composer integrado usa **Group by source** para que as definições das ferramentas de plataforma sejam carregadas sob demanda. Em um workspace existente, selecione a revisão candidata do Composer como padrão para adotar essa configuração.

## Busca e raspagem na web

Configure uma lista ordenada de `backends` para `search` e `scrape` no conjunto `web` do agente. Coloque `"native"` primeiro para priorizar o provedor do modelo (o acesso ao vivo à web usa `true` por padrão; defina `native.external_web_access: false` para restringir a resultados em cache) e adicione IDs de provedores Web registrados em **Providers → Add provider** (Tavily, Brave Search, Firecrawl, Exa etc.) para execução no Host ou fallback:

```json
{
  "toolsets": {
    "web": {
      "enabled": true,
      "tools": {
        "search": {
          "enabled": true,
          "config": {"backends": ["native", "wprov_search_123"], "max_results": 5}
        },
        "fetch": {"enabled": true}
      }
    }
  }
}
```

## Conexões

Registre servidores MCP Streamable HTTP remotos compartilhados ou conectores SaaS em **Connections → New connection** ou via `POST /api/v1/connections` (exige `write`; usar uma conexão exige `run`):

```json
{
  "type": "mcp",
  "name": "Internal Knowledge Base",
  "auth": "bearer",
  "config": {
    "url": "https://mcp.internal.corp/v1",
    "tools": ["query_handbook", "search_docs"]
  },
  "credential": {"token": "secret_mcp_token_xyz"}
}
```

- Escolha **Archive** no menu de uma Conexão para ocultá-la da lista padrão e das opções para novos Agentes. Agentes existentes e inscrições de eventos continuam podendo utilizá-la. Selecione **Status → Archived** para encontrá-la e **Unarchive** para exibi-la novamente.
- **Modos de autenticação:** `none`, `bearer`, `headers` ou `oauth` (fluxo de navegador `authorization_code` ou `client_credentials` M2M, com renovação automática de token). Teste a saúde via `POST /api/v1/connections/{id}/test` e inspecione os esquemas via `GET /api/v1/connections/{id}/tools`.
- **Instruções do servidor:** defina `config.authority` na API ou escolha **Server instructions** no Console em **New connection** ou **Details**. `operator` (System, o padrão) aplica instruções de sistema para conexões diretas; `user` passa contexto em nível de usuário, e `none` passa dados de referência sem autoridade de instrução. Grupos adiados de Tool Search recebem o texto de `operator` nos resultados de descoberta. Alterar essa configuração preserva credenciais e permissões das ferramentas. Com `user` ou `none`, o modelo lê o catálogo de ferramentas como dados e chama as ferramentas por um gateway local de definições (Definition Gate). A ferramenta de destino mantém sua identidade e suas permissões. O MCP nativo do provedor, os grupos explícitos de Proxy Tool Search e as sessões Live exigem `operator`. Cada chamada bem-sucedida pelo gateway consome duas unidades de `tool_calls_limit`. A aprovação não permite alterar os argumentos originais.
- **Vincular a um agente:** adicione entradas em `connection_tools` com a `permission` padrão (`"ask"`, `"allow"`, `"deny"`) e substituições por ferramenta em `permissions`. Passe cabeçalhos não secretos por sessão via `mcp_headers`. Desabilitar uma conexão bloqueia imediatamente chamadas subsequentes.
- **Descoberta de ferramentas para catálogos grandes:** configure `tool_search` no agente (`{"mode": "native", "sources": {}}` ou `groups` por domínio mapeando `connections` e `capabilities`) para carregar esquemas de ferramentas sob demanda. Consulte [Incorporar MCP Apps](mcp-apps.md) para interfaces interativas de ferramentas. No modo automático, o Proxy Tool Search deixa essas conexões fora dos grupos e mantém os prefixos habituais das ferramentas.

### Conexões Composio

Adicione um provedor de conector `composio` nas configurações do workspace, crie uma Conexão para o aplicativo SaaS desejado (Jira, Slack, GitHub, Google Drive etc.), conclua o OAuth hospedado no navegador e anexe-a em `connection_tools`.

### Sugestões de servidores MCP

Veja exemplos no [diretório de integrações](https://a13n.dev/integrations/) ou siga o [guia do GitHub MCP](https://a13n.dev/integrations/github/) para configurar um token Bearer e verificar o acesso de leitura a um pull request (ambos em inglês).

Operadores podem pré-popular endpoints MCP recomendados no Console via `service.toml`:

```toml title="service.toml"
[[providers.mcp_servers]]
key = "internal-handbook"
name = "Enterprise Handbook"
description = "Internal company wiki and documentation search"
url = "https://mcp.internal.corp/handbook"
auth = "oauth"
```

## Chamar uma ferramenta a partir de um backend

No Console, abra **Workspace settings → Service accounts**, selecione a conta e use **Connection access** para marcar as conexões de que a aplicação precisa. A lista exibe conexões conectadas, habilitadas e não arquivadas. Use o ID, o horário de criação ou o link **Details** para diferenciar conexões com o mesmo nome. A alteração entra em vigor imediatamente e cobre todas as ferramentas expostas pela conexão, incluindo ferramentas de escrita. Desmarque uma caixa para revogar o acesso direto. Concessões existentes da implantação para ferramentas individuais aparecem como **Configured tools only** e mantêm seu escopo original até que você altere a conexão.

Use a chave de API de workspace da conta. Ela precisa da permissão `run` e a conexão deve expor a ferramenta. Chame `POST /api/v1/connections/{connection_id}/tools/{tool_name}/execute` com um corpo JSON como `{"arguments":{"project_id":"123"}}`. O Control fornece as credenciais do serviço de destino.

Cada requisição executa uma vez e retorna um ID de chamada e um status. Respostas bem-sucedidas da Composio trazem o resultado do provedor em `result.data`; resultados estruturados e blocos de conteúdo MCP ficam em `result.data` e `result.content`. Resultados acima de 8 MiB retornam `result_too_large`. Use o ID da chamada para localizar o log de execução. O Control registra identificadores, nome da ferramenta, status e motivo; argumentos e resultados são excluídos. Enviar a requisição novamente inicia uma nova chamada. Verifique o sistema externo após uma escrita incerta antes de emitir outra.
