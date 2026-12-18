---
title: 'Por dentro do Envd: protocolo EIP, workers do sandbox e broker de saída'
sidebarTitle: Arquitetura em detalhes
description: Entenda como a13n-envd e EIP 0.5 separam mensagens de controle de frames binários, reproduzem operações, paginam a saída em disco, isolam processos e injetam segredos em HTTPS com roteamento pelo kernel.
---

O `a13n-envd` (daemon Rust) e o `a13n-envd-client` (cliente Python) operam arquivos, processos e interfaces gráficas via stdio, HTTPS e túneis WebSocket reversos. A arquitetura oferece reprodução determinística, isolamento pelo kernel e saída HTTPS sem expor segredos ao worker. Para configurar e usar o Envd, consulte [Limites de execução](isolation.md), [Rede de saída da sessão](egress.md) e a [referência do cliente Python](python-client.md).

## Dispositivos, sessões e os dois planos de EIP 0.5

No EIP, um **dispositivo** corresponde a um processo `a13n-envd` identificado por `device_id` e por uma `generation` que cresce a cada reinicialização. Esse processo multiplexa **sessões** independentes, identificadas por `session_id` e `owner_epoch`:

```mermaid
flowchart LR
    subgraph Client["a13n-envd-client (Python)"]
        Coord["RequestCoordinator<br/>Um leitor e admissão limitada"]
        Sess["EIPSession (eip_session + eip_owner_epoch)"]
    end

    subgraph Wire["Transporte (stdio / HTTPS / WS reverso)"]
        Control["ControlFrame: JSON-RPC 2.0"]
        Data["DataFrame: blocos binários brutos"]
    end

    subgraph Daemon["a13n-envd (Rust)"]
        Router["Roteador do dispositivo e registro de sessões"]
        Worker["Worker isolado da sessão<br/>(arquivos, shell, desktop)"]
        Spool["Buffer de saída em disco"]
    end

    Sess --> Coord --> Control & Data --> Router
    Router --> Worker --> Spool

    class Coord,Sess,Router,Worker a13n
    class Control,Data ext
    class Spool store
```

1. **Multiplexação em dois planos:** Mensagens `ControlFrame` carregam requisições e respostas JSON-RPC 2.0 de tamanho limitado, sem lotes. Leituras de arquivos grandes, uploads e capturas de tela passam por fluxos `DataFrame` de dados binários brutos. Isso evita o aumento de 33% do Base64 e grandes alocações de memória para JSON.
2. **Bloqueio de gerações e conexões antigas:** `session.open` verifica `expected_device_id` e `expected_generation` para que um daemon reiniciado rejeite tentativas de se conectar a um estado antigo. Uma reconexão com `session.attach` incrementa `owner_epoch` e bloqueia imediatamente pacotes atrasados da conexão substituída.

## Registro de operações e três classes de reprodução

Cada operação de uma sessão traz `EIPCallContext(operation_id, timeout_ms)`. O Envd calcula um hash de `(protocol, method, canonical_params)` para que clientes reconectados reconciliem de forma determinística as alterações que ainda estavam em andamento ou já haviam terminado. Há três contratos de reprodução:

