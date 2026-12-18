---
title: Exploiter Service
description: Dimensionnez les rôles de contrôle et de worker, vérifiez leur disponibilité, suivez les consignes de mise à niveau propres à chaque version, sauvegardez l’état et réglez la distribution de la file d’envoi.
---

Passez `--config service.toml` **avant** chaque sous-commande `a13n-service`, en utilisant les stockages et les clés de chiffrement partagés du déploiement.

## Rôles des processus

| Rôle               | Responsabilités                                                                                                                               |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `all` (par défaut) | API, Console, tâches périodiques en arrière-plan, migration automatique et exécution des agents                                               |
| `control`          | API, Console, flux SSE et tâches périodiques en arrière-plan                                                                                  |
| `worker`           | Prend en charge et lance les tentatives d’exécution des agents via Harness (les seuls endpoints HTTP sont les sondes `/healthz` et `/readyz`) |

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

Sur chaque réplique, vérifiez `/healthz` (`200 ok`) et `/readyz` (`200 ready` ; `"degraded": ["redis"]` indique que Redis est inaccessible alors que la lecture des données persistantes dans PostgreSQL reste disponible). Prévoyez `worker.drain_seconds` + `tool_executions.shutdown_grace_seconds` + `finalization_seconds` dans le délai de grâce avant l’arrêt forcé par le superviseur.

## Sauvegardes

Avant une mise à niveau, sauvegardez ensemble les trois éléments suivants à partir d’un point de restauration cohérent (voir les [notes de mise à niveau](upgrade-notes.md)) :

1. **PostgreSQL :** comptes, ressources, enregistrements d’exécution et pointeurs vers les objets.
2. **Stockage objet :** points de contrôle, transcriptions, ressources et paquets de compétences.
3. **Clés de chiffrement (`encryption.key_file` ou trousseau de clés) :** nécessaires au déchiffrement des secrets des fournisseurs et des connexions.

## Migrations du schéma

Les rôles `all` et `control` exécutent la migration au démarrage (`database.auto_migrate = true`, sous verrou consultatif PostgreSQL). Le rôle `worker` n’exécute pas de migration. Si vous utilisez un Job dédié à la migration, définissez `database.auto_migrate = false` sur les répliques qui assurent le service, puis lancez :

```sh
a13n-service --config service.toml migrate
a13n-service --config service.toml migrate --check
```

### Déployer le mode temps réel avec des rôles séparés

1. Exécutez `a13n-service --config service.toml migrate` avec l’image cible et attendez la réussite du Job de migration.
2. Mettez toutes les répliques `worker` à jour avec l’image cible. Vérifiez qu’elles sont prêtes et qu’aucun ancien worker ne prend plus en charge de nouvelles exécutions avant de continuer.
3. Mettez à jour les répliques `control`, puis lancez un appel de test et vérifiez qu’il atteint l’état `ready` et se termine normalement.

Cet ordre empêche les nouvelles répliques de contrôle d’accepter des exécutions en temps réel que les anciens workers ne sauraient traiter. Un appel peut se terminer lorsque son worker termine les tâches en cours avant de s’arrêter. Les clients peuvent se reconnecter à son fil une fois l’exécution précédente clôturée. Voir [Capacité et métriques du temps réel](monitoring.md#realtime-capacity-and-health).

## Rétention et capacité de la file d’envoi

La file d’envoi persistante assure le traitement au moins une fois des webhooks, des e-mails et des nettoyages asynchrones. Réglez la rétention et le parallélisme des workers par type dans `service.toml` :

```toml
[outbox.by_kind.webhook]
delivered_retention_seconds = 604800

[outbox.by_kind.checkpoint_cleanup]
delivered_retention_seconds = 3600
parallel = 2
```

Déclenchez une alerte sur `a13n_outbox_backlog_alert == 1` et sur `a13n_outbox_dead == 1` pour l’ensemble des répliques `all` et `control`. Si vmagent ou Alloy collecte les métriques par interrogation, exécutez exactement une réplique avec `writer = true` par collecteur (voir [l’initialisation du collecteur](environment-collectors.md#bootstrap-an-optional-collector)).

## Référence CLI pour les opérateurs

| Commande (`a13n-service --config service.toml ...`)           | Utilisation                                                                                                                                        |
| ------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `bootstrap --email EMAIL [--password-stdin]`                  | Initialiser la première organisation, son espace de travail et son compte administrateur ([démarrage rapide](get-started.md))                      |
| `user disable --email EMAIL` / `user enable --email EMAIL`    | Suspendre ou réactiver un compte utilisateur ([gestion des comptes par les opérateurs](identity.md#operator-account-control))                      |
| `user reset-password --email EMAIL [--password-stdin]`        | Réinitialiser le mot de passe local d’un compte utilisateur actif ([gestion des comptes par les opérateurs](identity.md#operator-account-control)) |
| `migrate [--check]`                                           | Mettre à niveau ou vérifier le schéma de la base de données                                                                                        |
| `migrate-run-objects [--apply --backup-dir PATH] [--limit N]` | Convertir les anciens objets d’exécution pendant que toutes les répliques sont arrêtées                                                            |
| `run [--role all\|control\|worker]`                           | Démarrer un processus Service                                                                                                                      |

<span id="convert-legacy-run-objects"></span>
