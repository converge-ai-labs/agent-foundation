---
title: Skills
description: Importe pacotes reutilizáveis de SKILL.md de arquivos compactados ou repositórios do GitHub para os workspaces do Service, fixe versões de skills nos agentes e escolha o modo de publicação.
---

Use uma skill para fornecer ao agente instruções reutilizáveis e arquivos de apoio. O agente vê uma breve descrição no catálogo e lê o `SKILL.md` correspondente quando necessário. Neste guia, você vai criar uma skill para redigir notas de versão a partir de um arquivo local e usá-la em uma execução do agente.

Para importar uma skill, você precisa da permissão `write` no workspace. Para carregar uma skill importada no workspace, é necessário ter um [ambiente principal](environments.md). Configure separadamente as [ferramentas](tools.md) necessárias para o fluxo de trabalho. Consulte [Skills do Harness](../a13n-harness/skills.md) para saber como funcionam o catálogo e a leitura sob demanda.

## Skills integradas

Para ensinar um agente a operar o Service, selecione **platform-operations** na seção **Skills** do agente e salve uma revisão. Veja o trecho correspondente da configuração do agente:

```json
{"builtin_skills": ["platform-operations"]}
```

Habilite também as [ferramentas da plataforma](tools.md#platform-tools) necessárias. A skill fornece as instruções para cada procedimento e os conjuntos de ferramentas concedem as permissões de execução.

`GET /api/v1/builtin-skills` lista as skills incluídas na versão do Service. No Console, abra uma delas para consultar o `SKILL.md`, as referências e o catálogo da implantação, visualizar o código-fonte ou baixar o ZIP. As skills integradas são atualizadas com a implantação e não têm ID de workspace nem histórico de revisões próprio. O pacote da plataforma inclui `schemas/agent-config.json` e `instance/catalog.json`.

Todos os agentes, inclusive as cópias personalizadas e os agentes filhos criados dinamicamente, usam ferramentas de arquivo autorizadas para ler as skills integradas selecionadas nas montagens somente leitura do Host em `/platform-skills` e `/platform-instance`. Essa leitura dispensa o ambiente principal. O `skill_sync` sincroniza as skills importadas do workspace com o ambiente principal. As skills integradas e importadas que você selecionar devem ter nomes declarados distintos.

## Formato do pacote

Crie um diretório para o pacote e salve o arquivo a seguir como `SKILL.md`:

```markdown title="SKILL.md"
---
name: release-notes
description: Write release notes from a supplied list of merged pull requests.
---

# Release notes

1. Read the supplied pull-request titles and descriptions.
2. Group changes under Features, Fixes, and Maintenance; omit empty groups.
3. Write one concise bullet per change and include its supplied PR number.
4. Ask for missing source details instead of inventing changes or PR numbers.
```

Nesse diretório, use o Python 3 para criar o ZIP:

```sh
python -m zipfile -c release-notes.zip SKILL.md
```

Você pode incluir arquivos de apoio e usar caminhos relativos ao `SKILL.md` para fazer referência a eles. Coloque o `SKILL.md` na raiz do arquivo compactado ou dentro do único diretório de primeiro nível. Salve o documento em UTF-8 com um cabeçalho YAML que contenha `name` e `description`.

O nome declarado é o que o modelo vê e também compõe o caminho do diretório. Use um nome compatível com diferentes sistemas, como `release-notes`, com até 255 bytes em UTF-8. Evite separadores, os nomes `.` e `..`, nomes reservados de dispositivos e caracteres reservados em nomes de arquivo.

| Limite do pacote       | Máximo     |
| ---------------------- | ---------- |
| Quantidade de arquivos | 1000       |
| Tamanho por arquivo    | 8 MiB      |
| Pacote descompactado   | 32 MiB     |
| `SKILL.md`             | 256 KiB    |
| Caminho relativo       | 1024 bytes |

Os arquivos do pacote devem usar caminhos relativos e o método de armazenamento sem compactação (stored) ou de compactação deflate. O Service rejeita links e entradas criptografadas. O endpoint de upload tem um limite de tamanho próprio: `objects.upload_bytes`, de 8 MiB por padrão.

## Adicionar uma skill

1. No Console, abra **Skills → Import skill** e escolha `release-notes.zip`. Você também pode importar um diretório de um repositório público do GitHub.
2. Abra o agente, selecione a skill importada e salve uma revisão. Ao salvar, você fixa a revisão exata da skill.
3. Inicie uma conversa com um [ambiente principal](environments.md). Forneça as descrições de alguns PRs já mesclados e peça ao agente que use `release-notes`.
4. Confira a execução: o agente deve ler o `SKILL.md` e gerar notas de versão agrupadas por categoria com base nos dados fornecidos.

Para integrar via HTTP, primeiro [faça o upload do ZIP](files-and-webhooks.md#uploads) e guarde o `upload_id` retornado. Envie o corpo a seguir para `POST /api/v1/skills`, substituindo `upl_...` por esse ID:

```json
{"source": {"kind": "upload", "upload_id": "upl_..."}}
```

Outra opção é usar o corpo a seguir e informar o repositório público, a referência e o diretório:

```json
{"source": {"kind": "github", "repository": "owner/repo", "ref": "main", "path": "skills/release-notes"}}
```

O Service acessa o GitHub sem autenticação e registra o commit correspondente à referência. Omita `ref` para usar a branch padrão ou `path` para usar a raiz do repositório. Se você informar `commit`, o valor deve corresponder exatamente ao commit identificado. Em caso de divergência, o Service retorna `409 conflict` com o motivo `commit_mismatch`. O parâmetro `control.import_timeout` limita a duração de cada requisição ao GitHub.

Para verificar a origem antes de criar a skill, envie o mesmo corpo para `POST /api/v1/skills/validate`. O endpoint retorna o manifesto validado com nome, descrição, arquivos, tamanhos, hash e origem resolvida, sem armazenar o pacote. A validação pelo GitHub também consome a cota de upload de quem faz a requisição.

Guarde o `id` (`sk_...`) da skill criada para usar nas URLs e na configuração do agente. Por padrão, o nome e a descrição do recurso vêm do cabeçalho do pacote. Você pode personalizá-los para exibição. O nome que o modelo vê vem sempre do `SKILL.md` da revisão fixada. Alterar o nome de exibição mantém o nome da skill no catálogo do modelo.

## Revisões

Para atualizar o fluxo de trabalho:

1. Edite o pacote e importe-o por meio de `POST /api/v1/skills/{skill_id}/revisions` com `{source, note?, make_default?}` e o valor atual de `If-Match` da skill.
2. Mantenha `make_default: true` (padrão) para usar a nova revisão nas próximas seleções ou defina `false` para preparar uma revisão sem alterar a padrão.
3. Selecione a revisão desejada da skill e salve uma nova revisão do agente. As revisões existentes do agente mantêm as versões que já estavam fixadas.
4. Execute a mesma tarefa simples e confira as novas instruções e o resultado.

Na configuração do agente, inclua `{"skill_id": "sk_...", "revision_id": "rev_..."}` em `skills`. Omita `revision_id` para fixar a revisão padrão da skill no momento em que salvar. Se o pacote for idêntico ao da revisão padrão atual, o Service retorna essa mesma revisão com o status `201`, sem criar outra, independentemente de `make_default`.

| Tarefa                                               | API                                                                                         |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| Listar revisões da mais recente para a mais antiga   | `GET /api/v1/skills/{skill_id}/revisions`                                                   |
| Alterar a revisão padrão                             | `POST /api/v1/skills/{skill_id}/revisions/{revision_id}/set-default`                        |
| Baixar o ZIP                                         | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/content`                             |
| Ler um arquivo do pacote                             | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/files/{path}`                        |
| Editar o nome de exibição, a descrição ou os rótulos | `PATCH /api/v1/skills/{skill_id}`                                                           |
| Encontrar agentes com a skill fixada                 | `GET /api/v1/agents?skill_id=sk_...`; adicione `skill_revision_id` para filtrar por revisão |

As listas de skills aceitam os filtros `label`, `q`, `archived` e `source`. O filtro `source` se refere à origem da revisão padrão. Arquive uma skill para impedir que ela seja selecionada em novas revisões de agentes. As versões já fixadas continuam funcionando. Desarquive a skill para voltar a editá-la e selecioná-la. Skills diferentes no workspace podem declarar o mesmo nome, mas as revisões de skills selecionadas para um mesmo agente devem declarar nomes distintos.

## Configurar a visibilidade do catálogo e a revisão das instruções

Quando um agente usa muitas skills especializadas, deixe as skills vinculadas a ferramentas ou comandos da CLI fora do prompt inicial. Configure uma pausa para revisar as instruções quando ocorrer uma chamada correspondente.

### Configurar no Console

Abra a seção **Skills** do agente para gerenciar a política geral do agente e os gatilhos de cada skill sem precisar digitar os IDs das ferramentas:

1. Expanda **Prompt visibility & review** para escolher quais skills aparecem no catálogo (`Follow each skill`, `Show all skills`, `Hide triggered skills` ou `Hide all skills`) e como apresentar as instruções para revisão (`Pause and link SKILL.md`, `Pause and inline short SKILL.md` com limite de tamanho ou `Off`).
2. Clique em **Configure** na linha de uma skill integrada ou do workspace para personalizar a visibilidade no prompt e as regras de acionamento (`Use skill defaults`, `Disable triggers`, `Add to skill defaults` ou `Replace skill defaults`).
3. Adicione regras por **Tool** (uma ferramenta, um conjunto de ferramentas, uma conexão ou um grupo de proxies configurado em **Tool Search groups**), **Command** (executável e, opcionalmente, subcomandos literais) ou **File path** (`docs/**`).

### Associar skills a executáveis de CLI e conexões MCP

[Adicione `expose-in-instructions` e `triggers` ao `SKILL.md`](../a13n-harness/skills.md#show-skills-on-demand) para definir regras padrão portáveis, como comandos da CLI (`- shell: [site-cli, publish]`, `- shell: [site-cli, build]`) ou caminhos do repositório (`- path: docs/**`). Na importação, o Service registra essas regras no manifesto imutável da revisão da skill.

No Service, as conexões MCP vinculadas identificam suas ferramentas pelo `connection_id` do workspace (`mcp/<connection_id>/*` para servidores MCP e `tool/<connection_id>/*` para conectores), independentemente dos prefixos de exibição ou do modo de proxy do Tool Search. Mantenha os pacotes compartilhados de `SKILL.md` independentes de conexões específicas. Depois, use `trigger_override` na entrada correspondente de `skills` do agente para vincular a conexão do workspace:

```json
{
  "connection_tools": [
    {"connection_id": "conn_01JLINEAR"}
  ],
  "skill_policy": {
    "instruction_catalog": "untriggered",
    "gate_mode": "reject_and_inline",
    "max_inline_bytes": 12000
  },
  "skills": [
    {
      "skill_id": "sk_01JRELEASE",
      "expose_in_instructions": false,
      "trigger_override": {
        "mode": "append",
        "rules": [
          {"kind": "tool", "tool_id": "mcp/conn_01JLINEAR/*"}
        ]
      }
    }
  ]
}
```

Com `"mode": "append"`, o agente mantém os gatilhos de CLI e de caminho declarados no pacote e adiciona a conexão MCP do Linear configurada no workspace. Use `"inherit"` para seguir as regras padrão do pacote, `"none"` para desativar os gatilhos neste agente ou `"replace"` para fornecer uma lista explícita de regras.

Para abranger várias ferramentas relacionadas em uma única regra, defina um grupo de proxies personalizado no Tool Search e use `{"kind": "tool_group", "group": "site-release"}`. Se você reutilizar o mesmo nome de grupo em várias instalações, inclua `- tool_group: site-release` junto com as regras `shell` do pacote. Um grupo de escopo restrito costuma acionar uma ou duas skills por chamada. Se apenas uma skill corresponder à regra e o texto for curto, as instruções podem ser incluídas diretamente na resposta, dispensando outra leitura. Vincular dezenas de skills ao mesmo grupo gera mais rodadas de revisão e pode ultrapassar o limite de itens para leitura no checkpoint.

Cada skill aceita até 128 gatilhos efetivos. Para ajustar a revisão, use `skill_policy.max_blocks_per_skill` (padrão: 4) ou `skill_policy.max_skills_per_checkpoint` (padrão: 8). Ambos aceitam números inteiros de 1 a 32. Para skills integradas, defina `expose_in_instructions` e `trigger_override` em `skill_policy.builtin_overrides`, usando o nome da skill selecionada como chave. Para substituir `skill_policy` em uma única execução, use `options.overrides`. Antes da aprovação e da execução da ferramenta, os checkpoints de revisão retornam `skill_review_required` com `executed: false`. Assim, o agente pode consultar as instruções e decidir se repete ou ajusta a chamada.

## Sincronização em tempo de execução

<span id="shared-directories"></span> <span id="isolated-packages"></span> <span id="override-one-run"></span> <span id="publication-and-cleanup"></span>

Por padrão, o Service aceita até 2.048 skills por agente, somando as integradas e as do workspace. Defina `A13N_CONTROL__MAX_AGENT_SKILLS` para aumentar esse limite até 10.000. Use `instruction_catalog: "untriggered"` ou `"none"` para manter o prompt inicial curto.

Se o catálogo for grande e mudar pouco, inclua os pacotes na imagem do ambiente principal ou monte um volume já preparado no diretório raiz compartilhado das skills. Defina `skill_sync` como `{"mode": "shared", "overwrite": false, "cleanup": false}` para que o Service verifique os diretórios em lotes e baixe apenas os pacotes das skills ausentes. Quando os agentes precisarem manter revisões específicas lado a lado, use um volume persistente com `{"mode": "isolated"}`. Com o cache já preenchido, o Service reutiliza os pacotes selecionados. Consulte [Publicação de skills](skill-publication.md) para ver os caminhos e as configurações de cache.

Antes da inferência, o Service monta o catálogo da conversa raiz com base nos manifestos das revisões. Com `environment_preparation: "warmup"`, a inicialização da instância do ambiente pode ocorrer em paralelo à inferência do modelo. A primeira operação que depende do ambiente abre a conexão e aguarda a publicação das skills. Incluir os pacotes na imagem ou preencher o cache de pacotes com antecedência reduz o tempo de espera no primeiro uso.
