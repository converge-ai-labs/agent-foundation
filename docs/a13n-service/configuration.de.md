---
title: Service konfigurieren
description: Konfiguriere PostgreSQL, Redis, S3-Objektspeicher, Verschlüsselungsschlüssel, ausgehenden Netzwerkzugriff, Kubernetes-Sandboxes und Telemetrie in service.toml.
---

Verbinde Service mit den gemeinsamen Datenspeichern, stelle dauerhafte Verschlüsselungsschlüssel bereit und starte die Prozessrollen `control` und `worker` oder `--role all`. Alle Felder und Standardwerte findest du in der [Konfigurationsreferenz](configuration-reference.md).

## Quellen und Vorrang

Speichere die Einstellungen in `service.toml` und setze `--config service.toml` **vor** den Unterbefehl. Alternativ setzt du `A13N_SETTINGS_FILE`. Einzelne Felder überschreibst du mit `A13N_<SECTION>__<FIELD>`, etwa `A13N_WORKER__SLOTS=6`. Für Schlüssel-Wert-Zuordnungen, Listen und verschachtelte Abschnitte gibst du einen vollständigen JSON-Wert an, zum Beispiel für `A13N_AUTH__MAIL`.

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

Starte Service und prüfe die Betriebsbereitschaft:

```sh
a13n-service --config service.toml run --role all
curl --fail --silent --show-error https://agents.example.com/readyz
```

Organisationsadministratoren finden unter **Settings → Organization → General** Hinweise zu stabilen Releases und Sicherheitsupdates. Setze für den Offline-Betrieb `A13N_CONTROL__UPDATE_NOTICES_ENABLED=false`, um die Abfragen bei PyPI und GitHub zu deaktivieren.

## Erforderliche Infrastruktur

Alle Prozessrollen (`control`, `worker`, `all`) verwenden dieselben PostgreSQL-, Redis- und Objektspeicher sowie dieselben Verschlüsselungsschlüssel:

