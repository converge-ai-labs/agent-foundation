---
title: Rastreamento no Harness UI
sidebarTitle: Rastreamento
description: Exporte traces e métricas OpenTelemetry do Harness UI para Logfire, Langfuse ou coletores OTLP locais e inspecione prompts, spans de ferramentas e consumo de tokens.
---

Use o rastreamento para identificar onde uma execução gastou tempo, quais modelos e ferramentas usou e se conseguiu salvar a continuação. A exportação vem desativada. Comece com uma [Primeira conversa](setup.md) funcionando e um coletor OTLP/HTTP, ou siga o fluxo de desenvolvimento local do repositório.

## Ative a exportação automática por OTLP

1. **Verifique a exportação com `none`.** Em um terminal compatível com Bash, configure a URL e as credenciais do coletor. Para Langfuse ou Logfire, use o endpoint e os cabeçalhos da seção correspondente abaixo.

   ```bash
   export A13N_HARNESS_TRACE_LEVEL=verbose
   export A13N_HARNESS_TRACE_CONTENT=none
   export A13N_HARNESS_METRICS=off
   export OTEL_SERVICE_NAME=a13n-harness-ui
   export OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local
   export OTEL_TRACES_EXPORTER=otlp
   export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
   export OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector.example
   export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_COLLECTOR_CREDENTIAL'
   ```

   Inicie `a13n-harness-ui` ou `a13n-harness-ui webui`, envie uma mensagem curta de teste e procure `harness_ui.root`, `harness.run` e os spans do modelo no coletor. Com `none`, você vê os tempos e os IDs, sem o conteúdo do prompt ou da resposta.

2. **Confira o conteúdo com `standard`.** Se a política de exportação permitir o envio do histórico da conversa e do conteúdo das ferramentas, execute `export A13N_HARNESS_TRACE_CONTENT=standard`, reinicie o Harness UI e envie outra mensagem. Confira as mensagens do modelo e os resultados das ferramentas no novo trace.

Defina as variáveis de ambiente **antes** de iniciar a CLI, a WebUI ou o aplicativo integrado. `OTEL_EXPORTER_OTLP_ENDPOINT` é uma URL base. A opção específica para traces, `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, precisa incluir `/v1/traces`. Remova configurações conflitantes em `OTEL_EXPORTER_OTLP_TRACES_*` ao trocar de backend.

Se não houver um provedor no host, o aplicativo cria um provedor de traces OTLP/HTTP privado. A configuração automática aceita `OTEL_TRACES_EXPORTER=otlp` ou `none` e o protocolo `http/protobuf`. Valem as opções padrão do OTel para recursos, amostragem, processamento em lote, TLS e limite de tempo. `OTEL_SDK_DISABLED=true` impede a configuração automática do SDK. Para métricas, configure um provedor de métricas à parte.

O exportador automático usa gzip e limita cada requisição a 16 MiB de protobuf descompactado. Se o coletor ou proxy exigir um limite menor, defina `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` com a quantidade de bytes desejada. Altere a compressão com `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` ou `OTEL_EXPORTER_OTLP_COMPRESSION`.

Se nenhum trace chegar, verifique o endpoint, as credenciais, as opções específicas do sinal, a amostragem e o [Diagnóstico local](automation-and-troubleshooting.md#logs-updates-and-exit). A resposta confirma que o modelo rodou. O trace no coletor confirma a exportação. As conversas salvas ficam disponíveis independentemente do rastreamento e da retenção no backend.

## Langfuse

Use o endpoint da sua região ou a URL da sua própria instância. Para autenticação Bearer, informe o token do Langfuse e o ID do projeto:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Bearer%20YOUR_TOKEN,langfuse-project-id=YOUR_PROJECT_ID,x-langfuse-ingestion-version=4'
```

Para autenticação Basic, substitua os cabeçalhos pela linha abaixo. Codifique `public-key:secret-key` em base64 em uma única linha. Os dois exemplos usam a ingestão em tempo real da v4 via OTLP.

