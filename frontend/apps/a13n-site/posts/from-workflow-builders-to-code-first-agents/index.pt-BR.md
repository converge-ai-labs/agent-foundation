---
title: Dos editores de workflows aos agentes definidos em código
description: Veja quais etapas manter no n8n ou no Dify e quando um ciclo de chamadas de ferramentas exige um harness em Python, um sandbox ou um runtime auto-hospedado com execução durável.
date: '2026-12-18'
authors: [a13n team]
---

Uma falha em um job de CI dispara um workflow. Ele busca o log, identifica o responsável pelo pacote afetado e publica um link no canal da equipe. Alguém pede mais uma etapa: “Encontre a menor alteração que reproduz a falha”. Que parte do workflow você reescreveria?

Mantenha o gatilho, a consulta ao responsável e a notificação. Separe a investigação em uma etapa autônoma. O workflow sabe qual é a próxima etapa. Já o agente investigador precisa ler a primeira falha para decidir se examina uma alteração de dependência, executa um teste mais específico ou solicita uma fixture que está faltando.

## O que você quer substituir?

A busca por uma alternativa ao n8n ou ao Dify costuma começar com um nó problemático. Antes de migrar o grafo, esboce o trabalho que vem antes e depois desse nó. Quem edita o fluxo, quem o executa e quem precisa recuperá-lo às duas da manhã?

| O que deve continuar simples                                                     | Um bom ponto de partida           | Quando repensar a divisão de responsabilidades                                                                           |
| -------------------------------------------------------------------------------- | --------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| Encaminhar eventos entre sistemas                                                | Um workflow do n8n                | Uma única etapa já mantém seu próprio ciclo de chamadas de ferramentas e log de recuperação                              |
| Ajustar uma sequência de etapas de recuperação de informações, geração e revisão | Um workflow do Dify               | As alterações na sequência precisam sair junto com ferramentas personalizadas e testes de integração                     |
| Ajudar um operador a investigar pelo chat                                        | Um agente pessoal como o OpenClaw | Equipes distintas precisam de credenciais e políticas de execução diferentes                                             |
| Incorporar ao código da aplicação as decisões sobre modelos e ferramentas        | Um framework como o LangChain     | A equipe da aplicação está assumindo o controle dos leases dos workers, do estado durável e da administração dos tenants |

Essas escolhas definem quem responde por cada parte. Uma equipe que busca uma alternativa ao LangChain já tem uma opção baseada em código. Se o código dos modelos e das ferramentas funciona bem, estime separadamente o esforço para operar o host e para reescrever o ciclo. Da mesma forma, quem avalia uma alternativa ao OpenClaw precisa primeiro decidir se quer um assistente pessoal ou um serviço de execução que outras aplicações possam chamar.

Se o operador consegue corrigir o workflow original alterando a regra de roteamento e reprocessando uma entrada conhecida, mantenha a regra ali. Migrá-la para Python exigiria revisão de código e implantação para uma mudança que o operador já conseguia fazer com segurança.

## Encontre a etapa em que a próxima ação depende das evidências

Considere duas falhas com a mesma última linha: `test_export failed`. Na primeira, uma mudança no formato da data quebra um snapshot. Na segunda, o teste nem chega à asserção porque o download de uma fixture excede o tempo limite. Reexecutar sempre a suíte inteira custa caro nos dois casos e pode mascarar a segunda falha.

O investigador precisa seguir um ciclo: identificar a causa inicial, escolher uma ferramenta, executá-la, atualizar a hipótese e decidir se vale a pena coletar mais evidências. Na hora de projetar o ciclo, ainda não se sabe quantas etapas serão necessárias. Defina um limite de requisições e uma regra de parada. Neste caso, obter um exemplo mínimo que reproduza a falha, identificar um pré-requisito ausente ou atingir o limite são resultados úteis.

Escreva o contrato antes de escolher o runtime. Por exemplo, a etapa de notificação poderia consumir este resultado definido pela aplicação:

```json
{
  "commit": "c18",
  "test": "test_export",
  "outcome": "blocked",
  "evidence": ["build 82: fixture download timed out"],
  "next_action": "Check access to the fixture host"
}
```

O workflow pode encaminhar `blocked` ao responsável pela infraestrutura e uma reprodução confirmada ao responsável pelo pacote. Deixe com o workflow a permissão para publicar no canal da equipe. Assim, o investigador pode rodar em paralelo com a lógica de roteamento antiga sem duplicar notificações.

## Escolha quanto do runtime você quer administrar

