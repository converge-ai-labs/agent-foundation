---
title: Onde os agentes executam seus comandos
description: Ambientes de execução, isolamento com sandbox e os prós e contras de executar comandos junto ao agente ou em um ambiente separado.
date: '2026-11-11'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Um usuário pede a um agente que analise um arquivo CSV. O agente inspeciona o arquivo, instala as bibliotecas Python de que precisa, roda um script de análise e devolve um gráfico.

O fluxo é comum, mas quem desenvolve a aplicação precisa decidir onde esses comandos vão rodar: no servidor que executa o agente, em um sandbox separado ou no próprio computador do usuário?

A escolha afeta quais dados os comandos podem acessar, o impacto que um erro pode ter e o que acontece com os arquivos e processos depois que a tarefa termina.

## O que é um ambiente de execução?

O modelo solicita chamadas de ferramentas para realizar uma tarefa. O runtime do agente executa essas chamadas e devolve os resultados ao modelo. As ferramentas precisam de processamento e armazenamento: as CPUs executam scripts e processam dados, enquanto o sistema de arquivos guarda as entradas, os programas e os resultados. Com esses recursos, o agente pode analisar dados, alterar código e gerar gráficos.

Chamamos de **ambiente de execução**, ou simplesmente **ambiente**, o local onde o agente lê e grava arquivos, executa programas ou interage com um desktop. Pode ser uma máquina local, um contêiner Docker, uma máquina virtual na nuvem ou o computador do usuário, acessado pela rede.

Na análise do CSV, o ambiente define onde ficam os dados, quais versões do Python e das bibliotecas estão disponíveis e onde o gráfico é salvo. Em tarefas de programação, também abriga o código-fonte, as ferramentas de build e os serviços em segundo plano.

![Um agente solicita a análise de um CSV. O ambiente de execução usa a CPU para rodar o Python e o sistema de arquivos para guardar a entrada, o script e o gráfico gerado](environment-capabilities.svg "Figura 1. O ambiente fornece processamento e armazenamento para a tarefa. A interface da figura serve tanto para execução local quanto remota.")

Quando as tarefas passam a instalar dependências, iniciar serviços ou reutilizar arquivos em uma execução futura, surgem outras decisões: como preparar o ambiente, quais tarefas podem compartilhá-lo e o que manter ou limpar ao final.

## O que o ambiente deve restringir?

O ambiente de execução fornece ao agente os recursos para trabalhar com os dados e produzir resultados. O próximo passo é definir o nível de acesso: quais recursos o agente pode usar, quais operações pode realizar e o que essas operações podem afetar.

Tarefas confiáveis em um computador pessoal pedem restrições diferentes das de um servidor compartilhado que atende vários usuários.

A segurança vem primeiro, inclusive para conter o impacto de erros no host e em outras tarefas. Um comando de exclusão com o caminho errado pode apagar os arquivos de outro projeto. Conteúdo não confiável também pode induzir o agente a acessar dados fora do escopo da tarefa. Se os comandos rodarem com a mesma conta do sistema operacional que o serviço da plataforma, eles podem ter acesso à configuração do serviço, às credenciais ou aos arquivos de outros usuários. Por isso, a aplicação precisa definir quais diretórios e destinos de rede ficam acessíveis e de quais credenciais a tarefa realmente precisa.

O consumo de recursos também precisa de limites. Um programa pode continuar criando processos, esgotar a memória ou encher o disco com logs. Sem limites, uma única tarefa pode comprometer o runtime do agente e interferir em outros agentes ou serviços na mesma máquina.

As dependências e os ciclos de vida trazem outras questões. Duas tarefas podem exigir versões diferentes de uma biblioteca Python, e uma mudança na configuração do sistema para atender uma tarefa pode quebrar a outra. Ambientes separados facilitam a instalação independente de dependências, a limpeza ao final da tarefa e o recomeço em um ambiente novo.

Um sandbox pode impor essas restrições. Ele limita os recursos que um programa pode acessar e as operações que pode realizar, reduzindo o impacto no host e nas demais tarefas. Pode liberar apenas o diretório da tarefa, restringir os destinos de rede e limitar o consumo de memória e CPU. Contêineres, máquinas virtuais e mecanismos de isolamento do sistema operacional permitem montar sandboxes, cada qual com suas garantias de isolamento e segurança.

O ambiente de execução descreve onde o programa roda e quais recursos estão disponíveis. O sandbox descreve como as operações são isoladas e quais restrições se aplicam. O ambiente pode usar a máquina local diretamente ou rodar dentro de um sandbox.

