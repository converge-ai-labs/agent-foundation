---
title: Ambientes
description: Provisione sandboxes do Docker, Kubernetes, E2B, Daytona, Modal, Vercel e Sprites no Service, crie instâncias diretamente ou a partir de modelos, gerencie políticas de inatividade e monte workspaces persistentes em threads.
---

Disponibilize um ambiente para o agente quando a tarefa exigir arquivos, comandos de shell ou um desktop.

Quatro conceitos fazem parte desse fluxo:

| Conceito           | O que você configura                                                                        | Resultado                                                           |
| ------------------ | ------------------------------------------------------------------------------------------- | ------------------------------------------------------------------- |
| Provedor           | Um Docker Engine, um cluster Kubernetes ou uma conta na nuvem                               | O Service pode criar instâncias nesse provedor                      |
| Modelo             | Imagem, CPU, memória, variáveis de ambiente e política de parada e exclusão por inatividade | Receita opcional e reutilizável para alocar instâncias              |
| Instância          | Uma sandbox em execução, parada ou reservada                                                | Mantém os arquivos do workspace, os processos e a política em vigor |
| Montagem na thread | Instância, nome da montagem, diretório e permissões                                         | Disponibiliza a instância para as execuções                         |

Você pode criar instâncias gerenciadas diretamente em um provedor ou alocá-las a partir de um modelo salvo. Também pode conectar uma máquina que já administra por meio de uma [conexão de saída do Envd](#connect-a-client-computer) ou de [HTTP direto](#register-an-external-target).

## Provisionamento do workspace

Antes de criar recursos manualmente, confira **Environments → Templates**.

- **Início rápido com Docker Compose (com o socket do Docker):** cria automaticamente um provedor **Docker** e um modelo **Linux Sandbox** com Python, Node.js, Git e permissão de escrita em `/workspace`.
- **Desenvolvimento a partir do código-fonte (`make dev`):** cria um provedor **Local** e um modelo **Local Workspace** em `var/dev/environments` (a execução ocorre diretamente com o usuário do sistema operacional que executa o Service, sem isolamento).

Para personalizar os padrões ou usar imagens criadas localmente, consulte a [configuração de provisionamento do workspace](workspace-provisioning.md#workspace-provisioning).

## Provedores

Adicione um provedor de ambientes em **Workspace settings → Providers → Environment** (exige permissão `write` no workspace):

1. Escolha um runtime (Docker, E2B, Daytona, Modal, Vercel, Sprites, boxd, kosa8 ou Local) e informe as credenciais.
2. Salve e mantenha o provedor habilitado.
3. Para o Docker, clique em **Test connection** para verificar o acesso ao Docker Engine.

![Catálogo de provedores de sandboxes e ambientes no Console](../../.github/assets/console-sandbox-providers.webp)

Para usar o Cloudflare Containers, selecione **Cloudflare Containers**, informe o ID da conta e o token da API e clique em **Deploy provider**.

- Consulte o [guia de provedores](../environments/providers.md) para configurar cada backend e a [referência de configuração](../environments/configuration-reference.md) para conhecer os campos da receita.
- Os clientes da API gerenciam provedores em `/api/v1/environment-providers` e consultam os esquemas em `GET /api/v1/provider-types/environment`.
- O acesso remoto ao Docker Engine deve atender à [política de saída](configuration.md#outbound-requests) da implantação. As montagens do tipo bind no host se limitam a `environments.docker_mount_roots`.

## Modelos

Crie um modelo e vincule-o a um agente:

1. Abra **Environments → Templates → Create template** e dê um nome ao modelo (por exemplo, **Sandbox Python**).
2. Selecione um provedor, defina os limites de CPU e memória e as políticas de inatividade e salve.
3. Abra o agente, habilite **Files** e **Shell**, selecione o modelo em **Default environment template** e salve.
4. Inicie uma conversa e peça ao agente que grave o arquivo `hello.txt`. Na mensagem seguinte, peça que leia o arquivo para verificar a persistência.

Quando a thread não tem uma montagem `workspace`, o Service reserva uma instância a partir do `default_environment_template_id` do agente (ou reutiliza `default_environment_id`) e a prepara no primeiro uso.

Crie um modelo pela API:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environment-templates" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Python sandbox","provider_id":"eprov_...",
       "config":{"recipe":{"cpus":2,"memory_gb":4},
                 "stop_after_seconds":1800,"delete_after_seconds":604800}}'
```

Com essa configuração, o Service interrompe as instâncias após 30 minutos de inatividade e as exclui após 7 dias. Para desativar uma das ações, defina o campo correspondente como `null`. As alterações na política de inatividade do modelo se aplicam às instâncias que a herdam. Instâncias com `idle_policy` definida explicitamente mantêm seus próprios prazos. As alterações na receita do modelo se aplicam às novas instâncias.

### Variáveis de ambiente padrão

Em **Environment variables** (`config.recipe.environment`) do modelo, adicione valores padrão não sigilosos para os comandos:

```json
{"environment":{"APP_MODE":"agent","TOOL_ENDPOINT":"https://tools.example.com"}}
```

Os comandos herdam esses valores. Você pode substituí-los a cada execução pela [política de execução](execution-options.md#execution-policy). Armazene os segredos nas [credenciais de saída](#https-credentials-in-commands). As variáveis do modelo contêm configurações de execução que podem ser lidas em texto claro.

### Versões das imagens do Docker

Quando você omite `recipe.image`, o Service usa a imagem `ghcr.io/converge-ai-labs/a13n-sandbox` revisada pela equipe:

| Build do Service                                                | Tag padrão |
| --------------------------------------------------------------- | ---------- |
| Versão estável ou RC                                            | `0.12.0`   |
| Código-fonte (`0.0.0`, inclusive com sufixos locais) ou `.devN` | `dev`      |

Para fixar outra imagem, especifique uma tag ou um digest. Use `pull_policy` (`if_missing` ou `never`) para controlar o download. As instâncias existentes mantêm a imagem selecionada até serem recriadas.

## Instâncias

Consulte as instâncias em **Environments → Instances** ou via `GET /api/v1/environments`.

| Status                 | Significado                                                                                                 |
| ---------------------- | ----------------------------------------------------------------------------------------------------------- |
| `reserved`             | Alocada a uma thread. Inicia no primeiro uso                                                                |
| `creating`, `starting` | Em provisionamento ou retomada                                                                              |
| `ready`                | Disponível para execuções                                                                                   |
| `stopping`, `stopped`  | Em pausa, com os arquivos preservados. Retoma a atividade na próxima execução ou com a inicialização manual |
| `deleting`, `deleted`  | Desativada. Selecione outra instância                                                                       |

Se o provedor informar `environment_lost` em uma montagem gerenciada `workspace`, a próxima execução criará automaticamente uma instância substituta com o mesmo modelo ou a mesma receita aceita. Se o aplicativo precisar do disco original, defina `"auto_recreate_lost_environment": false` na sessão.

### Reservar um ambiente gerenciado

Crie uma instância com antecedência para inspecioná-la ou compartilhá-la entre threads. Você pode alocá-la a partir de um modelo existente ou configurar um provedor diretamente.

#### Criar diretamente sem um modelo

No Console, abra **Environments → Instances → Create environment → Configure directly**, escolha um runtime e uma conta de provedor, preencha os campos de recursos e de política de inatividade e clique em **Create environment**. Habilite **Save as template** para guardar uma cópia reutilizável da configuração.

Pela API (exige permissão `write` no provedor):

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Shared workbench","provider_id":"eprov_...",
       "recipe":{"cpus":2,"memory_gb":4},
       "idle_policy":{"stop_after_seconds":1800,"delete_after_seconds":null}}'
```

As instâncias configuradas diretamente têm política de ciclo de vida própria. Quando você omite `idle_policy` e `reclamation`, as instâncias do Kubernetes usam as configurações padrão de `reclamation` e os demais provedores usam `{"stop_after_seconds": 1800, "delete_after_seconds": null}`.

#### Criar a partir de um modelo

Crie uma instância a partir de um modelo salvo (exige permissão `run` no provedor). Omita `idle_policy` para herdar os prazos do modelo e acompanhar suas alterações em tempo real ou inclua `idle_policy` para definir prazos específicos para a instância:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"template_id":"envtpl_...","name":"Shared data",
       "idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}'
```

Para um modelo do E2B, selecione volumes existentes em **Create environment** ou passe `"recipe_overrides":{"volume_mounts":{"/data":"project-123"}}` na solicitação. Cada chave é um caminho absoluto na sandbox. Omita essa personalização para herdar as montagens do modelo ou passe um mapa vazio para removê-las. As substituições automáticas mantêm sua seleção. Para usar os arquivos após excluir uma instância, monte o mesmo volume em uma nova instância. A conta do E2B precisa ter o recurso Volumes habilitado.

Para um modelo do Daytona, selecione um volume existente em **Create environment** ou inclua o trecho a seguir na solicitação de criação. Use o ID de um volume do Daytona pronto para uso e um caminho absoluto na sandbox. O campo opcional `subpath` permite montar uma única pasta do volume. Omita `volumes` para herdar as montagens do modelo ou passe `[]` para removê-las. As substituições preservam a seleção da instância. Após excluir a sandbox, monte o mesmo volume com o mesmo subcaminho em uma nova sandbox para voltar a ler os arquivos.

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "volume_id": "<daytona-volume-id>",
        "mount_path": "/data",
        "subpath": "projects/a"
      }
    ]
  }
}
```

Para um modelo do Modal, selecione os volumes existentes pelo nome em **Create environment** ou envie a personalização a seguir. O provedor busca os nomes no ambiente do Modal configurado para ele. O campo `mount_path` indica o diretório na sandbox. Use `sub_path` para montar um diretório do volume e `read_only: true` para permitir somente leitura. Omita `volumes` para herdar as montagens do modelo ou envie `[]` para removê-las. A retomada e a substituição automática reutilizam a seleção da instância. Após a exclusão, monte o mesmo volume e o mesmo subdiretório na próxima instância para ler os arquivos salvos.

```json
{
  "recipe_overrides": {
    "volumes": [
      { "volume_name": "project-files", "mount_path": "/data", "sub_path": "/projects/a" }
    ]
  }
}
```

Para um modelo do boxd, selecione um disco existente pelo ID em **Create environment** ou passe a personalização abaixo. Use um disco disponível para conexão na região do provedor. Cada disco só pode estar conectado a uma máquina por vez. O disco permanece conectado quando a máquina é parada. Após excluir a máquina, monte o mesmo disco em uma nova instância para ler os arquivos. Omita `volumes` para herdar as montagens do modelo ou passe `[]` para removê-las. Modelos com `from_snapshot` não permitem conectar discos durante a criação.

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "disk_id": "<boxd-disk-id>",
        "mount_path": "/home/boxd/data",
        "read_only": false
      }
    ]
  }
}
```

### Iniciar, parar, atualizar e excluir

<span id="stop-rename-and-delete"></span>

Envie a ETag atual do ambiente em `If-Match` (exige `write`):

| Operação                                                                                                        | Efeito                                                                                                |
| --------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `PATCH /api/v1/environments/{id}` com `{"name":"New name"}`                                                     | Renomeia a instância                                                                                  |
| `PATCH /api/v1/environments/{id}` com `{"idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}` | Define prazos de inatividade específicos da instância (`null` desativa o prazo correspondente)        |
| `PATCH /api/v1/environments/{id}` com `{"idle_policy":null}`                                                    | Faz a instância criada a partir de um modelo voltar a herdar as alterações desse modelo em tempo real |
| `PATCH /api/v1/environments/{id}` com `{"reclamation":{...}}`                                                   | Atualiza os prazos de liberação de recursos de uma instância pronta ou parada que usa essa política   |
| `POST /api/v1/environments/{id}/start`                                                                          | Reativa uma instância gerenciada parada sem iniciar uma execução                                      |
| `POST /api/v1/environments/{id}/stop`                                                                           | Para uma instância gerenciada compatível com a operação e preserva os arquivos                        |
| `DELETE /api/v1/environments/{id}`                                                                              | Destrói uma instância gerenciada ou remove o registro de um ambiente externo                          |

Antes de excluir uma instância, conclua as execuções ativas e remova as montagens das threads. No Console, gerencie as políticas de inatividade em **Environments → Instances → Details → Effective retention policy** e selecione **Start**, **Stop** ou **Delete** no menu da linha ou do painel.

## Montar ambientes em uma thread

Vincule uma instância existente a uma thread usando a ETag **da thread**:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d "{\"name\":\"data\",\"environment_id\":\"$ENVIRONMENT\"}"
```

- O ponto de montagem de `workspace` é `/workspace`. As montagens nomeadas, como `data`, usam caminhos como `/mnt/data`.
- Remova uma montagem com `DELETE /api/v1/threads/{thread_id}/environments/{name}`.
- Por padrão (`lazy_environment: true`), o Service prepara as montagens reservadas ou paradas no primeiro uso. Passe `{"options":{"overrides":{"lazy_environment":false}}}` para preparar todas as montagens antes da execução.
- As ramificações compartilham as montagens, a menos que você defina `fresh_environments`. Os [subagentes](agent-configuration.md#subagents) assíncronos seguem a política de ambiente do respectivo vínculo.

### Reutilizar uma instância com um diretório de projeto

No Console, escolha **Reuse existing** (nova conversa) ou **Environments and memory → Add environment** (conversa existente). Se quiser, defina o **Working directory** (`working_directory` na API). Esse diretório serve de base para caminhos relativos e comandos de shell. Várias threads podem usar diretórios diferentes na mesma instância, mas compartilham o mesmo espaço de processos e sistema de arquivos do sistema operacional.

## Selecionar um ambiente para uma única execução

Passe `options.environment` para substituir a montagem principal `workspace` em uma única execução sem alterar as montagens salvas na thread:

```json
{"mode":"fresh","template_id":"envtpl_..."}
```

```json
{"mode":"existing","environment_id":"env_..."}
```

Passe `{"mode":"none"}` (ou selecione **No primary environment**) para dispensar `workspace` nessa execução e manter as montagens nomeadas.

## Conectar sua própria máquina

### Conectar um computador cliente

Use uma conexão de saída do Envd quando seu computador puder acessar o Control via HTTPS/WSS, mas os workers do Service não conseguirem iniciar uma conexão com o computador.

**Pelo Console (recomendado):** abra **Environments → Instances → Connect my computer**, instale o [inicializador para macOS](../a13n-envd/installation.md#connect-this-computer-from-console) (ou execute no terminal o comando exibido), informe o código de verificação e aprove a conexão.

**Pela CLI ou API:** execute `a13n-envd connect-service` (consulte [Conectar ao Service](../a13n-envd/configuration.md#connect-to-service)) ou faça o cadastro prévio com `POST /api/v1/client-environments?workspace_id=…`:

```json
{
  "device_id": "dev-example",
  "name": "Laptop",
  "default_working_directory": "/Users/example/project",
  "permission_ceiling": {"operations": ["environment.file.list", "environment.file.read_text"]}
}
```

Salve o `token` retornado em um arquivo privado (`0600`) e execute o Envd com `A13N_ENVD_TRANSPORT=reverse_websocket`, `A13N_ENVD_REVERSE_WS_URL` e `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE`. Usuários com permissão `run` no workspace podem selecionar o computador conectado. Para desconectar, pressione `Ctrl+C` no Envd.

### Registrar um destino externo

Se os workers do Service conseguirem acessar o computador diretamente via HTTPS (ou HTTP pela interface de loopback):

1. Execute um [daemon HTTP do Envd](../environments/remote-envd.md#connect-to-an-existing-http-daemon) com ID de dispositivo e token estáveis.
2. Autorize o endpoint na [política de saída](configuration.md#outbound-requests).
3. Registre o destino com a permissão `write` do workspace:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"endpoint":"https://build-box.example.com:8443","token":"YOUR_ENVD_TOKEN","name":"Build box"}'
```

Somente a identidade que registrou o destino HTTP externo tem acesso a ele. Para trocar o token ou o endpoint, use `PATCH /api/v1/environments/{id}` com `If-Match`.

## Opções avançadas

### Sandboxes do Kubernetes

O Kubernetes executa cada instância como um Pod com o Envd em um contêiner específico.

1. Peça ao operador que configure `environments.kubernetes_clusters` (ou habilite a opção do Helm descrita em [Configuração do Kubernetes para operadores](configuration.md#kubernetes-environments)).
2. Crie um provedor do Kubernetes em **Workspace settings → Providers → Environment**, escolha o perfil do cluster e o namespace e clique em **Check connection**.
3. Crie uma imagem `a13n-sandbox` compatível e envie-a ao registro (ou use `kind load`):

```sh
make image-sandbox SANDBOX_IMAGE=a13n-sandbox:local
kind load docker-image a13n-sandbox:local --name my-cluster
```

4. Crie um modelo no Console (ou pelo campo `config` da API):

```json
{
  "recipe": {
    "execution_container": "envd",
    "envd_launcher": "non_root",
    "connection": "direct",
    "pod_template": {
      "spec": {
        "restartPolicy": "Never",
        "containers": [{"name": "envd", "image": "a13n-sandbox:local"}]
      }
    }
  },
  "reclamation": {
    "idle_delete_seconds": 1800,
    "preparation_seconds": 600,
    "failed_retention_seconds": 3600
  }
}
```

- **Modo de inicialização (`envd_launcher`):** `non_root` (padrão) atende ao perfil Restricted do Pod Security (UID/GID 1000, tráfego de saída em modo `inherit`, sem desktop nem sudo). O modo `root` exige um namespace que permita contêineres executados como root.
- **Conexão:** `direct` se conecta ao IP do Pod. A opção `port_forward` usa `kubectl` para depuração local.
- **Armazenamento e diagnóstico:** adicione volumes persistentes com `recipe.storage`, consulte os eventos e logs do Pod via `GET /api/v1/environments/{id}/kubernetes/diagnostics` e `/kubernetes/logs` ou adie a exclusão por inatividade com `PUT /api/v1/environments/{id}/debug-hold`.

### WebSocket de saída para sandboxes gerenciadas

Defina `execution: "envd_ws"` em um modelo do Docker, E2B, Daytona, Modal, Sprites ou Vercel para que o Envd da sandbox inicie uma conexão de saída com o Control sem expor uma porta HTTP de entrada. Configure `server.public_url` com uma origem HTTPS acessível a partir da sandbox e com encaminhamento de WebSocket habilitado (a visualização independente do desktop no Console exige `envd_http`).

### Instalação e atualização do Envd

As receitas gerenciadas aceitam `envd_management`:

| Valor          | Responsabilidade                                                                                                     |
| -------------- | -------------------------------------------------------------------------------------------------------------------- |
| `managed`      | O Service instala a versão do Envd que definiu para uso e reinicia o Envd ao criar, retomar ou atualizar a instância |
| `preinstalled` | Você fornece o Envd e o comando de inicialização. O Service apenas verifica se o Envd está pronto                    |

A preparação automática e as imagens oficiais do Docker usam `managed` por padrão. Imagens, modelos e snapshots personalizados usam `preinstalled` por padrão. A atualização de uma instância gerenciada encerra as sessões e os processos ativos do Envd. Se a atualização falhar, use **Retry preparation** (`POST /api/v1/environments/{id}/retry-creation`).

### Credenciais HTTPS em comandos

Para injetar segredos em solicitações HTTPS sem expor os tokens reais em variáveis de ambiente, crie uma [credencial de saída](resources.md#egress-credentials) no workspace e faça referência a ela na configuração da sessão:

```json
{
  "egress_mode": "controlled",
  "egress": {
    "destinations": { "mode": "allowlist", "hosts": ["api.github.com"] },
    "secrets": [
      {
        "env": "GH_TOKEN",
        "credential_id": "ecred_your_credential_id",
        "inject_hosts": ["api.github.com"]
      }
    ]
  }
}
```

Aplique essa política pelo campo `default_session_configuration` do agente, por um vínculo da thread (`PUT /api/v1/threads/{thread_id}/session-bindings/{environment_id}/{name}`) ou por `options.environment.session_configuration`. O Envd disponibiliza um marcador em `$GH_TOKEN` e o substitui pelo segredo real somente nos cabeçalhos HTTPS enviados aos hosts de `inject_hosts`.

### Configurações do Envd

Todo modelo inclui o painel **Envd settings** (`recipe.envd` na API) para ajustar os limites de concorrência por dispositivo e sessão, os tamanhos de arquivos e saídas e os tempos limite das sessões:

```json
{
  "envd": {
    "limits": {
      "max_concurrent_file_transfers": 32
    },
    "idle_timeout_ms": 3600000
  }
}
```

As configurações ficam fixas na criação da instância. Crie uma nova instância para aplicar as alterações do modelo.

## Computer Use

<span id="create-a-docker-desktop"></span> <span id="automatic-vercel-desktops"></span> <span id="enable-observation-and-interaction"></span> <span id="computer-coordinate-mode"></span> <span id="desktop-access-prerequisites"></span> <span id="get-and-return-desktop-control"></span> <span id="upgrade-desktop-control"></span> <span id="automatic-sprites-desktops"></span>

- [Trabalhar com um desktop](computer-use.md)

### Ler e editar arquivos em uma montagem da thread

Clientes com permissão de execução no workspace podem chamar `POST /api/v1/threads/{thread_id}/environments/{mount_name}/files`. Informe o `environment_id` esperado em cada solicitação. Os caminhos são relativos ao diretório de trabalho montado. Por exemplo, envie `{"action":"list","environment_id":"env_example","path":""}` para explorar a raiz. Cada página da listagem contém arquivos comuns e diretórios e retorna um deslocamento para continuar a consulta.

Guarde o `binding` retornado junto com o projeto e envie-o nas chamadas seguintes. Use `read` para obter o conteúdo, o caminho absoluto no dispositivo e uma revisão SHA-256. Para obter apenas o caminho, use `locate`. A leitura aceita UTF-8 ou, para recursos binários, base64. Para substituir um arquivo UTF-8, envie `write` com o vínculo, a revisão e o novo conteúdo. O limite por arquivo é de 16 MiB.

- **HTTP 409** (`conflict` com `error.details.reason` definido como `save_in_progress`) indica que já há um salvamento em andamento no mesmo ambiente e caminho absoluto. O Service rejeita a solicitação imediatamente, sem colocá-la na fila. Tente novamente quando o outro salvamento terminar.
- **HTTP 412** (`precondition_failed`) indica que o arquivo mudou desde a leitura. Leia a versão mais recente, concilie suas alterações com as do arquivo e envie a nova revisão com o conteúdo atualizado.

Ferramentas externas ainda podem gravar no arquivo de forma independente entre a verificação da revisão e a substituição atômica feita pelo Envd.

Esse endpoint abre uma sessão de curta duração do Envd, restrita ao diretório da montagem e com a execução de comandos desabilitada. O destino do Envd deve estar pronto para uso via HTTP ou WebSocket reverso, e a montagem deve conceder as permissões de arquivo necessárias. O endpoint rejeita provedores exclusivamente nativos e montagens com políticas de sessão personalizadas, como isolamento por VM. Ele não inicia instâncias nem execuções do modelo.

### Acessar um dispositivo pareado sem uma thread

O proprietário do registro do dispositivo pode chamar `POST /api/v1/environments/{environment_id}/files` com a permissão `run` no workspace do registro. Para `list`, `locate`, `read` e `write`, use os mesmos corpos de solicitação e respostas dos arquivos da thread. O `environment_id` do corpo deve corresponder ao da URL. Os caminhos partem do diretório de trabalho padrão registrado. Nas gravações, use o vínculo e a revisão retornados por esse endpoint, não os de uma montagem da thread. A rotação da credencial invalida o vínculo. Liste o diretório ou leia o arquivo novamente para obter um novo vínculo.

O dispositivo precisa estar pronto e conectado com a credencial dedicada a ele. O Service verifica cada operação com base no limite de permissões registrado e nas capacidades declaradas, se houver. Cada solicitação abre uma sessão do Envd restrita a esse diretório, com a execução de comandos desabilitada e acesso somente para leitura, exceto quando a ação é `write`. O Service não cria threads, montagens nem execuções.
