---
title: 'Por dentro do Harness UI: motor da aplicação, armazenamento híbrido e colaboração'
sidebarTitle: Arquitetura em detalhes
description: Conheça o núcleo HarnessUiApp no processo local, as cinco camadas de armazenamento em YAML, SQLite e objetos endereçados por conteúdo, a proteção das travas WAL no POSIX e os rascunhos compartilhados via CRDT.
---

O `a13n-harness-ui` usa o mesmo motor local para operar a interface de terminal (TUI), a WebUI no navegador, o adaptador ACP via stdio, a API HTTP, o MCP de gerenciamento, o Bot e o Coordinator ao mesmo tempo. Esse motor dispensa PostgreSQL, Redis e daemons de workers em segundo plano. Para configurar o produto ou incorporá-lo a uma aplicação, consulte a [referência de configuração](configuration.md) e [Incorpore a aplicação Python](embedding.md).

## Um núcleo `HarnessUiApp` para todas as interfaces

Todas as interfaces interativas e de automação chamam a mesma API assíncrona do `HarnessUiApp` no processo local:

```mermaid
flowchart TB
    subgraph Surfaces["Interfaces interativas e programáticas"]
        TUI["TUI no terminal"]
        WebUI["WebUI no navegador (HTTP + WS)"]
        ACP["ACP (stdio)"]
        MgmtMCP["MCP de gerenciamento (/api/automation/mcp)"]
        Bot["Bot e conectores"]
    end

    App["HarnessUiApp (coordenador no processo local)"]

    subgraph Storage["Armazenamento local em cinco camadas"]
        YAML["1. Configuração em YAML e Markdown<br/>(models/, agents/, mcp/, subagents/)"]
        Plugins["2. Content Plugins na raiz de dados<br/>(pacotes de skills e agentes hospedados no Git)"]
        SQLite["3. Referências atuais em SQLite WAL<br/>(threads, seleções, rascunhos, inbox, OAuth)"]
        Objects["4. Objetos imutáveis endereçados por conteúdo<br/>(gerações, composições de execução, HarnessState)"]
        Memory["5. Memória do processo<br/>(RootRunReceipt, tarefas ativas, PTYs, presença)"]
    end

    Surfaces --> App
    App --> YAML & Plugins & SQLite & Objects & Memory

    class TUI,WebUI,ACP,MgmtMCP,Bot app
    class App a13n
    class YAML,Plugins,SQLite,Objects,Memory store
```

No [Service](../a13n-service/architecture.md), workers distribuídos assumem tarefas com leases. O Harness UI mantém cada execução no processo que a iniciou, sem consultar PIDs nem transferir tarefas entre processos. A TUI e a WebUI podem compartilhar uma raiz de dados em processos separados: transações curtas no SQLite WAL atualizam as referências mutáveis com verificação otimista da versão ou referência esperada. Os handles `RootRunReceipt` ativos ficam no processo que está executando o trabalho.

## Armazenamento híbrido em cinco camadas e snapshots de geração

Os arquivos de configuração, as referências mutáveis e os snapshots imutáveis ficam em camadas separadas. Assim, editar a configuração preserva as execuções em andamento, e uma falha ou cancelamento preserva o último estado válido da conversa:

| Camada e localização                                 | O que fica armazenado                                                                                                                                                            | Concorrência e durabilidade                                                                                                                                    |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. Configuração desejada (`~/.a13n-harness-ui/`)** | `a13n-harness-ui.yaml`, `models/`, `agents/`, `projects/`, `devices/`, `mcp/`, `subagents/*.md`                                                                                  | A validação produz uma **geração aceita** imutável. Alterações inválidas no YAML mantêm ativa a geração anterior.                                              |
| **2. Content Plugins (`<data>/plugins/`)**           | Árvores de plugins locais ou clonadas (`SKILL.md`, subagentes em Markdown, declarações MCP)                                                                                      | Os plugins entram no índice da geração aceita sem alterar o YAML escrito pelo usuário.                                                                         |
| **3. SQLite WAL (`<data>/metadata.db`)**             | Metadados mutáveis das threads e referências às seleções persistentes, `last_execution`, `webui_draft`, `inbox_item`, `coordinator`, autorizações OAuth do MCP e chaves Web Push | Transações WAL curtas e não bloqueantes, fora de chamadas aos modelos, operações de E/S das ferramentas e fluxos de eventos.                                   |
| **4. Objetos imutáveis (`<data>/objects/`)**         | Gerações normalizadas da configuração, **composições resolvidas** de cada execução e checkpoints `HarnessState` das execuções raiz e filhas                                      | Os objetos são imutáveis e endereçados por conteúdo. O SQLite avança suas referências de forma atômica só depois que os bytes do objeto são gravados no disco. |
| **5. Credenciais e memória**                         | Chaves de API locais em modo `0600`, armazenamento de assinaturas compartilhado com CLIs (`~/.codex`, `~/.copilot`) e `RootRunReceipt` ativos                                    | Segredos ficam nos arquivos de credenciais e na memória da execução, separados de `HarnessState` e das transcrições.                                           |

