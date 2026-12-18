---
title: Tráfego de saída da sessão
description: Restrinja os domínios de saída por sessão no Envd e injete credenciais HTTPS com rotação via proxy egress local, sem expor segredos.
---

Com o controle de rede de saída, uma sessão Linux acessa destinos aprovados, enquanto os ambientes dos comandos recebem apenas valores opacos que representam as credenciais, chamados sentinelas. Fora do worker, o broker do Envd verifica os destinos, injeta os segredos reais nos cabeçalhos das requisições HTTPS autorizadas na porta `443` e oculta as ocorrências exatas desses segredos nas respostas.

Habilite o controle de saída no daemon com `A13N_ENVD_EGRESS_MODE=controlled`, `--egress-mode controlled` ou pela configuração JSON. Use um ambiente Linux 6.1.2 ou superior com permissões de root para namespaces, `seccomp`, `pidfds`, `/usr/bin/unshare`, `/usr/sbin/ip`, `/usr/sbin/nft` e `/usr/bin/ldd`. A [imagem de sandbox](sandbox.md) já inclui esses componentes:

```json
{
  "full_control": true,
  "default_working_directory": "/workspace",
  "egress": {"mode": "controlled"}
}
```

## Abrir uma sessão com controle de saída e injetar credenciais

Passe `egress_mode: "controlled"` e uma política explícita em `egress` ao chamar `session.open`:

```json
{
  "expected_device_id": "device-example",
  "expected_generation": 123,
  "required_methods": [],
  "configuration": {
    "working_directory": "/workspace",
    "egress_mode": "controlled",
    "egress": {
      "destinations": {"mode": "allowlist", "hosts": ["api.github.com"]},
      "secrets": [
        {
          "env": "GH_TOKEN",
          "value": "<real token supplied by the trusted caller>",
          "inject_hosts": ["api.github.com"]
        }
      ]
    }
  }
}
```

Os comandos recebem uma sentinela em `$GH_TOKEN` (`{"env": "GH_TOKEN", "sentinel": "a13n_...", "inject_hosts": ["api.github.com"]}`). O kernel encaminha todo o tráfego pelo broker, sem exigir variáveis `HTTP_PROXY`:

```bash
curl https://api.github.com/user -H "Authorization: Bearer $GH_TOKEN"
# Under sudo, preserve Session CA bundle variables if needed:
sudo --preserve-env=SSL_CERT_FILE,CURL_CA_BUNDLE curl https://api.github.com/
```

```mermaid
flowchart TB
    Caller["Chamador confiável"] -->|"session.open com os valores secretos"| Envd["Envd"]
    subgraph Session["Sessão com controle de saída"]
        Command["Comando: GH_TOKEN contém a sentinela"]
    end
    Envd --> Command
    Command -->|"Todo o tráfego passa pelo kernel"| Broker["Broker do Envd"]
    Broker -->|"Host permitido: segredo real no cabeçalho HTTPS"| Upstream["api.github.com"]
    Broker -->|"Destino fora da lista ou endereço não público"| Refused["Bloqueado"]
```

O Envd define `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE` e `NODE_EXTRA_CA_CERTS` para apontar para um conjunto que reúne os certificados de CA do sistema e da sessão. O tráfego HTTPS interceptado na porta `443` aceita HTTP/1.1. Na porta `80`, o broker rejeita cabeçalhos com sentinelas e não injeta segredos.

## Políticas de destino e rotação sem interrupção

| Política de `destinations`                           | Comportamento do tráfego de saída                                                                                                                        |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `{"mode": "public"}`                                 | Permite nomes DNS públicos. `inject_hosts` continua restringindo os destinos que recebem segredos.                                                       |
| `{"mode": "allowlist", "hosts": []}`                 | Bloqueia todo o acesso à rede externa.                                                                                                                   |
| `{"mode": "allowlist", "hosts": ["api.github.com"]}` | Permite apenas os nomes DNS exatos ou IPs públicos da lista. Não aceita curingas e sempre bloqueia IPs privados, de loopback e de serviços de metadados. |

Use `egress.update` para rotacionar segredos ou atualizar os hosts permitidos de forma atômica, sem reiniciar a sessão. A rotação mantém a sentinela existente, então os processos em execução usam a nova credencial na próxima requisição HTTPS:

```json
{
  "jsonrpc": "2.0",
  "id": 7,
  "eip_session": "session-example",
  "method": "egress.update",
  "params": {
    "expected_revision": 1,
    "destinations": {"mode": "allowlist", "hosts": ["api.github.com", "example.com"]},
    "set_secrets": [
      {"env": "GH_TOKEN", "value": "<replacement token>", "inject_hosts": ["api.github.com"]}
    ],
    "remove_secrets": []
  }
}
```

## Arquivos, sockets e ciclo de vida

Comandos e operações com arquivos compartilham um worker dedicado. As configurações do daemon, as credenciais de transporte e o estado do broker são ocultados antes da clonagem. Tanto `sandbox.mode: disabled` (com `sudo` nativo) quanto `sandbox.mode: restricted` bloqueiam escapes via namespaces e montagens, sockets de pacotes brutos, capacidades de administração de rede e tentativas de contornar os controles via `io_uring`. Use o controle de saída em sandboxes descartáveis, sem daemons privilegiados de terceiros nem sockets do Docker ou de proxy montados. Ao encerrar a sessão ou quando ela expira, o Envd desativa a rede do worker e apaga os segredos da memória.

## Verificar uma imagem de sandbox

Valide imagens personalizadas de sandbox Linux em um contêiner descartável com as suítes de integração EIP do repositório. Consulte o [Histórico de validação na nuvem](egress-validation.md) para ver os registros de testes anteriores com provedores:

```bash
python3 crates/a13n-envd/tests/egress_linux.py /path/to/a13n-envd
python3 crates/a13n-envd/tests/execution_linux.py /path/to/a13n-envd --controlled
```
