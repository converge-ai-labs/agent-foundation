---
title: Service
sidebarTitle: Visão geral
description: Plataforma auto-hospedada para agentes de IA. Ambiente de execução gerenciado e multi-tenant, com orquestração distribuída de workers, RBAC empresarial e persistência durável.
---

O **Service** é uma plataforma resiliente e auto-hospedada de agentes de IA para equipes de plataforma e infraestrutura e organizações empresariais. Gerencia identidades, isolamento entre workspaces, execução durável, memória de longo prazo e agendamento de tarefas em segundo plano na infraestrutura distribuída.

No **Console**, a interface web do Service, a equipe pode configurar e testar agentes de forma interativa. Aplicações e microsserviços usam os mesmos agentes por meio dos SDKs oficiais ou das APIs HTTP/SSE. A arquitetura separa o plano de controle dos nós que executam as tarefas, de modo que elas continuam rodando em segundo plano mesmo quando os usuários se desconectam.

## Por onde começar

Escolha o guia de implantação ou de primeiros passos que corresponde à sua infraestrutura:

| Etapa                               | Guia recomendado                                        | Resultado                                                                                           |
| :---------------------------------- | :------------------------------------------------------ | :-------------------------------------------------------------------------------------------------- |
| **Teste local e prova de conceito** | [Implante o Service com Docker Compose](get-started.md) | Console, PostgreSQL e Redis em execução e a primeira resposta de um agente                          |
| **Primeiro acesso da equipe**       | [Use o Console](use-platform.md)                        | Acesse um workspace existente, explore os agentes configurados e abra threads colaborativas         |
| **Integração de aplicações**        | [Conecte sua aplicação](connect-application.md)         | Autentique com chaves de API, dispare execuções em segundo plano e receba eventos em tempo real     |
| **Implantação em produção**         | [Implante no Kubernetes via Helm](operations.md)        | Plano de controle e workers com escala horizontal, PostgreSQL gerenciado externo e armazenamento S3 |

## Crie um agente para o seu trabalho

Comece pelas instruções e pelo modelo. Depois, adicione os recursos de que sua organização precisa:

| Recurso                               | Para que serve                                                                                      | Guia de configuração                |
| :------------------------------------ | :-------------------------------------------------------------------------------------------------- | :---------------------------------- |
| **Criação visual**                    | Descreva fluxos de trabalho em linguagem natural e crie agentes com ajuda da IA                     | [Agent Composer](agent-composer.md) |
| **Conexões de modelos**               | Configure endpoints da OpenAI, Anthropic, Gemini ou de instâncias auto-hospedadas de vLLM ou Ollama | [Modelos](models.md)                |
| **Integrações empresariais**          | Conecte servidores remotos do Model Context Protocol (MCP) e ferramentas de negócio                 | [Ferramentas e conexões](tools.md)  |
| **Procedimentos operacionais padrão** | Anexe arquivos de procedimentos e diretrizes de domínio com controle de versão                      | [Skills](skills.md)                 |
| **Execução em sandbox**               | Disponibilize ambientes isolados em contêineres para comandos de shell e automação de desktop       | [Ambientes](environments.md)        |
| **Memória compartilhada da equipe**   | Preserve decisões de projeto, preferências e documentação entre sessões                             | [Memória](memory.md)                |

Cada alteração de configuração cria uma **revisão** imutável e auditável. Você pode reverter para uma revisão anterior e implantar em produção com segurança.

## Trabalhe em conversas

As conversas seguem uma hierarquia que delimita o escopo de cada operação:

```mermaid
flowchart TB
    Session["Sessão: agrupa o trabalho do projeto"] --> Main["Thread principal: conversa com o usuário"]
    Session --> Task["Thread delegada: subagente especializado"]
    Main --> Runs["Execuções: processam solicitações"]
    Runs --> Attempts["Tentativas: leases dos workers"]

    class Session,Main,Task store
    class Runs,Attempts a13n
```

- **Sessões:** agrupam threads colaborativas no contexto de um projeto.
- **Threads:** guardam o histórico completo de conversas, anexos e logs de auditoria das ferramentas.
- **Execuções:** representam solicitações individuais para processar entradas do usuário ou retomar tarefas pausadas.
- **Tentativas:** correspondem às concessões de execução (*leases*) de cada worker. Em execuções recuperáveis, o agendador pode retomar o trabalho a partir do último checkpoint persistido. Se uma chamada em tempo real cair, inicie outra assim que a thread estiver ociosa.

Quando um agente pausa para pedir confirmação, o Console mostra os itens pendentes em cartões interativos. Pela API, esses itens chegam nos payloads da execução suspensa. Preencha e envie o lote de respostas para retomar a execução.

## Conecte sua aplicação

Integre sistemas externos pela API HTTP do Service ou pelos SDKs oficiais:

- **SDKs:** use as bibliotecas oficiais para Python, TypeScript/Node.js, Go ou Rust. Veja [SDKs e CLI](sdks.md).
- **Endpoints de streaming:** assine `/api/v1/sessions/{id}/stream` para receber eventos tipados de AG-UI e SSE em tempo real.
- **Voz em tempo real:** use a [API em tempo real (alfa)](realtime.md) para trocar áudio e texto nos dois sentidos com modelos de voz nativos.
- **Webhooks:** cadastre endpoints HTTPS para receber notificações de conclusão ou falha de execuções, ou de disparos de agendamentos. Veja [Webhooks](webhooks.md).
- **MCP da plataforma:** conecte IDEs e outras ferramentas cliente diretamente ao endpoint MCP do Service para descobrir e gerenciar recursos do workspace.

## Opere uma implantação compartilhada

O Service oferece os recursos necessários para operar em produção:

- **Identidade e RBAC:** controle o acesso com [papéis de organização e workspace](identity.md) granulares.
- **Configuração:** conecte clusters PostgreSQL externos, caches Redis, armazenamento de objetos compatível com S3 e proxies egress. Veja [Configuração](configuration.md).
- **Alta disponibilidade e operação:** dimensione de forma independente os nós de controle sem estado e os pools de workers, e configure backups automáticos. Para atualizar, consulte as orientações específicas da versão indicadas em [Operação](operations.md).
- **Monitoramento e telemetria:** audite consumo de tokens, latência de requisições e traces distribuídos com coletores OpenTelemetry. Veja [Monitoramento](monitoring.md).
- **Referência da API:** consulte endpoints, esquemas e códigos de erro na [referência da API](api-reference/index.md).

Os arquivos do Console já vêm compilados na imagem da distribuição Python (`ghcr.io/converge-ai-labs/a13n-service`), sem dependência de Node.js em produção.
