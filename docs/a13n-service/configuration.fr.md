---
title: Configurer Service
description: Configurez PostgreSQL, Redis, le stockage objet S3, les trousseaux de clés de chiffrement, les règles de trafic sortant, les sandboxes Kubernetes et la télémétrie dans service.toml.
---

Pour configurer Service, raccordez les stockages partagés, fournissez des clés de chiffrement persistantes et démarrez les rôles `control` et `worker` (ou utilisez `--role all`). La [référence des paramètres](configuration-reference.md) recense tous les champs et leurs valeurs par défaut.

## Sources et ordre de priorité

Enregistrez les paramètres dans `service.toml` et passez `--config service.toml` **avant** la sous-commande (ou définissez `A13N_SETTINGS_FILE`). Pour remplacer un champ, utilisez `A13N_<SECTION>__<FIELD>` (par exemple, `A13N_WORKER__SLOTS=6`) ; pour les dictionnaires, les listes et les sections imbriquées, fournissez la valeur JSON complète (par exemple avec `A13N_AUTH__MAIL`).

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

Démarrez Service et vérifiez qu’il est prêt :

```sh
a13n-service --config service.toml run --role all
curl --fail --silent --show-error https://agents.example.com/readyz
```

Les administrateurs d’organisation peuvent consulter les annonces de versions stables et les avis de sécurité sous **Settings → Organization → General**. Pour un déploiement hors ligne, définissez `A13N_CONTROL__UPDATE_NOTICES_ENABLED=false` afin de désactiver les vérifications auprès de PyPI et de GitHub.

## Prérequis d’infrastructure

Tous les rôles (`control`, `worker`, `all`) doivent partager les mêmes instances PostgreSQL et Redis, le même stockage objet et les mêmes clés de chiffrement :

