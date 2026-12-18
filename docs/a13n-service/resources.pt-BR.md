---
title: Fundamentos de recursos
description: Entenda a propriedade de recursos de workspace no Service, concorrência otimista com ETag/If-Match, semântica somente escrita de credenciais e fixação de revisões.
---

Para construir um agente de notas de projeto, primeiro conecte uma conta de provedor, salve um modelo desse provedor e selecione o modelo em um agente. Adicione uma conexão para ferramentas de sistemas de negócio ou um template de ambiente para trabalho com arquivos. Esses objetos salvos são **recursos de workspace**. Esta página explica como identificá-los, alterá-los e desativá-los.

Para os passos de criação, consulte [Modelos](models.md), [Ferramentas e conexões](tools.md), [Skills](skills.md), [Ambientes](environments.md), [Memória](memory.md) ou [Arquivos e webhooks](files-and-webhooks.md).

## Workspaces

Selecione o workspace antes de configurar recursos. Cada recurso pertence a um único workspace e permanece nele; suas referências devem apontar para recursos desse mesmo workspace. Um modelo, por exemplo, seleciona um dos provedores de modelo do workspace. Uma requisição a um recurso fora do workspace selecionado retorna `404`.

As coleções da API ficam sob `/api/v1`, como `/api/v1/agents`. As credenciais selecionam o workspace conforme descrito em [Convenções HTTP](http.md#workspace). Criar e alterar recursos exige `write`; inscrições de webhook exigem `admin`. No Console, gerencie contas de provedores em **Workspace settings → Providers**.

## Ciclos de vida

Escolha a operação de acordo com o que você está alterando:

| Alteração                                                                       | O que acontece                                                                                                                                        |
| ------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| Editar um provedor, modelo, conexão, template de ambiente, inscrição ou memória | O recurso ativo é alterado diretamente. Campos versionados modificados incrementam sua `version`; usos posteriores passam a resolver o recurso atual. |
| Editar a configuração de um agente ou skill                                     | O Service publica uma revisão imutável e numerada. O cabeçalho (`head`) identifica o recurso e seleciona sua revisão padrão.                          |
| Renomear um agente ou skill, ou alterar sua descrição ou rótulos                | Apenas o cabeçalho é alterado; suas revisões de configuração permanecem intactas.                                                                     |

Uma Run fixa as revisões que aceita; alterar o padrão de um agente vale para Runs subsequentes sem revisão fixada, enquanto Runs já aceitas terminam na revisão fixada. Recursos ativos permanecem ativos: desabilitar um provedor ou conexão bloqueia novos usos. Publicar uma configuração idêntica ao padrão atual retorna essa revisão com `201`, sem alterar o cabeçalho, mesmo com `make_default: false`.

Use a operação de encerramento do recurso quando ele não for mais necessário:

| Recurso                         | Operação e resultado                                                                                                 |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| Provedores, modelos             | `PATCH {"enabled": false}` interrompe novos usos. Provedores não utilizados também podem ser excluídos; veja abaixo. |
| Conexões, templates de ambiente | `PATCH {"enabled": false}` interrompe novos usos. `POST …/revoke` remove a credencial de uma conexão.                |
| Agentes, skills                 | `POST …/archive` mantém o cabeçalho e o histórico de revisões; `POST …/unarchive` restaura a disponibilidade.        |
| Assets                          | `DELETE` encerra o asset mantendo seus bytes legíveis para histórico.                                                |
| Inscrições, ambientes           | Use a operação `DELETE` do tipo correspondente.                                                                      |
| Memórias independentes          | `DELETE` remove montagens, arquivos e histórico, ou limpa o namespace de registros. Veja [Memória](memory.md).       |

## Convenções comuns

Use uma **chave de modelo** (`model key`) nos caminhos de modelo e na configuração do agente. As chaves são imutáveis e únicas no workspace: de 1 a 128 letras minúsculas, dígitos, `-` e `.`, começando por letra ou dígito (`^[a-z0-9][a-z0-9.-]{0,127}$`). Visualizações de modelos não têm `id`. Outros recursos usam IDs com prefixo de tipo, como `ap_…` para agentes e `sk_…` para skills; revisões têm seus próprios IDs.

Leia o recurso atual e guarde seu ETag antes de atualizar. Envie exatamente esse valor em `If-Match`; um valor desatualizado retorna `412`, e a ausência de um valor obrigatório retorna `428`. Siga o [exercício completo de atualização condicional](http.md#concurrency-control) e releia o recurso para confirmar a alteração.

Use até 32 `labels` em agentes, skills e templates de ambiente para organizar recursos. Filtre com `?label=key:value`; até oito seletores podem ser combinados e todos devem corresponder. Listagens de agentes e skills também aceitam `q` para busca por nome/descrição sem distinção entre maiúsculas e minúsculas e `archived=true|false`. As visualizações incluem IDs de criador/editor e timestamps; a [trilha de auditoria](identity.md#audit) registra as alterações nos recursos.

## Provedores

Um provedor armazena uma conta de backend configurada. Escolha o tipo conforme a necessidade:

| Tipo          | Uso                                                          |
| ------------- | ------------------------------------------------------------ |
| `model`       | [Inferência de modelos](models.md)                           |
| `web`         | [Busca e raspagem na web](tools.md#web-search-and-scrape)    |
| `environment` | [Ambientes de execução](environments.md)                     |
| `connector`   | [Conexões de conectores](tools.md#composio-connections)      |
| `memory`      | [Memórias de registro](standalone-memory.md#record-memories) |
| `browser`     | [Contas de navegador gerenciado](browsers.md)                |

1. Abra **Workspace settings → Providers**, escolha a categoria e adicione um provedor do tipo desejado.
2. Preencha sua configuração e credenciais. O Console monta o formulário a partir de `GET /api/v1/provider-types/{kind}`: a resposta contém os JSON Schemas de configuração/credenciais, os requisitos de credenciais e links de configuração. Tipos de modelo também descrevem APIs/parâmetros; tipos web listam operações; tipos de ambiente descrevem receitas e suporte a ciclo de vida.
3. Salve o provedor e use seu ID ao criar o modelo, conexão, template ou memória dependente. Clientes de API criam o recurso em `/{kind}-providers` com `type`, `name`, `config` e a credencial exigida por aquele tipo.
4. Execute o teste do provedor quando suportado e, em seguida, teste o fluxo real. `POST …/{provider_id}/test` exige `run` e retorna `succeeded`, `failed` ou `unsupported`. Depois que a verificação de conectividade passar, teste o recurso em uma execução real de agente para validar permissões de ponta a ponta.

Um resultado `unsupported` indica que o tipo não possui sonda de teste; valide-o por meio de uma execução. Tipos web não possuem sonda. Entre os tipos de ambiente, apenas o Docker é testado, fazendo ping no engine sem criar nada. Tipos de modelo usam sua sonda de conexão declarada; provedores de memória listam uma página de um namespace não utilizado por nenhuma memória.

Ao rotacionar credenciais ou alterar um endpoint, tenha em mente estas regras de atualização:

- Credenciais são criptografadas e somente escrita; as visualizações expõem apenas `credential_configured`. Em um `PATCH`, fornecer `credential` substitui o valor, `null` o remove e omiti-lo preserva o valor salvo.
- Alterar `config`, incluindo sua URL base, preserva uma credencial omitida e cabeçalhos extras de provedor de modelo omitidos. Um `extra_headers` vazio também preserva os valores salvos; defina um cabeçalho específico como `null` para removê-lo. A nova configuração deve permitir a credencial e os nomes de cabeçalho mantidos.
- Endpoints devem atender à [política de saída](configuration.md#outbound-requests) da implantação. HTTP simples exige permissão explícita de origem. Essa política permite endereços IP privados; aplique restrições de rede na fronteira da implantação.

Desabilite um provedor com `PATCH {"enabled": false}` para impedir novos usos. A manutenção dos ambientes já existentes continua normalmente. Para remover um provedor sem uso, abra sua caixa de diálogo de edição, selecione **Delete** e confirme. Isso remove permanentemente a configuração local e as credenciais no Service, mantendo intactos a conta no fornecedor externo e os recursos nativos. Referências de recursos, configurações retidas ou limpezas pendentes bloqueiam a exclusão com `provider_in_use`; nesse caso, desabilite o provedor. [Provedores de ambiente](environments.md#providers) exibem referências de templates e ambientes antes da exclusão.

## Credenciais de saída

Uma credencial de saída armazena um token estático para requisições HTTPS controladas do Envd. Ela pertence a um único workspace e usa um ID `ecred_…`. Criar, editar, rotacionar e revogar exige permissão `write` no workspace. Os valores são criptografados e somente escrita; consultas retornam apenas metadados e versões.

No Console, abra **Capabilities → Credentials**. Selecione **Add credential** para criar um recurso de token e abra sua página de detalhes para editar metadados, rotacionar o token ou inspecionar a aplicação nas Sessions. **Configuration** mostra os domínios imutáveis e a ação de revogação. Os campos de token iniciam vazios e são limpos ao fechar o diálogo; valores salvos não podem ser lidos de volta. Um salvamento bem-sucedido confirma a versão exibida no Service. **Sync active Sessions** solicita uma nova tentativa assíncrona e mantém Sessions ociosas desconectadas. A visualização de aplicação é atualizada a cada dez segundos enquanto aberta. O inspetor de detalhes do Ambiente também conta com a seção **Credentials**; expanda-a para inspecionar referências de credenciais e o estado de aplicação naquele ambiente.

1. Crie o recurso com `POST /api/v1/egress-credentials`, informando `name`, `description` opcional, `allowed_hosts` e `value`. Os hosts permitidos devem ser nomes DNS ASCII exatos, como `api.github.com`; URLs, endereços IP e curingas são recusados. O token deve ter de 1 a 8192 bytes UTF-8 sem caracteres de controle ASCII.
2. Leia o recurso e guarde seu ETag. Use `PATCH /api/v1/egress-credentials/{id}` com `If-Match` para editar nome ou descrição. `allowed_hosts` é fixo após a criação; crie um novo recurso para alterá-lo.
3. Rotacione com `PUT /api/v1/egress-credentials/{id}/value`, `If-Match` e `{"value": "<new token>"}`. A resposta retorna `202` e a nova `credential_version`. Edições de metadados alteram apenas a `version` comum.
4. Revogue com `POST /api/v1/egress-credentials/{id}/revoke` e `If-Match`. Isso apaga o valor armazenado e marca a credencial como revogada de forma permanente. Crie um novo recurso para retomar o uso; não há operação de restauração nem exclusão definitiva.

Use `GET /api/v1/egress-credentials/{id}/sessions` para inspecionar o estado de aplicação de cada Session, ou `GET /api/v1/environments/{id}/credential-sessions` para um Ambiente específico. Siga `next_cursor` sem alterar o destino. `applied` indica que a última versão confirmada corresponde à Session nativa registrada, sem sondar se essa conexão está online. `pending` e `retry` referem-se a uma execução ativa rastreada, `on_next_use` aguarda uma nova conexão, `on_create` aguarda a criação nativa e `unknown` indica que a Session atual não pode ser confirmada. A revogação só é confirmada em uma Session quando a versão revogada da credencial é aplicada nela.

`POST /api/v1/egress-credentials/{id}/sync` exige `write` no workspace e retorna `202` após solicitar uma nova verificação de versão pelos responsáveis das Sessions ativas. Funciona para recursos ativos e revogados, não altera a versão do recurso, dispensa `If-Match` e mantém Sessions ociosas desconectadas; consulte os endpoints de aplicação de Session acima para acompanhar o progresso da propagação.

Um `202` confirma que o Service salvou a rotação ou revogação e enfileirou atualizações assíncronas de Session; revogue tokens comprometidos diretamente no provedor externo também. Escritas de credenciais não ficam disponíveis em ferramentas de plataforma de agentes nem no MCP de gerenciamento; o MCP expõe apenas consultas de metadados.

Para selecionar credenciais para um Agente, abra **Environment → Default Session configuration** no editor. Configure saída HTTPS controlada, destinos permitidos e um vínculo de credencial como `GH_TOKEN` para `api.github.com`. Todo domínio de injeção também precisa estar nos destinos permitidos quando uma lista de permissão estiver em uso. **Agent usage preview** exibe a variável e um exemplo de comando. Salve o Agente para publicar esses padrões para novos vínculos de ambiente primário; vínculos de conversas existentes mantêm sua própria configuração. **Edit Session JSON** preserva o acesso às demais configurações de Session e atualiza o rascunho antes do salvamento. Ao importar um Agente para outro workspace, é necessário selecionar credenciais disponíveis nesse workspace.

Em uma conversa existente, abra **Session configuration** na montagem de ambiente para inspecionar ou editar o vínculo persistente. Salvar exige permissão `run` no workspace e vale para Runs posteriores; uma Run já aceita mantém sua configuração, e uma nova Run não pode substituir uma política de Session enquanto houver trabalho em andamento usando esse vínculo. Conflitos preservam seu rascunho: carregue a versão atual, compare-a com seu rascunho e salve explicitamente. Nos detalhes da Run, expanda **Environments and memory → Captured Session configuration** para inspecionar as referências aceitas para aquela Run (a versão atual da credencial exibida mostra a versão mais recente do recurso para comparação com o snapshot capturado pela Run).

Cada página de aplicação inclui contagens de `summary` para toda a coleção, exibidas pelo Console acima das referências paginadas. Cada versão de vínculo conta uma vez, mesmo com múltiplas variáveis, e só conta como confirmada quando todas as referências selecionadas estão aplicadas. As contagens também distinguem vínculos aguardando sincronização ativa, nova tentativa, próximo uso, criação e estado não confirmado. Essas contagens não sondam conexões nativas.