Com o [Harness](/docs/a13n-harness/), uma aplicação Python pode definir o agente em `AgentSpec`, fornecer dependências por execução via `RunBindings` e manter o estado portátil em `HarnessState`. Essa opção atende a aplicações que já cuidam da autenticação, do agendamento de jobs e da persistência. Para trabalhar diretamente em um repositório confiável, os desenvolvedores podem usar o [Harness UI](/docs/a13n-harness-ui/) para examinar um diff e orientar a investigação de forma interativa.

Escolha o [Service](/docs/a13n-service/) quando as aplicações precisarem enviar tarefas a um runtime auto-hospedado que gerencie permissões do workspace, credenciais, revisões de agentes e recuperação de workers. Você assume a implantação, as atualizações e a operação dos sistemas de armazenamento. A [comparação das três opções](/docs/overview/choose-your-path/) detalha quem cuida de cada parte.

### Revise o que de fato vai para produção

Versione no Git o código das ferramentas, a configuração do agente e alguns casos de falha. No CI, verifique se o tempo limite da fixture gera `blocked`, se o resultado de uma alteração de snapshot inclui a asserção que falhou e se a ausência de um commit interrompe a investigação. Teste as evidências e os efeitos permitidos: duas investigações corretas podem seguir caminhos diferentes.

No Service, valide a configuração e publique uma [revisão numerada do agente](/docs/a13n-service/agents-and-runs/). Registre o commit do Git e a revisão juntos no log de implantação. Fixe a revisão para um lote de teste. Mudar a revisão padrão afeta as próximas tarefas sem revisão fixa. Uma execução em andamento mantém a revisão capturada no início. Se a ferramenta for um serviço implantado à parte, registre também a versão dele. Reverter as instruções não reverte esse serviço.

### Execute o código do repositório com uma identidade separada

Um comando de teste executa código do checkout. Até uma consulta somente leitura a um build pode levar a um teste que lê variáveis de ambiente ou abre uma conexão de rede. Analise três decisões separadamente:

- **Quem pode iniciar a investigação?** Use o [controle de acesso baseado em funções (RBAC) do workspace](/docs/a13n-service/identity/): um `runner` pode executar agentes e um `builder` também pode alterar a configuração deles.
- **Onde o comando é executado?** Um [ambiente de execução](/docs/environments/) local direto usa a identidade do host. Para alterações não confiáveis, use um ambiente isolado com checkout descartável, montagens restritas e sem credenciais de implantação.
- **O que o comando pode acessar?** Com uma [política de rede de saída compatível com o Envd](/docs/a13n-envd/egress/), libere o host da fixture e verifique se o acesso a um destino sem relação com o teste é negado. Faça a verificação no mesmo sandbox em que o comando de teste vai rodar.

O caso de tempo limite é útil para testar a política. Se o host da fixture ficou de fora de propósito, retorne `blocked` e indique o pré-requisito ausente. Cabe ao operador decidir se amplia o acesso à rede. O artigo [Como os sandboxes de agentes controlam a rede de saída](/blog/pt-BR/how-agent-sandboxes-control-outbound-network-access/) acompanha uma requisição pelo proxy.

## Migre uma etapa e ensaie a reversão

1. **Reproduza falhas anteriores offline.** Forneça ao investigador as entradas salvas, sem credenciais de publicação. Compare o responsável sugerido, as evidências e as questões em aberto com o incidente original.
2. **Execute em modo sombra.** Mantenha o workflow original no comando. Na [integração com o Service](/docs/a13n-service/connect-application/), crie uma thread com uma `Idempotency-Key` e guarde os IDs da thread e da entrada na caixa de entrada. Se a resposta se perder, reutilize a chave e o corpo da requisição. Registre qual execução consumiu a entrada.
3. **Interrompa a execução.** Desconecte o observador e, em um teste separado, pare um worker em uma implantação de teste. Confira o resultado salvo ao se reconectar e examine as tentativas da execução após a recuperação. Elimine notificações duplicadas pelo ID do job de CI original. Verifique se o workflow publica uma única vez, mesmo que leia o mesmo resultado final duas vezes. O artigo [Do harness à aplicação com agentes](/blog/pt-BR/from-harness-to-agent-app/) aborda a recuperação quando há efeitos externos.
4. **Migre um repositório.** Encaminhe os resultados verificados à etapa de notificação existente. Mantenha o link original do log como alternativa para investigações bloqueadas ou com falha. Para reverter, faça os novos jobs pularem a investigação e reconcilie as tarefas já aceitas.

Um bom critério para decidir se é hora de migrar é verificar se, com os registros salvos, o engenheiro de plantão consegue responder a três perguntas: qual revisão investigou este commit, que evidências coletou e alguém já avisou o responsável? Se o workflow responde às três com uma única etapa nova, vale a pena manter o restante do grafo.
