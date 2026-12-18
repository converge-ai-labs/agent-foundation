---
title: Monitorar ambientes
description: Acompanhe gráficos de CPU, memória, disco e rede de sandboxes no Console e conecte o Prometheus ou o VictoriaMetrics para consultar o histórico de telemetria dos ambientes.
---

Monitore a atividade de CPU, memória, rede e disco de um destino Envd independentemente das execuções do agente. Comece com **Local Cache** para gerar gráficos sem um banco de métricas. Use um backend externo quando precisar de histórico persistente. Para acompanhar a integridade do próprio Service e o consumo das execuções, consulte [Monitoramento do Service](monitoring.md).

## Vincular e verificar um ambiente

Você precisa de permissão para gerenciar o ambiente, de um destino Envd compatível e de uma implantação do Service com monitoramento habilitado. O **Local Cache** funciona com destinos HTTP externos e destinos gerenciados Docker/E2B com `envd_http`. O destino deve estar em execução e com a amostragem do Envd habilitada.

1. Abra o ambiente no Console. Em **Monitoring**, selecione **Configure**.
2. Defina **Metrics data source** como **Local Cache** e selecione **Save selection**. Para um novo ambiente gerenciado Docker/E2B com `envd_http`, selecione a fonte antes de criá-lo para que o Service habilite a amostragem a cada 10 segundos.
3. Se o destino já existir e não coletar amostras, peça ao operador que habilite a [amostragem do Envd](../a13n-envd/configuration.md#system-information-and-resource-monitoring). Selecionar uma fonte ou iniciar um ambiente existente não altera a configuração do daemon.
4. Aguarde o destino gerar amostras e selecione **Open dashboard**. Escolha um intervalo recente e abra **Query details** para verificar se os dados estão atualizados e qual período cobrem de fato. Execute uma carga de trabalho típica para observar as mudanças no consumo de recursos.

O **Local Cache** guarda as amostras na memória do processo do Service responsável pela coleta. O Redis coordena entre as réplicas qual processo é responsável e como as consultas são encaminhadas. Reiniciar o processo ou transferir a responsabilidade para outra réplica pode descartar o histórico. Use um backend externo para manter os dados nesses casos.

Você também pode consultar os últimos 15 minutos via HTTP. Defina `A13N_SERVICE_URL` como a origem do Service, `A13N_API_KEY` como uma chave do workspace com acesso de leitura e `ENVIRONMENT_ID` como o ID do ambiente selecionado. Para um ambiente privado, é preciso também ser proprietário ou administrador. O exemplo abaixo usa `curl` e a saída de `date` em segundos Unix:

```sh
END=$(date +%s)
START=$((END - 900))
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  --data "{\"metric\":\"system_memory_used_bytes\",\"history\":\"temporary\",\"start\":$START,\"end\":$END,\"step\":60}" \
  "${A13N_SERVICE_URL%/}/api/v1/environments/$ENVIRONMENT_ID/metrics/query"
```

No caso do **Local Cache**, consulte `observation.status` e `history.series`. Depois de salvar o vínculo, confirme que a coleta está ativa observando se chegam amostras recentes e aparecem pontos no gráfico. Se o gráfico continuar vazio, confira primeiro a fonte selecionada, se o destino está pronto e se a amostragem está habilitada. Para fontes por coleta ativa (`pull`), consulte também `GET /api/v1/environments/{environment_id}/metrics/collector` e o status do destino no coletor.

Clientes da API definem `metrics_data_source_id` na criação ou usam `PUT /api/v1/environments/{environment_id}/metrics-binding` com a ETag do ambiente em `If-Match`. Defina o ID da fonte como `null` para remover o vínculo. A seleção de fontes personalizadas em destinos externos e o uso de rótulos de identidade personalizados exigem aprovação de um administrador.

Na criação de ambientes gerenciados, `metrics_application` registra a versão da fonte e o modo de coleta usados na inicialização. O campo `applied_at` confirma que o ambiente foi criado com esses parâmetros. Verifique a ingestão no receptor. Alterações posteriores na seleção de fontes `proxy` ou `pull` podem mudar a coleta em andamento se o destino já gerar amostras. Alterar o exportador nativo exige reconfigurar ou substituir o destino. Ao desvincular ou desabilitar uma fonte, as credenciais já injetadas permanecem no destino até que o exportador seja desativado ou reconfigurado.

## Usar painéis no Console

Abra **Environments → Metrics** e selecione um ambiente ou dispositivo de monitoramento. Busque no seletor por nome, ID ou rótulos como `region=west` e combine a busca com filtros de tipo, status e fonte de dados.

Use o botão de intervalo para escolher um período recente, datas absolutas ou atualização automática. Arraste sobre o gráfico para ampliar um trecho e clique em **Back to live** para retomar a atualização em tempo real. Passe o cursor sobre o gráfico para comparar valores no mesmo instante, clique nas legendas para ocultar séries ou use a busca de séries nos painéis com mais de quatro.

Para adaptar o painel integrado **Environment overview** ou editar um painel personalizado:

1. Selecione **Edit dashboard** e adicione ou edite um painel de visualização.
2. Escolha uma métrica de tipo predefinido para ambiente ou dispositivo. Administradores também podem selecionar uma fonte de dados e escrever consultas PromQL. O **Local Cache** aceita apenas métricas de tipo predefinido.
3. Selecione **Run queries**, confira o resultado e selecione **Apply panel**. Defina a unidade, o formato de visualização (série temporal ou estatística) e o tamanho do painel.
4. Arraste os painéis para posicioná-los e selecione **Save dashboard** para compartilhar o layout. Use **Discard** para descartar o rascunho. **Restore defaults** carrega o layout integrado no rascunho para você salvá-lo.

Para editar painéis, é necessário ter acesso de escrita no workspace. O rascunho de cada painel é mantido enquanto você navega no aplicativo. Salve antes de recarregar a página ou sair da conta. Se outra pessoa salvar antes de você, seu rascunho continua disponível até que você o recarregue explicitamente.

Os gráficos solicitam cerca de 600 passos de avaliação e exibem até 32 séries por painel. Use **Query details** para conferir truncamento, retenção e cobertura e, se necessário, restrinja as consultas maiores. Se uma atualização falhar, o resultado anterior pode continuar visível, identificado como tal, junto à mensagem de erro. As observações ausentes aparecem como lacunas no gráfico. Os layouts dos painéis são persistentes; as amostras do **Local Cache** são temporárias.

## Escolher uma fonte de dados

<span id="confirm-a-deployment-preset"></span> <span id="bootstrap-an-optional-collector"></span> <span id="vmagent"></span> <span id="grafana-alloy"></span> <span id="reconciliation-and-retirement"></span> <span id="connect-a-reverse-device"></span> <span id="query-and-size-temporary-history"></span>

- [Operar coletores de ambientes](environment-collectors.md)
