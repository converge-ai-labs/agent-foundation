---
title: Configurar o Service
description: Configure PostgreSQL, Redis, armazenamento de objetos S3, anéis de chaves de criptografia, políticas de rede de saída, sandboxes Kubernetes e telemetria no service.toml.
---

Configure o Service conectando seus armazenamentos de suporte compartilhados, fornecendo chaves de criptografia persistentes e iniciando os papéis `control` e `worker` (ou `--role all`). Consulte a [referência de configurações](configuration-reference.md) para ver todos os campos e valores padrão.

## Origens e precedência

Salve as configurações em `service.toml` e passe `--config service.toml` **antes** do subcomando (ou defina `A13N_SETTINGS_FILE`). Sobrescreva campos individuais com `A13N_<SECTION>__<FIELD>` (por exemplo, `A13N_WORKER__SLOTS=6`); mapas, listas e seções aninhadas aceitam um valor JSON completo (como `A13N_AUTH__MAIL`).

```toml
[server]
host = "0.0.0.0"
port = 8000
public_url = "https://agents.example.com"
trusted_proxies = ["10.0.0.0/8"]

[database]
url = "postgresql+psycopg://a13n_service@db.internal:5432/a13n_service"

[redis]
url = "redis://redis.internal:6379/0"

[objects]
backend = "s3"
bucket = "a13n-service-objects"
region = "us-east-1"

[providers]
return_urls = ["https://agents.example.com/connections/callback"]

[telemetry]
log_format = "json"
```

Inicie o serviço e verifique a prontidão:

```sh
a13n-service --config service.toml run --role all
curl --fail --silent --show-error https://agents.example.com/readyz
```

Administradores da organização podem visualizar avisos de versões estáveis e de segurança em **Configurações → Organização → Geral**. Em implantações offline, defina `A13N_CONTROL__UPDATE_NOTICES_ENABLED=false` para desativar as verificações no PyPI e no GitHub.

## Infraestrutura obrigatória

Todos os papéis (`control`, `worker`, `all`) devem compartilhar o mesmo PostgreSQL, Redis, armazenamento de objetos e chaves de criptografia:

