---
title: Operar o Service
description: Dimensione as réplicas de controle e os workers, verifique se estão prontos, siga as notas de atualização de cada versão, faça backup dos dados e ajuste a entrega da outbox.
---

Passe `--config service.toml` **antes** de cada subcomando de `a13n-service`. Use a configuração com os armazenamentos compartilhados e as chaves de criptografia da implantação.

## Papéis dos processos

| Papel          | Responsabilidade                                                                                                     |
| -------------- | -------------------------------------------------------------------------------------------------------------------- |
| `all` (padrão) | API, Console, varreduras em segundo plano, migração automática e execução de agentes                                 |
| `control`      | API, Console, streams SSE e varreduras em segundo plano                                                              |
| `worker`       | Assume e processa tentativas de execução de agentes via Harness (expõe apenas as sondas HTTP `/healthz` e `/readyz`) |

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

Verifique `/healthz` (`200 ok`) e `/readyz` (`200 ready`) em cada réplica. A resposta `"degraded": ["redis"]` indica que o Redis está inacessível, mas as leituras de dados persistidos no PostgreSQL continuam disponíveis. Reserve `worker.drain_seconds` + `tool_executions.shutdown_grace_seconds` + `finalization_seconds` no prazo de encerramento concedido pelo supervisor.

## Backups

Antes de atualizar (consulte as [notas de atualização](upgrade-notes.md)), faça backup dos três itens abaixo a partir de um mesmo ponto de recuperação consistente:

1. **PostgreSQL:** contas, recursos, registros de execução e referências aos objetos.
2. **Armazenamento de objetos:** checkpoints, transcrições, recursos e pacotes de Skills.
3. **Chaves de criptografia (`encryption.key_file` ou conjunto de chaves):** necessárias para descriptografar os segredos armazenados de provedores e conexões.

## Migrações de esquema

Os processos `all` e `control` aplicam migrações automaticamente na inicialização (`database.auto_migrate = true`, com bloqueio consultivo no PostgreSQL). O `worker` não aplica migrações. Se usar um Job dedicado de migração, defina `database.auto_migrate = false` nas réplicas que atendem às solicitações e execute:

```sh
a13n-service --config service.toml migrate
a13n-service --config service.toml migrate --check
```

### Atualizar o modo em tempo real em implantações com papéis separados

1. Execute `a13n-service --config service.toml migrate` com a imagem de destino e aguarde a conclusão do job de migração com sucesso.
2. Atualize todas as réplicas `worker` para a imagem de destino. Verifique se as novas réplicas estão prontas e confirme que todos os workers antigos pararam de assumir execuções antes de continuar.
3. Atualize as réplicas `control`, inicie uma chamada de teste e verifique se ela chega ao estado `ready` e termina normalmente.

Essa ordem impede que novas réplicas de controle aceitem execuções em tempo real que os workers antigos não conseguem processar. Uma chamada pode terminar durante o encerramento do worker. Os clientes podem se reconectar à thread depois que a execução anterior for finalizada. Consulte [Capacidade e métricas do modo em tempo real](monitoring.md#realtime-capacity-and-health).

## Retenção e capacidade da outbox

Webhooks, e-mails e limpezas assíncronas são entregues pelo menos uma vez pela outbox persistente. Ajuste a retenção e o paralelismo dos workers por tipo em `service.toml`:

```toml
[outbox.by_kind.webhook]
delivered_retention_seconds = 604800

[outbox.by_kind.checkpoint_cleanup]
delivered_retention_seconds = 3600
parallel = 2
```

Configure alertas para `a13n_outbox_backlog_alert == 1` e `a13n_outbox_dead == 1` nas réplicas `all` / `control`. Ao usar o modo `pull` do vmagent ou Alloy, mantenha exatamente uma réplica com `writer = true` por coletor (consulte [Configurar um coletor opcional](environment-collectors.md#bootstrap-an-optional-collector)).

## Referência da CLI do operador

| Comando (`a13n-service --config service.toml ...`)            | Finalidade                                                                                                                                           |
| ------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| `bootstrap --email EMAIL [--password-stdin]`                  | Cria a primeira organização, o primeiro workspace e o primeiro administrador ([início rápido](get-started.md))                                       |
| `user disable --email EMAIL` / `user enable --email EMAIL`    | Suspende ou reativa um usuário ([controle de contas pelo operador](identity.md#operator-account-control))                                            |
| `user reset-password --email EMAIL [--password-stdin]`        | Redefine a senha de um usuário ativo que usa autenticação por senha local ([controle de contas pelo operador](identity.md#operator-account-control)) |
| `migrate [--check]`                                           | Atualiza ou verifica o esquema do banco de dados                                                                                                     |
| `migrate-run-objects [--apply --backup-dir PATH] [--limit N]` | Converte objetos de execução legados enquanto todas as réplicas estão paradas                                                                        |
| `run [--role all\|control\|worker]`                           | Inicia um processo do Service                                                                                                                        |

<span id="convert-legacy-run-objects"></span>
