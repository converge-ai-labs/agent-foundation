---
title: Operar coletores de ambientes
description: Configure coletores de telemetria via remote write e OTLP para sandboxes gerenciadas e dispositivos Envd com conexão reversa no Service.
---

Use esta referência de operação depois de conferir o [primeiro gráfico com Local Cache](environment-monitoring.md). Escolha onde coletar e armazenar as amostras, configure um coletor se necessário e verifique separadamente a ingestão e a cobertura das consultas. Os administradores do workspace selecionam as fontes de dados. Os operadores da implantação cuidam dos processos e das credenciais dos coletores.

## Escolher uma fonte de dados

Defina separadamente como coletar e como consultar o histórico. O coletor leva as amostras ao armazenamento; o backend de consulta permite que o Console as leia.

| Coleta     | Quando usar                                                     | O que configurar                                                                           |
| ---------- | --------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| `proxy`    | Para gráficos temporários ou conexões reversas de dispositivos. | Service e Redis, com exportação OTLP via HTTP e backend de consulta opcionais.             |
| `native`   | Quando um destino Envd gerenciado deve exportar diretamente.    | Um receptor OTLP. Adicione um backend de consulta para gerar gráficos.                     |
| `pull`     | Quando vmagent ou Alloy devem coletar as métricas dos destinos. | Um coletor e seu pipeline de entrega. Adicione um backend de consulta para gerar gráficos. |
| `external` | Quando você já opera a ingestão.                                | Um backend de consulta HTTP do Prometheus.                                                 |

**Local Cache** é a fonte integrada do modo `proxy` e tem configuração fixa. Administradores do workspace podem criar fontes personalizadas no Console ou com `POST /api/v1/metrics-data-sources`. O corpo abaixo, por exemplo, configura a exportação nativa e um destino separado para consultas:

```json
{
  "name": "Production metrics",
  "config": {
    "collection": "native",
    "export": {"endpoint": "https://ingest.example.com/v1/metrics", "protocol": "http/protobuf"},
    "query": {"endpoint": "https://metrics.example.com", "scope_labels": {"workspace_id": "ws_example"}}
  },
  "export_credentials": {"headers": {"Authorization": "Bearer <write-token>"}},
  "query_credentials": {"headers": {"Authorization": "Bearer <read-token>"}}
}
```

Substitua os endpoints, rótulos e tokens pelos do seu backend e selecione a fonte retornada no ambiente. Para exportação nativa via HTTP, informe a URL completa de métricas. Para gRPC, informe a origem do receptor. A exportação via proxy aceita HTTP/protobuf. Para os endpoints de consulta, informe a URL base da API, sem `/api/v1/query` ou `/api/v1/query_range`. Para cada destino, confira a política de endpoints da implantação, a cadeia de confiança TLS e a conectividade de rede.

