---
title: Trabalhe com um desktop
description: Provisione desktops Linux com interface gráfica ou desktops na nuvem para agentes do Service, configure coordenadas em pixels ou relativas e transfira o controle do desktop em tempo real pelo Console.
---

Comece com um [provedor e um modelo de ambiente](environments.md). Em seguida, prepare um desktop compatível com a sua implantação. Antes de habilitar as ferramentas Computer, verifique se a observação funciona e confira as permissões necessárias. Esta página explica como o agente interage com o desktop e como você pode assumir o controle. Para automatizar apenas o navegador, consulte o [guia de navegadores](browsers.md).

## Computer Use (controle de desktop)

Uma tarefa no desktop exige três elementos: um ambiente gráfico compatível, o conjunto de ferramentas **Computer** habilitado para o agente e permissões do Computer na montagem da thread. Prepare o desktop primeiro e depois habilite a observação ou a interação.

### Crie um desktop no Docker

1. Configure **Environment operation channel** e **Host access address** no provedor Docker. Os workers precisam acessar esse endereço e a porta atribuída pelo Docker. O acesso ao Docker Engine usa uma conexão separada.
2. Crie um modelo do Docker e escolha **Desktop environment**. Essa predefinição seleciona a imagem de desktop, define a execução via HTTP e exige que o desktop esteja pronto para uso.
3. Selecione o modelo como ambiente padrão do agente ou crie uma instância e adicione-a a uma conversa.
4. Com a instância em execução, selecione **Check desktop** em **Environments and memory** e conceda as permissões descritas abaixo.

Use o endereço de loopback ou uma rota HTTP privada explicitamente marcada como confiável, com a política de saída correspondente. Para outros nomes de host, especifique o IP de escuta. Para usar uma imagem gráfica personalizada compatível com o Envd via HTTP, defina `execution: "envd_http"` e `desktop: true`. Para que uma pessoa possa controlar o desktop, o navegador também precisa ter acesso à rota do visualizador, conforme descrito abaixo.

### Desktops automáticos na Vercel

1. Adicione um provedor Vercel com um token de acesso. Escolha **Load Vercel teams** e selecione uma equipe e um projeto aos quais o token tenha acesso.
2. Crie um modelo com **Desktop environment → Automatic Envd**.
3. Crie uma instância. A instalação em cada novo ambiente de destino pode levar vários minutos. O Console mostra a fase atual e o tempo decorrido. Se sair da página, volte a **Environment instances** para acompanhar o progresso.
4. Quando a instância estiver pronta, confira a prévia do desktop e habilite as permissões do agente.

Use um token com permissões para gerenciar o ciclo de vida do sandbox e prazo de validade adequado para uso sem supervisão. O Service faz a instalação diretamente no sandbox Ubuntu persistente definitivo e mantém a identidade desse sandbox ao retomar a criação. Não cria um sandbox temporário de build nem um snapshot de preparação. Como alternativa, você pode especificar um snapshot personalizado exato com o software pré-instalado. Os snapshots nativos de parada e retomada mantêm permissões próprias de ciclo de vida.

### Habilite a observação e a interação

1. Habilite o conjunto de ferramentas **Computer** do agente e salve as alterações. As aprovações por ferramenta continuam em vigor.
2. Em **Environments and memory**, abra **Computer permissions** na montagem. Permita a observação para capturar a tela ou a interação para usar o mouse e o teclado.
3. Envie uma nova mensagem pedindo ao agente que descreva a tela. Expanda os detalhes do trabalho do agente e selecione **View screenshot** na etapa de observação.
4. Se a tarefa envolver interação, confira a captura de tela seguinte para confirmar que o aplicativo mudou conforme esperado.

Por padrão, as permissões do Computer ficam desativadas. As alterações valem para as execuções aceitas a partir desse momento, inclusive para `workspace`. A verificação de prontidão do desktop é independente: **Check desktop** verifica uma instância em execução sem capturar pixels, enviar comandos de entrada, conceder permissões ou iniciar uma instância parada. A captura de tela salva em uma etapa mostra o estado naquele momento. Para ver o desktop ao vivo, use o controle de desktop.