- **PostgreSQL (`database.url`):** Estado durável (`postgresql+psycopg://`); consulte [migrações de esquema](operations.md#schema-migrations).
- **Redis (`redis.url`):** Streams de saída ao vivo, despertares (wakeups), limites de taxa (rate limits) e coordenação de monitoramento.
- **Armazenamento de objetos (`objects.*`):** Use `backend = "local"` com um `root` compartilhado em configurações de host único, ou `backend = "s3"` entre múltiplos hosts (`addressing_style` suporta `"auto"`, `"path"` ou `"virtual"` para provedores como Alibaba Cloud OSS; defina `AWS_REQUEST_CHECKSUM_CALCULATION=when_required` caso um armazenamento compatível com S3 rejeite trailers de checksum em streaming).
- **Chaves de criptografia (`encryption.*`):** Proteção AES-GCM para credenciais armazenadas, tokens e links de e-mail. Use um `encryption.key_file` compartilhado (`0600`) ou um anel de chaves explícito:

```sh
export A13N_ENCRYPTION__ACTIVE_KEY_ID=primary
export A13N_ENCRYPTION__KEYS="{\"primary\": \"$(openssl rand -base64 32)\"}"
```

Para rotacionar chaves, adicione um novo ID em `keys` e altere `active_key_id`, mantendo as chaves antigas para descriptografar registros existentes.

## Servidor HTTP, identidade e e-mail

- **Servidor HTTP (`[server]`):** Defina `public_url` com a origem HTTPS externa e liste os IPs/CIDRs dos proxies reversos em `trusted_proxies`. Use `control_url` em implantações separadas quando os workers acessarem o `control` por um endereço interno.
- <span id="identity-and-mail"></span>**Identidade e e-mail (`[auth.mail]`):** Configure SMTP junto com as chaves de criptografia para enviar convites, redefinições de senha e links de alteração de e-mail:

```toml
[encryption]
key_file = "/var/lib/a13n/encryption.key"

[auth.mail]
smtp_host = "smtp.example.com"
smtp_port = 587
smtp_security = "starttls"
sender = "agents@example.com"
```

## Requisições de saída

Para conectar o Service diretamente a um servidor privado de Ollama, vLLM, Langfuse ou MCP, ou a um webhook privado, defina `providers.private_network_access` como `allow_local`. O padrão é `deny`; a variável de ambiente é `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS`.

O Service exige HTTPS por padrão para destinos de provedores, MCP e webhooks. Libere explicitamente origens HTTP internas confiáveis quando necessário:

```toml
[providers]
private_network_access = "allow_local"
http_origins = ["http://host.docker.internal:11434"]
```

Endereços conhecidos de metadados de nuvem continuam bloqueados em conexões diretas. Proxies, cargas de trabalho do Envd e sandboxes de navegador aplicam suas próprias políticas de rede. Consulte as [opções de rede por execução](execution-options.md#private-network-access).

Listas de permissão de destino por execução podem ser passadas em `options.configuration.allowed_hosts` (consulte [regras de host](../a13n-harness/context.md#host-rules-and-regular-expressions)).

### Proxies de saída

Defina `http_proxy`, `https_proxy` e `no_proxy` em cada processo/contêiner do Service para o tráfego de saída de modelos, MCP, conectores, web e webhooks. A verificação TLS permanece ativada a menos que `A13N_OUTBOUND_TLS_VERIFY=false` seja definido explicitamente para depuração local (consulte [verificação TLS de saída](../a13n-harness/models.md#outbound-tls-verification)).

## Execução

Cada `worker` executa até `worker.slots` tentativas simultâneas (padrão `128`, intervalo `1`–`1024`). Ajuste os limites relacionados em conjunto no `service.toml`:

- **Tentativas e leases do worker:** `worker.max_attempts`, `lease_seconds`, `authority_seconds`.
- **Delegação e caixa de entrada:** `worker.child_depth`, `child_count`, `control.inbox_count`, `inbox_bytes`.
- **Ferramentas retidas e encerramento gradual:** `tool_executions.max_active` (padrão `64`), `shutdown_grace_seconds` (`300`) e `finalization_seconds` (`10`).
- **Chamadas em tempo real (Realtime):** Configure slots dedicados de worker e limites de admissão por workspace em `[worker]` (consulte [Capacidade Realtime](monitoring.md#realtime-capacity-and-health)). Defina `control.realtime_ice_servers` para fornecer servidores STUN ou TURN aos clientes WebRTC (padrão: vazio; consulte a [referência de configuração](configuration-reference.md#control)).
- **Plugins:** Libere fábricas de plugins do Harness instaladas por meio de `plugins.keys`.

### Novas tentativas de modelo

O Service refaz tentativas elegíveis após interrupções de modelo, como sobrecarga temporária no provedor upstream, dentro da tentativa atual do worker. O worker aplica as mesmas configurações para agentes principais e subagentes. Por padrão, permite oito tentativas consecutivas (a tentativa inicial mais até sete novas tentativas), com atraso inicial de 1–2 segundos e backoff total de 91–182 segundos caso todas as sete novas tentativas sejam necessárias. O tempo gasto nas requisições ao modelo é somado à parte.

Ajuste o orçamento de novas tentativas e os atrasos no `service.toml`:

```toml
[worker]
model_recovery_max_attempts = 8
model_recovery_backoff_initial_seconds = 2.0
model_recovery_backoff_max_seconds = 60.0
```

Para sobrescrever um único campo, defina sua variável de ambiente, por exemplo `A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS=10`. Defina qualquer atraso como `0` para tentar novamente sem espera, ou defina `model_recovery_max_attempts` como `1` para uma única tentativa. Quando ambos os atrasos são positivos, o atraso inicial deve ser menor ou igual ao máximo. Consulte a [referência de configurações](configuration-reference.md#worker) para os intervalos permitidos.

## Logs, métricas e traces

Configure `telemetry.log_level`, `log_format` (`json`), `log_file` opcional com rotação e uma `telemetry.metrics_port` dedicada para coleta pelo Prometheus (consulte [monitoramento](monitoring.md#metrics)).

| `telemetry.trace_backend` | Configurações obrigatórias                                |
| ------------------------- | --------------------------------------------------------- |
| `none`                    | Padrão (rastreamento desativado)                          |
| `langfuse` (Bearer)       | `trace_url`, `langfuse_project_id`, `langfuse_secret_key` |
| `langfuse` (HTTP Basic)   | `trace_url`, `langfuse_public_key`, `langfuse_secret_key` |
| `logfire`                 | `trace_url`, `logfire_write_token`, `logfire_read_token`  |

Escolha apenas um método de autenticação para o Langfuse. O Service usa as mesmas credenciais para exportar e consultar traces.

Se quiser, use `telemetry.trace_environment` para identificar o ambiente de implantação (`deployment.environment.name`) e `telemetry.trace_release` para identificar a versão publicada (`langfuse.release`) nos traces. Cada valor aceita até 256 caracteres e deve conter pelo menos um caractere que não seja um espaço em branco.

Defina `telemetry.trace_content` (`none`, `standard` ou `full`) para controlar a exportação de payloads de prompts e ferramentas.

A exportação de traces usa gzip e limita cada requisição OTLP/HTTP a 16 MiB de protobuf não comprimido. Defina `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` com um valor menor em bytes se o seu backend ou proxy exigir. As variáveis padrão `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` e `OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` sobrescrevem a compressão de traces e o timeout por requisição; suas contrapartes genéricas `OTEL_EXPORTER_OTLP_*` servem como fallback.

## Monitoramento de ambientes

`monitoring.enabled` vem ativado (`true`) por padrão. Configure coletores pull em `monitoring.collectors.vmagent` ou `.alloy` (consulte [inicialização de coletor](environment-collectors.md#bootstrap-an-optional-collector)) e, opcionalmente, publique um preset para workspaces selecionados:

```toml
[monitoring.deployment_preset]
name = "Deployment metrics"
collector = "vmagent"
query_endpoint = "https://metrics.example.com"
workspace_ids = ["ws_example"]
```

## Ambientes Kubernetes

Ative Pods de sandbox Kubernetes via Helm (`kubernetesEnvironments.enabled: true`, `namespace: agent-sandboxes`, `allowPlaintextEnvd: true` em uma rede privada confiável) ou declare perfis de cluster idênticos tanto no `control` quanto no `worker`:

```toml title="service.toml"
[environments.kubernetes_clusters.in-cluster]
authentication = "in_cluster"
namespaces = ["agent-sandboxes"]
ownership_id = "production-service"
sandbox_service_account = "agent-sandbox"
allow_plaintext_envd = true
```

Para clusters `kind` locais fora do Kubernetes, use `authentication = "kubeconfig"` com `kubeconfig`, `context` e `allow_port_forward = true` (`kubectl` obrigatório). Em seguida, crie o provedor de workspace e o template conforme descrito em [sandboxes Kubernetes](environments.md#kubernetes-sandboxes).

## Navegadores no Kubernetes

Ative Pods Chromium gerenciados no Helm (`kubernetesBrowsers.enabled: true`, `namespace: agent-browsers` no Kubernetes 1.32+ com suporte a NetworkPolicy e PVC) e depois configure o provedor no Console ([guia de navegadores](browsers.md#kubernetes)).

## Guias relacionados

- [Configurar provisionamento de workspaces](workspace-provisioning.md)
- Implantações com [Docker Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose) e [Helm chart](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes)
