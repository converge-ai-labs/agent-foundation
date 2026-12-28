---
title: Como operar uma plataforma auto-hospedada de agentes de IA
description: Suba o a13n Service com Docker Compose, separe o plano de controle dos workers e acompanhe a recuperação de uma execução a partir do checkpoint após a falha de um worker.
date: '2026-12-18'
authors: [a13n team]
---

Em uma plataforma auto-hospedada de agentes de IA, você administra as políticas de execução, as credenciais e o estado persistente das tarefas. A inferência do modelo e a execução das ferramentas podem ocorrer em locais distintos. Mesmo instalada no seu cluster, a plataforma pode enviar prompts a um modelo externo e executar comandos em uma máquina remota. Mapeie esses fluxos de dados antes de decidir quais cargas de trabalho executar nela.

Na stack de código aberto do a13n, o [Harness](/docs/a13n-harness/) executa o ciclo de chamadas ao modelo e às ferramentas dentro de um processo Python. O [Harness UI](/docs/a13n-harness-ui/) oferece um workspace interativo para uso individual ou por uma pequena equipe de confiança. O [Service](/docs/a13n-service/) acrescenta uma API compartilhada, o Console, controle de acesso aos workspaces e workers que podem retomar trabalhos interrompidos. Veja as opções de implantação em [Escolha como começar](/docs/overview/choose-your-path/).

## Estabeleça uma referência local

Comece com uma conversa que use apenas o modelo. Assim você testa o cadastro, o armazenamento de credenciais, a inferência e um segundo turno com o histórico salvo antes de incluir as permissões adicionais de um sandbox.

Em uma máquina de desenvolvimento confiável com Docker Compose e `curl`, siga o [início rápido do Service](/docs/a13n-service/get-started/) usando a imagem publicada. Revise o arquivo do Compose antes de iniciar a stack: ele monta o socket do Docker do host, o que dá ao Service controle sobre esse Docker Engine.

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

Procure `"status":"ready"` na resposta. Abra o Console em `http://127.0.0.1:8080`. Mantenha a stack acessível só pela interface de loopback: a primeira pessoa a se cadastrar se torna administradora. Em uma implantação compartilhada, siga o procedimento de inicialização para operadores antes de liberar o acesso. O arquivo original do Compose usa `latest` por padrão. Fixe uma versão para poder reproduzir a implantação.

Conecte um provedor em **Modelos → Adicionar modelo**. Em **Agentes → Criar manualmente**, selecione o modelo e peça ao agente que extraia duas ações pendentes das anotações de um projeto. Use **Testar agente** para enviar um exemplo e depois peça mais detalhes sobre a segunda ação. Reabra a thread no Console e confira se os dois turnos aparecem. As chamadas ao modelo podem gerar cobranças na conta conectada.

## Separe o processamento de requisições da execução

A stack do Compose usa a função `all`. Para implantar em vários hosts, coloque as réplicas de `control` atrás do ingress da aplicação e execute as réplicas de `worker` em uma rede privada. Dê às duas funções acesso ao mesmo banco PostgreSQL, à mesma instância do Redis, ao mesmo armazenamento de objetos compatível com S3 e às mesmas chaves de criptografia. Execute estes comandos em contêineres separados com a [configuração compartilhada](/docs/a13n-service/configuration/):

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

| Componente               | Responsabilidade                                                                                 | O que verificar                                                                                                             |
| ------------------------ | ------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------- |
| Control                  | API, Console, eventos enviados pelo servidor e varreduras em segundo plano                       | Os clientes acessam a URL pública correta e conseguem se reconectar a um fluxo de eventos.                                  |
| Worker                   | Tentativas de execução pelo Harness sob concessão temporária                                     | O worker consegue acessar o modelo e o ambiente de execução selecionado. Mantenha as sondas de integridade na rede privada. |
| PostgreSQL               | Atribuição de entradas, tentativa ativa, ponteiro para o checkpoint confirmado e resultado final | O worker substituto vê o mesmo estado confirmado.                                                                           |
| Armazenamento de objetos | Dados dos checkpoints, transcrições, arquivos de mídia e pacotes de skills                       | Todas as réplicas conseguem ler os objetos referenciados pelo banco.                                                        |
| Redis                    | Sinais de ativação e progresso em tempo real                                                     | Monitore a degradação do estado de prontidão separadamente das leituras de dados persistidos.                               |

