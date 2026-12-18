---
title: Skills e Content Plugins
description: Amplie seu agente com procedimentos reutilizáveis em Skills e distribua fluxos de trabalho e equipes de subagentes por Content Plugins em Git.
---

Uma **Skill** reúne um procedimento reutilizável em um diretório com um arquivo de instruções `SKILL.md`. As Skills são carregadas sob demanda: o modelo vê primeiro descrições curtas do catálogo e só lê o `SKILL.md` completo quando surge uma tarefa correspondente.

Um **Content Plugin** reúne várias Skills e funções de subagentes especializados em um repositório Git versionado. Qualquer integrante da equipe pode instalá-lo com um único comando.

## Ative Skills

Confira se o agente ativo tem a capacidade `skills` registrada na configuração YAML em `agents/`:

```yaml title="agents/default.yaml"
capabilities:
  - capability: dynamic_environment
  - capability: skills
    configuration:
      roots: []  # Automatically discover from project and user directories
```

Valide a configuração:

```bash
a13n-harness-ui config validate
```

Inicie a TUI (`a13n-harness-ui`). No campo de mensagem, digite `$` para abrir o seletor interativo de Skills ou chame uma Skill diretamente pelo nome:

```text
Use $harness-ui-configuration to review how Model configuration files are structured.
```

Quando a execução começa, o agente consulta o catálogo selecionado, usa as ferramentas de arquivos para ler o `SKILL.md` completo e segue as instruções da Skill.

### Escreva sua primeira Skill

Para criar uma Skill personalizada, basta uma pasta e um arquivo Markdown. Crie `~/.agents/skills/change-summary/SKILL.md` na máquina host:

```markdown title="~/.agents/skills/change-summary/SKILL.md"
---
name: change-summary
description: Summarize code changes and git commits cleanly for pull request reviews.
---

When asked to summarize code changes, structure your output into three distinct sections:

1. **Architectural Intent**: High-level summary of what changed and why.
2. **Key Modifications**: Grouped bullet points covering altered modules and interfaces.
3. **Validation & Risks**: List of tests executed, edge cases considered, and potential regressions.

Ask clarifying questions if git diff context is incomplete rather than assuming behavior.
```

Inicie uma nova execução na TUI, digite `$change-summary` e informe um diff do Git. O agente consulta suas instruções para estruturar a resposta.

Para restringir a Skill a um repositório específico, coloque-a em `<project-root>/.agents/skills/change-summary/SKILL.md`.

## Instale um Content Plugin

Content Plugins reúnem Skills e subagentes definidos em Markdown em um repositório Git.

1. Encontre um repositório Git com um manifesto de plugin válido.
2. Instale o plugin com a CLI:

```bash
a13n-harness-ui plugin install https://github.com/example-org/team-agent-plugins.git
```

Durante o desenvolvimento de um plugin, passe o caminho de um diretório local para instalar a partir dele:

```bash
a13n-harness-ui plugin install /path/to/my-plugin-repo
```

Confira a instalação:

```bash
a13n-harness-ui plugin list --format json
```

As Skills do plugin ficam imediatamente disponíveis no menu de preenchimento automático de `$` na TUI e na WebUI.

## Use subagentes fornecidos por plugins

Content Plugins também podem oferecer subagentes especializados em Markdown, como auditores de segurança, redatores de documentação ou revisores de código. Para incluir um deles na equipe do agente principal, informe o ID do subagente no YAML do agente:

```yaml title="agents/default.yaml"
subagents:
  - markdown: subagent-security-reviewer
```

Valide com `a13n-harness-ui config validate`. O agente principal já pode delegar tarefas especializadas a esse subagente.

## Remova um Content Plugin

Para desinstalar um plugin e remover os arquivos da instalação local:

```bash
a13n-harness-ui plugin uninstall plugin-review
```

Confira se o plugin deixou de aparecer em `a13n-harness-ui plugin list`.

## Crie um repositório de Content Plugin

Para preparar um repositório de Content Plugin para distribuição, crie os manifestos e adicione o conteúdo:

1. Crie `.agents/plugins/marketplace.yaml` na raiz do repositório Git:

```yaml title=".agents/plugins/marketplace.yaml"
schema_version: "1"
name: Team Workflows
plugins:
  - path: ./plugins/engineering
```

2. Crie o manifesto do plugin em `plugins/engineering/.a13n-plugin/plugin.yaml`:

```yaml title="plugins/engineering/.a13n-plugin/plugin.yaml"
schema_version: "1"
kind: content_plugin
id: plugin-engineering-tools
name: Engineering Workflows
version: "1.0.0"
description: Standardized engineering review skills and specialized auditor subagents.
skills: ./skills
subagents: ./subagents
```

3. Coloque os diretórios das Skills em `plugins/engineering/skills/` (por exemplo, `skills/change-summary/SKILL.md`) e os arquivos Markdown dos subagentes em `plugins/engineering/subagents/`.

Faça commit desses arquivos e compartilhe a URL do repositório com a equipe.

### Campos do marketplace

| Campo            | Descrição                                              | Requisito             |
| :--------------- | :----------------------------------------------------- | :-------------------- |
| `schema_version` | Versão do formato do manifesto                         | Deve ser `"1"`        |
| `name`           | Nome legível da coleção de plugins                     | 1 a 256 caracteres    |
| `plugins`        | Lista de caminhos relativos para os plugins da coleção | Pelo menos um caminho |

### Campos do manifesto

| Campo            | Descrição                                                    | Requisito                                                    |
| :--------------- | :----------------------------------------------------------- | :----------------------------------------------------------- |
| `schema_version` | Versão do formato do manifesto                               | Deve ser `"1"`                                               |
| `kind`           | Tipo de plugin                                               | Deve ser `content_plugin`                                    |
| `id`             | Identificador alfanumérico único com hífens                  | String em minúsculas, por exemplo `plugin-engineering-tools` |
| `name`           | Título exibido nos menus da interface                        | 1 a 256 caracteres                                           |
| `version`        | String de versão semântica                                   | Por exemplo, `"1.0.0"`                                       |
| `description`    | Resumo dos recursos fornecidos                               | 1 a 4096 caracteres                                          |
| `skills`         | Diretório relativo que contém os subdiretórios das Skills    | Opcional se houver subagentes                                |
| `subagents`      | Diretório relativo que contém definições `.md` de subagentes | Opcional se houver Skills                                    |

## Origens automáticas e precedência

Quando várias Skills têm o mesmo nome, o Harness UI usa a seguinte ordem de prioridade:

1. Caminhos explícitos definidos em `capabilities.skills.configuration.roots` (prioridade mais alta).
2. Diretórios de trabalho do projeto: `<project-root>/.agents/skills/`.
3. Content Plugins instalados, na ordem de registro.
4. Skills globais do usuário: `~/.agents/skills/`.
5. Skills integradas de configuração do sistema (prioridade mais baixa).

Ao trabalhar em um projeto, as instruções específicas do repositório têm prioridade sobre os padrões do usuário e do sistema.

## Diretórios explícitos de Skills

Para montar um diretório de Skills fora dos caminhos padrão, inclua seu caminho absoluto na configuração da capacidade do agente:

```yaml
capabilities:
  - capability: skills
    configuration:
      roots:
        - /shared/enterprise/team-skills
```

O Harness UI indexa o diretório durante a execução e inclui as Skills no catálogo.

## Skill de configuração integrada

O Harness UI inclui a Skill `harness-ui-configuration`. O agente pode consultar a documentação e os índices de configuração localmente, sem acesso à Web.

Digite `$harness-ui-configuration` para que o agente consulte instruções da versão instalada ao configurar um provedor de modelos, editar parâmetros YAML ou ajustar políticas de execução.

## Montagens de arquivos do usuário e de plugins

Quando as Skills estão ativadas, o Harness UI expõe `~/.agents/skills` ao agente por uma montagem dedicada e somente leitura. O agente pode ler as instruções sem ter acesso arbitrário ao diretório pessoal. Cada Content Plugin instalado também é mapeado em uma montagem isolada e somente leitura.

## Solucione problemas de descoberta

Se uma Skill personalizada não aparecer no menu de preenchimento automático:

1. **Confira a capacidade:** verifique se `capability: skills` foi declarada no YAML do agente ativo.
2. **Valide o YAML:** execute `a13n-harness-ui config validate` para detectar erros de sintaxe.
3. **Confira a estrutura:** use `SKILL.md` com a grafia em maiúsculas e coloque o arquivo em um diretório nomeado, como `my-skill/SKILL.md`.
4. **Verifique a precedência:** se outra Skill com o mesmo nome for selecionada, consulte a ordem de prioridade acima para ver qual diretório prevalece.