- **PostgreSQL (`database.url`) :** état persistant (`postgresql+psycopg://`) ; voir [Migrations du schéma](operations.md#schema-migrations).
- **Redis (`redis.url`) :** flux de sortie en direct, signaux de réveil, limites de débit et coordination de la supervision.
- **Stockage objet (`objects.*`) :** utilisez `backend = "local"` avec un `root` partagé sur un seul hôte, ou `backend = "s3"` sur plusieurs hôtes. Pour les fournisseurs comme Alibaba Cloud OSS, `addressing_style` accepte `"auto"`, `"path"` ou `"virtual"`. Si un stockage compatible S3 refuse les sommes de contrôle envoyées en fin de flux, définissez `AWS_REQUEST_CHECKSUM_CALCULATION=when_required`.
- **Clés de chiffrement (`encryption.*`) :** protection AES-GCM des identifiants, des jetons et des liens envoyés par e-mail qui sont conservés en stockage. Utilisez un fichier `encryption.key_file` partagé (permissions `0600`) ou un trousseau de clés explicite :

```sh
export A13N_ENCRYPTION__ACTIVE_KEY_ID=primary
export A13N_ENCRYPTION__KEYS="{\"primary\": \"$(openssl rand -base64 32)\"}"
```

Pour renouveler les clés, ajoutez un nouvel identifiant à `keys` et indiquez-le dans `active_key_id`. Gardez les anciennes clés pour déchiffrer les enregistrements existants.

## Serveur HTTP, identité et e-mail

- **Serveur HTTP (`[server]`) :** définissez `public_url` sur votre origine HTTPS externe et renseignez les adresses IP ou blocs CIDR des proxys inverses dans `trusted_proxies`. Si les rôles sont déployés séparément et que les workers joignent `control` via une adresse interne, utilisez `control_url`.
- <span id="identity-and-mail"></span>**Identité et e-mail (`[auth.mail]`) :** configurez SMTP et les clés de chiffrement pour envoyer les invitations, les liens de réinitialisation de mot de passe et les liens de changement d’adresse e-mail :

```toml
[encryption]
key_file = "/var/lib/a13n/encryption.key"

[auth.mail]
smtp_host = "smtp.example.com"
smtp_port = 587
smtp_security = "starttls"
sender = "agents@example.com"
```

## Requêtes sortantes

Pour connecter Service directement à un serveur privé Ollama, vLLM, Langfuse ou MCP, ou à un webhook privé, définissez `providers.private_network_access` sur `allow_local`. La valeur par défaut est `deny` et la variable d’environnement est `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS`.

Par défaut, Service exige HTTPS pour joindre les fournisseurs, les serveurs MCP et les destinations de webhooks. Au besoin, autorisez explicitement les origines HTTP internes de confiance :

```toml
[providers]
private_network_access = "allow_local"
http_origins = ["http://host.docker.internal:11434"]
```

Les adresses connues des services de métadonnées cloud restent bloquées en connexion directe. Les proxys, les charges Envd et les bacs à sable de navigateur appliquent leurs propres politiques réseau. Voir les [options réseau par exécution](execution-options.md#private-network-access).

Pour définir la liste des destinations autorisées pour une exécution, passez `options.configuration.allowed_hosts` (voir [Règles d’hôtes](../a13n-harness/context.md#host-rules-and-regular-expressions)).

### Proxys sortants

Définissez `http_proxy`, `https_proxy` et `no_proxy` sur chaque processus ou conteneur Service pour le trafic sortant vers les modèles, les serveurs MCP, les connecteurs, le Web et les webhooks. La vérification TLS reste active, sauf si vous définissez explicitement `A13N_OUTBOUND_TLS_VERIFY=false` pour un débogage local (voir [Vérification TLS des connexions sortantes](../a13n-harness/models.md#outbound-tls-verification)).

## Exécution

Chaque `worker` traite jusqu’à `worker.slots` tentatives simultanées (`128` par défaut, de `1` à `1024`). Réglez ensemble les limites associées dans `service.toml` :

- **Tentatives des workers et baux :** `worker.max_attempts`, `lease_seconds`, `authority_seconds`.
- **Délégation et boîte de réception :** `worker.child_depth`, `child_count`, `control.inbox_count`, `inbox_bytes`.
- **Exécutions d’outils conservées et arrêt progressif :** `tool_executions.max_active` (`64` par défaut), `shutdown_grace_seconds` (`300`) et `finalization_seconds` (`10`).
- **Appels en temps réel :** configurez sous `[worker]` les créneaux réservés et les limites d’admission par espace de travail (voir [Capacité du temps réel](monitoring.md#realtime-capacity-and-health)). Renseignez `control.realtime_ice_servers` pour indiquer des serveurs STUN ou TURN aux clients WebRTC (vide par défaut ; voir la [référence de configuration](configuration-reference.md#control)).
- **Plugins :** renseignez les fabriques de plugins Harness installées que vous souhaitez autoriser dans `plugins.keys`.

### Nouvelles tentatives de requêtes modèle

Pour les interruptions qui autorisent une relance, comme une surcharge temporaire du fournisseur, Service réessaie d’interroger le modèle au sein de la tentative en cours du worker. Le worker applique les mêmes paramètres aux agents principaux et aux sous-agents. Par défaut, il autorise huit essais consécutifs (l’essai initial et jusqu’à sept relances). Le premier délai est de 1 à 2 secondes, et les délais cumulés atteignent 91 à 182 secondes si les sept relances sont nécessaires. La durée des requêtes au modèle s’ajoute à ces délais.

Réglez le nombre d’essais et les délais dans `service.toml` :

```toml
[worker]
model_recovery_max_attempts = 8
model_recovery_backoff_initial_seconds = 2.0
model_recovery_backoff_max_seconds = 60.0
```

Pour remplacer un seul champ, définissez sa variable d’environnement, par exemple `A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS=10`. Pour réessayer sans attendre, définissez l’un des deux délais à `0`. Pour n’effectuer qu’un seul essai, définissez `model_recovery_max_attempts` à `1`. Si les deux délais sont strictement positifs, le délai initial ne doit pas dépasser le maximum. Consultez la [référence des paramètres](configuration-reference.md#worker) pour connaître les plages autorisées.

## Journaux, métriques et traces

Configurez `telemetry.log_level`, `log_format` (`json`), éventuellement la rotation d’un `log_file`, et un port `telemetry.metrics_port` distinct pour la collecte par Prometheus (voir la [supervision](monitoring.md#metrics)).

| `telemetry.trace_backend` | Paramètres requis                                         |
| ------------------------- | --------------------------------------------------------- |
| `none`                    | Valeur par défaut (traçage désactivé)                     |
| `langfuse` (Bearer)       | `trace_url`, `langfuse_project_id`, `langfuse_secret_key` |
| `langfuse` (HTTP Basic)   | `trace_url`, `langfuse_public_key`, `langfuse_secret_key` |
| `logfire`                 | `trace_url`, `logfire_write_token`, `logfire_read_token`  |

Choisissez une seule méthode d’authentification pour Langfuse. Service utilise les mêmes identifiants pour exporter et interroger les traces.

Vous pouvez préciser l’environnement de déploiement (`deployment.environment.name`) avec `telemetry.trace_environment` et la version publiée (`langfuse.release`) avec `telemetry.trace_release`. Chaque valeur peut contenir jusqu’à 256 caractères, dont au moins un caractère non blanc.

Définissez `telemetry.trace_content` (`none`, `standard` ou `full`) pour contrôler l’exportation des prompts et des données des outils.

L’exportation des traces utilise gzip et limite chaque requête OTLP/HTTP à 16 Mio de protobuf non compressé. Si votre système de traçage ou votre proxy impose une limite inférieure, définissez `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` sur un nombre d’octets plus petit. Les variables standard `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` et `OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` remplacent respectivement la compression des traces et le délai d’expiration par requête. À défaut, leurs équivalents génériques `OTEL_EXPORTER_OTLP_*` s’appliquent.

## Supervision des environnements

`monitoring.enabled` vaut `true` par défaut. Configurez les collecteurs qui interrogent les cibles sous `monitoring.collectors.vmagent` ou `.alloy` (voir [Initialisation du collecteur](environment-collectors.md#bootstrap-an-optional-collector)). Vous pouvez aussi publier un préréglage pour certains espaces de travail :

```toml
[monitoring.deployment_preset]
name = "Deployment metrics"
collector = "vmagent"
query_endpoint = "https://metrics.example.com"
workspace_ids = ["ws_example"]
```

## Environnements Kubernetes

Activez les Pods sandbox Kubernetes via Helm (`kubernetesEnvironments.enabled: true`, `namespace: agent-sandboxes`, `allowPlaintextEnvd: true` sur un réseau privé de confiance), ou déclarez les mêmes profils de cluster sur `control` et `worker` :

```toml title="service.toml"
[environments.kubernetes_clusters.in-cluster]
authentication = "in_cluster"
namespaces = ["agent-sandboxes"]
ownership_id = "production-service"
sandbox_service_account = "agent-sandbox"
allow_plaintext_envd = true
```

Pour accéder à des clusters `kind` locaux depuis l’extérieur de Kubernetes, utilisez `authentication = "kubeconfig"` avec `kubeconfig`, `context` et `allow_port_forward = true` (`kubectl` requis). Créez ensuite le fournisseur et le modèle d’environnement de l’espace de travail, comme indiqué dans [Sandboxes Kubernetes](environments.md#kubernetes-sandboxes).

## Navigateurs Kubernetes

Activez les Pods Chromium managés dans Helm (`kubernetesBrowsers.enabled: true`, `namespace: agent-browsers` sur Kubernetes 1.32 ou ultérieur, avec prise en charge de NetworkPolicy et PVC), puis configurez le fournisseur dans Console (voir le [guide des navigateurs](browsers.md#kubernetes)).

## Guides associés

- [Configurer le provisionnement des espaces de travail](workspace-provisioning.md)
- Déployer avec [Docker Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose) ou le [chart Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes)
