---
title: Instalação do Envd
sidebarTitle: Instalação
description: Baixe binários verificados do a13n-envd, escolha variantes para servidores, desktops ou VMs ou compile o código-fonte com Cargo.
---

Instale `a13n-envd` nas máquinas que executarão operações de arquivos, comandos ou desktop. Para o modo Sandbox local, o Harness UI baixa automaticamente o binário correspondente. Use este guia para registrar um computador como dispositivo remoto ou operar `a13n-envd` diretamente.

## Escolha uma variante do binário

Os seis alvos de release para Linux, macOS e Windows publicam builds `slim` e `default`. O Linux também publica `vm`. Todas as variantes usam o mesmo esquema EIP. Confira a variante instalada com `a13n-envd --build-variant`:

| Variante     | Recursos incluídos                                                                                                                                        | Sufixo do pacote |
| ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------- |
| `slim`       | Arquivos, shell e processos, transferências, isolamento nativo e controle de saída, transportes e TLS, monitoramento e exportação, cadastro e atualizador | `-slim`          |
| `default`    | Recursos de `slim` e capturas, entrada, área de transferência e acessibilidade no desktop nativo                                                          | Nenhum           |
| `vm` (Linux) | Recursos de `default` e backends de microVM incorporados                                                                                                  | `-vm`            |

Os instaladores usam `default` por padrão. Passe `--variant slim` (`A13N_ENVD_VARIANT=slim`) para servidores sem interface gráfica ou `--variant vm` (`A13N_ENVD_VARIANT=vm`) no Linux quando precisar de isolamento por microVM.

## Compile o binário correspondente

Ao desenvolver a partir do código-fonte, compile `a13n-envd` no mesmo checkout que `a13n-envd-client` para manter as versões compatíveis:

```bash
cargo build --locked --package a13n-envd
export A13N_ENVD_EXECUTABLE="$PWD/target/debug/a13n-envd"
```

Use `--no-default-features` para compilar `slim`. No Linux, com um compilador C e `protoc >= 3.12`, use `BOXLITE_DEPS_STUB=2 BOXLITE_EMBED_RUNTIME=1 cargo build --locked --package a13n-envd --features vm` para compilar `vm`.

## Conecte este computador pelo Console

Registre sua estação de trabalho em um workspace do Service por **Console → Ambientes → Instâncias → Conectar meu computador**:

- **Aplicativo de inicialização do macOS (checkout do código-fonte):** compile o binário acima e execute `make envd-app-install` (ou `ENVD_APP_ARGS=--replace` ao atualizar) para instalar `~/Applications/A13N Envd.app`. Clique em **Conectar meu computador**, escolha o diretório de trabalho e, se quiser, permita acesso ao desktop no app. Digite no Console o código de pareamento de seis dígitos. Se habilitar o uso do desktop, conceda as permissões de Gravação de Tela e Acessibilidade do macOS.
- **Pareamento pelo terminal (Linux, Windows ou macOS sem o aplicativo):** escolha **Conectar pelo terminal** no Console e execute em até 10 minutos o comando copiado `a13n-envd connect-service --pairing-id ...`. `A13N_ENVD_FULL_CONTROL=1` habilita o shell sem restrições; `--computer-use true` habilita o controle de desktop. Reconecte perfis salvos a qualquer momento com `a13n-envd connect-service <saved-host-name>`.

## Instale um binário publicado

Use a versão nativa de `a13n-envd` correspondente à versão instalada do [`a13n-envd-client`](python-client.md#install) para Python (`1.2.3rc1` corresponde a `1.2.3-rc.1`). Ambos os instaladores verificam `SHA256SUMS` antes de extrair o binário de forma atômica.

### Linux e macOS

```bash
curl -fsSLo install-a13n-envd.sh \
  https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.sh
ENVD_VERSION="$(python -c 'from importlib.metadata import version; import re; print(re.sub(r"rc([0-9]+)$", r"-rc.\1", version("a13n-envd-client")))')"
sh install-a13n-envd.sh --version "$ENVD_VERSION" --install-dir "$HOME/.local/bin"
"$HOME/.local/bin/a13n-envd" --version
```

### Windows (PowerShell)

```powershell
Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.ps1' -OutFile install-a13n-envd.ps1
$envdVersion = python -c "from importlib.metadata import version; import re; print(re.sub(r'rc([0-9]+)$', r'-rc.\1', version('a13n-envd-client')))"
& .\install-a13n-envd.ps1 --version $envdVersion --install-dir "$env:LOCALAPPDATA\A13N\bin"
& "$env:LOCALAPPDATA\A13N\bin\a13n-envd.exe" --version
```

| Opção de instalação                  | Variável de ambiente            | Comportamento                                                                                      |
| ------------------------------------ | ------------------------------- | -------------------------------------------------------------------------------------------------- |
| `--version X.Y.Z`                    | `A13N_ENVD_VERSION`             | Versão nativa exata; omita para instalar a versão indicada como estável na publicação mais recente |
| `--install-dir PATH`                 | `A13N_ENVD_INSTALL_DIR`         | Diretório de destino (`~/.local/bin`, `/usr/local/bin` para root ou `%LOCALAPPDATA%\A13N\bin`)     |
| `--variant default\|slim\|vm`        | `A13N_ENVD_VARIANT`             | Variante do pacote (`default` se não for substituída)                                              |
| `--add-to-path` / `--no-add-to-path` | `A13N_ENVD_ADD_TO_PATH=1` / `0` | Controla a adição do diretório de instalação ao `PATH` do shell ou perfil do usuário atual         |

## Atualize uma instalação existente

Pare primeiro os daemons `a13n-envd` que usam o binário para evitar que novos workers usem versões misturadas. Depois, execute o atualizador integrado:

```console
a13n-envd update --check
a13n-envd update
# Pin a specific client-matched version, reinstall, or switch flavors:
a13n-envd update --version 0.12.1
a13n-envd update --version 0.12.1 --variant slim
```

Depois de atualizar no macOS, siga [Restaure as permissões do macOS](computer-use.md#restore-macos-permissions-after-an-upgrade) se o sistema voltar a pedir permissões de Gravação de Tela ou Acessibilidade. Para cargas em contêineres, veja [Imagem de sandbox](sandbox.md) (`<version>`, `<version>-vm`, `<version>-slim-vm`, `<version>-desktop-vm`), [Configuração do daemon](configuration.md) e [Limites de execução](isolation.md).