As garantias dependem dos mecanismos de isolamento e da configuração. Um contêiner com privilégios excessivos ou permissão de escrita em diretórios importantes do host ainda pode afetar a máquina. Ao usar um sandbox, defina explicitamente o que ele isola e o que permite.

## Três opções de implantação

Com as capacidades e restrições definidas, a próxima decisão é como implantar o runtime do agente e o ambiente que executa seus comandos. Há três opções comuns: executar os comandos diretamente no host do agente, colocar cada execução do agente e seus comandos no mesmo sandbox ou conectar o runtime a um ambiente separado. Cada opção traz vantagens e custos diferentes em permissões, gestão de recursos, ciclos de vida e comunicação.

![Três configurações: dois agentes executam comandos diretamente no mesmo host; cada agente e seus comandos ficam em um sandbox próprio no mesmo host; e um runtime se conecta a um ambiente de execução separado](deployment-options.svg "Figura 2. Três formas de implantar o runtime do agente e executar seus comandos. Um ambiente separado pode ficar na mesma máquina ou em outra. O isolamento depende da configuração.")

### Executar comandos diretamente no host do agente

Na implementação mais simples, o runtime do agente inicia processos filhos na máquina em que está rodando.

Essa opção funciona bem para ferramentas locais. Os arquivos do projeto e as ferramentas de desenvolvimento já estão no computador do usuário, então os comandos podem acessá-los diretamente, sem sincronizar arquivos nem abrir uma conexão remota. Para tarefas confiáveis e protótipos iniciais, a configuração é simples.

A desvantagem é que os comandos podem acessar recursos dos quais o próprio runtime depende. Se ambos rodarem com a mesma conta e sem restrições adicionais, um comando pode alterar os arquivos do runtime ou ler credenciais às quais não deveria ter acesso. O consumo excessivo de recursos também pode impedir o runtime de continuar.

A escolha pela execução direta depende do nível de confiança na tarefa, das permissões da conta e dos outros usos da máquina. O trabalho interativo em uma máquina pessoal de desenvolvimento pede restrições diferentes das de um serviço usado por várias pessoas.

### Executar cada agente e seus comandos no mesmo sandbox

Outra opção é preparar um sandbox para cada execução do agente e colocar nele tanto o runtime quanto os comandos que ele inicia.

Assim, a tarefa roda em uma unidade autônoma. Programas, dependências e arquivos ficam em um só ambiente, e iniciar um comando dispensa uma chamada de rede. Com o isolamento bem configurado, as alterações de uma instância ficam contidas nela. É possível remover o ambiente inteiro quando a tarefa termina.

O sandbox separa principalmente a instância dos sistemas externos. Dentro dele, comandos que compartilham permissões e recursos com o runtime ainda podem alterar seus arquivos, ler as credenciais às quais ele tem acesso ou esgotar sua memória. Proteger o runtime exige separar permissões e recursos também dentro do sandbox.

Os ciclos de vida do sandbox e do agente ficam atrelados. Parar ou recriar o sandbox interrompe o agente que roda nele. Manter os arquivos de trabalho ou retomar o agente exige mecanismos de armazenamento e recuperação. Também é preciso disponibilizar e manter as dependências do runtime do agente em cada instância.

Essa costuma ser uma opção simples para tarefas independentes e de curta duração que podem ser implantadas e removidas como uma unidade. Algumas aplicações também precisam isolar o próprio runtime do agente, por exemplo, quando ele carrega código de extensões fornecido pelo usuário.

### Separar o runtime do agente do ambiente de execução

Uma terceira opção é fazer o runtime acessar um ambiente de execução separado por meio de uma interface. Os dois podem ficar em domínios de isolamento distintos na mesma máquina ou rodar em máquinas diferentes.

Isso permite gerenciar cada lado de forma independente. Um script de análise roda em um ambiente restrito, enquanto o runtime do agente mantém os recursos necessários para chamar modelos, registrar o estado da tarefa e receber entradas do usuário. O ambiente de execução recebe apenas o acesso necessário para aquela tarefa.

Os arquivos e o ambiente também podem continuar disponíveis depois que uma execução do agente termina. Se o runtime reiniciar, ele pode se reconectar a um ambiente que ainda exista. Um diretório de trabalho pode ficar disponível para tarefas futuras.

