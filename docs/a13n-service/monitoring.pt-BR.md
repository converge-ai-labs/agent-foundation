---
title: Monitoramento e solução de problemas
description: Exporte métricas do Prometheus e traces do OpenTelemetry no Service, correlacione IDs de requisições HTTP com execuções dos workers e consulte o uso e os gastos do workspace.
---

| Pergunta                                                 | Onde consultar                                                          |
| -------------------------------------------------------- | ----------------------------------------------------------------------- |
| Por que uma requisição HTTP ou uma execução falhou?      | [Investigue uma requisição ou execução](#troubleshoot-a-request-or-run) |
| Os workers ou as filas estão acumulando atrasos?         | [Métricas do Prometheus](#metrics)                                      |
| O que aconteceu durante uma tentativa do agente?         | [Traces](inspect-runs.md#traces) da tentativa                           |
| Quantos tokens ou dólares foram gastos?                  | [Uso do workspace](#usage)                                              |
| Está faltando CPU, RAM ou espaço em disco em um sandbox? | [Monitoramento do ambiente](environment-monitoring.md)                  |

## Investigue uma requisição ou execução

1. Copie o `X-Request-Id` (`error.request_id`) da resposta e procure esse `request_id` nos logs de `control` (`Request finished`, `Run accepted`).
2. Siga o `run_id` pelos logs de `control` e `worker` (`Run accepted` → `Attempt claimed` → `Attempt ended` → `Run sealed`) e consulte `GET /api/v1/runs/{run_id}`.
3. Com o rastreamento configurado (veja as [configurações de traces](configuration.md#logs-metrics-and-traces)), consulte `GET /api/v1/runs/{run_id}/attempts/{attempt_id}/trace`.
4. Em caso de atraso em webhooks ou e-mails, procure `Outbox` nos logs (`outbox_id`, `kind`) e verifique a [capacidade da outbox](operations.md#outbox-retention-and-capacity).

No `service.toml`, configure logs em JSON na saída padrão (padrão) ou arquivos de log com rotação (`telemetry.log_file`, `log_file_max_mb`, `log_file_backups`).

No backend de traces, `a13n.observation.metadata.agent_id` identifica o agente responsável pela execução do Service, e `a13n.observation.metadata.agent_revision_id` identifica a revisão publicada adotada no momento da aceitação. Os spans filhos registrados na própria execução mantêm a correlação com o agente dessa execução. Execuções filhas aceitas separadamente registram seu próprio agente de origem. As execuções que usam snapshots dinâmicos mantêm o ID do agente de origem e omitem o campo de revisão publicada. Traces armazenados anteriormente podem não ter esses novos atributos e continuam acessíveis pelos caminhos de consulta atuais.

## Métricas

Habilite um endpoint privado para o Prometheus em uma porta diferente de `server.port` e colete métricas de **todas as réplicas de `control` e `worker`**. Consulte [`deploy/monitoring`](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/monitoring) para ver os dashboards e alertas do Grafana:

```toml
[telemetry]
metrics_port = 9464
```

| Sinal                                | Principais métricas do Prometheus                                                                                                      |
| ------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| Latência e erros HTTP                | `http_server_request_duration_seconds` (`a13n_request_kind="api"`)                                                                     |
| Taxa de execuções                    | `a13n_runs_accepted_total`, `a13n_runs_sealed_total`                                                                                   |
| Saturação dos workers                | `a13n_worker_slots` (`free`/`busy`), `a13n_attempt_queue_wait_seconds`, `a13n_attempt_duration_seconds`                                |
| Pendências na fila                   | `a13n_backlog_size`, `a13n_backlog_oldest_age_seconds` (consulte `a13n_backlog_updated_seconds` para saber quão recentes são os dados) |
| Outbox e varreduras em segundo plano | `a13n_outbox_deliveries_total`, `a13n_outbox_backlog_alert`, `a13n_outbox_dead`, `a13n_sweep_passes_total`                             |

Os plugins de aplicativo instalados também podem emitir métricas personalizadas do OpenTelemetry nesse mesmo endpoint (veja como [publicar métricas personalizadas](app-plugins.md#report-custom-metrics)).

### Capacidade e integridade do tempo real

Defina `worker.realtime_slots` em cada réplica de worker (padrão: 8). Essas vagas são independentes das vagas para processamento em lote. Mantenha vagas livres suficientes para iniciar o volume previsto de chamadas durante atualizações graduais. A mesma seção `[worker]` configura os limites de admissão por workspace:

| Limite                    | Padrão | O que conta                                                                         |
| ------------------------- | -----: | ----------------------------------------------------------------------------------- |
| `realtime_call_limit`     |     32 | Chamadas em tempo real aceitas ou em andamento via WebSocket e WebRTC               |
| `realtime_pcm_limit`      |      8 | Chamadas WebSocket aceitas ou em andamento, que podem retransmitir PCM pelo Service |
| `realtime_accepted_limit` |     16 | Execuções em tempo real aceitas que aguardam um worker                              |
| `realtime_ticket_limit`   |    128 | Tíquetes de conexão ativos e ainda válidos                                          |

Dimensione o Redis para um pool separado de até 128 conexões por processo do Service. Assim que o processamento em tempo real começa, esse pool inclui duas assinaturas Pub/Sub compartilhadas. Quando o pool atinge a capacidade, as operações aguardam uma conexão por até `redis.timeout`. Inclua no cálculo os clientes Redis comuns e todas as réplicas. Cada chamada usa até dois Streams de controle do Redis, com 512 entradas cada. Estime a memória com base no pico de chamadas, nos tamanhos típicos e máximos dos quadros de controle e nas chamadas encerradas nos últimos 40 segundos, cujos Streams ainda estão expirando. O PCM passa pelo Pub/Sub e usa buffers locais de tamanho limitado em cada processo; o áudio WebRTC vai direto para o provedor. Faça testes de carga para medir o número de conexões Redis e o uso de memória na concorrência esperada.

| Métrica do Prometheus                       | Uso                                                                                                                                            |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| `a13n_worker_realtime_slots`                | Vagas em tempo real livres e ocupadas (`state`); some os valores de todos os workers                                                           |
| `a13n_realtime_connections_active`          | WebSockets de sinalização abertos por `transport`, incluindo a sinalização WebRTC                                                              |
| `a13n_realtime_handshakes_duration_seconds` | Latência entre a aceitação e `ready` e resultados do handshake (`transport`, `result`); use `_count` para calcular taxas de falha e de timeout |
| `a13n_realtime_calls_ended_total`           | Encerramentos de conexões de sinalização por `transport` e `reason`                                                                            |
| `a13n_realtime_pcm_discontinuities_total`   | Lacunas detectadas no PCM por `direction` (`ingress` ou `egress`)                                                                              |
| `a13n_realtime_control_overflows_total`     | Lacunas na sequência de controle e estouros de fila por `side` (`control` ou `worker`)                                                         |
| `a13n_realtime_orphan_hangups_total`        | Tentativas de encerrar chamadas WebRTC órfãs por `result`                                                                                      |

Comece pelo dashboard Operations e pelos alertas opcionais de tempo real nos presets de capacidade e execução. Quando as falhas de handshake aumentarem, compare as vagas livres, os timeouts de handshake e os estouros das filas de controle antes de aumentar a capacidade. Acompanhe `abandoned` separadamente: esse resultado inclui clientes que fecham o socket quando seu próprio prazo de inicialização expira. Falhas persistentes ao encerrar chamadas órfãs indicam problemas de conectividade com o provedor ou com as credenciais usadas na limpeza.

## Uso

No Console, consulte os totais de tokens, as taxas de cache e os gastos em USD em **Insights → Usage**. Administradores do workspace podem filtrar por membro. Pela API, consulte um intervalo RFC 3339 semiaberto `[start, end)` de até 366 dias:

```sh
curl --get "${A13N_SERVICE_URL%/}/api/v1/usage/overview" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  --data-urlencode "start=$START" \
  --data-urlencode "end=$END" \
  --data-urlencode "timezone=UTC"
```

Consulte os detalhamentos paginados em `/api/v1/usage/agents`, `/api/v1/usage/models` e `/api/v1/usage/members` (requer `admin`). Os resumos por execução, thread ou sessão estão disponíveis em `GET /api/v1/usage` (veja como [inspecionar execuções](inspect-runs.md#usage)).

### Defina um orçamento recorrente

Em **Insights → Usage → Budgets**, um administrador do workspace pode selecionar **New budget**, escolher um workspace, agente ou conta de serviço e definir um limite em USD ou tokens. Escolha a periodicidade diária ou mensal, o fuso horário e a hora de reinicialização. No caso mensal, a reinicialização pode ocorrer entre os dias 1 e 28 do mês.

Selecione **Notify only** para continuar aceitando trabalho ao atingir o limite ou **Block and notify** para bloquear novas execuções assim que o total registrado chegar ao limite. O limiar de aviso antecipado é opcional. Use [webhooks de orçamento](webhooks.md#budget-alerts) para enviar notificações a um endpoint externo. Um orçamento em USD contabiliza custos conhecidos de modelos; requisições sem preço continuam elegíveis e aparecem separadamente na tela do orçamento.

O orçamento mostra o horário local exato da próxima reinicialização automática. Para desbloquear imediatamente, aumente o limite ou selecione **Reset current period**. A reinicialização manual zera o contador e preserva o histórico de uso e o horário da próxima reinicialização. Trabalhos admitidos simultaneamente podem levar o contador além do limite; consulte o progresso exibido para ver o uso real.

A API HTTP disponibiliza os orçamentos em `/api/v1/budgets`. Leia o `ETag` do orçamento antes de enviar uma alteração, exclusão ou reinicialização com `If-Match`. Administradores do workspace podem consultar os orçamentos de contas de serviço e gerenciar todos os tipos de orçamento.

<span id="bind-and-verify-an-environment"></span> <span id="system-information-and-resource-monitoring"></span>
