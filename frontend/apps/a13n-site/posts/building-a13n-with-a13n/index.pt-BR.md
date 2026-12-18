---
title: Como desenvolvemos o a13n com o próprio a13n
description: Desenvolvimento aberto, contratos compartilhados e as ferramentas de colaboração que aprimoramos no uso diário.
date: '2026-11-05'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

## Princípios de desenvolvimento

Seguimos dois princípios no desenvolvimento do a13n:

- Desenvolver e discutir em público.
- Trabalhar em ciclos de reflexão, discussão, prática e validação.

### Desenvolver e discutir em público

Usamos Issues e PRs para tornar públicos os problemas, as discussões de design, as ações a tomar e os resultados da implementação. A comunidade pode participar de todas as etapas: apresentar demandas, questionar propostas de design, contribuir com informações, implementar mudanças e validar resultados.

Também discutimos o projeto em reuniões de alinhamento fora desses canais. Publicamos nas Issues as conclusões e os motivos de cada decisão para que desenvolvedores e membros da comunidade que não participaram possam acompanhar o andamento e dar continuidade ao trabalho com as mesmas informações. Registramos os próximos passos na própria Issue para manter a discussão ligada ao trabalho.

### Refletir, discutir, praticar e validar

É nas Issues e nos PRs que colaboramos ao longo desse ciclo. As Issues reúnem a análise do problema, as discussões seguintes e as novas ações. Os PRs reúnem os resultados da implementação e a revisão. A reflexão e a discussão definem os objetivos, as restrições e as responsabilidades de cada iteração. A prática e a validação põem essas decisões à prova.

Quando a discussão chega a uma conclusão, atribuímos a Issue a uma pessoa que vai conduzir o trabalho. Ela escolhe as ferramentas e os agentes mais adequados à tarefa e conta com tempo sem interrupções e autonomia para avaliar, implementar e verificar o que está sob sua responsabilidade. Se surgirem dúvidas, pode retomar a discussão na Issue ou conversar pelo Slack ou pelo Lark.

Levamos os problemas encontrados durante o trabalho de volta à Issue. Se a prática mostrar que erramos em uma decisão, retomamos a discussão e ajustamos a abordagem à luz dos novos fatos. Cada rodada de discussão deve incorporar o que aprendemos na prática e levar à próxima ação.

Revisamos as implementações nos PRs. Podemos fazer o merge de um PR e continuar os testes e o uso em situações reais ou devolver a proposta à Issue para aprofundar a discussão. As descobertas e as novas ações que surgem na validação alimentam a próxima rodada de reflexão, discussão e prática.

![O ciclo de desenvolvimento em Issues e PRs](development-cycle.svg "Figura 1. A Issue reúne as discussões da comunidade e as conclusões das reuniões de alinhamento. A pessoa responsável escolhe ferramentas e agentes para implementar e verificar a mudança e abre um PR. A revisão pode levar a proposta de volta à discussão. Após o merge, os testes e o uso continuam e geram novas descobertas e ações.")

## Especificações e responsáveis

Para manter a qualidade do código, contamos com especificações e responsáveis por área. As especificações definem o comportamento, as responsabilidades e os limites do sistema. Os responsáveis tomam decisões de design e revisam as mudanças nas respectivas áreas. Pessoas e agentes trabalham dentro desses limites.

No repositório, guardamos as definições aprovadas de produto e arquitetura em `spec/`, as propostas e discussões nas Issues e as revisões de implementação nos PRs. Quando um contrato de design muda, atualizamos em conjunto as especificações, a implementação, os testes e a documentação afetados. Assim, o design que serve de referência acompanha o comportamento real do sistema. Quem chegar depois pode usar essa base para entender, modificar e validar o sistema.

O arquivo `MAINTAINERS.md` lista os mantenedores por área de responsabilidade. Escolhemos os revisores de acordo com o objetivo da mudança e os limites arquiteturais que ela afeta. Os caminhos dos arquivos servem de pista adicional. Uma mudança que abrange várias áreas exige a revisão dos respectivos mantenedores. Quando os limites dos módulos mudam, a distribuição de responsabilidades acompanha a mudança.

O `DEVELOPMENT.md` define o que esperamos da qualidade do código: conceitos de domínio consistentes, responsabilidades claras, um lugar bem definido para as regras compartilhadas e fluxos de execução diretos, que facilitem acompanhar o estado, os efeitos colaterais, o ciclo de vida dos recursos e o tratamento de falhas. Crie abstrações para as necessidades atuais e reduza o que o mantenedor precisa entender ou alterar de uma só vez. Corrija o problema onde a regra é definida e depois verifique os pontos de chamada afetados.

Os mesmos requisitos valem para o código escrito por pessoas e para o gerado por agentes. Uma mudança se justifica quando se encaixa no design, resolve um problema real e compensa os custos de execução e manutenção. A IA não substitui essa avaliação. Ao analisar a dívida técnica, examinamos primeiro as vantagens e desvantagens das escolhas de design, a clareza das responsabilidades e se alguém continua a cargo da manutenção.