As credenciais são criptografadas e só podem ser gravadas. As respostas informam apenas se estão configuradas. Ao atualizar, omita a credencial para mantê-la, envie `null` para removê-la ou forneça um objeto para substituí-la. Ao alterar um destino, substitua ou remova explicitamente a credencial correspondente. Use [atualizações condicionais](http.md#concurrency-control). Antes de excluir uma fonte, desvincule todos os ambientes e dispositivos.

No backend, restrinja as credenciais de leitura aos dados que o workspace tem permissão para consultar. Os rótulos de escopo filtram as consultas integradas. Consultas PromQL arbitrárias exigem privilégios de administrador do workspace e podem acessar dados fora desses rótulos. Os endpoints de monitoramento são para pessoas e aplicativos e ficam fora do alcance das ferramentas dos agentes e do MCP. Erros de consulta do backend aparecem na interface sem recorrer ao **Local Cache**.

> [!WARNING]
> A exportação nativa entrega a credencial de escrita ao processo de destino. Usuários e agentes com acesso de execução nesse destino podem ler e reutilizar a credencial. Use credenciais exclusivas para escrita, com escopo restrito no receptor, e só conceda acesso de execução a quem você confia nesse escopo de ingestão. Rótulos não comprovam a identidade das amostras. Se as credenciais do receptor precisarem ficar fora do destino, use `pull` ou `proxy`.

## Confirmar uma predefinição da implantação

O operador pode oferecer uma predefinição de coleta `pull` e consulta a uma lista explícita de workspaces. Em um workspace autorizado, um administrador pode criar uma fonte com base nessa predefinição:

1. Abra **Add data source** e confira o coletor e o endpoint de consulta preenchidos previamente.
2. Mantenha **Use deployment query credentials** em **No** ou selecione **Yes** para usar o token de leitura atual da implantação no endpoint original. Alterar o endpoint limpa essa seleção.
3. Selecione **Save data source** e vincule a fonte a um ambiente. A predefinição só preenche o formulário; a criação da fonte e o vínculo exigem essas ações.

Se o carregamento falhar, tente novamente ou selecione **Configure manually**. Reabra o formulário se os dados públicos da predefinição mudarem. Ao herdar a credencial, o Service salva uma cópia criptografada no servidor e mantém o token fora do navegador. A rotação posterior da credencial na implantação ou a remoção da predefinição não altera as fontes salvas. Substitua explicitamente as credenciais dessas fontes.

Clientes da API consultam `GET /api/v1/metrics-data-sources/deployment-preset` e criam a fonte com o `deployment_preset_revision` retornado e, se quiserem herdar a credencial, `use_deployment_query_credentials: true`. Escolha entre herdar as credenciais de consulta e informá-las explicitamente. A consulta da predefinição exige privilégios de administrador e retorna `null` se o monitoramento ou o coletor não estiverem configurados ou se o workspace não for elegível. A lista de permissões determina quais workspaces podem consultar a predefinição. Aplique o isolamento das consultas de métricas no próprio backend.

Os operadores configuram a predefinição nas [configurações do Service](configuration.md#environment-monitoring) ou na [implantação via Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes#environment-monitoring-collectors).

## Configurar um coletor opcional

Siga esta seção para a coleta `pull`. O Service grava um fragmento de configuração da coleta e solicita o recarregamento. O pipeline de entrega do coletor envia as amostras ao seu armazenamento. Configure separadamente o endpoint de consulta ao histórico.

Se o Helm gerenciar o vmagent, habilite `monitoring.vmagent.enabled` e configure o destino de remote write. O chart fornece um processo de escrita dedicado, fragmentos compartilhados protegidos, recarregamento pela interface de loopback e uma fila persistente de encaminhamento. Siga as [instruções de ciclo de vida do Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes#environment-monitoring-collectors) para drenar a fila e desativar o coletor. O PVC é preservado ao desabilitar ou desinstalar o coletor. Isole um nó inacessível antes de forçar sua substituição.

Para uma instalação externa do vmagent ou Alloy:

1. Monte um **diretório** compartilhado e protegido no Service e no coletor. Os arquivos gerados são substituídos de forma atômica, por isso a montagem de um único arquivo não funciona nesse caso.
2. Use UIDs compatíveis para que os dois processos possam ler os fragmentos com modo `0600`. Esses fragmentos contêm as credenciais dos listeners, que também autorizam o acesso via EIP.
3. Use armazenamento com suporte a bloqueios consultivos POSIX e renomeação atômica. Processos que substituírem o processo de escrita devem usar o mesmo diretório.
4. Defina `writer = true` em exatamente um processo `all` ou `control` por coletor. As outras réplicas da API anunciam o mesmo coletor com `writer = false`.
5. Permita que o coletor alcance os listeners HTTP dos destinos e que o processo de escrita acesse o endpoint de recarregamento protegido. O Service acrescenta `/-/reload` à origem ou ao prefixo do gateway configurado. Defina os `headers` opcionais de recarregamento nas configurações protegidas do Service.

### vmagent

Crie o arquivo `a13n-managed.yml` com o conteúdo `[]` no diretório compartilhado e defina suas permissões como 0600. Inclua o caminho pelo qual o coletor acessa esse arquivo na configuração existente do vmagent:

```yaml
scrape_config_files:
  - /etc/vmagent/a13n/a13n-managed.yml
```

Mantenha os jobs de coleta existentes e `-remoteWrite.url`. Configure o Service com o caminho da sua própria montagem:

```toml
[monitoring.collectors.vmagent]
directory = "/var/lib/a13n/vmagent"
endpoint = "http://vmagent:8429"
allow_http_reload = true
writer = true
```

O Service substitui apenas `a13n-managed.yml`, que contém uma lista de jobs de coleta, e solicita o recarregamento. O operador continua responsável pela configuração principal e pelas opções de entrega.

### Grafana Alloy

Execute o Alloy com um diretório de configuração que contenha o receptor e os pipelines. Se a configuração definir `prometheus.remote_write "metrics"`, configure o Service para usar esse receptor:

```toml
[monitoring.collectors.alloy]
directory = "/var/lib/a13n/alloy"
endpoint = "http://alloy:12345"
allow_http_reload = true
receiver = "prometheus.remote_write.metrics.receiver"
writer = true
```

Monte o mesmo diretório no Alloy. O Service substitui apenas `a13n-managed.alloy`. O receptor indicado, o destino e as credenciais já devem estar configurados nos seus próprios arquivos. O OpenTelemetry Collector e o Prometheus Server podem participar de pipelines mantidos pelo operador, mas o Service não fornece adaptadores para configurar a coleta neles.

### Reconciliação e desativação

Crie uma fonte com a configuração `{"collection":"pull","collector":"vmagent"}` ou `{"collection":"pull","collector":"alloy"}` e uma configuração `query` separada para os gráficos. Vincule a fonte a um destino HTTP compatível e confira cada etapa:

| Verificação                                 | O que confirma                                     | Próxima verificação                                                                |
| ------------------------------------------- | -------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `/api/v1/metrics-data-sources/capabilities` | Há um coletor configurado.                         | Consulte o status em `/metrics/collector` do ambiente.                             |
| `reload_requested`                          | O coletor aceitou a solicitação de recarregamento. | Confira a configuração aplicada e o estado da coleta no coletor.                   |
| Coleta bem-sucedida                         | O coletor consegue ler as métricas do destino.     | Verifique a entrega ao armazenamento e consulte um intervalo recente do histórico. |

Por padrão, a reconciliação ocorre a cada 30 segundos e considera até 512 destinos por coletor. `truncated: true` indica que há recursos no inventário além do limite de varredura ou de destinos. Destinos incompatíveis ou indisponíveis são omitidos e informados no resultado. Solicitações de recarregamento que falham são repetidas no ciclo seguinte. O vmagent aplica o recarregamento de forma assíncrona.

Para desativar a coleta de um destino, desvincule ou desabilite sua fonte com o processo de escrita em execução. Confira se o próximo ciclo de reconciliação bem-sucedido remove o job. Antes de parar um processo de escrita externo ou desabilitar o monitoramento, remova o fragmento gerenciado e recarregue o coletor manualmente. Parar o processo de escrita mantém ativos os jobs já carregados.

## Conectar um dispositivo por conexão reversa

Cadastre um dispositivo de monitoramento quando um destino Envd precisar iniciar a conexão com o Service. O cadastro é separado dos ambientes de execução e não cria montagem nem destino para executar tarefas.

1. Como administrador do workspace, crie o registro com a identidade nativa esperada do dispositivo e uma fonte `proxy`.
2. Guarde o token de conexão retornado uma única vez na criação. Consultas de metadados não recuperam esse token.
3. Habilite a amostragem do Envd e configure o transporte reverso para `/api/v1/devices/{device_id}/connect`, com WSS e o subprotocolo `eip.v1`. Envie o token de conexão no cabeçalho de autorização com o esquema Bearer.
4. Selecione o dispositivo no Console e confira se há métricas recentes. A réplica receptora mantém a conexão e o histórico temporário. As demais réplicas encaminham as consultas autorizadas para ela.

Apenas para desenvolvimento com conexão direta por loopback, `A13N_MONITORING__ALLOW_LOOPBACK_WS=true` permite WS. Mantenha essa opção desabilitada atrás de proxies reversos. Quando o proxy terminar a conexão TLS, configure `server.trusted_proxies` para que o Service aceite o cabeçalho confiável que indica o esquema seguro. As conexões rejeitam credenciais na string de consulta, cabeçalhos Origin de navegadores e autenticação somente por cookie.

A rotação do token, a desativação ou desvinculação do registro e a perda de titularidade encerram a conexão. Dispositivos com conexão reversa não podem usar `pull` porque não expõem um endpoint HTTP que o coletor possa acessar. O histórico de dispositivos nos modos `native` e `external` usa ingestão gerenciada pelo operador e pode ser consultado sem conexão reversa ativa.

## Consultar e dimensionar o histórico temporário

Consultas de tipo predefinido selecionam uma métrica e um intervalo. `history = "configured"` usa o backend de consulta selecionado ou o buffer do proxy caso não haja backend configurado. `history = "temporary"` seleciona esse buffer explicitamente. Adicione `include_snapshot = true` para obter o snapshot mais recente do EIP ao montar uma visão geral ou de inventário.

| Histórico do Local Cache                                                     | Retenção                       |
| ---------------------------------------------------------------------------- | ------------------------------ |
| Métricas de visão geral do tipo gauge, agregadas por minuto                  | 24 horas                       |
| Taxas de rede por interface e taxas de I/O de disco e cgroup por dispositivo | 1 hora, até 64 fontes por tipo |

Confira a cobertura e o truncamento em cada resultado. Zerar contadores ou substituir fontes interrompe a continuidade das taxas. Observações ausentes ou desatualizadas deixam lacunas. Interfaces e discos mantêm identidades distintas. O histórico de métricas de pressão e do sistema de arquivos exige um backend externo.

O proxy aceita 64 conexões por processo de controle por padrão, com limite configurável de até 512. Com o inventário completo, o histórico numérico usa menos de 2 MiB por conexão, além do consumo de objetos, snapshots e exportações. Dimensione a memória do processo antes de aumentar a capacidade. Se o banco de dados ficar indisponível, o histórico existente e as conexões reversas podem ser preservados por até três intervalos de coleta enquanto o Redis ainda reconhecer o processo responsável. Observações, consultas e exportações aguardam a validação das autorizações vigentes. Indisponibilidade mais longa ou perda da titularidade no Redis descarta o cache.

Por padrão, consultas externas permitem oito solicitações simultâneas, têm tempo limite de cinco segundos e aceitam respostas de até 4 MiB. Cada consulta aceita até 200 séries, 90 dias de histórico e 11.000 pontos por série. Escolha um passo adequado à largura do gráfico. As taxas externas usam janelas de cinco minutos em PromQL; as taxas temporárias usam observações consecutivas, por isso as estimativas podem divergir. Consulte a [referência de configurações](configuration-reference.md#monitoring) para ver os limites e use armazenamento externo para obter histórico persistente ou atender frotas maiores.
