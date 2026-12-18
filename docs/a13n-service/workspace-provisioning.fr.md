---
title: Configurer le provisionnement des espaces de travail
description: Configurez Service pour créer automatiquement les fournisseurs d’environnements et les modèles Local et Docker par défaut pour les nouveaux espaces de travail.
---

Utilisez cette configuration de déploiement pour créer les ressources d’exécution Local ou Docker par défaut dans les espaces de travail. Le provisionnement automatique s’effectue uniquement avec le rôle `all`. Si vous déployez séparément le plan de contrôle et les workers, configurez ces ressources explicitement. Avant d’activer le provisionnement Docker, configurez l’accès au moteur, puis testez une instance une fois les ressources créées.

## Provisionnement des espaces de travail

Seul le rôle `all` crée automatiquement les fournisseurs et les modèles Local ou Docker. Les paramètres génériques désactivent les deux options par défaut. La configuration Compose fournie avec accès au socket active Docker et laisse Local désactivé. Dans un déploiement où le plan de contrôle et les workers sont séparés, configurez les ressources d’exécution explicitement.

Pour initialiser Docker, donnez au processus Service accès au moteur voulu via `environments.docker_host` ou les variables d’environnement Docker du processus. L’installation de la CLI ne suffit pas à donner accès au moteur. Activez ensuite le provisionnement :

```toml
[provisioning.docker]
enabled = true
```

Le modèle par défaut utilise l’image de sandbox validée par Service et `pull_policy = "if_missing"`. À la création de l’espace de travail, le provisionnement enregistre le fournisseur par défaut et les métadonnées du modèle. Le lancement d’une instance d’environnement télécharge l’image si nécessaire et démarre le conteneur. Les modifications ultérieures des paramètres ne remplacent pas les modèles existants : modifiez-les dans Console ou via l’API. Les instances existantes conservent leur image.

Pour utiliser une image construite localement depuis une copie du dépôt :

1. Exécutez `make image-sandbox` à la racine du dépôt.
2. Enregistrez cette surcharge sous `compose.local.yaml` à la racine :

```yaml
services:
  service:
    environment:
      A13N_PROVISIONING__DOCKER: '{"enabled":true,"image":"a13n-sandbox:local","pull_policy":"never"}'
```

3. Démarrez la pile avec les deux fichiers :

```sh
docker compose -f deploy/docker/compose/a13n-service.yaml -f compose.local.yaml up -d --wait
```

Pour un déploiement configuré directement en TOML, ajoutez les mêmes champs `image` et `pull_policy` à `[provisioning.docker]`. Utilisez `if_missing` pour les images issues d’un registre. Une surcharge par variable d’environnement remplace l’objet JSON complet. L’ancien raccourci `A13N_DOCKER_ENVIRONMENT_IMAGE` n’est plus pris en compte.

Réservez l’exécution Local aux déploiements de développement et indiquez un répertoire racine absolu pour l’activer :

```toml
[provisioning.local]
enabled = true
root = "/srv/a13n/environments"
```

Local exécute les commandes directement sur l’hôte du worker, sans isolation. Sa désactivation conserve les répertoires et les ressources, mais empêche les exécutions ultérieures avec Local. La désactivation du provisionnement Docker laisse les fournisseurs Docker configurés manuellement utilisables. Consultez le [provisionnement des espaces de travail](environments.md#workspace-provisioning) pour les règles de nouvelle tentative et de propriété des ressources.
