---
title: Incorpore MCP Apps
description: Incorpore à sua aplicação web componentes interativos de MCP Apps das conversas no Service, com origens isoladas e autorização por escopo.
---

Use este guia para criar uma aplicação que exibe resultados interativos de uma conexão MCP remota. Você precisa de um cliente autenticado do Service, um servidor MCP compatível e uma ponte com um iframe isolado. Primeiro, [configure e teste a conexão](tools.md#connections). Depois, abra o App salvo: a abertura reaproveita a chamada de ferramenta original.

## MCP Apps em aplicações integradoras

A aplicação integradora pode renderizar um MCP App a partir do resultado de uma ferramenta. O Service salva os argumentos originais, a declaração da ferramenta e o resultado completo, incluindo `_meta`. O HTML é carregado quando a aplicação abre o App. O Console não renderiza MCP Apps.

Para acompanhar os resultados em tempo real:

1. Assine `GET /api/v1/sessions/{session_id}/stream`.
2. Trate um delta com `a13n.mcp_apps` como referência ainda em carregamento. Nesse momento, até `unavailable: false` é provisório.
3. Aguarde `app_ready`, que confirma que os dados originais e a referência foram gravados. Identifique cada App pelo par `(run_id, app_id)`. Eventos de disponibilidade podem se repetir após uma reconexão.
4. Abra o App com `run_id` e `apps[].app_id` do evento.

O evento chega depois dos `items` gravados, após um checkpoint que inclui o App. A execução pode continuar em andamento. Se a publicação falhar, a referência fica indisponível e nenhum evento de disponibilidade é emitido. Ao consultar `GET /api/v1/runs/{run_id}/items`, você pode abrir diretamente as referências disponíveis e já gravadas, inclusive quando a conexão cai e a execução já terminou. O stream da thread não emite `app_ready`.

| Requisição                                                | Corpo                                 | Resultado                                   |
| --------------------------------------------------------- | ------------------------------------- | ------------------------------------------- |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/open`           | Nenhum                                | Dados originais salvos e HTML atual         |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/tools/call`     | `{"name":"increment","arguments":{}}` | Resultado bruto do MCP no campo `result`    |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/resources/read` | `{"uri":"ui://counter/app.html"}`     | HTML e metadados atuais da URI salva do App |

Cada requisição usa um novo cliente MCP e verifica as permissões de acesso vigentes. A abertura não chama a ferramenta original novamente. Servidores que exigem a sessão MCP original do worker não são compatíveis. As chamadas acionadas pelos botões devem respeitar a seleção de ferramentas e as permissões do agente original, a seleção da conexão atual e a visibilidade do App. O Service recusa operações que exigem aprovação ou revisão pelo modelo. Implantações com política de admissão também precisam de suporte explícito à admissão de Apps.

Crie o iframe, aplique a CSP do recurso e o isolamento, e passe os argumentos originais e o resultado pela ponte do MCP App. Sua aplicação gerencia o estado da interface e envia contexto ou mensagens pela API de execuções existente. Os resultados de chamadas de ferramenta subsequentes ficam com quem fez a chamada, sem substituir o resultado original nem entrar no histórico do modelo. Não há novas tentativas automáticas: ao receber `outcome_unknown`, verifique o estado no sistema externo antes de repetir a chamada. O HTML é buscado a cada abertura e pode ser de uma versão diferente da que produziu um resultado anterior. Ao migrar para o formato 4 de checkpoint, atualize os processos de controle e os leitores antes de iniciar novos workers.
