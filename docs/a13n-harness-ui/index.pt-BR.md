---
title: Harness UI
sidebarTitle: Visão geral
description: Bancada de trabalho no terminal e no navegador para explorar bases de código, gerenciar fluxos multiagente e personalizar os recursos dos agentes.
---

**Harness UI** é uma bancada interativa para desenvolvedores que trabalham por conta própria ou criam suas próprias soluções. Use a interface de terminal (TUI) para examinar repositórios Git e executar comandos junto com um agente, ou trabalhe no navegador pela WebUI, com árvore de arquivos, visualização de diffs do Git e voz em tempo real. As duas interfaces já vêm prontas para uso e rodam sobre o mecanismo de execução do Harness.

## Instale e comece

Comece a trabalhar no seu repositório em dois passos:

1. [Instale o Harness UI](installation.md): o mesmo pacote inclui o aplicativo de terminal (CLI) e o serviço web.
2. [Configure seu primeiro agente](setup.md): conecte um modelo por assinatura ou chave de API, conceda permissões de execução e inicie sua primeira conversa.

A primeira execução dispensa arquivos de configuração e preparação de banco de dados. Assim que receber a primeira resposta, você já pode trabalhar pelo terminal ou pelo navegador.

## Escolha como trabalhar

Use o Harness UI no ambiente que preferir:

- **Terminal (TUI):** execute `a13n-harness-ui` em qualquer diretório de projeto. A TUI funciona dentro do shell, com atalhos de teclado, cartões interativos para decisões e ajustes de instruções durante a execução. [Veja o guia do terminal](everyday-use.md).
- **Navegador (WebUI):** execute `a13n-harness-ui webui` e abra o link gerado. A WebUI oferece visualização de Markdown, explorador de arquivos recolhível, diffs com destaque de sintaxe e painéis de terminal integrados. [Veja o guia da WebUI](webui.md).
- **Modo de voz Live:** fale diretamente com um agente na WebUI. A transmissão de áudio WebRTC de baixa latência permite orientar o agente por voz enquanto você examina as alterações no código. [Conheça o modo Live](live-mode.md).
- **Editores e clientes ACP:** conecte o Zed, o JetBrains AI Assistant ou scripts próprios via stdio com `a13n-harness-ui acp`. [Conecte um cliente ACP](agent-client-protocol.md).

## Configure a bancada

A configuração declarativa do Harness UI gira em torno de três recursos:

| Recurso     | Função na bancada                                                                 | Onde configurar                             |
| :---------- | :-------------------------------------------------------------------------------- | :------------------------------------------ |
| **Modelo**  | Credenciais do provedor, IDs de modelo na API e parâmetros de geração             | Diretório `models/` ou configuração guiada  |
| **Agente**  | Prompt de sistema, modelo padrão, permissões de ferramentas e subagentes próprios | Diretório `agents/`                         |
| **Projeto** | Diretórios raiz de trabalho, ajustes locais e vínculos padrão de ambiente         | `.a13n-project.yaml` ou raízes do workspace |

Veja exemplos prontos em [receitas de configuração](configuration-recipes.md) ou consulte a [referência de configuração](configuration.md) para conhecer toda a sintaxe YAML.

## Ajuste seu fluxo de trabalho

Personalize e amplie a bancada conforme as necessidades do projeto:

- **Conecte outros modelos:** alterne entre OpenAI, Anthropic, Gemini ou servidores Ollama locais com o guia de [modelos e autenticação](models-and-authentication.md).
- **Organize subagentes:** defina papéis especializados, como revisão de código e pesquisa, com o guia de [agentes e subagentes](agents-and-subagents.md).
- **Ensine procedimentos reutilizáveis:** escreva guias em Markdown com [Skills e plugins de conteúdo](skills-and-content-plugins.md).
- **Guarde anotações de trabalho:** mantenha orientações pessoais e memórias do projeto entre conversas com a [memória em arquivos](configuration.md#file-memory).
- **Conecte ferramentas externas:** integre outras ferramentas via [MCP](mcp.md) e renderize widgets dinâmicos no navegador com [MCP Apps](mcp-apps.md).
- **Adicione ferramentas nativas e web:** habilite Computer Use, extração de dados de páginas e buscas com [ferramentas nativas e web](native-and-web-tools.md).

A [referência de comandos](command-reference.md) reúne todos os argumentos da CLI e comandos iniciados por barra.

## Compartilhe e retome o trabalho

O banco de dados local guarda automaticamente o contexto das conversas, o histórico de execução e os rascunhos.

- **Continuidade da conversa:** para continuar depois de fechar a aba ou sair da TUI, execute `/resume` no terminal ou selecione a thread na barra lateral da WebUI.
- **Recuperação após interrupções:** quando um processo termina de forma inesperada, o Harness UI preserva os rascunhos intermediários e guarda checkpoints de execução para retomar o trabalho com um clique.
- **Acesso colaborativo:** cada instância do Harness UI opera como uma bancada de confiança com privilégios elevados. Ao compartilhar uma instância com uma equipe local, você também compartilha as credenciais, os arquivos dos projetos e os terminais da instância.

Para implantações centralizadas com múltiplos tenants, permissões granulares por função e clusters de workers remotos, use o [Service](../a13n-service/index.md).

## Integre o Harness UI

O Harness UI oferece interfaces programáticas para integrações:

- **Incorpore como aplicativo Python:** importe e monte a bancada completa em aplicativos de desktop personalizados ou serviços locais pela [interface de aplicativo Python](embedding.md).
- **Automatize por HTTP:** integre scripts de terceiros, extensões de editores ou webhooks pela [API HTTP](http-api.md).
- **Incorpore o mecanismo de execução:** para executar agentes sem uma interface de usuário, integre diretamente o [SDK do Harness](../a13n-harness/getting-started.md).
