---
title: Configuração e limites dos provedores de nuvem
sidebarTitle: Provedores de nuvem
description: Configure os sandboxes em nuvem E2B, Daytona, Modal, Vercel, Sprites, boxd e kosa8 com execução nativa ou Envd e imagens de desktop personalizadas.
---

Escolha um backend de nuvem na [visão geral dos ambientes](index.md#choose-a-backend), separe os parâmetros conforme o guia de [Configuração](configuration.md) e persista os destinos retornados como descrito em [Ciclo de vida](lifecycle.md).

## Provedores de nuvem

Daytona e Modal executam via Envd. E2B, Vercel e Sprites oferecem tanto operações nativas de arquivos e shell quanto Envd. boxd e kosa8 oferecem apenas operações nativas de arquivos e shell. Guarde as chaves de API no armazenamento de credenciais e mantenha as receitas e o `EnvironmentState` salvo sem segredos:

| Provedor       | Configuração do backend                                                          | Campos de credenciais        | Configurações comuns de receita                                                                                     |
| -------------- | -------------------------------------------------------------------------------- | ---------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| E2B            | `domain`, `api_url` opcional                                                     | `api_key`                    | `template`, `execution`, `preparation`, `desktop`, `user`, `root`, `allow_internet_access`, `timeout_seconds`       |
| Daytona        | `organization_id`, `target` (padrão `us`)                                        | `api_key`                    | `snapshot` (`"auto"` ou nome do snapshot), `desktop`, `desktop_assistance`                                          |
| Modal          | `workspace` opcional, `app_name` (`a13n-sandboxes`), `environment_name` (`main`) | `token_id`, `token_secret`   | `image` (`"auto"` ou ID da imagem), `desktop`, `desktop_assistance`, `cpu`, `memory` (MiB), `timeout_seconds`       |
| Vercel Sandbox | `team_id`, `project_id`                                                          | `api_key` (token de acesso)  | `execution`, `snapshot` (`"auto"` ou ID), `desktop`, `runtime`, `vcpus`, `timeout_seconds`                          |
| Fly.io Sprites | `organization`                                                                   | `api_key` (token do Sprites) | `region`, `execution`, `desktop`                                                                                    |
| boxd           | `region` (`fra` ou `nyc`), `organization` opcional                               | `api_key`                    | `size` (`1x4`–`8x32`), `volumes`, `from_snapshot`, `auto_suspend_timeout_seconds`, `auto_hibernate_timeout_seconds` |
| kosa8          | Nenhuma                                                                          | `api_key`                    | `region` opcional (`us` ou `us-ash1`), `size` (`2x4`–`16x32`), `image`, `disk_gb`, `docker`, `ttl_seconds`          |

### Reconexão e ciclo de vida

Crie ou inicie o destino pela interface de gerenciamento e persista o `EnvironmentState` retornado antes de executar agentes. Conecte-se a cada execução por um conector de destino fixo. Ao terminar, pare ou destrua o destino pela interface de gerenciamento:

| Provedor       | Comportamento ao parar e retomar                                              | Preserva a memória | Expiração e renovação                                                                                         |
| -------------- | ----------------------------------------------------------------------------- | ------------------ | ------------------------------------------------------------------------------------------------------------- |
| E2B            | Pausa e retomada nativas preservam o disco                                    | Sim                | TTL renovável para todo o sandbox (`timeout_seconds`, padrão `3600`)                                          |
| Daytona        | Parada e início nativos, inclusive para sandboxes arquivados                  | Sem garantia       | Requer exclusão automática desativada e ausência de TTL rígido imposto pela organização                       |
| Modal          | Snapshot do sistema de arquivos ao parar; `start()` cria outro sandbox        | Não                | TTL máximo de 24 h em execução; snapshots não expiram e são removidos ao retomar ou destruir                  |
| Vercel Sandbox | Parada e retomada nativas de sandboxes nomeados preservam o disco             | Não                | Timeout de sessão renovável até o limite total; snapshots de parada não expiram                               |
| Fly.io Sprites | Sem `stop()` explícito; Sprites ociosos adormecem e despertam automaticamente | Sem garantia       | Disco durável sobrevive à suspensão; destrua explicitamente ao terminar                                       |
| boxd           | Hibernação e retomada nativas preservam disco e RAM                           | Sim                | Sem expiração rígida; `auto_hibernate_timeout_seconds` opcional mantém a VM parada até um `start()` explícito |
| kosa8          | Suspensão e retomada nativas preservam disco e memória                        | Sim                | Suspensão por inatividade desativada; `ttl_seconds` opcional exclui o sandbox ao expirar                      |

### Execução no E2B

Use `template: "base"` para operações nativas de arquivos e shell (`/home/user`, `/usr/bin/python3`), sem compilar um template. Para um exemplo que remove os próprios recursos, execute `cd examples/environment-provider && uv run python -m a13n_environment_example.e2b`:

```python
import os
from a13n_service.providers.environments.e2b.definition import E2B

recipe = {"template": "base", "timeout_seconds": 300}
async with await E2B.open_provider(
    configuration={"domain": "e2b.dev"}, credential={"api_key": os.environ["E2B_API_KEY"]}
) as provider:
    state = await provider.create(recipe, environment_id="env-example", operation_id="op-create")
    await state_store.publish(environment_key, state)
    connector = E2B.execution.execution_connector(
        E2B.execution_environment(recipe),
        credential={"api_key": os.environ["E2B_API_KEY"]},
        environment_id="env-example",
        state=state,
    )
result = await executable.run("Inspect the sandbox", environment=PreparedSource(connector))
```

O E2B nativo limita os buffers de observação independentemente do TTL do sandbox (`max_active_observations=128`, `max_observation_bytes=1 MiB`, `max_retained_output_bytes=128 MiB`, `request_timeout_seconds=30`). Para usar Envd sem desktop, escolha um template com glibc 2.39 ou mais recente (Debian 13 / Ubuntu 24.04+) e configure `{"template": "your-base", "execution": "envd_http", "preparation": "headless", "timeout_seconds": 1200}` (prazo `>= 960` segundos).

### Preparação do desktop no E2B

Habilite **Desktop automático** no Service (`{"template": "auto", "execution": "envd_http", "desktop": true, "desktop_assistance": true}`) para criar e reutilizar automaticamente um template privado de desktop. Para criar um template personalizado, use um binário Envd para Linux `amd64`:

```bash
cd examples/environment-provider && uv sync --locked
uv run python desktop_template.py my-envd-desktop --binary /absolute/path/to/linux-amd64/a13n-envd
```

As operações de arquivos, shell e [Computer Use](../a13n-envd/computer-use.md) passam pelo EIP em `/workspace`. O supervisor do desktop controla o acesso humano para visualização e tomada de controle e permite revogá-lo.

### Daytona

Defina a região padrão da organização no Daytona e forneça uma chave de API com permissões de Sandbox e Snapshot. Use `snapshot: "auto"` (2 vCPUs, 4 GiB de RAM, 10 GiB de disco) para preparar automaticamente o Envd com ou sem desktop. Para preparar um snapshot personalizado e usar chaves com permissões apenas de execução:

```bash
uv run --with daytona==0.225.0 python examples/environment-provider/daytona_desktop_snapshot.py \
  my-envd --region us --binary /absolute/path/to/linux-amd64/a13n-envd
```

As operações do agente usam o EIP na porta `8888`, em `/workspace`. A assistência humana no desktop usa rotas assinadas de curta duração na porta `6081`.

### Modal

Forneça `token_id` e `token_secret` e deixe `image` sem valor ou use `"auto"`. Use `desktop=false` para execução sem interface ou `desktop=true` para Computer Use e assistência humana com 2 CPUs e 4.096 MiB. As compilações automáticas do Modal e do Daytona também aceitam `base_image` opcional fixada por digest, com glibc >= 2.39 e UID/GID 1000 livres. Para criar uma imagem personalizada com Envd pré-instalado:

```sh
uv run --locked python examples/environment-provider/modal_desktop_image.py \
  --app a13n-sandbox-dev --binary /path/to/linux-amd64/a13n-envd
```

Aponte para a imagem resultante `"image": "im-..."` com `"envd_management": "preinstalled"` e `"startup_command": ["a13n-sandbox-entrypoint", "a13n-sandbox-desktop", "a13n-envd", "supervise"]`. O EIP opera em `/workspace` (UID/GID 1000) com TLS na porta `8888`, separada da porta `6081` de visualização.

### Vercel Sandbox

Use `execution: "native"` (`/vercel/sandbox`) para operações nativas de arquivos e shell. Para preparar o Envd em `/workspace` (UID/GID 1001), use `{"execution": "envd_http", "snapshot": "auto", "desktop": false, "timeout_seconds": 2700}`; `desktop: true` habilita Computer Use e acesso humano. Você também pode criar um snapshot personalizado com `uv run --locked python examples/environment-provider/vercel_desktop_snapshot.py --binary /path/to/linux-amd64/a13n-envd` e passar `"envd_management": "preinstalled"` junto do `startup_command` em segundo plano.

### Fly.io Sprites

O Sprites usa `/home/sprite` por padrão para execução nativa. Com `execution="envd_http"` e `desktop=false`, instala Envd sem interface gráfica. Habilite Desktop no Service para usar [desktops automáticos do Sprites](../a13n-service/computer-use.md#automatic-sprites-desktops). Sprites adormecem ao ficar ociosos e despertam na próxima execução dispensando `stop()`.

### boxd

Cada ambiente provisiona uma VM [boxd](https://boxd.sh?ref=agent-foundation) isolada com raiz em `/home/boxd`. Instale com `pip install a13n-harness[boxd]` e gere a chave da API com `boxd auth keys create <name>`. `stop()` hiberna disco, memória e processos. `start()` reativa a máquina.

### kosa8

Crie uma chave de API no painel da [kosa8](https://kosa8.com) para a organização que executará os sandboxes. O provedor usa a API REST da kosa8 Cloud sem dependências adicionais. Cada ambiente recebe uma microVM, com `/workspace` como raiz padrão. Defina `region` na receita como `us` ou `us-ash1` para definir onde criar as instâncias. Se omitir o campo, vale a região padrão da organização.

Escolha um `size`: `2x4`, `4x8`, `8x16` ou `16x32` (vCPU × GiB). Omita `image` para usar o template Ubuntu `universal-<size>` correspondente, que inclui `python3`. Para uma imagem personalizada, indique em `python` e `shell` os executáveis disponíveis na imagem. A verificação de prontidão testa o Python configurado. `disk_gb` e `docker: true` exigem imagem explícita. Docker também exige `dockerd` na imagem.

`stop()` suspende o sandbox e preserva memória, disco e processos; `start()` o reativa. A suspensão por inatividade fica desativada. Uma nova conexão de execução rejeita um sandbox suspenso. Chamadas de arquivos ou shell em uma conexão já aberta podem reativá-lo caso a suspensão tenha ocorrido depois de a conexão abrir. Defina `ttl_seconds` para que a kosa8 exclua o sandbox após esse prazo; o Service não renova o TTL.

### Configuração em aplicações com Harness integrado

Conecte-se diretamente em um Host Python com Harness integrado usando `select_builtin_environment_providers` e um `EnvironmentState` persistido:

```python
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers

(DAYTONA,) = select_builtin_environment_providers(("daytona",))
connector = DAYTONA.execution_connector(
    {"snapshot": "my-envd"},
    configuration={"organization_id": "your-organization"},
    credential={"api_key": api_key},
    environment_id="env-workspace",
    state=saved_state,
)
async with await connector.open() as execution:
    assert execution.operations.files is not None
    listing = await execution.operations.files.list("/", max_results=20)
```

### Validação na nuvem

Por padrão, execute os testes unitários dos adaptadores offline. Para habilitar verificações reais na nuvem, forneça credenciais específicas do provedor. Esses testes criam sandboxes que podem gerar cobranças e os removem ao final:

```sh
A13N_TEST_CLOUD_PROVIDERS=daytona make test \
  PYTHON_TEST_DIRS=packages/a13n-service/tests/environment_providers/test_cloud_live.py
```

Documentação dos SDKs dos provedores: [E2B](https://e2b.dev/docs), [Daytona](https://www.daytona.io/docs/en/python-sdk/async/async-sandbox/), [Modal](https://modal.com/docs/guide/sandbox-snapshots), [Vercel Sandbox](https://github.com/vercel/sandbox), [Sprites](https://docs.sprites.dev/api/dev-latest/exec/), [boxd](https://docs.boxd.sh/reference/python-sdk?ref=agent-foundation) e [kosa8](https://docs.kosa8.com/guides/cloud/).
