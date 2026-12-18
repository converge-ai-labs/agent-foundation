---
title: Exploiter les collecteurs de métriques d’environnement
description: Configurez des collecteurs de télémétrie remote write et OTLP pour les sandboxes gérés et les appareils Envd qui se connectent à Service.
---

Consultez cette référence d’exploitation après avoir vérifié un [premier graphique dans le cache local](environment-monitoring.md). Choisissez où collecter et conserver les échantillons, configurez un collecteur si nécessaire, puis vérifiez séparément l’ingestion et la couverture des requêtes. Les administrateurs d’espace de travail choisissent les sources de données ; les opérateurs du déploiement gèrent les processus des collecteurs et leurs identifiants.

## Choisir une source de données

Choisissez séparément le mode de collecte et le mode de conservation de l’historique. Un collecteur achemine les échantillons vers le stockage ; un backend de requêtes permet à Console de les lire.

| Collecte   | Cas d’usage                                                                                    | Configuration                                                                                                  |
| ---------- | ---------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `proxy`    | Vous voulez des graphiques temporaires ou des connexions entrantes établies par les appareils. | Service et Redis ; export OTLP sur HTTP et backend de requêtes facultatifs.                                    |
| `native`   | Une cible Envd gérée doit exporter directement ses métriques.                                  | Un récepteur OTLP ; ajoutez un backend de requêtes pour les graphiques.                                        |
| `pull`     | vmagent ou Alloy doit interroger les cibles.                                                   | Un collecteur configuré avec son pipeline d’acheminement ; ajoutez un backend de requêtes pour les graphiques. |
| `external` | Vous disposez déjà d’un système d’ingestion.                                                   | Un backend de requêtes accessible via l’API HTTP Prometheus.                                                   |

**Cache local** est la source proxy intégrée ; sa configuration est fixe. Les administrateurs d’espace de travail créent des sources personnalisées dans Console ou via `POST /api/v1/metrics-data-sources`. Par exemple, ce corps de requête configure un export natif et un endpoint de requêtes distinct :

```json
{
  "name": "Production metrics",
  "config": {
    "collection": "native",
    "export": {"endpoint": "https://ingest.example.com/v1/metrics", "protocol": "http/protobuf"},
    "query": {"endpoint": "https://metrics.example.com", "scope_labels": {"workspace_id": "ws_example"}}
  },
  "export_credentials": {"headers": {"Authorization": "Bearer <write-token>"}},
  "query_credentials": {"headers": {"Authorization": "Bearer <read-token>"}}
}
```

Remplacez les endpoints, libellés et jetons par ceux de votre backend, puis sélectionnez la source renvoyée dans la configuration de l’environnement. L’export natif sur HTTP attend l’URL complète des métriques ; sur gRPC, il attend l’origine du récepteur. L’export proxy prend en charge HTTP/protobuf. Pour les requêtes, indiquez l’URL de base de l’API, sans `/api/v1/query` ni `/api/v1/query_range`. Vérifiez la politique du déploiement concernant les endpoints, la chaîne de confiance TLS et l’accessibilité réseau de chaque destination.