| Classe de reprodução | Exemplos de métodos                                                                                                                | Comportamento do daemon quando recebe um `operation_id` duplicado                                                                                                                         |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ledger_external`    | `initialize`, `device.*`, `session.open`, `session.attach`, `session.close`, `egress.update`                                       | A reconciliação ocorre fora do registro da sessão, por comparação e troca (CAS) explícita de `generation`, `owner_epoch` ou `expected_revision`.                                          |
| `active_only`        | `file.read_text`, `file.list`, `file.search`, `process.wait`, `output.read`, `computer.observe`, `computer.a11y_*`                 | Deduplica chamadas em andamento (`operation_in_progress`) e atende a `operation.cancel`. Não guarda as páginas de respostas concluídas.                                                   |
| `terminal_evidence`  | `file.write_text`, `file.patch_text`, `shell.exec`, `process.start`, `process.kill`, `computer.click`, `computer.{ax,uia,atspi}_*` | Registra a chamada antes do envio e guarda o recibo com o resultado final ou o erro. O mesmo hash recupera o recibo salvo. Um hash diferente retorna `conflict` sem reexecutar a chamada. |

A saída padrão e a saída de erro dos comandos passam por buffers em disco, com limites gerenciados pelo daemon e independentes da conexão de rede. `EIPOutputReader` lê os bytes em páginas via `output.read` e verifica se os offsets são contíguos, os contadores de bytes crescem de forma monotônica e os prefixos de prévia permanecem imutáveis. Se encontrar evidências corrompidas, bloqueia a sessão com `EIPProtocolError`.

## Sandboxes multiplataforma e isolamento por microVM

Cada `session.open` prepara um `ExecutionBoundary` imutável dentro dos limites definidos na inicialização do daemon. O daemon informa esse limite de execução com um `policy_digest` determinístico em SHA-256:

| Backend (`boundary.backend`) | SO / modo                     | Mecanismo de isolamento e garantias de privilégios                                                                                                                                                                |
| ---------------------------- | ----------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `linux_bubblewrap`           | Linux `sandbox: restricted`   | Namespaces de montagem, PID e IPC expõem só os `grants` canônicos e um runtime mínimo somente leitura em `/usr`. O backend remove capabilities e define `no_new_privs` (`privilege_gain_blocked: true`).          |
| `linux_managed`              | Linux `egress: controlled`    | Clona o worker a partir de uma árvore de sistema com dados já ocultos, em namespaces privados de montagem, PID, IPC e rede. Mantém as restrições de `seccomp` e de capabilities mesmo depois de um `sudo` nativo. |
| `macos_seatbelt`             | macOS `sandbox: restricted`   | Aplica regras de caminhos canônicos via `sandbox-exec`. Requer que os caminhos ancestrais dos grants permaneçam estáveis (`privilege_gain_blocked: false`).                                                       |
| `windows_mxc`                | Windows `sandbox: restricted` | Usa os Process Security Environments nativos do Microsoft eXecution Container (MXC) e um objeto Job que encerra os processos ao fechar, mantendo estáveis os handles dos grants.                                  |
| `boxlite` / `microsandbox`   | Linux `isolation: {mode: vm}` | Inicia uma microVM Linux dedicada por sessão, com root `0:0` no sistema convidado. A microVM conversa com o daemon do host por RPC em loopback com um token de uso único.                                         |

No Linux, quando os comandos deixam de rodar como root e assumem um UID sem privilégios, o supervisor do Envd conserva a permissão de enviar os sinais necessários para encerrar e recolher todo o grupo de processos POSIX, mesmo que algum descendente tenha chamado `sudo`. No Windows, ao fechar uma sessão, o Envd espera que o objeto Job fique vazio antes de excluir o estado do worker.

## Broker de saída controlada fora do worker

Com `egress_mode: "controlled"` no Linux (6.1.2 ou superior, com `unshare`, `ip`, `nft`, `seccomp` e `pidfds`), as credenciais reais das APIs ficam exclusivamente no broker privilegiado, fora do worker:

```mermaid
sequenceDiagram
    participant Host as Cliente confiável
    participant Broker as Broker Envd como root (segredos e CA em memória)
    participant Worker as Worker da sessão (netns privado e FS mascarado)
    participant Upstream as Host HTTPS permitido (443)

    Host->>Broker: session.open (GH_TOKEN="<real-secret>", inject_hosts=["api.github.com"])
    Broker->>Broker: Oculta os caminhos .a13n/config/broker e cria o sentinela a13n_7d4e9c2a_GH_TOKEN
    Broker->>Worker: Inicia o worker com GH_TOKEN=a13n_7d4e9c2a_GH_TOKEN e o conjunto de CAs da sessão
    Worker->>Broker: curl https://api.github.com (roteamento transparente pelo kernel/nftables)
    Broker->>Broker: Rejeita IPs DNS privados, de loopback ou de metadados; verifica a lista de permissões e inject_hosts
    Broker->>Upstream: Requisição TLS na porta 443 com o valor real do cabeçalho Authorization
    Upstream-->>Broker: Cabeçalhos HTTP/1.1 e blocos do corpo da resposta
    Broker->>Broker: Oculta os bytes exatos do segredo, inclusive entre blocos
    Broker-->>Worker: Fluxo de resposta sanitizado
```

1. **Mascaramento antes da clonagem e runtime imutável:** Antes de aceitar qualquer sessão, o Envd copia os binários do broker e o material de CA para uma montagem privada. Ele oculta configurações do daemon, tokens de transporte e diretórios `.a13n` na árvore usada como modelo. Assim, mesmo processos root em `sandbox: disabled` não conseguem expor esse material renomeando diretórios ancestrais. `seccomp` impede o contorno por sockets `raw`, `packet`, `VSOCK` e `io_uring`.
2. **Substituição só nos cabeçalhos HTTPS e ocultação durante o streaming:** O kernel roteia o tráfego IPv4 do worker ao broker sem depender de `HTTP_PROXY`. A resolução DNS rejeita IPs privados, de loopback, link-local e de serviços de metadados da nuvem, e fixa o IP público validado. O broker substitui sentinelas apenas em **valores de cabeçalho** de requisições HTTPS na porta `443` que correspondem a `inject_hosts`. A porta 80 rejeita cabeçalhos com sentinelas. O broker examina cabeçalhos, corpos e trailers da resposta, inclusive nas fronteiras entre blocos, para ocultar segredos que tenham sido devolvidos literalmente.
3. **Rotação CAS sem interrupção (`egress.update`):** A rotação de um segredo com `expected_revision` atualiza o mapa em memória do broker e mantém **a mesma string sentinela**. Os processos que já estão rodando na sessão usam o token atualizado logo na próxima chamada HTTPS. Ao remover o segredo, o broker invalida a sentinela e passa a rejeitar cabeçalhos que a contenham.
