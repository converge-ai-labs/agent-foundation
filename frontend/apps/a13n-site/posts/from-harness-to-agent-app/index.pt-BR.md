---
title: Do agent harness à plataforma de agentes gerenciados
description: Quando sua aplicação com agentes precisa de execução durável, acesso por escopo e traces, veja quais responsabilidades passam do agent harness para uma plataforma de agentes gerenciados.
date: '2026-11-06'
authors: [a13n team]
---

Ao criar uma aplicação com agentes, talvez você queira adicionar um agente a um produto existente ou dar a uma equipe interna uma forma de delegar tarefas. Um agent harness como o [a13n Harness](/docs/a13n-harness/) é um bom ponto de partida. Ele cuida do ciclo de chamadas ao modelo e às ferramentas, para que você possa se concentrar nas instruções, ferramentas e skills de que o agente precisa.

Um harness também pode oferecer checkpoints, aprovações humanas, conexões MCP e rastreamento. Dependendo do que você está criando, boa parte do código de execução talvez já exista.

A aplicação também tem responsabilidades em torno dessa execução. Ao aceitar uma tarefa, precisa acompanhar o trabalho. Quando o agente usa uma conexão, a aplicação precisa garantir que ele opere com as permissões certas. Quando um usuário relata um resultado incorreto, a equipe precisa descobrir o que aconteceu. Esses requisitos envolvem o harness, mas também abrangem armazenamento, implantação, identidade e frontend. Integrar essas peças e manter tudo funcionando é a parte do desenvolvimento que pode ficar por sua conta se você usar só um harness.

## Tarefas aceitas precisam de um ciclo de vida

Algumas funções de um agente cabem em uma requisição comum: quem fez a chamada espera, recebe o resultado e segue em frente. Delegar tarefas mais longas muda essa dinâmica. A aplicação pode aceitar uma tarefa que leva vários minutos, exige aprovação no meio do caminho ou gera um resultado que o usuário vai consultar depois. A tarefa passa a ter um ciclo de vida próprio.

Isso cria algumas obrigações concretas para a aplicação:

- **Aceite:** quando a aplicação confirma a tarefa, a entrada já está salva e outro processo pode assumir o trabalho mesmo que o processo que o aceitou termine.
- **Progresso:** a aplicação distingue tarefas na fila, em execução, aguardando entrada ou concluídas.
- **Interação:** uma aprovação, um cancelamento ou uma mensagem complementar chega à execução correta.
- **Resultados:** as tarefas concluídas e suas saídas continuam disponíveis após o fim da execução.

Um harness pode oferecer eventos e callbacks para tudo isso. O backend precisa convertê-los em estado persistido e interfaces em que o restante da aplicação possa confiar. Um callback que pede aprovação, por exemplo, precisa virar uma ação pendente à qual uma pessoa autorizada possa responder mais tarde.

Uma execução, geralmente chamada de **run**, precisa manter uma identidade estável ao longo desse ciclo de vida. Uma conversa pode conter várias execuções, e uma execução pode incluir várias ações pendentes. Essas distinções importam quando as entradas chegam de forma assíncrona. Também é preciso evitar envios duplicados: se uma resposta se perder, uma nova tentativa com a mesma chave de idempotência deve retornar a execução existente em vez de reiniciar a tarefa.

O frontend segue esse contrato. Ele pode assinar eventos em tempo real e carregar o histórico salvo enquanto o backend continua a execução de forma independente. A interface já não precisa deduzir o estado da tarefa com base no fato de a conexão continuar aberta.

## A execução confiável vai além dos checkpoints

Depois que a aplicação aceita uma tarefa, uma implantação de rotina não pode fazer o trabalho desaparecer sem aviso. Isso vale até para um único worker. Processos reiniciam, hosts falham e ferramentas demoram mais que o previsto. O backend precisa registrar as tarefas inacabadas e ter como decidir o que pode continuar com segurança.

### Como retomar o trabalho em outro worker

Um checkpoint preserva o progresso no ciclo do agente. A recuperação também exige um local de armazenamento durável para o checkpoint, um processo que encontre execuções interrompidas e acesso aos recursos que elas usavam.

Em uma implantação distribuída, há mais um requisito: só o responsável atual pela execução pode gravar o progresso. Um worker que parece ter parado pode estar apenas desconectado. Se um substituto assumir a tarefa e o worker anterior voltar mais tarde, ambos podem tentar avançar a mesma execução. A camada de armazenamento e coordenação precisa rejeitar atualizações do responsável anterior.

