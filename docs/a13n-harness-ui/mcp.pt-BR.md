---
title: Servidores MCP
description: Conecte servidores MCP via stdio e Streamable HTTP no Harness UI, configure o OAuth DCR e os filtros de ferramentas e gerencie as conexões do Host e as solicitações de dados ao usuário.
---

Conecte servidores do Model Context Protocol (MCP) em três etapas: registre o servidor em um arquivo `mcp/*.yaml` ao lado do arquivo de configuração principal `a13n-harness-ui.yaml` (ou em **Configurações → Conexões → MCP**), selecione o servidor em um Agente ou Projeto e valide a configuração com `a13n-harness-ui config validate`.

## Adicionar um servidor MCP

Salve em `mcp/` a configuração de transporte remoto via **Streamable HTTP** ou de transporte local por **comando stdio**:

Encontre exemplos de YAML prontos para copiar no [diretório de integrações](https://a13n.dev/integrations/). O [guia do GitHub MCP](https://a13n.dev/integrations/github/) inclui um exemplo de token Bearer e uma verificação somente leitura (ambos em inglês).

```yaml title="mcp/docs.yaml — Streamable HTTP server"
schema_version: "2"
kind: mcp_server
id: mcp-docs
name: Documentation service
transport:
  url: https://mcp.example.com/mcp
  init_timeout_seconds: 20
  headers:
    Authorization:
      env: DOCS_MCP_AUTHORIZATION
```

```yaml title="mcp/local.yaml — stdio command server"
schema_version: "2"
kind: mcp_server
id: mcp-local
name: Local tools
transport:
  command: /absolute/path/to/mcp-server
  arguments: ["--readonly"]
  environment:
    API_TOKEN:
      env: LOCAL_MCP_TOKEN
```

Para ativar o servidor, adicione `mcp_servers: [mcp-docs]` à configuração de um Agente (`agents/*.yaml`), defina `defaults.mcp_servers` em um Projeto ou selecione o servidor nas configurações da conversa (`null` herda os padrões; `[]` não seleciona nenhum servidor). Você também pode colar o JSON padrão de cliente `{"mcpServers": {...}}` em **Configurações → Conexões**.

## Referência dos campos do MCP

| Campo                    | Finalidade                                                                                                                                                                                                                |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_version`, `kind` | `"2"` e `mcp_server`                                                                                                                                                                                                      |
| `id`, `name`             | ID exclusivo com o prefixo `mcp-` e nome de exibição                                                                                                                                                                      |
| `transport`              | `{url, init_timeout_seconds, headers, oauth}` (HTTPS ou HTTP via loopback sem cabeçalhos) ou `{command, arguments, environment}` (comando iniciado no Host)                                                               |
| `tools`                  | `null` ou campo omitido (todas as ferramentas), `[]` (nenhuma ferramenta) ou lista de ferramentas permitidas `[exact_name, ...]`                                                                                          |
| `tool_prefix`            | `true` gera um prefixo a partir do ID do servidor, uma string define o prefixo explicitamente e `false` mantém os nomes originais das ferramentas.                                                                        |
| `object_ref_tools`       | Lista opcional de nomes ou padrões que selecionam as ferramentas que usam o [transporte de referências a objetos](../a13n-harness/capabilities.md#object-reference-transport)                                             |
| `expose_roots`           | Compartilha os diretórios raiz locais salvos na Thread. O padrão é `true` para stdio e `false` para HTTP.                                                                                                                 |
| `on_error`               | Se a conexão MCP falhar na inicialização, `skip` (padrão) ignora o servidor e `raise` propaga o erro.                                                                                                                     |
| `authority`              | Como aplicar as instruções do servidor: `operator` (padrão, instruções de sistema para conexões diretas), `user` (contexto do usuário) ou `none` (dados de referência). A serialização dos recursos omite o valor padrão. |

Defina `authority` no recurso ou em uma entrada nomeada de `mcpServers`. Para editar um servidor existente na WebUI, abra **Configurações → Conexões**, selecione o servidor e altere **Avançado → Instruções do servidor**. O editor mantém as credenciais salvas ocultas e preserva as permissões das ferramentas.

Com `user` ou `none`, o modelo lê o catálogo de ferramentas como dados e chama as ferramentas por um gateway local de definições (Definition Gate). A ferramenta de destino mantém sua identidade e suas permissões. O MCP nativo do provedor, os grupos explícitos de Proxy Tool Search e as sessões Live exigem `operator`. Cada chamada bem-sucedida pelo gateway consome duas unidades de `tool_calls_limit`. A aprovação não permite alterar os argumentos originais.

Com o MCP Roots, o servidor pode identificar os diretórios locais salvos na Thread pelo nome e pelo URI `file://`. Isso inclui os diretórios locais de Threads sem Projeto e exclui os vínculos com Dispositivos. Ao editar um Projeto, você altera apenas os padrões das novas Threads. Para atualizar uma Thread existente, use **Aplicar ambientes do Projeto**.

Após a atualização, os servidores stdio existentes sem esse campo passam a receber Roots. Defina `expose_roots: false` para manter os caminhos privados em relação a um servidor iniciado por comando. Use `expose_roots: true` apenas em servidores HTTP aos quais você confia o acesso aos caminhos absolutos locais. Defina esse campo no nível do recurso ou em uma entrada nomeada de `mcpServers`.

### Valores literais e referências a segredos

Selecione o servidor em **Configurações → Conexões → Servidores MCP**. Em `transport.headers` ou `transport.environment`, escolha **Variável de ambiente** (`{env: VAR_NAME}`) para manter as credenciais fora do arquivo. **Valor salvo** grava o texto no arquivo. Mantenha a linha para preservar o valor, escolha **Substituir** para alterá-lo ou exclua a linha para removê-lo. Salve a conexão e a seleção de ferramentas separadamente.

## Nomes e prefixos das ferramentas

Na WebUI, abra **Avançado → Prefixo das ferramentas** no servidor. Você também pode definir `tool_prefix` no recurso YAML do servidor ou em uma entrada de `mcpServers`. Por exemplo, por padrão, o servidor `mcp-openviking` disponibiliza a ferramenta `write` como `openviking_write`. Escolha um prefixo personalizado para distinguir servidores com nomes semelhantes ou selecione **Nenhum (nomes originais)** para manter `write`.

| Onde informar o nome da ferramenta       | Nome a usar                                                          |
| ---------------------------------------- | -------------------------------------------------------------------- |
| `tools` e `object_ref_tools` do servidor | O nome original no servidor, como `write`.                           |
| Regra de permissão da ferramenta         | O ID do servidor e o nome original, como `mcp/mcp-openviking/write`. |
| `tools` do Agente                        | O nome canônico exibido ao modelo, como `openviking_write`.          |

O grupo do Tool Search substitui o prefixo automático. No grupo `openviking`, o modelo chama `write` pelo grupo e pelo nome local, e a lista de ferramentas permitidas em `tools` do Agente usa `openviking__write`. Se o prefixo personalizado for diferente do nome do grupo, ele permanece no nome local. Se for igual, o sistema o omite para evitar a repetição.

## Autorização OAuth

Para servidores HTTPS com suporte ao registro dinâmico de clientes OAuth (DCR), omita `headers` e configure `transport.oauth`:

```yaml title="mcp/oauth-docs.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-oauth-docs
name: OAuth documentation service
transport:
  url: https://mcp.example.com/mcp
  oauth:
    registration: dcr
    scope: read
```

Na WebUI, abra **Configurações → Conexões**, selecione o servidor e clique em **Conectar** para conceder a autorização no navegador. Em implantações remotas da WebUI, configure a origem HTTPS pública exata em `webui.allowed_origins` e o roteamento de `/oauth/mcp/callback`. A renovação dos tokens é automática e vale para as Execuções da WebUI e da TUI que compartilham o mesmo diretório raiz de dados.

## Duração das conexões e protocolo

- **Conexões por Execução ou gerenciadas pelo Host:** por padrão, os clientes MCP abrem uma conexão a cada Execução. Adicione os IDs dos servidores a `mcp.host_owned_servers` em `a13n-harness-ui.yaml` para manter as conexões abertas entre Execuções. Para inspecionar ou fechar as conexões, use `mcp_status` ou abra **Conexões** na WebUI.
- **Versão do protocolo por servidor:** quando um servidor exigir uma revisão específica do protocolo MCP, defina `mcp.protocol_overrides` para o ID desse servidor (`auto`, `legacy` ou `2026-07-28`).

## Solicitações de dados ao usuário por servidores MCP

Quando um servidor MCP ativo solicita o preenchimento de um formulário ou a confirmação de uma URL, o Harness UI exibe um cartão interativo na WebUI ou na TUI, fora dos iframes das ferramentas. Você pode aceitar (`accept`, com os dados do formulário), recusar (`decline`) ou cancelar (`cancel`).
