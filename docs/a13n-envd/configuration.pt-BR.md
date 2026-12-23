---
title: Configuração e transportes do daemon
sidebarTitle: Configuração e transportes
description: Configure stdio, HTTP e WebSocket reverso no Envd, além dos padrões de sessão, das permissões de comandos e da coleta de telemetria.
---

Na inicialização de `a13n-envd`, escolha como o daemon se conecta ao Host, quais comandos permite e qual conta do sistema operacional usa. Para uma imagem de contêiner pronta com configurações de sandbox, veja [Imagem de sandbox](sandbox.md).

## Conecte-se ao Service

Registre um computador em um workspace do Service com um token de API que tenha permissão `write`, guardado em um arquivo com modo `0600`:

```sh
a13n-envd connect-service https://control.example.com --host work \
  --workspace-id ws_example --api-token-file /private/path/api-token \
  --default-working-directory /path/to/project
```

A primeira execução cadastra o computador e salva a credencial exclusiva do dispositivo em `--state-dir` (padrão `~/.a13n-envd`). Ao reiniciar, execute `a13n-envd connect-service work` sem o arquivo do token de API.

Se perder a credencial salva, faça a rotação com `POST /api/v1/client-environments/{id}/rotate-credential?workspace_id=…` e o cabeçalho `If-Match`. Salve o novo token em um arquivo privado e reinicie com `--credential-file /private/path/device-token`.

## Conecte-se ao Harness UI

Inicie uma conexão de saída para um servidor Harness UI:

```console
a13n-envd connect https://host.example.com --host work
```

1. Abra a URL de aprovação exibida, faça login e aprove o código de verificação correspondente.
2. Mantenha o Envd em execução. Ao reiniciar, execute `a13n-envd connect work`.

Use HTTPS, exceto em loopback (`http://127.0.0.1:8765`). Para definir uma CA privada, passe `--ca-file`. Para o nome de exibição, use `--name`; para o diretório padrão, `--default-working-directory`.

### Instâncias e Hosts salvos

Envd guarda a identidade do dispositivo e as credenciais de cada Host em `--state-dir` (`A13N_ENVD_STATE_DIR`, por padrão `~/.a13n-envd` em Unix ou `%LOCALAPPDATA%/.a13n-envd` no Windows).

Para conectar o mesmo computador a dois Hosts, execute um processo separado para cada conexão, com seus próprios `--instance` e `--host`:

```console
a13n-envd connect https://personal.example.com --instance personal --host personal
a13n-envd connect https://team.example.com --instance team --host team
```

Preserve o diretório de estado entre reinicializações e proteja-o como uma credencial de conta.

## Habilite comandos

Por padrão, Envd permite apenas operações com arquivos. Habilite o controle total (Full Control) para disponibilizar `/bin/sh` (Unix) ou PowerShell (Windows) sob a conta de execução:

```bash
A13N_ENVD_FULL_CONTROL=1 a13n-envd connect https://host.example.com
```

Como alternativa, omita `full_control` e declare `trusted_executable_roots` e `shell_profiles` explicitamente no JSON do daemon:

```json
{
  "default_working_directory": "/absolute/path/to/workspace",
  "trusted_executable_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
  "shell_profiles": [
    {
      "profile_id": "sh",
      "display_name": "POSIX shell",
      "native_executable": "/bin/sh",
      "fixed_arguments": ["-c"],
      "executable_search_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
      "max_script_bytes": 1048576
    }
  ]
}
```

## Camadas de configuração

<span id="minimal-standalone-configuration"></span>

Envd combina cinco camadas, da menor para a maior precedência. Objetos são mesclados recursivamente; escalares e arrays são substituídos:

1. Padrões integrados.
2. `--config /path/to/a13n-envd.json`.
3. `A13N_ENVD_CONFIG_JSON`.
4. Variáveis de ambiente escalares `A13N_ENVD_*` (por exemplo, `A13N_ENVD_FULL_CONTROL=true`, `A13N_ENVD_DEVICE_ID=...` e `A13N_ENVD_ALLOW_SUDO=false`).
5. Opções explícitas da CLI.

## Perfis de transporte

Defina `A13N_ENVD_TRANSPORT` conforme a implantação:

| Perfil              | Direção                                    | Uso comum                                  |
| ------------------- | ------------------------------------------ | ------------------------------------------ |
| `stdio`             | Pipes do processo pai                      | Daemon local gerenciado pelo Host (padrão) |
| `http`              | O Host inicia a conexão com o Envd         | Daemon HTTPS direto ou HTTP em loopback    |
| `reverse_websocket` | O Envd inicia a conexão com o Host (`wss`) | Conexão de saída atrás de NAT ou firewall  |

Exemplo de inicialização por HTTP em loopback:

```bash
mkdir -p "$HOME/.a13n-envd-runtime" && chmod 700 "$HOME/.a13n-envd-runtime"
export A13N_ENVD_RUNTIME_DIR="$HOME/.a13n-envd-runtime"
export A13N_ENVD_DEVICE_ID=device-http-example
export A13N_ENVD_TRANSPORT=http
export A13N_ENVD_HTTP_BIND=127.0.0.1:8787
export A13N_ENVD_HTTP_CREDENTIAL_FILE=/private/envd-token
export A13N_ENVD_HTTP_PLAINTEXT_SCOPE=loopback
a13n-envd --default-working-directory /absolute/path/to/workspace
```