Separar a execução das tentativas de realizá-la facilita a representação desse cenário. A aplicação acompanha uma única execução enquanto o backend registra quais workers tentaram realizá-la e onde cada um parou.

![A execução mantém a identidade ao passar do worker interrompido para o substituto](execution.svg "Figura 1. O worker substituto continua a mesma execução a partir do progresso salvo. Quando a responsabilidade muda de mãos, os workers anteriores devem perder a capacidade de gravar atualizações.")

### Como lidar com efeitos externos na recuperação

**Nem sempre um checkpoint permite saber se uma chamada de ferramenta surtiu efeito.** O sistema externo pode ter aceitado uma gravação logo antes de o worker perder a resposta. Repetir a chamada pode duplicar a ação.

A recuperação depende do contrato da ferramenta. Uma chave de idempotência pode tornar segura uma nova tentativa. O ID da operação externa pode permitir que o backend consulte o resultado. Algumas operações não oferecem nenhum desses recursos, e a execução precisa parar para revisão. Repetir todo o ciclo do agente não elimina essa incerteza.

Essa responsabilidade continua com a integração da ferramenta mesmo quando um serviço gerenciado cuida da execução. O serviço pode preservar a operação pendente e aplicar uma política de novas tentativas, mas não pode deduzir o estado de um sistema externo pela ausência de resposta.

### Como manter os recursos de execução disponíveis

O estado da conversa é só parte do que uma execução usa. Os arquivos podem estar em um sandbox, e outro provedor pode gerenciar o estado do navegador. A recuperação falha se o checkpoint sobreviver, mas o diretório de trabalho ou a sessão do navegador a que ele se refere não existir mais. A retenção, a restauração e a limpeza dos recursos precisam acompanhar o ciclo de vida da execução.

Esses recursos também limitam a capacidade de processamento. Além de CPU disponível, um worker pode precisar de um sandbox e de folga na cota do provedor do modelo. À medida que mais usuários compartilham a implantação, o escalonamento precisa levar esses limites em conta e impedir que poucas tarefas caras ocupem toda a capacidade disponível. Escalar a camada HTTP não resolve esse problema.

## Gerenciamento de agentes e dependências

O agente que a aplicação chama vai mudar depois do lançamento. A equipe revisa instruções, atualiza skills e adiciona ou desativa conexões. A aplicação precisa continuar chamando o agente enquanto a equipe testa e publica essas mudanças.

### A configuração precisa de um histórico

Manter as definições dos agentes em código pode funcionar bem. O importante é saber qual configuração cada execução usou e controlar quando uma nova configuração entra em vigor. Registre junto com a execução as instruções escolhidas, as versões das skills e os parâmetros relevantes do modelo. A configuração de hoje pode ser diferente da que gerou o resultado de ontem.

Recursos compartilhados ampliam o impacto das atualizações. Uma skill usada por vários agentes é uma dependência de cada um deles. Para atualizá-la, é preciso saber quais agentes vão receber a mudança. Uma conexão MCP também exige manutenção: definições de ferramentas mudam, credenciais expiram e servidores ficam indisponíveis. Carregar as ferramentas no harness resolve a parte da execução. Manter a conexão e as integrações que a utilizam é um trabalho contínuo.

Uma interface de gerenciamento permite à equipe examinar essas dependências, testar um agente e publicar uma mudança. Ela precisa usar a mesma configuração da API para que os testes na interface reflitam o que a aplicação vai executar.

### As permissões precisam valer em cada chamada de ferramenta

Um agente compartilhado pode agir em nome de usuários com permissões diferentes. O backend precisa decidir de quem são as credenciais que vai usar e impor esse escopo nas chamadas de ferramentas, no acesso a arquivos e na alocação de ambientes. Autenticar a requisição HTTP inicial não estende automaticamente essas restrições a todas as ferramentas que o agente chama.

A autorização também muda independentemente das versões do agente. Uma execução pode manter as instruções originais e perder a permissão para usar uma conexão. Fixar todos os parâmetros no início poderia preservar um acesso que o administrador quis revogar. Recarregar todos os parâmetros a cada etapa poderia mudar as instruções no meio da tarefa. Configuração e autorização precisam de regras distintas.

![A execução mantém a configuração escolhida enquanto as chamadas de ferramentas verificam a autorização atual](configuration.svg "Figura 2. Uma execução pode manter as instruções escolhidas enquanto as chamadas de ferramentas seguintes usam as permissões atuais.")