- **PostgreSQL (`database.url`):** Dauerhafter Zustand (`postgresql+psycopg://`); siehe [Schema-Migrationen](operations.md#schema-migrations).
- **Redis (`redis.url`):** Live-Ausgabestreams, Signale zum Aufwecken, Anfragelimits und Koordination der Überwachung.
- **Objektspeicher (`objects.*`):** Nutze auf einem einzelnen Host `backend = "local"` mit einem gemeinsamen `root`, über mehrere Hosts hinweg `backend = "s3"`. `addressing_style` erlaubt `"auto"`, `"path"` oder `"virtual"` für Anbieter wie Alibaba Cloud OSS. Wenn ein S3-kompatibler Speicher Prüfsummen im Trailer von Streams ablehnt, setze `AWS_REQUEST_CHECKSUM_CALCULATION=when_required`.
- **Verschlüsselungsschlüssel (`encryption.*`):** AES-GCM schützt gespeicherte Zugangsdaten, Tokens und E-Mail-Links. Verwende entweder eine gemeinsam genutzte Datei `encryption.key_file` (`0600`) oder einen expliziten Schlüsselbund:

```sh
export A13N_ENCRYPTION__ACTIVE_KEY_ID=primary
export A13N_ENCRYPTION__KEYS="{\"primary\": \"$(openssl rand -base64 32)\"}"
```

Für einen Schlüsselwechsel fügst du `keys` eine neue ID hinzu und wechselst `active_key_id`. Behalte die bisherigen Schlüssel, um vorhandene Datensätze weiter entschlüsseln zu können.

## HTTP-Server, Identität und E-Mail

- **HTTP-Server (`[server]`):** Setze `public_url` auf deinen externen HTTPS-Origin und trage die IP-Adressen oder CIDR-Bereiche der Reverse-Proxys in `trusted_proxies` ein. Wenn Worker bei getrennten Prozessrollen `control` über eine interne Adresse erreichen, verwende `control_url`.
- <span id="identity-and-mail"></span>**Identität und E-Mail (`[auth.mail]`):** Konfiguriere SMTP und Verschlüsselungsschlüssel, um Einladungen, Links zur Passwortzurücksetzung und Links zur Änderung der E-Mail-Adresse zu versenden:

```toml
[encryption]
key_file = "/var/lib/a13n/encryption.key"

[auth.mail]
smtp_host = "smtp.example.com"
smtp_port = 587
smtp_security = "starttls"
sender = "agents@example.com"
```

## Ausgehende Anfragen

Für direkte Verbindungen zu privaten Ollama-, vLLM-, Langfuse- oder MCP-Servern oder Webhooks setze `providers.private_network_access` auf `allow_local`. Der Standardwert ist `deny`; die Umgebungsvariable heißt `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS`.

Für Anbieter-, MCP- und Webhook-Ziele verlangt Service standardmäßig HTTPS. Erlaube vertrauenswürdige interne HTTP-Origins bei Bedarf ausdrücklich:

```toml
[providers]
private_network_access = "allow_local"
http_origins = ["http://host.docker.internal:11434"]
```

Bekannte Cloud-Metadatenadressen bleiben bei direkten Verbindungen gesperrt. Proxys, Envd-Workloads und Browser-Sandboxes setzen eigene Netzwerkregeln durch. Siehe [Netzwerkoptionen pro Run](execution-options.md#private-network-access).

Mit `options.configuration.allowed_hosts` kannst du für einen Run zulässige Ziele angeben (siehe [Host-Regeln](../a13n-harness/context.md#host-rules-and-regular-expressions)).

### Proxys für ausgehende Anfragen

Setze `http_proxy`, `https_proxy` und `no_proxy` für jeden Service-Prozess bzw. Container. Die Einstellungen gelten für ausgehende Anfragen an Modellanbieter, MCP-Server, Connectoren, Websites und Webhook-Endpunkte. Die TLS-Prüfung ist aktiv. Deaktiviere sie nur zur lokalen Fehlersuche ausdrücklich mit `A13N_OUTBOUND_TLS_VERIFY=false` (siehe [TLS-Prüfung für ausgehende Anfragen](../a13n-harness/models.md#outbound-tls-verification)).

## Ausführung

Jeder `worker` führt bis zu `worker.slots` Versuche parallel aus (Standard `128`, Bereich `1`–`1024`). Stimme die zugehörigen Limits in `service.toml` aufeinander ab:

- **Worker-Versuche und Leases:** `worker.max_attempts`, `lease_seconds`, `authority_seconds`.
- **Delegation und Inbox:** `worker.child_depth`, `child_count`, `control.inbox_count`, `inbox_bytes`.
- **Gespeicherte Tool-Ausführungen und geordnetes Herunterfahren:** `tool_executions.max_active` (Standard `64`), `shutdown_grace_seconds` (`300`) und `finalization_seconds` (`10`).
- **Echtzeitanrufe:** Konfiguriere eigene Worker-Slots und Limits für die Annahme im Workspace unter `[worker]` (siehe [Realtime-Kapazität](monitoring.md#realtime-capacity-and-health)). Über `control.realtime_ice_servers` gibst du WebRTC-Clients STUN- oder TURN-Server mit (standardmäßig leer; siehe [Konfigurationsreferenz](configuration-reference.md#control)).
- **Plugins:** Erlaube installierte Harness-Plugin-Factories über `plugins.keys`.

### Modellanfragen wiederholen

Service wiederholt geeignete fehlgeschlagene Modellanfragen, etwa bei einer vorübergehenden Überlastung beim Anbieter, innerhalb desselben Worker-Versuchs. Für primäre Agenten und Sub-Agenten gelten dieselben Einstellungen. Standardmäßig sind acht aufeinanderfolgende Versuche möglich: die erste Anfrage und bis zu sieben Wiederholungen. Vor der ersten Wiederholung liegen 1–2 Sekunden Wartezeit. Sind alle sieben Wiederholungen nötig, summiert sich die Wartezeit auf 91–182 Sekunden, zuzüglich der Dauer der Modellanfragen.

Passe die Zahl der Versuche und Wartezeiten in `service.toml` an:

```toml
[worker]
model_recovery_max_attempts = 8
model_recovery_backoff_initial_seconds = 2.0
model_recovery_backoff_max_seconds = 60.0
```

Um ein einzelnes Feld zu überschreiben, setze die zugehörige Umgebungsvariable, zum Beispiel `A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS=10`. Setze eine der Wartezeiten auf `0`, um ohne Pause zu wiederholen, oder setze `model_recovery_max_attempts` für genau einen Versuch auf `1`. Sind beide Wartezeiten größer als null, darf die anfängliche Wartezeit das Maximum nicht überschreiten. Die zulässigen Wertebereiche stehen in der [Konfigurationsreferenz](configuration-reference.md#worker).

## Logs, Metriken und Traces

Konfiguriere `telemetry.log_level`, `log_format` (`json`), optional eine rotierende Logdatei in `log_file` und einen separaten `telemetry.metrics_port` für Prometheus (siehe [Monitoring](monitoring.md#metrics)).

| `telemetry.trace_backend` | Erforderliche Einstellungen                               |
| ------------------------- | --------------------------------------------------------- |
| `none`                    | Standard (Tracing deaktiviert)                            |
| `langfuse` (Bearer)       | `trace_url`, `langfuse_project_id`, `langfuse_secret_key` |
| `langfuse` (HTTP Basic)   | `trace_url`, `langfuse_public_key`, `langfuse_secret_key` |
| `logfire`                 | `trace_url`, `logfire_write_token`, `logfire_read_token`  |

Wähle für Langfuse genau eine Authentifizierungsmethode. Service verwendet für den Export und die Abfrage von Traces dieselben Zugangsdaten.

Optional kannst du mit `telemetry.trace_environment` die Deployment-Umgebung (`deployment.environment.name`) und mit `telemetry.trace_release` das Release (`langfuse.release`) in den Traces angeben. Jeder Wert darf höchstens 256 Zeichen lang sein und muss mindestens ein Zeichen enthalten, das kein Leerraumzeichen ist.

Mit `telemetry.trace_content` (`none`, `standard` oder `full`) legst du fest, in welchem Umfang Prompts und Tool-Payloads exportiert werden.

Der Trace-Export verwendet gzip und begrenzt jede OTLP/HTTP-Anfrage auf 16 MiB unkomprimierte Protobuf-Daten. Wenn dein Backend oder Proxy weniger Daten pro Anfrage zulässt, setze `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` auf einen kleineren Byte-Wert. Die Standardvariablen `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` und `OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` überschreiben die Trace-Komprimierung und das Timeout pro Anfrage. Die entsprechenden allgemeinen Variablen `OTEL_EXPORTER_OTLP_*` dienen als Fallback.

## Ausführungsumgebungen überwachen

`monitoring.enabled` ist standardmäßig `true`. Konfiguriere Pull-Collectoren unter `monitoring.collectors.vmagent` oder `.alloy` (siehe [Collector einrichten](environment-collectors.md#bootstrap-an-optional-collector)). Veröffentliche bei Bedarf eine Voreinstellung für ausgewählte Workspaces:

```toml
[monitoring.deployment_preset]
name = "Deployment metrics"
collector = "vmagent"
query_endpoint = "https://metrics.example.com"
workspace_ids = ["ws_example"]
```

## Kubernetes-Ausführungsumgebungen

Aktiviere Sandbox-Pods für Kubernetes über Helm (`kubernetesEnvironments.enabled: true`, `namespace: agent-sandboxes`, `allowPlaintextEnvd: true` in einem vertrauenswürdigen privaten Netz). Alternativ hinterlegst du identische Clusterprofile in `control` und `worker`:

```toml title="service.toml"
[environments.kubernetes_clusters.in-cluster]
authentication = "in_cluster"
namespaces = ["agent-sandboxes"]
ownership_id = "production-service"
sandbox_service_account = "agent-sandbox"
allow_plaintext_envd = true
```

Wenn Service außerhalb von Kubernetes auf einen lokalen `kind`-Cluster zugreift, verwende `authentication = "kubeconfig"` mit `kubeconfig`, `context` und `allow_port_forward = true` (`kubectl` erforderlich). Erstelle anschließend den Workspace-Anbieter und die Vorlage wie unter [Kubernetes-Sandboxes](environments.md#kubernetes-sandboxes) beschrieben.

## Kubernetes-Browser

Aktiviere verwaltete Chromium-Pods in Helm (`kubernetesBrowsers.enabled: true`, `namespace: agent-browsers`, Kubernetes ab 1.32 mit Unterstützung für NetworkPolicy und PVCs). Konfiguriere anschließend den Anbieter in Console (siehe [Kubernetes-Browser einrichten](browsers.md#kubernetes)).

## Weiterführende Anleitungen

- [Workspace-Provisionierung konfigurieren](workspace-provisioning.md)
- Bereitstellung mit [Docker Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose) oder dem [Helm-Chart](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes)