```bash
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Basic%20BASE64_PUBLIC_KEY_COLON_SECRET_KEY,x-langfuse-ingestion-version=4'
```

No Langfuse, procure o ID da Thread em `session.id`. Cada turno tem seu próprio trace. As execuções filhas inline compartilham a sessão; as assíncronas iniciam traces vinculados com o próprio ID da Thread como `session.id`. Filtre por `root_thread_id` para ver toda a família.

## Logfire

Mantenha a mesma política e substitua o endpoint e os cabeçalhos:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://logfire-us.pydantic.dev
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_LOGFIRE_WRITE_TOKEN'
```

Use o token de escrita e a região do projeto. Projetos na União Europeia usam `https://logfire-eu.pydantic.dev`. O Harness já instrumenta seus agentes, portanto dispense `logfire.instrument_pydantic_ai()`.

Se a aplicação que incorpora o Harness UI já gerencia um provedor Logfire ou OTel, passe esse provedor ao aplicativo. No ponto de entrada assíncrono de [Integração em Python](embedding.md), após carregar `settings` e `configuration_path`, use o trecho a seguir:

```python
from a13n_harness import HarnessInstrumentation, HarnessTraceContent
from a13n_harness_ui.app import open_harness_ui_app

instrumentation = HarnessInstrumentation(
    tracer_provider=provider,
    trace_content=HarnessTraceContent.NONE,
)
async with open_harness_ui_app(
    settings,
    configuration_path=configuration_path,
    instrumentation=instrumentation,
) as app:
    thread = await app.create_thread()
    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Say hello.")
    operation = await app.wait_root_operation(receipt.receipt_id)
    print(operation.status)
```

Aqui, `provider` é o provedor de traces já configurado pelo host. A instrumentação explícita tem precedência sobre a escolha por variáveis de ambiente; `None` explícito desativa a observação do Harness UI e do Harness. Com a seleção padrão, a política `A13N_HARNESS_*` pode usar um provedor OTel global existente. Para ambos os tipos de provedor externo, o host gerencia a exportação e o encerramento. O aplicativo mantém o provedor existente sem adicionar exportadores.

O enriquecimento com metadados do Harness UI e do Harness funciona com os dois tipos de provedor. O host que incorpora o aplicativo continua responsável pelos SDKs instrumentados separadamente. O antigo `HarnessUiSpanProcessor` foi removido.

## Desenvolvimento no repositório

