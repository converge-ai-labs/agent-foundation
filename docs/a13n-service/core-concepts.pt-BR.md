---
title: Como funcionam as conversas no Service
description: Entenda como workspaces, revisões imutáveis de agentes, sessões, threads, execuções e tentativas dos workers compõem a execução durável no Service.
---

Acompanhe uma conversa no **Service**: envie notas de um projeto a um agente, leia a resposta e volte com outra pergunta. Você precisa ter acesso a uma implantação do Service pelo **Console** ou por um SDK. Para incorporar a execução em Python ou usar a bancada interativa, veja [Escolha seu caminho](../overview/choose-your-path.md).

## Escolha um agente

Selecione o **workspace** da sua equipe e escolha um agente que você tem permissão para executar. O workspace reúne agentes, recursos e conversas. Um administrador atribui os papéis da organização e do workspace que determinam seu acesso.

A configuração do **agente** orienta o modelo sobre como trabalhar e quais ferramentas pode usar. Um agente que acompanha o andamento de um projeto pode receber a instrução: “Resuma as notas fornecidas e liste duas próximas ações.” Adicione outros recursos conforme a tarefa:

| Componente     | Papel no trabalho do agente                                                     |
| -------------- | ------------------------------------------------------------------------------- |
| **Modelo**     | Interpreta solicitações e produz respostas ou chamadas de ferramentas           |
| **Ferramenta** | Consulta uma tarefa, lê um arquivo ou executa outra ação configurada            |
| **Conexão**    | Dá acesso a ferramentas externas via MCP ou por meio de uma conta de aplicativo |
| **Ambiente**   | Fornece arquivos e execução de comandos para as ferramentas                     |
| **Memória**    | Guarda decisões do projeto que o agente pode ler e atualizar entre conversas    |

Um modelo e instruções bastam para resumir as notas que você fornece. Para consultar o andamento direto em um sistema de gestão de projetos, configure [uma ferramenta ou conexão](tools.md) com acesso de leitura a esse sistema.

## Inicie uma conversa

1. No Console, abra **Sessions → New session** e escolha o agente.
2. Envie: “Resuma estas notas e liste duas próximas ações: rascunho pronto; revisão pendente; lançamento previsto para sexta-feira.”
3. Leia a resposta à medida que ela chega. A atividade das ferramentas configuradas aparece junto com a resposta.
4. Em seguida, peça: “Detalhe a primeira ação.”

Uma aplicação segue o mesmo fluxo por meio de um [SDK do Service](connect-application.md). Enquanto o trabalho estiver em andamento, você pode enviar orientações ou interromper a execução. As orientações compatíveis entram na próxima requisição ao modelo; as demais mensagens ficam na fila.

## Responda a uma pergunta ou aprove uma chamada de ferramenta

Quando a execução pausar para pedir sua intervenção, preencha cada cartão de pergunta ou aprovação. Para aprovar ou negar o uso de uma ferramenta, escolha **Approve once** ou **Deny**. Quando todos os itens pendentes tiverem uma resposta, selecione **Submit responses**. Assim que o lote for aceito, o trabalho prossegue. Aplicações [coletam e enviam o mesmo lote completo](agents-and-runs.md#waits-approvals-and-questions).

## Continue mais tarde

Volte a **Sessions**, escolha **Continue thread** e faça outra pergunta. O Service salva o histórico da conversa, e a execução continua mesmo se você se desconectar. Uma aplicação envia novas mensagens usando a referência da thread retornada pelo Service.

Escolha onde guardar cada tipo de informação:

| Informação           | Finalidade                                                           |
| -------------------- | -------------------------------------------------------------------- |
| Histórico da thread  | Continuar a conversa na mesma thread                                 |
| Memória              | Salvar e recuperar informações entre conversas                       |
| Arquivos do ambiente | Guardar documentos e outros arquivos de trabalho para as ferramentas |

Vincule uma [memória](memory.md) à thread ou à configuração padrão do agente para compartilhar decisões entre conversas. Escolha o [armazenamento e o ciclo de vida do ambiente](environments.md) para controlar por quanto tempo os arquivos de trabalho ficam disponíveis.

## Entenda como o trabalho é executado

A conversa fica em uma **thread**, com histórico e caixa de entrada próprios. Threads relacionadas pertencem a uma **sessão**. O Service processa a entrada em uma **execução** (run) com o modelo e as ferramentas do agente. Cada vez que o worker executa esse trabalho, ele faz uma **tentativa**. Uma recuperação inicia outra tentativa.

```mermaid
flowchart TB
    Session["Sessão"] --> Main["Thread da conversa"]
    Session --> Child["Thread da tarefa delegada"]
    Main --> Runs["Execuções: processam entradas"]
    Runs --> Attempts["Tentativas: realizam ou recuperam uma execução"]

    class Session,Main,Child store
    class Runs,Attempts a13n
```

Selecione **Inspect execution** para abrir a tela **Debug** do Console. Nessa tela, você pode distinguir as orientações incorporadas a uma execução ativa dos lotes de respostas que deram origem a uma execução sucessora.

Alterações à configuração do agente geram **revisões** imutáveis, listadas em **Versions**. Novas mensagens usam a revisão padrão, a menos que especifiquem outra. Execuções ativas e retomadas após aprovação mantêm a revisão original.

Continue com o [guia do Console](use-platform.md) ou o [guia de integração de aplicações](connect-application.md). Consulte [Agentes, threads e execuções](agents-and-runs.md) quando precisar selecionar revisões ou inspecionar o comportamento de uma execução.
