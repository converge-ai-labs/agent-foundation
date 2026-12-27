---
title: Ambientes e projetos
description: Organize projetos com vários diretórios raiz, alterne entre Controle total e o sandbox de sistema operacional do Envd e conecte dispositivos Envd remotos ao Harness UI.
---

Um **ambiente** define onde o agente pode ler arquivos e executar comandos. Um **projeto** agrupa conversas e fornece diretórios de trabalho e configurações padrão.

## Selecione um ambiente

Abra o Harness UI a partir do diretório do projeto com um dos modos de execução:

```console tab="Full Control"
a13n-harness-ui --environment-mode full-control
```

```console tab="Sandbox"
a13n-harness-ui --environment-mode sandbox
```

- Use `/environment` na TUI ou **Ambientes** no campo de mensagem da WebUI para alterar o modo nos próximos turnos.
- Para escolher um perfil personalizado, use `--environment-profile <id>` e consulte os IDs com `a13n-harness-ui environment list --format json`.

## Permissões de execução

| Perfil integrado      | Execução e permissões                                                                              |
| --------------------- | -------------------------------------------------------------------------------------------------- |
| `environment-native`  | Execução direta com sua conta no host, sem daemon Envd                                             |
| `environment-envd`    | Controle total via Envd local, com Computer Use desativado                                         |
| `environment-desktop` | Controle total via Envd local, com Computer Use ativado                                            |
| `environment-sandbox` | Worker do Envd com isolamento de arquivos e processos pelo sistema operacional; usa a rede do host |

- **Controle total** herda o `PATH`, as variáveis exportadas e as permissões da conta do terminal. Nas conversas locais comuns, as ferramentas de arquivos e a pasta inicial do shell aceitam caminhos absolutos e `..` permitidos pela conta, inclusive a partir da pasta temporária da conversa sem um Project. Leituras explícitas seguem links simbólicos. Comece na pasta de trabalho e respeite o escopo da tarefa. Desativar o shell ou exigir aprovação de comandos não reduz os caminhos acessíveis às ferramentas de arquivos. Escolha Sandbox para impor limites ao sistema de arquivos.
- **Sandbox** limita as gravações aos diretórios raiz do projeto e a `tmp/` da thread. Linux e macOS também restringem a leitura. No Windows (MXC experimental), há restrições de gravação, mas a leitura do disco local é ampla. Falhas no Sandbox aparecem como erros, sem troca automática para Controle total. Consulte o [Isolamento do Envd](../a13n-envd/isolation.md) para ver os limites por sistema operacional.

### Gerencie o Envd local

Abra **Configurações → Ambientes → Runtime local** (ou use a CLI) para instalar, iniciar, verificar ou parar o binário gerenciado do Envd, usado pelo Sandbox e pelo Computer Use local:

```console
a13n-harness-ui environment status
a13n-harness-ui environment check --profile environment-envd
a13n-harness-ui environment configure --profile environment-envd
```

Para ativar o Computer Use local, habilite **Capacidade de desktop** em **Configurações → Ambientes**, reinicie o Harness UI e execute **Verificar permissões** no host.

## Referência do arquivo de projeto

Para projetos com vários diretórios ou para reutilizar valores padrão, salve `projects/work.yaml` no diretório do arquivo de configuração principal:

```yaml title="projects/work.yaml"
schema_version: "1"
kind: project
id: project-work
name: Work
position: 0
roots:
  - path: /absolute/path/to/code
  - path: /absolute/path/to/notes
```

Valide com `a13n-harness-ui config validate`. A primeira raiz serve como diretório de inicialização da TUI e diretório de trabalho padrão.

### Valores padrão para novas conversas

Inclua um bloco `defaults` no arquivo do projeto ou edite **Configurações do projeto** na WebUI:

```yaml
defaults:
  agent: agent-reviewer
  environment_profile: environment-native
  harness_plugins: []
  environment_run_extensions: []
  mcp_servers: []
```

Ordem de prioridade para novas conversas: escolhas explícitas ao iniciar ou na interface → padrões do projeto → padrões do agente → padrões no YAML principal. Conversas existentes mantêm as configurações salvas até que você clique em **Aplicar padrões do projeto**.

## Vincule dispositivos

Conecte outro computador via Envd para que os agentes possam acessar arquivos e executar comandos remotamente.

### Conecte e aprove o Envd

1. No computador remoto, execute:

```console
a13n-envd connect https://your-webui-host.example.com --host work
```

2. Abra na WebUI a URL de aprovação exibida e aprove o código de verificação.
3. Em **Configurações do projeto → Ambientes** (ou em **Detalhes da conversa → Configuração**), vincule o dispositivo aprovado, selecione um diretório de trabalho e defina as operações permitidas.

Para manter a suspensão normal durante o trabalho remoto, adicione `--keep-awake off` ao comando. Consulte [suspensão automática](../a13n-envd/configuration.md#idle-sleep-during-remote-work).

Para definir manualmente um dispositivo HTTP ou WebSocket reverso, salve um arquivo em `devices/*.yaml` com referências a credenciais. Mantenha os tokens fora do YAML.

Se um dispositivo ficar offline, a conversa pode continuar sem as Skills e o contexto opcionais desse dispositivo. As solicitações que precisam dos arquivos ou comandos dele continuam direcionadas ao mesmo dispositivo. Para voltar a usá-lo, reconecte-o e envie outra mensagem.

Se o mesmo dispositivo reiniciar sem mudanças nas configurações, o próximo turno que precisar dele abrirá uma nova sessão e exibirá um aviso na conversa. Os comandos anteriores não são executados novamente de forma automática. Confira o resultado do comando original antes de tentar de novo.

### Revogue um dispositivo

Abra **Configurações → Ambientes → Dispositivos** e clique em **Revogar** para invalidar imediatamente a credencial do dispositivo. A revogação impede novas conexões. Esquecer a configuração local remove o registro salvo e preserva os arquivos remotos.

## Perfis de ambiente personalizados

Crie perfis em `environment_profiles/*.yaml` (com `schema_version: "1"`, `kind: environment_profile`, `id` e `name`) para conectar provedores de sandbox na nuvem (Docker, E2B, Modal, Daytona, Vercel, Sprites) ou aplicar políticas próprias de tráfego de saída e isolamento do Envd. Veja os exemplos por provedor em [Visão geral dos ambientes](../environments/index.md).