### Proteção de travas consultivas do SQLite WAL em POSIX

Em sistemas POSIX, abrir *e fechar* um descritor para um banco SQLite ativo ou para seus arquivos auxiliares `-wal`, `-shm` ou `-journal`, mesmo em modo somente leitura, libera as travas consultivas `fcntl` do processo. Isso permite que gravações concorrentes corrompam ou removam arquivos auxiliares em uso. Antes de executar migrações, o `HarnessUiApp` registra os caminhos exatos do banco e dos arquivos auxiliares, incluindo links simbólicos e físicos, em uma proteção nativa de leitura no processo. As ferramentas de arquivo do Direct Local, as prévias de arquivos do host, os leitores de anexos e da área de transferência e as ramificações de threads consultam essa proteção.

## Seleções persistentes da thread e composições imutáveis da execução

Cada thread mantém uma referência mutável `thread_configuration` com o agente selecionado, a substituição do modelo padrão, o perfil de ambiente, os vínculos de dispositivos e os servidores MCP. Quando `submit_thread()` aceita uma execução:

1. A aplicação resolve as seleções da thread com base na **geração de configuração aceita** e grava uma **composição imutável da execução** com o prompt exato, a rota para o modelo, os recursos, o conjunto de servidores MCP e os diretórios raiz do workspace.
2. `last_execution` registra a tentativa aceita no SQLite antes de qualquer operação com o modelo.
3. Se você editar `agents/*.yaml` ou usar `/model` enquanto a saída está sendo transmitida, a execução em andamento termina com a composição que já tinha capturado. Suas alterações entram em vigor na execução seguinte.
4. Se uma execução falhar ou for cancelada, `last_execution` registra o erro final para inspeção na interface. A **referência de continuação selecionada** da thread fica no último checkpoint válido, incluindo o estado parcial quando foi possível exportá-lo com segurança.
5. As alterações observadas nos arquivos são anexadas aos metadados do retorno da ferramenta no checkpoint (`a13n.harness-ui.applied_edit`, com os snapshots exatos de `before` e `after`). Assim, o visualizador de diffs mostra a edição histórica mesmo que o workspace mude depois.

As migrações do SQLite avançam apenas para versões mais novas do esquema. Isso permite que diferentes processos abertos da TUI e da WebUI compartilhem o banco durante atualizações de versões menores do pacote, sem travas para reverter o esquema.

## Segmentos de subagentes, supervisão de shell e sincronização ao vivo

- **Segmentos delegados:** Subagentes assíncronos (`SubagentOperator`) rodam em threads filhas independentes, correlacionadas por `execution_id` e por um índice de segmento crescente. Cada `delegate` ou `resume_subagent` abre um segmento imutável. Se um segmento posterior falhar, a interface ainda pode paginar a resposta final mais recente que foi concluída.
- **Topologia do Coordinator:** Promover uma thread vinculada a um projeto a Coordinator insere uma linha `coordinator` (`auto_followup`) e vínculos de propriedade `coordinator_worker` em uma transação atômica de escrita no SQLite, sem duplicar as tabelas do histórico da thread.
- **Recuperação de comandos do shell após reiniciar:** Quando `tools.execution.mode: auto` ou o shell em segundo plano desvincula um comando de longa duração, o SQLite guarda o registro congelado da execução e os identificadores exatos da sessão do Envd e do processo. Se o `HarnessUiApp` reiniciar com o daemon externo `a13n-envd` e a sessão ainda ativos, a nova aplicação passa a supervisionar o comando em andamento e recolhe seu resultado sem reexecutá-lo. Chamadas Python que rodavam no processo, sem daemon externo, ficam com status `lost`.
- **`watch_thread` sem condição de corrida e rascunhos em CRDT:** Ao entrar em `app.watch_thread()`, a aplicação registra o assinante em memória **antes** de ler o snapshot do SQLite e do checkpoint, para preservar todos os eventos de transição entre a renderização inicial e o streaming. `LiveCursor` e `SummaryCursor` registram uma época do processo para forçar uma nova consulta após reiniciar o servidor. Os rascunhos do campo de composição no navegador se sincronizam separadamente em uma linha Yjs CRDT limitada a `<= 512 KiB` em `webui_draft`. O texto escrito em colaboração e os anexos ainda não enviados sobrevivem a recargas da página até que alguém clique em enviar.
