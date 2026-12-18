---
title: Descubra e use Skills
sidebarTitle: Skills
description: Organize procedimentos reutilizáveis em arquivos SKILL.md, busque Skills nos diretórios do workspace e da organização e controle quais ficam disponíveis em cada Execução no Harness.
---

Uma **Skill** reúne instruções reutilizáveis e recursos de apoio em torno do arquivo `.agents/skills/<name>/SKILL.md`. `SkillsCapability()` inclui nas instruções do Modelo um catálogo com os nomes e as descrições das Skills disponíveis. Com `DynamicEnvironmentCapability`, o Modelo pode usar `view` para ler o arquivo `SKILL.md` sob demanda.

## Adicione e execute uma Skill

<span id="add-a-skill"></span>

Em `.agents/skills/<name>/SKILL.md`, insira um cabeçalho YAML (`name`, `description`) antes do procedimento:

```markdown title=".agents/skills/code-review/SKILL.md"
---
name: code-review
description: Review a code change for correctness and maintainability.
---

# Code review

Report findings with file paths.
```

Ao criar o Agente, adicione `SkillsCapability()` e `DynamicEnvironmentCapability(...)`. Se quiser limitar as Skills descobertas que serão vinculadas a uma Execução, use `RunBindings.skill_selection`:

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.capabilities import SkillsCapability
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

agent = HarnessBuilder().build(
    AgentSpec(model="openai-responses:gpt-5"),
    output_type=str,
    capabilities=(
        SkillsCapability(),
        DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
    ),
)

result = await agent.run(
    "Review the latest diff.",
    environment=workspace_source,  # see Environments: PreparedSource
    bindings=RunBindings.embedded(skill_selection=frozenset({"code-review"})),
)
```

| `RunBindings.skill_selection` | Catálogo vinculado                                                                |
| ----------------------------- | --------------------------------------------------------------------------------- |
| `None` (padrão)               | Todas as Skills descobertas após a resolução de duplicatas                        |
| `frozenset` não vazio         | Só as Skills indicadas por nome (`skill_selection_unknown` se alguma não existir) |
| `frozenset()`                 | Nenhuma Skill vinculada                                                           |

## Adicione fontes e materializadores da organização

Use `SkillManager` para adicionar diretórios raiz de Skills compartilhadas (`FileSkillSource`) ou hooks `SkillMaterializer` que são executados antes da descoberta:

```python
from a13n_harness.capabilities import FileSkillSource, SkillManager, SkillsCapability