A partir de um [Checkout do código-fonte](installation.md#run-from-source) preparado, inicie o Langfuse local e execute o teste rápido do aplicativo:

```bash
make langfuse-up
make harness-ui-smoke
```

O teste usa um modelo local com respostas roteirizadas e exibe os IDs de thread e de execução. Procure no Langfuse dois traces de execuções principais e um trace vinculado de subagente. A instância descartável fica em `var/harness-ui-smoke/<id>/`. O teste dispensa credenciais de modelo reais.

Para rastrear seu próprio trabalho interativo, execute `make cli`. O comando usa configuração e dados do checkout e carrega explicitamente `dev/harness-ui/.env`, ignorado pelo Git. O iniciador cria o arquivo privado a partir do exemplo quando necessário e preserva um arquivo existente. Revise a política de conteúdo antes de usar conversas reais. `CLI_ARGS` repassa as opções normais da CLI, e `HARNESS_UI_ENV` seleciona outro arquivo privado de variáveis de ambiente.

O fluxo separado de desenvolvimento do Harness usa `dev/harness/.env` e `make harness-dev HARNESS_ARGS=summary`. Esse iniciador configura seu provedor com `opentelemetry-instrument`. O iniciador do Harness UI usa a configuração automática do aplicativo.

## Ambiente de implantação

Defina `OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local` para marcar novos registros como `local`. O modelo de configuração para desenvolvimento já inclui esse valor. Combine-o com os demais atributos de recurso no arquivo privado de variáveis de ambiente e reinicie o aplicativo. Valores exportados no shell têm precedência sobre o arquivo.

O rótulo descreve a implantação, independentemente dos perfis de ambiente de execução e dos nomes das montagens. Traces existentes mantêm os rótulos anteriores. Se o provedor for externo, configure o recurso de implantação no provedor gerenciado pelo host.

## Analise a execução a partir da raiz

1. Abra `harness_ui.root` ou, para um segmento de subagente, `harness_ui.subagent`. Confira o estado da operação e os IDs de thread e execução. O span do aplicativo abrange a preparação, a execução e o salvamento da continuação.
2. Expanda `configuration` para conferir o agente, o modelo, as capacidades, as integrações e o ambiente capturados. O resumo tem tamanho limitado e omite prompts, credenciais, endpoints e diretórios raiz do sistema de arquivos.
3. Acompanhe `harness.run` e os spans de modelo e ferramentas para ver duração, recuperação, uso e custo. Os campos de modelo por requisição mostram mudanças feitas por um resolvedor de modelo.
4. Para trabalho delegado, filtre por `root_thread_id`. Use `parent_thread_id`, `subagent_role`, `execution_id` e `segment_index` para identificar um segmento subordinado. Ao retomar, o subagente preserva o ID de thread e sessão, recebe `resumed_from_execution_id` e inicia outro trace.

O Link do disparo de um subagente conecta o contexto de trace válido em tempo real. O vínculo durável entre execuções pode sobreviver a esse contexto; se já não houver contexto ativo do pai, o subagente retomado inicia um trace novo. Cancelamentos normais são registrados como cancelamento, sem marcar o span como erro.

### Fases no host e inspeção de Skills

| Span ou campo                                            | Pergunta que ele responde                                                        |
| -------------------------------------------------------- | -------------------------------------------------------------------------------- |
| `harness_ui.prepare`                                     | A configuração, o carregamento de estado e a preparação do ambiente deram certo? |
| `harness_ui.finalize`                                    | O ambiente foi finalizado e a continuação foi salva?                             |
| `a13n.phase.step`                                        | Qual etapa de preparação ou finalização falhou?                                  |
| `a13n.ui.continuation.status`                            | Foi selecionada uma continuação para a próxima execução?                         |
| Resumos de Skills na raiz da operação e em `harness.run` | Quais Skills estavam disponíveis e quais foram lidas na thread?                  |

Se a resposta estiver visível, mas a operação do aplicativo tiver falhado, examine a finalização antes de repetir a tarefa. A execução do Harness pode terminar com sucesso mesmo quando o salvamento falha. O span registra a leitura de `SKILL.md`. Para ver como o agente aplicou o fluxo, confira as chamadas de ferramentas e as saídas posteriores.

## Conteúdo e limites

Escolha a política de conteúdo antes de exportar conversas reais:

| `A13N_HARNESS_TRACE_CONTENT` | Conteúdo coletado                                                                                      |
| ---------------------------- | ------------------------------------------------------------------------------------------------------ |
| `none`                       | Diagnóstico estrutural, sem os corpos normais das execuções                                            |
| `standard`                   | Entrada atual e saída final nas raízes das operações, além de conteúdo nativo de modelos e ferramentas |
| `full`                       | Conteúdo padrão, acrescido de binários e parâmetros de requisição das integrações subjacentes          |

A entrada e a saída da raiz de cada operação têm limite de 8 KiB cada. Consulte `a13n.input.capture`, `a13n.output.capture` e os indicadores de truncamento para identificar valores ausentes ou parciais. As raízes descrevem mídias nativas sem copiar binários, histórico completo, credenciais, exceções brutas ou corpos de checkpoints. Os spans dos modelos e ferramentas subjacentes têm regras de captura próprias. Mesmo com `none`, podem aparecer exceções, descrições de agentes, metadados e schemas de ferramentas. Consulte [Rastreamento do Harness](../a13n-harness/observation.md) ao escolher a política de exportação.

No encerramento, depois que as tarefas e os colaboradores terminam, o aplicativo esvazia a fila do próprio exportador fora do loop de eventos e dentro do tempo de espera disponível. A entrega depende da disponibilidade do exportador. Para retomar o trabalho, a fonte de referência é o estado da thread gravado no armazenamento local.
