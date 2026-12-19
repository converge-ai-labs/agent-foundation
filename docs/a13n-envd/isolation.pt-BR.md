---
title: Limites de execução e solução de problemas
sidebarTitle: Limites de execução
description: Entenda o isolamento do Envd com namespaces e Landlock no Linux, Seatbelt no macOS, MXC no Windows e VMs, e diagnostique falhas de inicialização.
---

Antes de iniciar o Envd, escolha a conta de execução, os padrões de inicialização e as permissões da implantação. Cada sessão seleciona seu sandbox, modo de rede e comandos disponíveis dentro dessas permissões por `session.open.configuration`. Comandos, operações de arquivos e transferências obedecem às concessões efetivas da sessão. A descoberta de diretórios no dispositivo obedece às concessões de inicialização. O Host controla a conta, o contêiner ou a VM externos; o Envd prepara e libera os workers da sessão.

## Comportamento do isolamento

Comece escolhendo a visão do sistema de arquivos:

- **Sandbox desativado:** aplica as permissões nativas da conta de execução. Por padrão, usa a conta que iniciou o daemon, inclusive root, e herda a rede.
- **Sandbox de sistema de arquivos** (`filesystem`, só no Linux): usa Landlock para controlar acesso ao conteúdo de arquivos, sem bubblewrap. Operações de metadados continuam sob as permissões da conta.
- **Sandbox restrito:** expõe concessões fixas de diretório, uma visão mínima e somente leitura do sistema e áreas privadas graváveis para HOME, TMP e estado. No Windows, `sandbox.full_disk_read: true` também permite leitura ampla do disco.

Escolha separadamente entre rede herdada, negada ou [saída de rede controlada](egress.md), conforme as combinações aceitas abaixo. O diretório de trabalho define os caminhos padrão dentro dessa visão. Ele não amplia as concessões nem muda a rede. Como sessões compartilham os arquivos concedidos, use implantações externas separadas para cargas que não confiam umas nas outras.

O descritor do dispositivo informa a configuração de inicialização. O descritor da sessão informa o `boundary` efetivo preparado, o backend, o digest da política sem segredos e as capacidades de execução. O Host precisa validar o isolamento da sua própria implantação externa. Para selecionar outro limite permitido, abra uma nova sessão. Para mudar as permissões da implantação, reinicie o daemon. Comandos não podem sobrescrever o limite, e combinações incompatíveis falham na preparação sem recorrer a um isolamento mais fraco.

### Exemplo de sandbox restrito

Este exemplo concede aos comandos acesso de leitura e escrita em `/workspace`, leitura em `/reference` e nenhuma rota de rede externa.