manager = SkillManager.default(
    additional_sources=(
        FileSkillSource("organization", ("/environment/shared/skills",), required=True),
    )
)
capability = SkillsCapability(manager)
```

Por padrão, quando há Skills de mesmo nome, prevalece a da última fonte. Para rejeitar duplicatas, passe `SkillsPolicy(conflict="error")`.

## Busque Skills no código do Host

- **Com `FileOperator` diretamente:** `await manager.scan(files=files)` retorna `tuple[SkillCatalogItem, ...]`.
- **Com um `BoundEnvironment` ativo:** `catalog = await manager.scan_environment(environment=env)` retorna um `BoundSkillCatalog`. Após uma operação assíncrona, chame `catalog.require_current(env)` antes de reutilizar os caminhos resolvidos.

## Exiba Skills sob demanda

Quando o Agente tiver muitas Skills especializadas, deixe os procedimentos associados a ferramentas fora do prompt inicial. Solicite a revisão das instruções apenas quando o Agente chamar uma ferramenta ou um comando correspondente.

Adicione `expose-in-instructions: false` e uma ou mais entradas de `triggers` ao cabeçalho do `SKILL.md`. As entradas seguem a lógica **OU**: basta que uma regra corresponda à chamada para que a execução seja pausada. Assim, o Modelo pode ler o `SKILL.md` e revisar a chamada antes de continuar:

```markdown title=".agents/skills/site-release/SKILL.md"
---
name: site-release
description: Build and publish documentation releases safely with site-cli.
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
  - shell: [site-cli, build]
  - path: docs/**
  - tool: mcp/linear/*
  - tool_group: site-release
---

# Site release

Run preflight checks before publishing and link the release issue in Linear.
```

O Modelo pode ler todo o `SKILL.md` em uma ou mais páginas de `view` até o fim do arquivo, com `read_skill` ou diretamente na resposta de revisão. Após a leitura completa, todos os gatilhos dessa Skill liberam as chamadas enquanto o documento permanecer no contexto ativo do Modelo. As Skills ocultas mantêm o caminho de leitura habitual, o limite ampliado de `view` para Markdown e a retenção na inicialização a frio.

### Gatilhos de comandos de shell

Um gatilho `shell` identifica chamadas a `environment.shell_exec` pelo nome do executável sem o caminho e, opcionalmente, por um prefixo literal de subcomando de até quatro tokens. Use uma lista (`[site-cli, publish]`) ou uma string com os termos separados por espaços (`site-cli publish`). Para incluir vários subcomandos, adicione várias entradas `- shell:`.

| Comando em `shell_exec`                   | Corresponde a `shell: [site-cli, publish]` | Observações                                                                                              |
| ----------------------------------------- | ------------------------------------------ | -------------------------------------------------------------------------------------------------------- |
| `site-cli publish --prod`                 | Sim                                        | O executável e o prefixo do subcomando correspondem exatamente                                           |
| `TOKEN=1 /usr/local/bin/site-cli publish` | Sim                                        | O gatilho desconsidera as atribuições iniciais de variáveis de ambiente e os caminhos dos diretórios     |
| `cd web && env -- site-cli publish 2>&1`  | Sim                                        | O gatilho separa comandos em `&&`, `\|`, `;` e quebras de linha fora de aspas e ignora redirecionamentos |
| `site-cli build`                          | Não                                        | O subcomando é outro (adicione `- shell: [site-cli, build]` para incluí-lo)                              |
| `site-cli --verbose publish`              | Não                                        | Há uma opção global antes de `publish` (use `- shell: site-cli`)                                         |
| `echo "site-cli publish"`                 | Não                                        | O texto entre aspas é um argumento                                                                       |
| `cat <<'EOF'\nsite-cli publish\nEOF`      | Não                                        | O gatilho ignora as linhas do corpo do here-doc                                                          |
| `sh -c "site-cli publish"`                | Não                                        | O gatilho não expande strings passadas a wrappers ou subshells                                           |

Omita o subcomando (`- shell: site-cli`) se a CLI costuma receber opções globais antes dos subcomandos ou se uma única Skill cobre todo o executável. Como as Skills ocultas de CLI não aparecem em `<available-skills>`, inclua uma nota breve para que o Modelo saiba que o executável está disponível. Por exemplo, liste as CLIs instaladas nas instruções do Agente ou em uma Skill curta de apresentação.

### Ferramentas MCP, prefixos e proxy do Tool Search

Um gatilho `tool` usa o identificador canônico de permissão da ferramenta (`tool_id`), que permanece estável mesmo quando um wrapper altera o nome exibido:

- **Ferramentas integradas:** namespaces separados por pontos, como `filesystem.edit` ou `filesystem.*`.
- **Servidores MCP:** `mcp/<source_id>/<tool_name>` ou `mcp/<source_id>/*`, em que `<source_id>` é o valor de `MCPServer.id` (por exemplo, `MCPServer(id="linear")` gera `mcp/linear/create_issue`).
- **Conjuntos de ferramentas de funções ou conectores:** `tool/<source_id>/<tool_name>` ou `tool/<source_id>/*`.

Duas configurações comuns funcionam sem alterações nas regras dos gatilhos:

- **Ferramentas MCP com prefixos ou nomes alterados:** aplicar `PrefixedToolset` ou `RenamedToolset` a um conjunto de ferramentas MCP altera apenas o nome que o Modelo vê (`lin_create_issue`). Ao resolver `tool_id`, o Harness desconsidera esses wrappers padrão, e `- tool: mcp/linear/*` continua funcionando. Se um wrapper personalizado renomear as ferramentas, aplique `ToolIdentityToolset` à fonte antes de usar esse wrapper. Se o próprio servidor MCP retornar nomes com prefixos em `tools/list`, use o nome retornado pelo servidor ou `mcp/<source_id>/*`.
- **Proxy do Tool Search (`ToolSearchCapability`):** indique a ferramenta de destino (`mcp/linear/*`) e omita a chamada externa do proxy (`call_tool`). As chamadas de descoberta somente leitura (`discover_tools`, `describe_tool`) prosseguem sem interrupção. Quando o Modelo usa `call_tool` para chamar uma ferramenta que corresponde à regra, o Harness verifica se a ferramenta exige revisão e retorna o checkpoint estruturado de revisão diretamente por `call_tool`. A mesma regra vale em `CodeActCapability`.

Use `- tool_group: site-release` para abranger qualquer ferramenta de destino atribuída a esse grupo do proxy do [Tool Search](tool-search.md). Os nomes de grupo diferenciam maiúsculas de minúsculas e aceitam de 1 a 32 caracteres ASCII: letras, dígitos, sublinhados ou hífens. Comece com uma letra e evite `__`. Crie um grupo específico para ferramentas relacionadas, sejam elas funções ou ferramentas MCP, e use regras `shell` separadas para os comandos de CLI do mesmo fluxo de trabalho. Procure limitar a correspondência a uma ou duas Skills por chamada. Quando há uma única Skill curta, `reject_and_inline` dispensa uma chamada de leitura separada. Grupos muito abrangentes que correspondem a dezenas de Skills exigem mais interações de revisão e podem exceder o limite de documentos para leitura no checkpoint.

### Configure a visibilidade e a entrega em Python

Em `SkillsCapability`, configure quais Skills aparecem nas instruções do Agente, o modo de entrega e os ajustes específicos de cada Skill:

```python
from a13n_harness.capabilities import (
    ShellCommandTrigger,
    SkillCatalogExposure,
    SkillGatePolicy,
    SkillOverride,
    SkillsCapability,
    SkillTriggerOverride,
    ToolGroupTrigger,
    ToolTrigger,
)

capability = SkillsCapability(
    exposure=SkillCatalogExposure(mode="untriggered"),
    gate=SkillGatePolicy(delivery="reject_and_inline", max_inline_bytes=12_000),
    overrides={
        "site-release": SkillOverride(
            trigger_override=SkillTriggerOverride.append(
                ShellCommandTrigger.command("site-cli preview"),
                ToolTrigger(tool_id="mcp/linear/*"),
                ToolGroupTrigger(group="site-release"),
            ),
        ),
    },
)
```

- **Modos de visibilidade:** omita `mode` (`None`) para respeitar o campo `expose-in-instructions` de cada Skill. Use `untriggered` para mostrar apenas as Skills sem gatilhos em vigor ou defina a visibilidade explicitamente com `all`, `none` ou `selected` (`names=...`).
- **Modos de entrega:** `reject` (padrão) pausa a execução e retorna o caminho do `SKILL.md` para leitura com `view` ou `read_skill`. O modo `reject_and_inline` inclui o `SKILL.md` completo no checkpoint de revisão quando há uma única Skill correspondente e o arquivo cabe no limite de `max_inline_bytes` (até `20,000` bytes). O modo `off` desativa as pausas por gatilho.
- **Modos de ajuste:** o campo `trigger_override` de cada Skill aceita `inherit` (padrão), `none` (remove os gatilhos), `replace` ou `append` (elimina duplicatas, com limite de 128 gatilhos por Skill). `SkillGatePolicy` controla quantos bloqueios consecutivos uma Skill pode causar por Execução (`max_blocks_per_skill`, padrão 4) e quantas Skills cada checkpoint lista para revisão (`max_skills_per_checkpoint`, padrão 8).

Quando uma chamada corresponde a uma regra, o Harness retorna com sucesso um checkpoint de orientação com `code: "skill_review_required"` e `executed: false`. O Modelo lê o `SKILL.md` indicado ou incluído na resposta, verifica se precisa de arquivos de apoio e então repete ou ajusta a chamada. As permissões de execução de ferramentas continuam valendo quando a chamada prossegue. Nas sessões em tempo real do Live, o catálogo e as ferramentas de leitura ficam disponíveis sem pausas por gatilho.

No CodeAct, uma chamada aninhada que corresponde a uma regra interrompe a execução do trecho de código com `paused_for_skill_review`. Chamadas anteriores ou paralelas podem já ter surtido efeito. Consulte `completed_calls` e as orientações da Skill para decidir o que ainda precisa executar. `run_code` reinicia o interpretador de código inline e preserva os valores armazenados explicitamente.

## Amplie o catálogo

O valor padrão de `SkillsPolicy.max_skills` é 2.048 e o máximo é 10.000. `SkillManager.default(policy=...)` aplica o mesmo limite à raiz do workspace, com um mínimo de 256 entradas para reservar espaço para arquivos como `README.md`. Para manter o prompt enxuto, use `SkillCatalogExposure(mode="untriggered")` ou exiba uma lista curta de Skills selecionadas explicitamente. Se o Host já valida os manifestos dos pacotes, forneça um `ManifestSkillSource` para reutilizar essas entradas do catálogo e disponibilize os arquivos quando o ponto de montagem correspondente for aberto:

```python
from a13n_harness.capabilities import SkillCatalogExposure, SkillsCapability, SkillsPolicy
from a13n_harness.capabilities.skills import ManifestSkillSource, SkillCatalogItem, SkillManager

source = ManifestSkillSource(
    source_id="organization",
    roots=("/workspace/org-skills",),
    items=(
        SkillCatalogItem(
            name="site-release",
            description="Release the documentation site.",
            path="/workspace/org-skills/site-release",
        ),
    ),
)
capability = SkillsCapability(
    manager=SkillManager((source,), policy=SkillsPolicy(max_skills=5_000)),
    exposure=SkillCatalogExposure(mode="untriggered"),
)
```

Se o Agente usa um Ambiente e o catálogo fica totalmente oculto, configure `SkillsPolicy(max_skills=5_000, preparation="background")` e `SkillCatalogExposure(mode="none")`. Deixe sem configurar os ajustes de visibilidade por Skill e os servidores MCP de Skills. A busca de Skills e a preparação dos gatilhos ocorrem em paralelo com a primeira solicitação ao Modelo. A primeira chamada de ferramenta aguarda o fim da preparação e informa eventuais erros antes de executar a ferramenta. Uma resposta apenas em texto pode terminar sem esperar pelo catálogo. Mantenha o modo padrão `eager` se incluir Skills no prompt ou quiser receber os erros de preparação antes da inferência.
