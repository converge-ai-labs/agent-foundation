---
title: Superviser et dépanner
description: Exportez les métriques Prometheus et les traces OpenTelemetry de Service, reliez les identifiants de requête HTTP aux exécutions des workers et consultez l’utilisation et les coûts par espace de travail.
---

| Question                                                            | Où chercher                                                                  |
| ------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| Pourquoi une requête HTTP ou une exécution a-t-elle échoué ?        | [Diagnostiquer une requête ou une exécution](#troubleshoot-a-request-or-run) |
| Les workers ou les files d’attente accumulent-ils du retard ?       | [Métriques Prometheus](#metrics)                                             |
| Que s’est-il passé pendant une tentative d’exécution de l’agent ?   | [Traces](inspect-runs.md#traces) de la tentative                             |
| Combien de tokens ou de dollars ont été consommés ?                 | [Utilisation de l’espace de travail](#usage)                                 |
| Un sandbox manque-t-il de CPU, de mémoire vive ou d’espace disque ? | [Supervision des environnements](environment-monitoring.md)                  |

## Diagnostiquer une requête ou une exécution

1. Copiez `X-Request-Id` (`error.request_id`) dans la réponse et recherchez `request_id` dans les journaux de `control` (`Request finished`, `Run accepted`).
2. Suivez `run_id` dans les journaux de `control` et de `worker` (`Run accepted` → `Attempt claimed` → `Attempt ended` → `Run sealed`), puis consultez `GET /api/v1/runs/{run_id}`.
3. Si vous avez activé le traçage ([configuration des traces](configuration.md#logs-metrics-and-traces)), consultez `GET /api/v1/runs/{run_id}/attempts/{attempt_id}/trace`.
4. Si des webhooks ou des e-mails tardent à partir, recherchez `Outbox` (`outbox_id`, `kind`) dans les journaux et vérifiez la [capacité de la file d’envoi](operations.md#outbox-retention-and-capacity).

Dans `service.toml`, configurez la journalisation JSON sur la sortie standard (par défaut) ou la rotation des fichiers journaux (`telemetry.log_file`, `log_file_max_mb`, `log_file_backups`).

Dans votre système de traçage, `a13n.observation.metadata.agent_id` identifie l’agent auquel appartient l’exécution Service et `a13n.observation.metadata.agent_revision_id` identifie la révision publiée avec laquelle l’exécution a été acceptée. Les spans enfants intégrés à l’exécution conservent l’identifiant de son agent. Les exécutions enfants acceptées séparément portent leur propre identifiant d’agent source. Les exécutions basées sur un instantané dynamique conservent l’identifiant de l’agent source et omettent le champ de révision publiée. Les traces conservées avant l’ajout de ces attributs peuvent en être dépourvues ; les moyens de les consulter restent les mêmes.

## Métriques

Activez un endpoint Prometheus privé sur un port distinct de `server.port` et collectez les métriques sur **chaque réplique `control` et `worker`** (voir [`deploy/monitoring`](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/monitoring) pour les tableaux de bord Grafana et les alertes) :

```toml
[telemetry]
metrics_port = 9464
```

| Signal                                             | Principales métriques Prometheus                                                                                |
| -------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| Latence et erreurs HTTP                            | `http_server_request_duration_seconds` (`a13n_request_kind="api"`)                                              |
| Débit des exécutions                               | `a13n_runs_accepted_total`, `a13n_runs_sealed_total`                                                            |
| Saturation des workers                             | `a13n_worker_slots` (`free`/`busy`), `a13n_attempt_queue_wait_seconds`, `a13n_attempt_duration_seconds`         |
| Retard dans les files d’attente                    | `a13n_backlog_size`, `a13n_backlog_oldest_age_seconds` (fraîcheur des données : `a13n_backlog_updated_seconds`) |
| File d’envoi et tâches périodiques en arrière-plan | `a13n_outbox_deliveries_total`, `a13n_outbox_backlog_alert`, `a13n_outbox_dead`, `a13n_sweep_passes_total`      |

Les plugins d’application installés peuvent aussi [publier des métriques OpenTelemetry personnalisées](app-plugins.md#report-custom-metrics) sur le même endpoint.

### Capacité et état du temps réel

Définissez `worker.realtime_slots` pour chaque réplique `worker` (8 par défaut). Cette réserve de créneaux est indépendante de celle des tâches par lots. Gardez assez de créneaux libres pour les ouvertures d’appel prévues pendant les mises à jour progressives. La même section de configuration `[worker]` définit les limites d’admission de chaque espace de travail :

| Limite                    | Par défaut | Éléments comptabilisés                                                               |
| ------------------------- | ---------: | ------------------------------------------------------------------------------------ |
| `realtime_call_limit`     |         32 | Appels en temps réel acceptés ou en cours, sur WebSocket et WebRTC                   |
| `realtime_pcm_limit`      |          8 | Appels WebSocket acceptés ou en cours, dont le signal PCM peut transiter par Service |
| `realtime_accepted_limit` |         16 | Exécutions en temps réel acceptées, en attente d’un worker                           |
| `realtime_ticket_limit`   |        128 | Tickets de connexion en circulation et non expirés                                   |

Dimensionnez Redis pour un pool de clients réservé au temps réel pouvant atteindre 128 connexions par processus Service. Il comprend deux abonnements Pub/Sub partagés dès le démarrage du mode temps réel. À saturation, les opérations attendent une connexion pendant au plus `redis.timeout`. Ajoutez à votre budget de connexions les clients Redis ordinaires et tenez compte de toutes les répliques. Chaque appel utilise jusqu’à deux Streams Redis de contrôle, de 512 entrées chacun. Pour estimer la mémoire, tenez compte du nombre d’appels en période de pointe, de la taille habituelle et maximale des trames de contrôle, ainsi que des appels fermés dans les 40 dernières secondes, dont les Streams sont en cours d’expiration. Le PCM transite par Pub/Sub avec des tampons locaux de taille limitée dans chaque processus ; l’audio WebRTC passe directement au fournisseur. Testez en charge le nombre de connexions Redis et la consommation mémoire au niveau de concurrence que vous prévoyez.

| Métrique Prometheus                         | Utilisation                                                                                                                                                              |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `a13n_worker_realtime_slots`                | Créneaux temps réel libres et occupés (`state`) ; faites la somme sur tous les workers                                                                                   |
| `a13n_realtime_connections_active`          | WebSockets de signalisation ouverts par `transport`, y compris pour la signalisation WebRTC                                                                              |
| `a13n_realtime_handshakes_duration_seconds` | Délai entre l’acceptation et l’état `ready`, et résultats de la négociation (`transport`, `result`) ; utilisez `_count` pour les taux d’échec et de dépassement de délai |
| `a13n_realtime_calls_ended_total`           | Fermetures de connexions de signalisation par `transport` et `reason`                                                                                                    |
| `a13n_realtime_pcm_discontinuities_total`   | Interruptions PCM détectées par `direction` (`ingress` ou `egress`)                                                                                                      |
| `a13n_realtime_control_overflows_total`     | Trames de contrôle manquantes dans la séquence et débordements de la file par `side` (`control` ou `worker`)                                                             |
| `a13n_realtime_orphan_hangups_total`        | Tentatives de fermeture des appels WebRTC orphelins, par `result`                                                                                                        |

Commencez par le tableau de bord **Operations** et les alertes facultatives du temps réel dans les préréglages de capacité et d’exécution. Si les échecs de négociation augmentent, comparez les créneaux libres, les dépassements de délai de négociation et les débordements des files de contrôle avant d’augmenter la capacité. Suivez `abandoned` séparément : cette catégorie comprend les clients qui ferment leur socket à l’expiration de leur propre délai de démarrage. Des échecs persistants de fermeture des appels orphelins orientent le diagnostic vers la connectivité au fournisseur ou les identifiants utilisés pour le nettoyage.

## Utilisation

Consultez le total des tokens, les taux de mise en cache et les dépenses en USD dans Console sous **Insights → Usage** (les administrateurs de l’espace de travail peuvent filtrer par membre). Vous pouvez aussi interroger l’API sur un intervalle semi-ouvert `[start, end)` au format RFC 3339, d’au plus 366 jours :

```sh
curl --get "${A13N_SERVICE_URL%/}/api/v1/usage/overview" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  --data-urlencode "start=$START" \
  --data-urlencode "end=$END" \
  --data-urlencode "timezone=UTC"
```

Les répartitions paginées sont disponibles à `/api/v1/usage/agents`, `/api/v1/usage/models` et `/api/v1/usage/members` (rôle `admin` requis), et les récapitulatifs par exécution, fil ou session à `GET /api/v1/usage` ([examiner les exécutions](inspect-runs.md#usage)).

### Définir un budget récurrent

Dans **Insights → Usage → Budgets**, un administrateur d’espace de travail peut sélectionner **New budget**, choisir un espace de travail, un agent ou un compte de service, puis fixer une limite en USD ou en tokens. Choisissez une fréquence quotidienne ou mensuelle, un fuseau horaire et une heure de remise à zéro. Pour une fréquence mensuelle, choisissez un jour entre le premier et le vingt-huitième du mois.

Choisissez **Notify only** pour continuer à accepter des demandes une fois la limite atteinte, ou **Block and notify** pour bloquer toute nouvelle exécution dès que le total enregistré atteint la limite. Le seuil d’alerte anticipée est facultatif. Utilisez les [webhooks de budget](webhooks.md#budget-alerts) pour envoyer des notifications à un endpoint externe. Un budget en USD ne comptabilise que les coûts connus des modèles. Les requêtes sans tarif peuvent toujours s’exécuter et apparaissent à part dans la vue du budget.

Le budget affiche la date et l’heure exactes de la prochaine remise à zéro automatique dans votre fuseau horaire. Pour débloquer immédiatement les exécutions, augmentez la limite ou sélectionnez **Reset current period**. Une remise à zéro manuelle réinitialise le compteur, tout en conservant l’historique d’utilisation et l’heure de la prochaine remise à zéro. Des demandes acceptées simultanément peuvent faire dépasser la limite ; consultez la progression affichée pour connaître l’utilisation réelle.

L’API HTTP expose les budgets à `/api/v1/budgets`. Lisez l’`ETag` d’un budget avant d’envoyer une modification, une suppression ou une remise à zéro avec `If-Match`. Les administrateurs de l’espace de travail peuvent consulter les budgets des comptes de service et gérer tous les types de budgets.

<span id="bind-and-verify-an-environment"></span> <span id="system-information-and-resource-monitoring"></span>
