---
title: Engenharia junto ao cliente (FDE)
sidebarTitle: Engenharia junto ao cliente
description: 'Implante o Service de ponta a ponta na nuvem do cliente, em um ambiente auto-hospedado: prepare a infraestrutura, conecte modelos e servidores MCP, defina as aprovações de ferramentas e transfira a operação.'
---

Entregue um fluxo de trabalho completo ao cliente antes de ampliar a plataforma. Por exemplo, crie um agente que leia as anotações de um projeto e proponha próximos passos. A equipe do cliente pode testar o resultado e aprovar as alterações em seus sistemas. Este guia cobre a implantação, a integração, a aceitação e a transferência da operação.

O Service executa o Console, a API HTTP, os workers e o armazenamento gerenciado na infraestrutura do cliente. Escolha backends de modelos, ferramentas, traces e memória baseada em registros de acordo com os requisitos de dados do cliente. Esses backends recebem os dados que o Service lhes envia. Se o cliente quiser executar agentes no mesmo processo de um aplicativo Python existente, incorpore o [Harness](../a13n-harness/index.md) diretamente.

```mermaid
flowchart TB
    Deploy["Implantar o Service"] --> Models["Conectar modelos"]
    Models --> Systems["Conectar sistemas"]
    Systems --> Build["Criar agentes"]
    Build --> Control["Controlar chamadas de ferramentas"]
    Control --> Review["Revisar execuções"]
    Review --> Build
    Review --> Handover["Transferir a operação"]

    class Deploy,Build,Control,Review a13n
    class Models,Systems ext
    class Handover success
```

## Implantar na nuvem do cliente

Comece com uma conta de implantação do cliente, uma URL pública acordada e responsáveis pelo PostgreSQL, Redis, armazenamento de objetos e chaves de criptografia. Todos os processos do Service devem usar os mesmos armazenamentos persistentes e o mesmo conjunto de chaves. Para armazenar objetos, use um bucket compatível com S3 ou um volume compartilhado.