As mesmas regras de propriedade valem para ambientes reutilizáveis. Um sandbox ou uma sessão de navegador pode conter dados de tarefas anteriores. Antes de reutilizar o ambiente, o backend precisa saber a quem pertencem esses dados e se a próxima execução pode acessá-los.

## Como rastrear o comportamento e medir os resultados

A infraestrutura pode indicar que a execução terminou mesmo quando o resultado está errado. O agente pode ter recebido dados incompletos, interpretado mal a resposta de uma ferramenta ou repetido uma sequência improdutiva de ações. A resposta final e um código de status HTTP pouco ajudam a explicar essas falhas.

### Os traces precisam facilitar a investigação

Um **trace de execução** registra as requisições ao modelo, as chamadas de ferramentas e os subagentes envolvidos em uma execução. Entre as evidências úteis estão:

- a configuração e as entradas da execução;
- os argumentos e resultados das ferramentas, junto com as ações seguintes do modelo;
- erros, novas tentativas de operação e tentativas de execução;
- tempo em execução, na fila ou à espera de uma pessoa;
- consumo de tokens e custo atribuível à execução.

Um harness pode emitir spans sem oferecer todo o fluxo de investigação. Ainda é preciso armazenar os spans e vinculá-los aos registros de execução e de usuário da aplicação. Ao atender um relato de usuário, o desenvolvedor deve conseguir abrir a execução e seguir as evidências em uma interface clara. Reenviar o prompt é uma alternativa pouco confiável: os dados, a configuração ou as escolhas do modelo podem ter mudado.

![Esquema de um trace que vincula requisições ao modelo, uma chamada de ferramenta e um subagente à mesma execução](trace.svg "Figura 3. Cada operação pertence a uma execução que pode ser inspecionada. A largura dos spans é ilustrativa e não representa durações medidas.")

O armazenamento dos traces também segue as regras de acesso e retenção de dados da aplicação. As saídas das ferramentas podem conter as mesmas informações privadas que a aplicação trata em outros pontos.

### Dados de produção podem orientar melhorias

Ao vincular consumo e custo às execuções, a equipe consegue comparar versões dos agentes, investigar tarefas caras e detectar falhas recorrentes nas ferramentas. Estatísticas agregadas revelam padrões. Os traces explicam os casos individuais por trás deles.

Os dados de execução ganham valor quando a aplicação registra o que aconteceu com o resultado. Concluir uma execução, ter o resultado aceito ou entregar algo que alguém precisou corrigir são observações distintas. Registrar essas diferenças dá à equipe uma base para avaliar mudanças em instruções, skills ou ferramentas.

Esses registros também dão aos agentes material para análise. Um agente pode examinar falhas nas execuções de vários usuários, identificar padrões e propor melhorias, sujeito aos mesmos controles de acesso de qualquer outra análise. Antes de publicar as mudanças, a equipe pode testar as propostas com falhas anteriores e tarefas novas. Registros de execução compartilhados permitem fazer isso em uma escala que vai além das conversas de teste de um único desenvolvedor.

## O que fica a cargo da plataforma de agentes gerenciados

Boa parte desse trabalho faz parte da rotina de engenharia de backend. A equipe talvez já tenha uma fila de jobs, um sistema de identidade e uma stack de rastreamento. Faz sentido aproveitá-los. A integração ainda precisa vincular cada tarefa aceita às suas permissões, configuração, estado de execução e resultados, inclusive quando um worker falha ou um recurso muda.

Uma plataforma de agentes gerenciados fornece um backend para esse trabalho. As aplicações chamam os agentes por uma API, e o serviço assume uma combinação de funções de execução, persistência, recuperação, gerenciamento de recursos e inspeção. A vantagem é implementar e manter essas funções em conjunto. A equipe da aplicação pode dedicar menos tempo à integração da infraestrutura de execução e mais ao comportamento e à experiência que quer oferecer.

Os limites do serviço importam. Ele pode vir com um harness específico, restringir os ambientes disponíveis ou impor um modelo de acesso incompatível com a aplicação. Efeitos externos continuam exigindo contratos seguros para as ferramentas. A aplicação continua responsável pelas regras de negócio e pelos critérios que definem um resultado útil. Para uma aplicação pequena cujo backend já cobre essas necessidades, adotar outro serviço pode trazer pouco benefício.

No a13n, o Service fornece o backend dos agentes e roda na sua infraestrutura. O Console é o frontend para gerenciar e testar agentes, inspecionar traces de execução e analisar consumo e custos. As aplicações chamam esses agentes por uma API ou um SDK. A [documentação do Service](/docs/a13n-service/) detalha esse fluxo e os requisitos de implantação.