Ampliar o conjunto de workers aumenta o número de chamadas ao modelo e operações de sandbox que o sistema pode manter em andamento ao mesmo tempo. Dimensione esse conjunto conforme as cotas dos provedores e a capacidade dos ambientes. Adicionar réplicas de Control atende a outra necessidade: processar mais requisições e manter mais conexões de clientes abertas.

## Acompanhe uma execução durante a falha de um worker

Uma **Run** é a execução lógica. Uma **Attempt** é a concessão temporária que autoriza um worker a fazer essa execução avançar. Em uma execução comum de texto, o [protocolo de execução](/docs/a13n-service/architecture/) distingue quatro transições:

1. **Aceitação.** Quando a execução pode começar, o Service atribui a entrada e fixa a revisão do agente e as configurações de execução.
2. **Aquisição.** Um worker obtém uma concessão renovável e libera a conexão com o banco antes de chamar o modelo.
3. **Execução.** O worker envia um checkpoint para uma nova chave de objeto. Uma transação curta no PostgreSQL verifica a tentativa ativa e avança o ponteiro do checkpoint.
4. **Encerramento.** O Service registra o resultado, a entrada consumida e o uso acumulado até aquele momento.

Em homologação, encerre à força um worker descartável depois do envio, mas antes da atualização do ponteiro. O novo objeto já existe, mas o checkpoint anterior continua sendo a referência válida. Quando a concessão expirar e a execução puder passar por outra tentativa, um worker substituto poderá retomá-la com o mesmo ID de Run. Uma gravação tardia da tentativa anterior não consegue avançar o ponteiro.

Isso protege o histórico da conversa. Mas uma API de chamados pode já ter aceitado uma requisição quando o worker saiu do ar. Use uma chave de negócio estável e exclusiva para a criação do chamado e consulte o sistema de chamados antes de repetir uma gravação de resultado incerto. Mantenha a mesma chave entre tentativas.

| Interrupção                                                      | Registro de referência                                           | Ação de recuperação                                                                                     |
| ---------------------------------------------------------------- | ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| Checkpoint enviado, atualização do ponteiro ainda não confirmada | Ponteiro confirmado no PostgreSQL                                | Quando a concessão expira, uma nova tentativa elegível retoma a execução do checkpoint confirmado.      |
| Resultado incerto de uma escrita externa                         | Registro do sistema externo associado à chave de negócio estável | Consulte o resultado antes de tentar novamente e mantenha a mesma chave entre tentativas.               |
| O cliente perde o fluxo de progresso                             | Novo snapshot da sessão e itens persistidos da execução          | Reconecte, reconstrua a exibição ao vivo e leia os itens das execuções encerradas durante a desconexão. |

## Separe login, acesso da aplicação e credenciais das ferramentas

Para autenticar pessoas e controlar o acesso, use [OIDC e controle de acesso baseado em funções](/docs/a13n-service/identity/). Cadastre a URL de callback da implantação no provedor de identidade, mapeie os atributos (claims) para funções e teste com um usuário comum. As permissões da organização valem para todos os workspaces e se somam às permissões de cada um. Uma função mais restrita no workspace não revoga permissões concedidas pela organização.

Para uma aplicação que envia tarefas, crie uma conta de serviço no workspace com a função `runner` e guarde a chave de API no backend. A função `builder` permite alterar definições de agentes e provedores; a função `admin` permite gerenciar membros e chaves. Teste a chave da aplicação executando um agente e confirmando que uma operação administrativa é negada.

Mantenha separadas três credenciais: a chave que autentica a aplicação no Service, a credencial do provedor do modelo usada para cobrar a inferência e a credencial que uma ferramenta usa para acessar um sistema externo. A rotação da chave da aplicação deve preservar as outras duas integrações.

## Controle o acesso à rede de saída e os gastos