Para HTTPS, remova `A13N_ENVD_HTTP_PLAINTEXT_SCOPE` e defina `A13N_ENVD_HTTP_TLS_CERT_FILE` e `A13N_ENVD_HTTP_TLS_KEY_FILE`. Para `reverse_websocket`, defina `A13N_ENVD_REVERSE_WS_URL` e `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE`.

## Ciclo de vida e reinicializações do daemon

<span id="lifecycle-and-ownership"></span>

| Implantação                                                     | Comando                         | Quem reinicia                                 |
| --------------------------------------------------------------- | ------------------------------- | --------------------------------------------- |
| Gerenciador de serviços externo ou `stdio` gerenciado pelo Host | `a13n-envd daemon [options]`    | Gerenciador de serviços ou Host               |
| HTTP independente ou WebSocket reverso                          | `a13n-envd supervise [options]` | Supervisor integrado (até 3 reinicializações) |

Reiniciar preserva o ID do dispositivo, os arquivos do workspace e as credenciais. A nova geração exige que os clientes abram outra sessão.

### Suspensão automática durante o trabalho remoto

`connect` e `connect-service` usam `--keep-awake active` por padrão. O Envd pede ao sistema que evite a suspensão por inatividade até que todas as tarefas terminem e tenham passado cinco minutos desde a última solicitação de trabalho. Uma conexão ociosa ou mensagens de manutenção da conexão não prolongam esse prazo. Tarefas longas e transmissões de tela conectadas podem consumir a bateria mesmo com a imagem parada.

Para manter a suspensão normal, execute `a13n-envd connect work --keep-awake off`. Daemons independentes usam `off` por padrão. Ative a função com `--keep-awake active`. Você também pode definir `A13N_ENVD_KEEP_AWAKE` ou o campo JSON `keep_awake`.

A tela ainda pode desligar ou bloquear. O bloqueio pode interromper o controle da área de trabalho. A suspensão manual, o fechamento da tampa, a bateria fraca ou as políticas do sistema podem suspender o computador. O Linux requer suporte do GNOME, KDE ou systemd-logind. O broker gerenciado do Linux deixa o sistema cuidar do gerenciamento de energia.

## Identidade nativa e sudo

No Linux, Envd usa por padrão a identidade do usuário que o iniciou. Para sair de root e executar sob uma conta sem root já provisionada, defina `execution.uid` e `execution.gid` ou `A13N_ENVD_EXECUTION_UID` e `A13N_ENVD_EXECUTION_GID`.

> [!IMPORTANT]
> `execution.allow_sudo` usa `true` por padrão e respeita o sudoers da imagem. Para bloquear a elevação de privilégios com `no_new_privs` no Linux, passe `--allow-sudo false` ou defina `A13N_ENVD_ALLOW_SUDO=false`.

## Sondagem de integridade e monitoramento

### Sondagem de integridade opcional

Habilite uma sondagem HTTP de atividade sem autenticação. `GET /healthz` ou `/ping` retorna `200 ok`:

```bash
A13N_ENVD_HEALTH_ENABLED=true A13N_ENVD_HEALTH_BIND=127.0.0.1:8080 a13n-envd daemon
```

### Informações do sistema e monitoramento de recursos

Envd pode coletar amostras de métricas de CPU, memória e disco do host ou contêiner e exportá-las com Prometheus ou OpenTelemetry. Veja [Monitoramento e métricas](monitoring.md) para configurar a coleta.

## Referência de campos da configuração independente

| Campo JSON                                   | Padrão ou finalidade                                                                                |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `device_id`                                  | Identidade estável do dispositivo (usa o diretório de estado da instalação por padrão)              |
| `default_working_directory`                  | Diretório inicial da sessão (por padrão, o diretório de inicialização do daemon)                    |
| `directory_discovery`                        | `true`: permite navegação limitada por diretórios antes de abrir uma sessão                         |
| `keep_awake`                                 | `off` / `active`                                                                                    |
| `idle_timeout_ms` / `max_lifetime_ms`        | Tempo padrão de inatividade da sessão (`3600000` ms) e duração máxima                               |
| `vm_startup_timeout_ms`                      | `120000` ms: prazo de admissão da inicialização da VM                                               |
| `execution.uid`, `execution.gid`             | Par opcional UID/GID no Linux                                                                       |
| `execution.allow_sudo`                       | `true`: defina `false` no Linux para aplicar `no_new_privs`                                         |
| `sandbox`                                    | `{"mode":"disabled"}`, `filesystem` no Linux ou `restricted` com `grants` de diretórios             |
| `egress`                                     | `{"mode":"inherit"}`, `deny` ou `controlled` (veja [Saída de rede da sessão](egress.md))            |
| `full_control`                               | `false`: quando habilitado, permite shell nativo e herança do ambiente                              |
| `computer_use`                               | `false`: controle de desktop opcional (veja [Computer Use](computer-use.md))                        |
| `trusted_executable_roots`, `shell_profiles` | Lista explícita de comandos permitidos quando `full_control` é `false`                              |
| `limits`                                     | Limites de concorrência, tamanho de arquivo e armazenamento temporário por dispositivo e por sessão |