1. Crie `/workspace` e `/reference` no dispositivo.
2. Salve o conteúdo abaixo como configuração JSON do daemon.
3. Inicie o Envd com esse arquivo seguindo o [procedimento de configuração](configuration.md#minimal-standalone-configuration) e abra uma sessão em `/workspace`.

```json
{
  "full_control": true,
  "default_working_directory": "/workspace",
  "sandbox": {
    "mode": "restricted",
    "grants": [
      {"path": "/workspace", "access": "read_write"},
      {"path": "/reference", "access": "read_only"}
    ]
  },
  "egress": {"mode": "deny"}
}
```

Use diretórios absolutos existentes e sem sobreposição para as concessões. Uma nova sessão pode restringir as concessões da implantação. Para alterar as concessões da implantação, reinicie o daemon. Uma lista de concessões vazia é válida se o diretório de trabalho escolhido estiver acessível na visão resultante.

| Plataforma | Sandbox restrito                                                                                                  | Rede                                                                                                                                                                                             |
| ---------- | ----------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Linux      | bubblewrap, visões privadas de processos e arquivos, remoção de capacidades e bloqueio de elevação de privilégios | No sandbox restrito, `inherit` e `deny` funcionam sem root com namespaces de usuário utilizáveis. `deny` com sandbox desativado e `controlled` exigem o backend privilegiado, iniciado como root |
| macOS      | Seatbelt via `sandbox-exec`, regras com caminhos canônicos e restrições de processo herdadas                      | `inherit` ou `deny`; `controlled` não é compatível                                                                                                                                               |

No macOS, mantenha estáveis os caminhos concedidos enquanto os workers estiverem ativos. O Seatbelt permite ler metadados dos diretórios pais necessários para resolver caminhos e ler a raiz para inicialização nativa. O conteúdo de arquivos fora das concessões permanece bloqueado. Como ele não oferece os namespaces de montagem e PID do Linux nem `no_new_privs`, `privilege_gain_blocked` é falso. No Linux, o Envd vincula referências de diretórios já verificadas.

### Modo de sistema de arquivos no Linux sem bubblewrap

Use `sandbox.mode: filesystem` quando o contêiner ou a VM externos já fornecerem isolamento e você precisar restringir diretórios por sessão. No exemplo anterior, altere o modo do sandbox para `filesystem` e o da rede para `inherit`. Os mesmos `grants[].path` e `grants[].access` passam a valer para as APIs de arquivos, os comandos e seus processos filhos. `disabled` continua usando as permissões nativas da conta.

O destino precisa oferecer **Landlock ABI 3 ou posterior** e permitir criar e instalar conjuntos de regras. Envd verifica essas operações em cada worker antes de aceitar requisições. O nome do provedor, a versão do kernel ou uma consulta bem-sucedida à ABI não substituem essa verificação. Destinos incompatíveis rejeitam a criação da sessão, sem execução irrestrita. Uma sessão bem-sucedida informa `boundary.backend: linux_landlock` e `boundary.landlock_abi`.

`read_only` protege o conteúdo e bloqueia truncamento, inclusão e remoção de entradas em diretórios. **Ele não bloqueia mudanças via chmod ou chown, alterações de data ou xattr, nem oculta metadados**, inclusive fora das concessões. Essas operações ainda obedecem às permissões da conta. Para um limite mais forte no sistema de arquivos, use o modo restrito. Ambos os modos dependem do isolamento da implantação externa entre inquilinos hostis.

Binários e bibliotecas do sistema, determinados arquivos de configuração, dispositivos básicos e áreas privadas graváveis para HOME, TMPDIR e estado são fornecidos separadamente. Outros diretórios de ferramentas exigem concessões explícitas. O modo de arquivos não cria uma raiz privada. Ele bloqueia elevação de privilégios mesmo com `allow_sudo: true`. Rede herdada funciona sem root, bubblewrap ou namespaces de usuário. Se quiser negar ou controlar a rede, ainda precisa dos [recursos Linux gerenciados](egress.md). Computer Use e sandbox nativo aninhado em uma VM gerenciada pelo Envd não são aceitos.

Mantenha a configuração do Envd, as credenciais de transporte e o estado do broker fora das árvores de sistema fornecidas. Não crie hard links para os arquivos protegidos de inicialização. O Envd rejeita esses layouts porque o Landlock não consegue excluir um arquivo protegido de uma concessão mais ampla.

Valide um binário compilado a partir do código-fonte no host Linux de destino:

```bash
cargo build -p a13n-envd --no-default-features --locked
python3 crates/a13n-envd/tests/landlock_linux.py target/debug/a13n-envd
```

O teste exige suporte real a Landlock e verifica APIs de arquivos, comandos, herança em processos filhos, truncamento em modo somente leitura, concessões de diretório, rejeição na inicialização, comportamento de metadados e liberação de recursos. Quando rodado como root, verifica também a inicialização sem root.

### Windows MXC nativo

No Windows, o sandbox restrito usa o backend experimental Microsoft eXecution Container (MXC) Process Security Environment, identificado como `windows_mxc`. Ele aceita rede herdada ou negada. O Envd sonda a criação nativa, a preparação dos dados de inicialização e o fechamento com as capacidades de rede e a política de pares selecionadas. Rode a sondagem no host de destino para confirmar o suporte ativo a PSEC do Windows. WSL usa o backend Linux.

A visão padrão inclui os diretórios Windows e Program Files somente leitura, o executável Envd e áreas privadas graváveis para HOME, USERPROFILE, TEMP e estado. Para ampliar a leitura, defina `sandbox.full_disk_read: true`. A escrita continua limitada às concessões de leitura e escrita e ao estado privado do worker. Com a opção ativa, comandos podem ler configurações e credenciais do Host acessíveis à conta no disco. Use-a apenas quando quiser conceder esse acesso. O Envd continua bloqueando sua própria configuração de inicialização, credenciais de transporte e diretório de runtime do broker.

No Windows, a leitura ampla vem desativada por padrão no Envd e ativada no Harness UI. Linux e macOS rejeitam a opção. Unidades de rede mapeadas ficam de fora. A visão de leitura das raízes dos volumes é fixada ao iniciar o worker. Abra uma sessão para incluir volumes locais recém-conectados ou novas entradas de nível superior. Diretórios já concedidos mantêm suas regras de acesso.

Mantenha estáveis os caminhos ancestrais dos diretórios concedidos. O Envd retém referências verificadas a esses diretórios, sem permitir o compartilhamento para exclusão durante a vida do worker. O PowerShell inicia em um desktop privado, com acesso somente leitura ao Registro, sem alteração de ACL nem elevação. O descritor informa `privilege_gain_blocked: false`, pois o MXC não oferece a garantia de `no_new_privs` do Linux.

Valide as ferramentas de compilação que você vai usar no host de destino. A suíte de aceitação nativa exercita PowerShell, Git e Python com leitura ampla. `fs.realpathSync.native` do Node.js 24.21 pode falhar com `EPERM` no MXC.

Para executar os testes de aceitação a partir do código-fonte, instale Rust, Python, uv, Git e PowerShell em um host Windows nativo. Execute os comandos a partir da raiz do repositório:

```powershell
cargo build -p a13n-envd --locked
cargo test -p a13n-envd native_mxc_probe --locked -- --ignored --nocapture
uv sync --locked --all-packages
$env:A13N_ENVD_TEST_BINARY = (Resolve-Path target/debug/a13n-envd.exe).Path
uv run --no-sync pytest packages/a13n-harness-ui/tests/test_windows_sandbox.py -v
```

As sondagens nativas verificam rede herdada e negada, loopback IPv4, loopback IPv6 quando disponível e bloqueio de leitura de arquivos sem concessão. A suíte do Harness UI verifica prontidão, leitura ampla com escrita restrita, proteção de arquivos do broker, permissões do projeto e dos arquivos da thread, operações com arquivos e limpeza de sessões e processos. Também verifica contenção de junctions, exclusão sem seguir links, ambiente privado, perda do broker durante um comando e substituição de concessões. Ao selecionar o binário, a falta de MXC faz o teste falhar.

Teste também o cancelamento da abertura da sessão na versão de Windows de destino. A compilação cruzada não valida a limpeza no kernel. Se a limpeza não for confirmada, o estado do worker e a contabilização dos processos ativos são mantidos até reiniciar o dispositivo.

### Controle de processos nativos

| Plataforma | Ciclo de vida do processo                                                                                                                                |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| POSIX      | Grupos de processos sob controle do worker, prazo limitado para encerramento e retenção independente de stdout e stderr                                  |
| Windows    | Admissão de processos suspensos em um Job próprio, com limpeza de descendentes em caso de término, interrupção forçada, timeout ou perda do proprietário |

Escolha o controle de processos de acordo com os recursos anunciados. Encerramento forçado e sinais de encerramento cooperativo são capacidades distintas. No Windows, um Job controla a limpeza dos processos. O isolamento de arquivos e rede segue o sandbox selecionado e a política de saída de rede. Passe nomes exatos de executáveis, inclusive `.exe` no Windows, e configure perfis do shell selecionado. A interface de comandos não oferece PTY nem ConPTY.

Enderece arquivos no namespace do dispositivo: `/work/file` em POSIX ou `/C:/work/file` e `/UNC/server/share/file` no Windows. No Windows, `/` lista volumes para descoberta de diretórios. Para o diretório de trabalho de um comando, selecione um diretório real.

Com o sandbox desativado, permissões de arquivos, links e sudo nativo seguem a conta de execução e o sudoers existente. Workers restritos aplicam as concessões da plataforma a cada caminho. Workers Linux com rede controlada também usam namespaces privados.

## Valide a partir deste repositório

Em um checkout do código-fonte com as dependências de desenvolvimento instaladas, execute:

```bash
make local-envd-test
make eip-test

# Native macOS worker/grants/network/lifecycle integration:
cargo test -p a13n-envd --test sandbox_macos -- --nocapture
```

Essas verificações cobrem a operação do daemon, o enquadramento do dispositivo e da sessão, o ciclo de vida dos recursos, a limpeza, as transferências e a adaptação de provedores. Execute testes específicos de plataforma no sistema operacional nativo. Valide separadamente a política de sandbox externa da implantação.

## Solução de problemas

Comece pelo erro tipado da sessão que falhou e verifique a configuração correspondente:

- **Executável não encontrado:** selecione um caminho absoluto com `resolve_a13n_envd_executable()`, defina `A13N_ENVD_EXECUTABLE` no Host ou instale `a13n-envd` em um diretório do `PATH`.
- **Versões incompatíveis:** alinhe exatamente as versões publicadas do daemon nativo e do cliente Python. A versão do protocolo EIP é um identificador separado.
- **Variável de inicialização desconhecida:** remova do ambiente do processo filho as configurações `A13N_ENVD_*` que só pertencem ao Host. Passe as variáveis listadas em [Configuração](configuration.md).
- **Métodos de comando ausentes:** habilite Full Control, configure raízes de executáveis confiáveis ou declare perfis de shell. Em seguida, inspecione `available_methods`.
- **Comandos de arquivos falham com um binário Envd montado do host:** instale ou copie o Envd no sistema de arquivos do contêiner. Bind mounts do host no Docker Desktop podem impedir acesso ao executável sob Landlock, mesmo se houver uma regra explícita para ele.
- **Sudo falha:** verifique primeiro o sandbox selecionado. No Linux, os modos de sistema de arquivos e restrito bloqueiam elevação de privilégios. Com sandbox desativado, `allow_sudo` usa `true` por padrão, mas ainda exige que sudo esteja instalado, que a conta tenha sido provisionada e que sudoers conceda o acesso. Restrições externas `no_new_privs` ou `nosuid` continuam valendo. Use as [configurações de identidade nativa](configuration.md#native-identity-and-sudo) para escolher uma conta. Sem UID/GID explícitos, permanece a identidade do processo que iniciou o daemon, inclusive root. Bloquear elevação futura não rebaixa um processo root.
- **HTTPS como root falha em uma sessão controlada:** veja se sudo removeu as variáveis de CA da sessão. Preserve-as conforme sudoers ou configure o armazenamento de confiança do cliente. Veja [Saída de rede da sessão](egress.md).
- **Diretório de trabalho inválido:** use a descoberta de diretórios para selecionar um caminho existente no dispositivo. A descoberta funciona antes de abrir a sessão.
- **Uma sessão falha e as outras funcionam:** investigue o erro e as evidências nativas dessa sessão e mantenha o dispositivo compartilhado ativo.
- **Perda do transporte:** reconcilie os efeitos pendentes com os registros da operação original. Para reconectar à mesma sessão, a geração precisa ser a mesma e a sessão deve estar dentro dos prazos de inatividade e duração máxima. Reconectar não autoriza repetir alterações.
- **Arquivos desapareceram:** examine a política de ciclo de vida do Host. O fechamento normal do adaptador preserva o diretório de trabalho e os arquivos do workspace.
- **Conflito de lock no runtime:** atribua um diretório privado de runtime diferente a cada inicialização do daemon.

## Referências

- [Guia de provedores de ambientes](../environments/index.md)
- [Configuração do daemon](configuration.md)
- [Ciclo de vida de sessões e saídas](operations.md)
- [Cliente EIP em Python](python-client.md)