Agentes e ambientes podem se relacionar de várias formas. Um agente pode usar vários ambientes: por exemplo, rodar código em um sandbox na nuvem e ler material autorizado no computador do usuário. Vários agentes autorizados também podem usar o mesmo ambiente ao mesmo tempo, compartilhando arquivos do projeto, dependências e serviços. Um agente pode analisar os logs de testes enquanto outro examina o código correspondente, sem que cada um precise de uma cópia completa do ambiente. Alterações simultâneas ainda exigem coordenação para evitar que um agente sobrescreva os arquivos do outro.

Essas possibilidades aumentam o trabalho de engenharia. É preciso gerenciar conexões, autenticação e transferência de arquivos entre os dois lados, além de lidar com interrupções na comunicação.

**Um comando pode ter rodado mesmo sem devolver um resultado.** Ele pode ter alterado um arquivo antes de a conexão cair durante o envio do resultado. Depois de se reconectar, a aplicação precisa consultar os registros de execução ou inspecionar o estado real antes de decidir o que fazer. Repetir automaticamente cada chamada interrompida pode duplicar seus efeitos.

Segurança e recuperação exigem medidas além da separação. O ambiente precisa limitar o acesso, e a aplicação precisa salvar o estado do agente. A implementação do ambiente também define se os processos sobrevivem a uma desconexão e se é possível voltar a ler sua saída.

Em resumo:

| Configuração                                    | Principal vantagem                                              | Principal custo                                                    |
| ----------------------------------------------- | --------------------------------------------------------------- | ------------------------------------------------------------------ |
| Executar diretamente no host                    | Acesso simples a arquivos e programas já disponíveis            | Os comandos podem afetar o host e outras tarefas                   |
| Colocar o agente e os comandos no mesmo sandbox | Ambiente completo da tarefa, implantado e removido como unidade | Risco de interferência interna e ciclos de vida atrelados          |
| Separar o runtime do ambiente                   | Controle independente de permissões, recursos e ciclos de vida  | Mais trabalho com comunicação, autenticação e tratamento de falhas |

O grau de isolamento depende tanto da configuração do ambiente quanto do local em que cada componente é implantado. A escolha depende do nível de confiança na tarefa, de onde os dados ficam, do que precisa ser mantido e da complexidade operacional que a aplicação consegue sustentar.

## Como o a13n lida com ambientes de execução

No a13n, [ambientes de execução](/docs/environments/) são recursos que podem ser selecionados e gerenciados de forma independente. A aplicação pode usar diretamente um ambiente local ou se conectar a um contêiner, a um sandbox na nuvem ou a um dispositivo remoto já existente, como o computador do usuário. Os comandos também podem rodar localmente, e diferentes execuções do agente podem reutilizar o mesmo sandbox.

Gerenciar um ambiente e usá-lo são responsabilidades distintas. Criar, iniciar, parar, renovar e destruir um ambiente são operações de gestão do recurso. Ler e gravar arquivos ou executar comandos no ambiente selecionado são capacidades de execução.

Essa divisão deixa explícito o ciclo de vida de cada recurso. Fechar uma conexão de execução libera a conexão e os recursos de execução que ela controla, sem destruir o ambiente em si.

![A execução A do agente se desconecta, e o ambiente e seus arquivos continuam disponíveis. Uma execução posterior, B, se reconecta para reutilizá-los](environment-lifecycle.svg "Figura 3. Quando a retenção está configurada, o ambiente pode continuar disponível depois que uma execução do agente termina. Manter os processos e restaurar o estado do agente exige mecanismos separados.")

Um ambiente pode ser usado de forma flexível, sem ficar permanentemente vinculado a uma instância do agente. Uma tarefa pode usar um ambiente dedicado, uma execução posterior pode reutilizar um ambiente existente e agentes autorizados podem compartilhar um ambiente para colaborar.

Voltando ao CSV: uma aplicação local pode ler o arquivo que o usuário selecionou. Um serviço compartilhado pode colocá-lo em um sandbox restrito. Se os dados precisarem ficar no dispositivo do usuário, a aplicação pode se conectar ao dispositivo e executar as operações ali. Ainda assim, precisa controlar o que volta pela conexão: um agente remoto pode pedir o conteúdo do arquivo, e o resultado de uma ferramenta pode enviar esse conteúdo ou os dados da análise para a nuvem. Restringir os dados devolvidos é um requisito à parte.

Continue com [como os agentes usam ambientes de execução](/blog/pt-BR/how-agents-use-execution-environments/) para ver como o Harness seleciona um ambiente, chama suas ferramentas e recebe os resultados.