Os clientes da API atualizam uma montagem com `PATCH /api/v1/threads/{thread_id}/environments/{name}` e o ETag da thread. O corpo da requisição a seguir permite apenas a observação pelo Computer:

```json
{"permission_ceiling":{"operations":["environment.computer.describe","environment.computer.observe","environment.computer.zoom"]}}
```

A lista de ações substitui todo o conjunto de permissões. Inclua as ações de arquivo e de execução que deseja manter. As predefinições do Console preservam essas ações. As permissões do Computer regem as ferramentas Computer. O shell e as demais ferramentas mantêm suas próprias permissões.

### Permissões de acessibilidade nativa

O conjunto de ferramentas Computer permite leituras semânticas e agrupa as operações de alteração nas ferramentas `computer_ax`, `computer_uia` e `computer_atspi`. Identifique o backend com `computer_accessibility_describe`, confira os recursos que o destino de fato oferece e verifique cada alteração com uma nova leitura ou captura de tela. A prontidão do backend nativo independe das permissões.

A permissão de observação inclui as sete ações de leitura `environment.computer.a11y_*`. Para autorizar alterações individuais nas ferramentas agrupadas, conceda ações específicas da plataforma no limite de permissões da montagem, como `environment.computer.uia_invoke` ou `environment.computer.atspi_do_action`. As referências salvas a nós e intervalos de texto continuam vinculadas à montagem e à execução de origem. Se houver um limite de resultados, verifique se a resposta está completa antes de concluir que um nó não existe.

As mesmas regras de transferência de controle do Computer se aplicam às leituras semânticas e às alterações. Depois que o agente recebe o controle de volta, uma alteração nativa exige uma nova captura de tela e uma decisão posterior do modelo. Leituras semânticas, projeções e leituras de verificação de alterações não substituem a nova captura. Se o resultado de uma alteração nativa for desconhecido, reconcilie o estado antes de tentar novamente.

### Modo de coordenadas do Computer

Se o modelo retornar posições relativas, adicione este trecho à configuração do agente:

```json
{"toolsets":{"computer":{"enabled":true,"config":{"coordinate_space":"normalized_1000"}}}}
```

Passe diretamente as posições de 0 a 1000. As ferramentas convertem as posições em pixels da captura de tela, inclusive os pontos inicial e final de cada arrasto. Modelos que retornam pixels usam o modo padrão `pixels`. As distâncias de rolagem e a entrada pelo teclado permanecem inalteradas. Confira o resultado no aplicativo após cada ação.

### Pré-requisitos de acesso ao desktop

Habilite `desktop: true` e `desktop_assistance: true` na receita para que uma pessoa possa visualizar o desktop e assumir o controle interativo pelo Console. Configure separadamente as ferramentas Computer do agente e as permissões da montagem. Aplicativos que queiram permitir que o agente solicite ajuda explicitamente podem fornecer uma ferramenta personalizada. Prepare um endpoint compatível com desktop-access v2 seguindo o [guia de provedores](../environments/providers.md).

Para o Docker, configure `desktop_viewer_url` com um endereço como `wss://desktop.example/{container_id}/websockify` e direcione o tráfego para a porta 6081 de cada contêiner. O acesso ao Docker Engine e ao Envd não fornece essa rota para o navegador. Só é possível usar WS sem criptografia em loopback. O E2B requer um modelo de desktop preparado automaticamente ou um modelo personalizado compatível. O modelo padrão `desktop` por si só não atende aos requisitos. Os demais provedores usam um supervisor já preparado e rotas específicas de cada provedor. Abrir o visualizador não inicia o ambiente nem prolonga seu tempo de execução.

### Assuma e devolva o controle do desktop

1. Em uma conversa interativa, selecione o ícone **Desktop** ao lado de **Browser**. O painel à direita abre automaticamente uma visualização somente leitura da montagem de ambiente selecionada.
2. Escolha **Take control** para reservar a entrada do Computer. O Service bloqueia as chamadas seguintes ao Computer e conecta os dispositivos de entrada assim que recebe a autorização. As chamadas já admitidas podem ser concluídas, inclusive com o envio de comandos de entrada.
3. Use o desktop enquanto prosseguem as operações com arquivos, Shell, processos, scripts e outros desktops, bem como o trabalho do modelo do agente.
4. Se você usar o desktop durante a concessão de controle, o Console a renovará perto do vencimento. Em caso de inatividade, o Console avisa antes que o controle expire. Para continuar, use o desktop ou escolha **Renew control**. A concessão padrão dura cinco minutos. Os operadores configuram a duração padrão e os limites das solicitações em `control.desktop_control_seconds`, `control.desktop_control_min_seconds` e `control.desktop_control_max_seconds`.
5. Ao terminar, escolha **Return control**. O Service revoga o acesso aos dispositivos de entrada e confirma a liberação das teclas e dos botões pressionados antes de reabrir o canal do Computer.