Por padrão, o Service exige HTTPS para destinos de provedores, MCP e webhooks. Quando um endpoint interno confiável precisar de HTTP, autorize a origem exata nas [configurações de requisições de saída](/docs/a13n-service/configuration/#outbound-requests). Um shell dentro de um sandbox usa outro caminho de rede. Aplique a política no [ambiente de execução](/docs/environments/) ou no limite da rede e teste de dentro da carga de trabalho. O [Envd](/docs/a13n-envd/) oferece controle de tráfego de saída nas implantações Linux compatíveis.

Em **Insights → Uso → Orçamentos**, defina um orçamento diário ou mensal em dólares americanos ou tokens para um workspace, agente ou conta de serviço. Escolha o fuso horário e a hora de zerar o contador. **Apenas notificar** mantém a admissão de novas execuções aberta. **Bloquear e notificar** impede novas execuções assim que o uso registrado atinge o limite.

Essa diferença importa quando um lote chega pouco antes de o contador zerar. Tarefas admitidas em paralelo podem levar o total além do limite, e um orçamento em dólares só contabiliza preços conhecidos. Analise separadamente o uso sem preço definido e siga o [guia de orçamentos e monitoramento](/docs/a13n-service/monitoring/) para encaminhar os alertas à equipe que pode agir.

## Escolha o que a próxima sessão deve saber

Um checkpoint ajuda a recuperar a tarefa atual. Um [Memory Space](/docs/a13n-service/memory/) leva conhecimentos selecionados para outras conversas. Em um fluxo de suporte, coloque a política de escalonamento em `global/` e as anotações dos chamados em `sessions/{session_id}/`. As execuções comuns veem os arquivos compartilhados e as anotações da própria sessão. O organizador pode ler dados de várias sessões, então revise o escopo de acesso antes de ativar a organização automática.

Comece dando acesso de leitura aos agentes que consultam a política. Conceda acesso de escrita ao fluxo responsável por mantê-la. Por padrão, o arquivo carregado em todas as execuções é `global/MEMORY.md`. Mantenha-o curto e inclua referências aos procedimentos detalhados. Teste com duas sessões e números de chamado fictícios distintos. Confira quais arquivos de memória contribuíram para cada resposta.

## Integre o backend e ensaie a recuperação

Use **Conectar ao aplicativo** para obter a URL do Service e o ID do agente. Os [SDKs](/docs/a13n-service/sdks/) oferecem esse fluxo em Python, TypeScript, Go e Rust. Se usar [HTTP diretamente](/docs/a13n-service/connect-application/), guarde a chave da requisição e os IDs da thread, do item da caixa de entrada e da execução junto ao registro da aplicação.

- Envie a entrada inicial para `POST /api/v1/threads`. Se a resposta se perder, repita a requisição com o mesmo corpo e a mesma `Idempotency-Key`.
- Acompanhe o item da caixa de entrada até o estado `consumed` e use o campo `assigned_run_id` para consultar `GET /api/v1/runs/{run_id}`. O resultado `waiting` indica que falta uma decisão ou o resultado de uma ferramenta. Envie as respostas com uma nova chave de requisição e acompanhe a execução seguinte.
- Acompanhe o progresso pelo fluxo de eventos em tempo real. Quando um cliente se reconectar, consulte o resultado salvo antes de oferecer a opção de reenviar a tarefa.

Antes de atualizar, restaure o PostgreSQL, o armazenamento de objetos e as chaves de criptografia em conjunto em uma implantação isolada. Leia uma conversa antiga, abra um artefato referenciado nela e verifique a conexão com um provedor de teste. Cada verificação exercita uma parte diferente do backup.

Por padrão, `control` e `all` executam migrações sob um bloqueio consultivo do PostgreSQL. Os workers nunca executam migrações. Se uma tarefa dedicada cuidar das migrações, desative `database.auto_migrate` nas réplicas que atendem requisições e execute essa tarefa primeiro. O [guia de operações](/docs/a13n-service/operations/) aborda prontidão, prazos para encerramento normal e ordem de implantação. Inclua no ensaio o teste de interrupção de uma execução: ele verifica o mecanismo de recuperação do qual os usuários dependem quando uma implantação interrompe um trabalho real.

O [caso de uso de agentes gerenciados em infraestrutura própria (em inglês)](/use-cases/self-hosted-managed-agents/) acompanha uma execução do envio à leitura dos resultados salvos. [Claude Managed Agents e a13n Service (em inglês)](/blog/claude-managed-agents-vs-a13n-service/) compara onde cada implantação guarda o histórico e executa os workers.