Les identifiants sont chiffrés et accessibles en écriture seule ; les réponses indiquent seulement leur présence. Lors d’une mise à jour, omettez un identifiant pour le conserver, envoyez `null` pour l’effacer ou fournissez un objet pour le remplacer. Si vous changez une destination, remplacez ou effacez explicitement l’identifiant associé. Utilisez les [mises à jour conditionnelles](http.md#concurrency-control). Dissociez tous les environnements et appareils avant de supprimer une source.

Limitez côté backend les droits des identifiants de lecture aux données autorisées pour l’espace de travail. Les libellés de portée filtrent les requêtes intégrées ; les requêtes PromQL libres nécessitent des droits d’administration sur l’espace de travail et peuvent interroger des données au-delà de ces libellés. Les endpoints de supervision s’adressent aux utilisateurs et aux applications. Ils ne sont accessibles ni par les outils des agents ni par MCP. Les erreurs de requête du backend s’affichent directement dans l’interface, sans repli sur le cache local.

> [!WARNING]
> L’export natif transmet son identifiant d’écriture au processus cible. Les utilisateurs et les agents qui exécutent des commandes sur cette cible peuvent le lire et le réutiliser. Utilisez des identifiants en écriture seule, limités au récepteur, et n’accordez l’exécution à ces utilisateurs et agents que si vous leur faites confiance dans ce périmètre d’ingestion. Les libellés ne permettent pas d’authentifier l’origine des échantillons. Choisissez le mode pull ou proxy si les identifiants du récepteur doivent rester hors de la cible.

## Valider un préréglage du déploiement

Un opérateur peut proposer un préréglage de collecte pull et de requêtes à une liste explicite d’espaces de travail. Dans un espace autorisé, un administrateur peut créer une source à partir de ce préréglage :

1. Ouvrez **Ajouter une source de données** et vérifiez le collecteur et l’endpoint de requêtes préremplis.
2. Laissez **Utiliser les identifiants de requête du déploiement** sur **Non** ou choisissez **Oui** pour utiliser le jeton de lecture actuel du déploiement sur son endpoint d’origine. Le choix est réinitialisé si vous modifiez l’endpoint.
3. Sélectionnez **Enregistrer la source de données**, puis associez la source à un environnement. Le préréglage ne crée automatiquement ni la source ni l’environnement.

Si le chargement échoue, réessayez ou choisissez **Configurer manuellement**. Rouvrez le formulaire si les paramètres publics du préréglage ont changé. Lorsque vous héritez des identifiants, le serveur enregistre une copie chiffrée ; le jeton ne transite pas par le navigateur. Le renouvellement ultérieur du jeton du déploiement ou la suppression du préréglage ne modifie pas les sources déjà enregistrées. Remplacez donc leurs identifiants explicitement.

Les clients API appellent `GET /api/v1/metrics-data-sources/deployment-preset`, puis créent la source avec la valeur renvoyée de `deployment_preset_revision` et, si nécessaire, `use_deployment_query_credentials: true`. Choisissez entre l’héritage et des identifiants de requête explicites. La consultation du préréglage nécessite des droits d’administration et renvoie `null` si la supervision ou le collecteur n’est pas configuré, ou si l’espace de travail n’est pas autorisé. La liste d’autorisation détermine quels espaces de travail peuvent consulter le préréglage ; appliquez l’isolation des requêtes au niveau du backend de métriques.

Les opérateurs configurent le préréglage dans les [paramètres de Service](configuration.md#environment-monitoring) ou dans le [déploiement Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes#environment-monitoring-collectors).

## Configurer un collecteur facultatif

Cette section concerne la collecte en mode `pull`. Service écrit un fragment de configuration de collecte et demande son rechargement. Le pipeline existant du collecteur transmet les échantillons à votre stockage. Configurez séparément l’endpoint qui permet d’interroger l’historique.

Pour vmagent géré par Helm, activez `monitoring.vmagent.enabled` et configurez la destination remote write. Le chart fournit un processus d’écriture dédié, des fragments partagés protégés, un rechargement via l’interface de bouclage et une file de transfert persistante. Suivez les [instructions Helm sur le cycle de vie](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes#environment-monitoring-collectors) pour vider la file et retirer le collecteur. Le PVC est conservé après désactivation ou désinstallation. Isolez tout nœud inaccessible avant de forcer son remplacement.

Pour une installation vmagent ou Alloy externe :

1. Montez le même **répertoire** protégé dans Service et dans le collecteur. Les fichiers générés sont remplacés de façon atomique, ce qui exclut un montage limité à un seul fichier.
2. Utilisez des UID de processus compatibles pour que les deux processus puissent lire les fragments de mode 0600. Ces fragments contiennent les identifiants des écouteurs, qui autorisent aussi l’accès EIP.
3. Utilisez un stockage qui prend en charge les verrous consultatifs POSIX et le renommage atomique. Tout processus d’écriture de remplacement doit partager ce répertoire.
4. Définissez `writer = true` sur un seul processus `all` ou `control` par collecteur. Les autres réplicas de l’API déclarent le même collecteur avec `writer = false`.
5. Autorisez le collecteur à joindre les écouteurs HTTP des cibles et le processus d’écriture à joindre l’endpoint de rechargement protégé. Service ajoute `/-/reload` à l’origine configurée ou au préfixe de la passerelle. Renseignez les éventuels `headers` de rechargement dans les paramètres protégés de Service.

### vmagent

Dans le répertoire partagé, créez un fichier `a13n-managed.yml` contenant `[]` et attribuez-lui le mode 0600. Ajoutez son chemin côté collecteur à la configuration vmagent existante :

```yaml
scrape_config_files:
  - /etc/vmagent/a13n/a13n-managed.yml
```

Conservez vos tâches de collecte et votre réglage `-remoteWrite.url`. Configurez Service avec son propre chemin de montage :

```toml
[monitoring.collectors.vmagent]
directory = "/var/lib/a13n/vmagent"
endpoint = "http://vmagent:8429"
allow_http_reload = true
writer = true
```

Service remplace uniquement `a13n-managed.yml`, qui contient une liste de tâches de collecte, puis demande le rechargement. La configuration principale et les paramètres d’acheminement restent sous votre responsabilité.

### Grafana Alloy

Exécutez Alloy avec un répertoire de configuration qui contient votre récepteur et vos pipelines. S’il définit `prometheus.remote_write "metrics"`, configurez Service pour qu’il utilise ce récepteur :

```toml
[monitoring.collectors.alloy]
directory = "/var/lib/a13n/alloy"
endpoint = "http://alloy:12345"
allow_http_reload = true
receiver = "prometheus.remote_write.metrics.receiver"
writer = true
```

Montez le même répertoire dans Alloy. Service ne remplace que `a13n-managed.alloy` ; le récepteur nommé, la destination et les identifiants doivent déjà figurer dans vos propres fichiers de configuration. OpenTelemetry Collector et Prometheus Server peuvent faire partie des pipelines gérés par les opérateurs. Service ne fournit pas d’adaptateur qui génère leur configuration de collecte.

### Réconciliation et retrait

Créez une source dont la configuration est `{"collection":"pull","collector":"vmagent"}` ou `{"collection":"pull","collector":"alloy"}`, avec une configuration `query` distincte pour les graphiques. Associez-la à une cible HTTP prise en charge, puis vérifiez chaque étape :

| Vérification                                | Ce qu’elle confirme                                 | Étape suivante                                                                               |
| ------------------------------------------- | --------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `/api/v1/metrics-data-sources/capabilities` | Un collecteur est configuré.                        | Consultez l’état `/metrics/collector` de l’environnement.                                    |
| `reload_requested`                          | Le collecteur a accepté la demande de rechargement. | Vérifiez la configuration appliquée et le bon fonctionnement de la collecte côté collecteur. |
| Collecte réussie                            | Le collecteur peut lire la cible.                   | Vérifiez l’écriture dans le stockage et lancez une requête sur l’historique récent.          |

Par défaut, la réconciliation s’effectue toutes les 30 secondes et couvre jusqu’à 512 cibles par collecteur. `truncated: true` indique que d’autres cibles restent dans l’inventaire au-delà de la limite de parcours ou de cibles. Les cibles non prises en charge ou indisponibles sont ignorées et signalées. Les rechargements en échec sont relancés au passage suivant ; vmagent applique ses rechargements de manière asynchrone.

Pour retirer une cible, dissociez ou désactivez sa source pendant que le processus d’écriture est actif. Vérifiez ensuite que la prochaine réconciliation réussie supprime la tâche. Avant d’arrêter un processus d’écriture externe ou de désactiver la supervision, supprimez vous-même le fragment géré et rechargez le collecteur. L’arrêt du processus d’écriture laisse actives les tâches déjà chargées.

## Connecter un appareil en mode inverse

Enregistrez un appareil de supervision lorsqu’une cible Envd doit se connecter à Service. Cet enregistrement est indépendant d’un environnement d’exécution et ne crée ni montage ni cible d’exécution.

1. En tant qu’administrateur de l’espace de travail, créez l’enregistrement avec l’identité native attendue de l’appareil et une source proxy.
2. Enregistrez le jeton de rattachement, renvoyé une seule fois à la création. La lecture des métadonnées ne permet pas de le récupérer.
3. Activez l’échantillonnage Envd, puis configurez le transport inverse sur `/api/v1/devices/{device_id}/connect`, avec WSS, le sous-protocole `eip.v1` et le jeton de rattachement dans l’en-tête `Authorization` de type `Bearer`.
4. Sélectionnez l’appareil dans Console et vérifiez que les métriques sont récentes. Le réplica qui reçoit la connexion la gère et conserve l’historique temporaire. Les autres réplicas lui transmettent les requêtes autorisées.

Pour le développement uniquement, avec une connexion directe via l’interface de bouclage, `A13N_MONITORING__ALLOW_LOOPBACK_WS=true` autorise WS. Laissez cette option désactivée derrière un proxy inverse. Si le proxy termine TLS, configurez `server.trusted_proxies` pour que Service accepte l’en-tête de confiance indiquant un schéma sécurisé. Les connexions refusent les identifiants dans les paramètres d’URL, les en-têtes `Origin` envoyés par un navigateur et l’authentification par cookie seul.

Le renouvellement du jeton, la désactivation ou la dissociation de l’enregistrement, ou la perte de propriété ferment la connexion. Les appareils connectés en mode inverse ne peuvent pas utiliser le mode pull : ils n’exposent aucun endpoint HTTP accessible au collecteur. Pour les appareils utilisant le mode natif ou externe, l’ingestion est gérée par les opérateurs et l’historique peut être interrogé sans connexion inverse active.

## Interroger et dimensionner l’historique temporaire

Les requêtes typées sélectionnent une métrique et une période. `history = "configured"` interroge le backend sélectionné ou, à défaut, le tampon proxy. `history = "temporary"` sélectionne explicitement ce tampon. Pour construire une vue d’ensemble ou un inventaire, ajoutez `include_snapshot = true` pour obtenir le dernier instantané EIP.

| Historique du cache local                                                     | Rétention                            |
| ----------------------------------------------------------------------------- | ------------------------------------ |
| Jauges de la vue d’ensemble, agrégées par minute                              | 24 heures                            |
| Débits réseau par interface et débits d’E/S disque ou cgroup par périphérique | 1 heure, jusqu’à 64 sources par type |

Vérifiez la couverture et la troncature de chaque résultat. La réinitialisation d’un compteur ou le remplacement d’une source interrompt le calcul continu du débit ; les observations manquantes ou périmées laissent des lacunes. Les interfaces et les disques conservent chacun leur propre identité. L’historique de la pression sur les ressources et des systèmes de fichiers nécessite un backend externe.

La capacité du proxy est de 64 connexions par processus du plan de contrôle par défaut, avec un maximum configurable de 512. Lorsque l’inventaire est plein, l’historique numérique occupe moins de 2 Mio par connexion, hors surcoût des objets, des instantanés et de l’export. Dimensionnez la mémoire du processus avant d’augmenter la capacité. En cas d’indisponibilité de la base de données, l’historique et les connexions inverses existants peuvent être conservés pendant trois intervalles d’interrogation au maximum, tant que l’attribution de la responsabilité dans Redis reste valide. Les observations, les requêtes et l’export attendent la confirmation des droits en vigueur. Une panne plus longue ou une perte de propriété entraîne le retrait du cache.

Les requêtes externes sont limitées par défaut à huit requêtes simultanées, avec un délai de cinq secondes et une taille de réponse maximale de 4 Mio. Chaque requête est limitée à 200 séries, 90 jours et 11 000 points par série. Choisissez un pas adapté à la largeur du graphique. Les débits issus du backend externe utilisent des fenêtres PromQL de cinq minutes, tandis que le cache temporaire les calcule à partir d’observations consécutives ; les estimations peuvent donc différer. Consultez la [référence des paramètres](configuration-reference.md#monitoring) pour les limites et utilisez un stockage externe pour conserver l’historique ou superviser un parc plus important.