Fechar o visualizador ou a página desconecta apenas aquele visualizador. O controle permanece com a mesma pessoa até a devolução explícita ou o vencimento da concessão. As autorizações de conexão de curta duração são renovadas separadamente da concessão de controle à pessoa. Uma única identidade por vez controla o desktop nativo, mesmo quando vários aliases de ambiente ou threads compartilham esse desktop. Os visualizadores somente leitura continuam independentes. O controle do navegador tem seu próprio ciclo de vida.

Cada requisição normal ao modelo informa se o Computer aceita chamadas naquele momento para as montagens de desktop nativo conhecidas. Essa informação é independente das permissões e da prontidão. Ao detectar que uma pessoa está no controle, o agente pode chamar `computer_notify(alias="workspace")` para receber um aviso quando o controle for devolvido, sem precisar tentar uma ação bloqueada. Uma chamada ao Computer bloqueada durante esse período também registra automaticamente o pedido de aviso. O Service elimina registros duplicados por thread e por período de controle humano. Se o controle já tiver sido devolvido, o registro retorna `already_available` e não inscreve o agente para um período futuro. O agente pode continuar outras tarefas ou encerrar seu turno sem consultar o estado repetidamente. Quando esse período termina, mesmo em caso de cancelamento antes da autorização de entrada, a caixa de entrada existente entrega um único aviso a cada solicitante elegível. Se alguém assumir o controle novamente, o evento anterior permanece registrado. O aviso pede que o agente verifique se o Computer aceita chamadas naquele momento. Não garante que o desktop continue disponível nem inscreve o agente para um período de controle posterior. Antes de enviar comandos de entrada, o agente precisa observar o estado atual do desktop e obter uma nova decisão do modelo. Gestos anteriores não são repetidos. Uma execução filha já encerrada não é reiniciada. Perguntas e aprovações pendentes continuam exigindo o lote completo de respostas de praxe.

Se faltar a confirmação de que o acesso do visualizador humano foi revogado ou de que as teclas e os botões pressionados foram liberados, o acesso ao Computer permanece bloqueado até a reconciliação do estado. Chamadas do agente ao Computer que falharam ou foram abandonadas não atrasam a transferência de controle. Esse mecanismo abrange as chamadas gerenciadas ao Computer, inclusive dentro do CodeAct. Ele não suspende processos arbitrários no sistema convidado, automações de interface iniciadas pelo Shell nem clientes independentes.

### Atualize o controle de desktop

[Siga o procedimento de atualização coordenada do desktop](upgrade-notes.md#desktop-control-cutover).

### Desktops automáticos no Sprites

1. Adicione um provedor Sprites com a organização correspondente e um token que permita definir rótulos de propriedade, executar comandos, excluir recursos e configurar URLs.
2. Crie um modelo com **Desktop environment** habilitado.
3. Crie uma instância. Cada novo Sprite instala o Envd, as dependências do desktop e o Chrome. O Console mostra o progresso. Volte mais tarde para conferir o andamento ou repetir a instalação em caso de falha confirmada.
4. Quando a instância estiver pronta, escolha **View desktop** para ver uma captura de tela. Para interagir com o desktop, use o controle de desktop de uma conversa.

Um Sprite existente preserva os arquivos e a instalação durante a suspensão. Um novo Sprite repete a instalação. Em caso de falha na instalação, o Service mantém o ambiente de destino sob sua gestão para que você possa repetir a tentativa ou excluí-lo explicitamente. O Sprites não oferece uma operação explícita de parada. O acesso pelo navegador usa autorizações de curta duração e autenticação VNC. O token da API da nuvem permanece no Service.