![Como se articulam as especificações, os responsáveis e a revisão de mudanças](spec-owner.svg "Figura 2. As especificações dão à implementação e à revisão uma base comum. Os responsáveis revisam as mudanças conforme suas atribuições e os limites da arquitetura. Quando um contrato de design muda, as especificações, o código, os testes e a documentação afetados mudam juntos. O código escrito por pessoas e o gerado por agentes seguem o mesmo padrão de qualidade.")

## Criar ferramentas de colaboração e aprimorar o a13n com o uso

Conduzimos esse ciclo de desenvolvimento no [a13n Harness UI](/docs/a13n-harness-ui/). O artigo complementar sobre [como dividir a atenção em um único repositório](/blog/pt-BR/partitioning-attention-in-one-repository/) acompanha uma mudança desde o design até a implementação e uma revisão com um novo olhar.

Para melhorar a colaboração, criamos nosso próprio bot com o a13n e o conectamos ao Lark, ao Slack e ao GitHub. Usamos o bot no desenvolvimento do dia a dia, e esse trabalho nos ajuda a identificar o que precisamos melhorar no a13n.

Queremos uma forma unificada de acessar o contexto do projeto. As discussões podem ocorrer em lugares diferentes, mas, ao trocar de plataforma, queremos continuar as conversas e o trabalho sem precisar explicar tudo de novo. Nosso bot conecta o contexto do projeto entre essas discussões. Em paralelo, aprimoramos o compartilhamento de contexto e a comunicação entre threads no a13n para que as informações acompanhem o trabalho.[^shared-context]

Queremos uma ótima experiência de uso: um canal principal ágil, respostas em tempo hábil e resultados de alta qualidade nas tarefas. Isso orienta as melhorias na execução assíncrona e na gestão de contexto, como o envio automático de ferramentas demoradas para segundo plano, o recebimento de novas instruções durante a execução e a compactação de contexto em segundo plano. O canal principal continua aberto para a conversa, enquanto os agentes encarregados das tarefas têm espaço para trabalhar e o contexto de que precisam.[^responsive-entry]

Também queremos que o sistema cresça com nossos projetos e tarefas e continue funcionando no longo prazo. Por isso, aprimoramos continuamente a memória e a gestão de ambientes e threads. Assim, acumulamos conhecimento sobre o projeto, definimos ambientes de execução explícitos para as tarefas e conseguimos organizar, acompanhar e retomar o trabalho distribuído por várias threads. Esses recursos sustentam a colaboração diária com o bot e se tornam componentes reutilizáveis do a13n.[^long-running]

![Canais de discussão do bot, coordenação de tarefas e contexto compartilhado do projeto](bot-architecture.svg "Figura 3. As discussões acontecem no Lark, no Slack e no GitHub. O Main de cada discussão planeja e coordena suas próprias threads Work. Um único Core por projeto conecta o conhecimento dos Mains e mantém a memória compartilhada. Cada thread conserva seu contexto de trabalho e colabora com as demais por meio do conhecimento compartilhado do projeto.")

Esse é o nosso ciclo de dogfooding. As necessidades de colaboração definem os objetivos, e o uso real põe o design à prova. Os problemas voltam às Issues para discussão, os responsáveis por cada área conduzem as melhorias e, após a revisão dos PRs, elas entram em uso. O ciclo de reflexão, discussão, prática e validação também vale para nossas próprias ferramentas e nosso processo de desenvolvimento.

![Ciclo de feedback entre necessidades de colaboração, melhorias no a13n e uso diário](dogfooding-workflow.svg "Figura 4. Os objetivos da colaboração são preservar o contexto, responder em tempo hábil e manter o sistema em funcionamento no longo prazo. As Issues transformam problemas em discussões e ações. A pessoa responsável escolhe ferramentas e agentes para executar o trabalho e abre um PR para revisão pelos responsáveis da área. A versão aprimorada do a13n volta ao bot e ao desenvolvimento diário, onde o uso gera novas evidências e perguntas.")

[^shared-context]: Memória compartilhada: [PR #711](https://github.com/converge-ai-labs/agent-foundation/pull/711). Coordenação de threads: [PR #672](https://github.com/converge-ai-labs/agent-foundation/pull/672).

[^responsive-entry]: Execução assíncrona e redirecionamento durante a execução: [Issue #1130](https://github.com/converge-ai-labs/agent-foundation/issues/1130), [PR #1140](https://github.com/converge-ai-labs/agent-foundation/pull/1140), [PR #1162](https://github.com/converge-ai-labs/agent-foundation/pull/1162). Compactação em segundo plano: [PR #1241](https://github.com/converge-ai-labs/agent-foundation/pull/1241), [PR #1250](https://github.com/converge-ai-labs/agent-foundation/pull/1250).

[^long-running]: Limites de memória: [Issue #873](https://github.com/converge-ai-labs/agent-foundation/issues/873), [PR #874](https://github.com/converge-ai-labs/agent-foundation/pull/874). Ciclos de vida dos ambientes: [PR #584](https://github.com/converge-ai-labs/agent-foundation/pull/584). Liberação de recursos das threads: [PR #1339](https://github.com/converge-ai-labs/agent-foundation/pull/1339).