1. Escolha entre [Docker Compose em um único host](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#single-host-deployment-with-native-docker) e [Helm no Kubernetes](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes). O Service também está disponível no pacote Python `a13n-service`. As imagens de contêiner publicadas são compatíveis com `linux/amd64` e `linux/arm64`. O chart do Helm executa Deployments de controle e de workers, além de um Job de migração. Disponibilize separadamente o banco de dados, o Redis e o armazenamento de objetos do cliente.
2. Configure a [infraestrutura necessária](configuration.md#required-infrastructure) e, se for o caso, um [proxy de saída](configuration.md#outbound-proxies). Aplique as variáveis de proxy a cada processo do Service que precisar delas.
3. [Crie o primeiro administrador](get-started.md#initialize-a-shared-deployment) antes de abrir o acesso a outras pessoas.
4. Verifique `/readyz` nos processos implantados e entre no Console. Um processo pronto concluiu a inicialização. Teste o acesso ao modelo na próxima etapa. Resolva qualquer resposta `degraded: ["redis"]` antes de aceitar a implantação compartilhada.

Registre a versão escolhida, o local da configuração e os responsáveis pela infraestrutura para a transferência da operação. Consulte o guia de implantação para configurar a rede e o armazenamento na plataforma do cliente.

## Usar as contas de modelos do cliente

Conecte uma conta de provedor de modelos aprovada no workspace do cliente, salve um modelo habilitado e envie uma solicitação curta de texto com ele para verificar a conexão de inferência de ponta a ponta.

| Infraestrutura do cliente                     | Configuração a verificar                                                                                                                                                                                          |
| --------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Azure OpenAI, AWS Bedrock ou Google Vertex AI | Selecione `azure_openai`, `aws_bedrock` ou `google_vertex`. O Vertex AI aceita uma conta de serviço do Google Cloud ou um gateway com chave de API.                                                               |
| Gateway de modelos                            | Defina `base_url` nos tipos de provedor compatíveis. Até 32 cabeçalhos adicionais podem enviar valores de roteamento ou cobrança. Os valores são armazenados de forma criptografada e não aparecem nas respostas. |
| Servidor de modelos na rede do cliente        | Defina a origem do servidor como `base_url`. Se a origem usar HTTP sem TLS, adicione-a a `providers.http_origins`.                                                                                                |

Consulte [Provedores de modelos](model-providers.md) para conhecer os campos do tipo selecionado. Defina os [preços do modelo](models.md#usage-and-prices) e, depois da solicitação de teste, confira o consumo registrado e o custo calculado.

## Conectar os sistemas do cliente

Escolha a integração necessária para a primeira tarefa:

| Se a tarefa exigir                                                         | Configure                                                                                                                                                                           |
| -------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Ler ou alterar dados em um sistema de negócio por meio de suas ferramentas | Uma [conexão](tools.md#connections) MCP remota autenticada com OAuth, um token do tipo Bearer ou cabeçalhos estáticos. Use `config.tools` para selecionar as ferramentas pelo nome. |
| Trabalhar em um computador já usado pelo cliente                           | Execute `a13n-envd` nessa máquina e [registre um destino externo](environments.md#register-an-external-target). Somente a identidade que registrou o destino pode montá-lo.         |
| Criar arquivos ou executar comandos em uma sandbox                         | Um [provedor de ambientes](environments.md#providers) que use o Docker Engine do cliente ou sua conta em um serviço de sandboxes.                                                   |

Teste uma operação que não altere dados, como ler uma anotação conhecida de um projeto, com a identidade que executará o fluxo de trabalho. Confira o resultado retornado e o sistema do cliente. Resolva falhas de autenticação, rede ou seleção de ferramentas antes de adicionar a integração ao agente.

## Criar agentes com o cliente

1. Abra o [Agent Composer](agent-composer.md) e descreva os dados de entrada e o resultado esperado: “Leia estas anotações de projeto e proponha próximos passos com seus responsáveis. Peça autorização antes de criar tarefas no nosso sistema.”
2. Revise as instruções propostas, o modelo selecionado e as ferramentas. Aprove as alterações de recursos que correspondam à tarefa acordada.
3. Peça à equipe do cliente que [teste o agente salvo no Console](use-platform.md) com anotações representativas. Verifique se o resultado identifica ações concretas e sinaliza quando o responsável é desconhecido.
4. Ajuste o agente e teste novamente com a mesma amostra. Registre a revisão aceita e o resultado do teste. Cada execução identifica a revisão salva que foi usada.

Se um aplicativo for chamar o agente, execute novamente o fluxo aceito com as credenciais do próprio aplicativo. Siga [Conectar seu aplicativo](connect-application.md).

## Controlar chamadas de ferramentas

Configure inicialmente as ferramentas que escrevem nos sistemas do cliente com **Ask** e teste tanto a aprovação quanto a recusa. Uma execução em espera só deve continuar depois que as respostas pendentes forem enviadas. Escolha **Allow**, **Deny** ou **Automatic review** conforme o fluxo exigir. A revisão automática usa um modelo para avaliar o risco: chamadas abaixo do limiar prosseguem; chamadas que atingem ou excedem esse limiar são recusadas ou aguardam uma decisão humana. Consulte [Permissões de ferramentas](agent-configuration.md#tool-permissions).

Defina `allowed_hosts` para as [solicitações de saída](configuration.md#outbound-requests) compatíveis. Imponha os limites de tráfego do shell e de outros canais cujo tráfego não é inspecionado no perímetro da implantação ou do ambiente.

Inclua a desativação de conexões no procedimento operacional. Como o Service verifica a conexão antes de enviar uma chamada de ferramenta, desativá-la bloqueia chamadas futuras, inclusive em execuções já em andamento. As solicitações já enviadas ao sistema do cliente não são canceladas. Consulte [Conexões](tools.md#connections).

## Revisar o trabalho do agente

Para cada caso de aceitação, registre a entrada, o resultado esperado, o resultado obtido e o ID da execução. Use a visualização **Debug** do Console para conferir a configuração, os detalhes da execução, o consumo e o custo.

- Para entender uma chamada de ferramenta ou uma falha, abra **Traces** depois de configurar um [backend de traces](inspect-runs.md#traces). Cada tentativa exporta seus spans.
- Para investigar um problema recorrente de execução, abra **Insights → Findings** para consultar as evidências e as mudanças sugeridas. Consulte [Identificar e corrigir problemas de execução](inspect-runs.md#find-and-improve-execution-issues).
- Para revisar alterações de acesso ou da segurança de contas, consulte os [eventos de auditoria](identity.md#audit).
- Para definir verificações operacionais, consulte [Monitorar e resolver problemas](monitoring.md) para acompanhar logs, métricas e consumo do workspace.

## Verificar uma gravação no sistema do cliente

Para um fluxo que cria issues, use um repositório de teste conectado pelo servidor MCP do cliente. Confirme que a conexão disponibiliza uma ferramenta de criação de issues e que sua credencial permite escrever no repositório de teste. Selecione apenas as ferramentas necessárias para o teste e configure a ferramenta de escrita com **Ask**.

1. No Console, peça ao agente que crie uma issue intitulada `Service acceptance test` no repositório de teste. Confira o nome da ferramenta, o repositório de destino e o título antes de responder ao pedido de aprovação.
2. Recuse a solicitação. Procure pelo título no repositório e verifique que nenhuma issue foi criada.
3. Repita a solicitação com as credenciais do aplicativo. Consulte as solicitações pendentes, aprove a gravação e [acompanhe a execução que dá continuidade à anterior](connect-application.md#handle-a-waiting-result).
4. Abra a issue no sistema do cliente e confira o título e o repositório. Registre a URL, o ID da thread e o ID da execução de continuidade. Peça ao cliente que abra a mesma thread no Console e localize o resultado da ferramenta em **Debug**.

## Transferir a operação

Conclua a transferência com um administrador do cliente:

1. Atribua às equipes do cliente seus [workspaces e papéis](identity.md#organizations-and-workspaces). Peça a um usuário do cliente que execute a tarefa aceita com a própria conta.
2. Forneça a cada aplicativo uma [conta de serviço](identity.md#service-accounts) e suas próprias chaves de API. Teste o aplicativo com essas credenciais.
3. Registre a versão, a configuração, os responsáveis pelas integrações, a revisão aceita do agente e o procedimento de diagnóstico. Faça backup do PostgreSQL, dos dados dos objetos e do conjunto de chaves de criptografia no mesmo ponto de recuperação e verifique o [procedimento de restauração](operations.md#backups) do cliente. Para ler as credenciais armazenadas, é necessária a chave que as criptografou.
4. Remova suas [concessões de acesso](identity.md#members-and-grants) ao encerrar o trabalho. Verifique novamente o fluxo com as credenciais do cliente após a remoção.

A transferência está concluída quando o cliente consegue executar, inspecionar e manter o fluxo acordado usando seus próprios acessos.
