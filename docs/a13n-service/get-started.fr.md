---
title: Auto-héberger Service avec Docker Compose
sidebarTitle: Démarrage rapide
description: Déployez Service en local avec Docker Compose, initialisez le compte administrateur, connectez un fournisseur de modèles et exécutez votre premier agent dans Console.
---

Partez d’un répertoire vide et lancez une conversation avec un agent dans Console. Prévoyez Docker avec Docker Compose, `curl` et une clé API de votre fournisseur de modèles. La stack utilise des images déjà publiées : Python, Node.js et la compilation depuis les sources ne sont pas nécessaires. Les appels au modèle utilisent votre compte fournisseur et peuvent vous être facturés.

Si vous avez déjà accès à Service, passez à [Utiliser Console](use-platform.md) ou [Connecter votre application](connect-application.md).

## Démarrer avec Docker Compose

Exécutez ces commandes dans un terminal. Elles créent un répertoire, téléchargent le fichier Compose et attendent que la stack soit prête :

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

La réponse de la sonde doit contenir `"status":"ready"`. Ouvrez <http://127.0.0.1:8080> pour accéder à Console. Si le démarrage échoue, consultez [Dépannage](#troubleshooting) avant de poursuivre.

Cette stack lance Service, Console, PostgreSQL et Redis. Elle publie le port uniquement sur l’adresse de boucle locale ci-dessus et monte le socket Docker de l’hôte, ce qui donne à Service les droits d’accès au moteur Docker de l’hôte. Si ce moteur est accessible, Service prépare un fournisseur Docker et un modèle d’environnement `Linux Sandbox` dans chaque espace de travail. Votre première conversation utilise uniquement le modèle : elle se déroule sans sandbox.

Le [fichier Compose source](https://github.com/converge-ai-labs/agent-foundation/blob/main/deploy/docker/compose/a13n-service.yaml) sélectionne l’image publiée `latest`. Les fichiers fournis avec une version publiée épinglent l’image à cette version. Depuis une copie du dépôt, `make compose-up` démarre la même stack et affiche l’URL de Console.

## Créer votre compte administrateur

1. Ouvrez Console et inscrivez-vous avec votre adresse e-mail et un mot de passe d’au moins **8 caractères**. Aucun compte administrateur n’est créé par défaut.
2. Une fois la connexion automatique établie, continuez dans l’organisation et l’espace de travail qui viennent d’être créés.
3. Conservez ces identifiants pour les prochaines connexions. Les redémarrages préservent votre compte et vos données. Les autres utilisateurs rejoignent l’organisation sur [invitation](identity.md#invitations).

La première personne à s’inscrire devient administratrice. Pendant cette étape, gardez la stack locale accessible uniquement sur l’adresse de boucle locale. Pour un déploiement que d’autres personnes pourraient joindre avant votre première connexion à Console, [initialisez-le avec la commande d’administration](#initialize-a-shared-deployment) avant de l’exposer.

## Ajouter un modèle

1. Dans Console, ouvrez **Models → Add model**. Si aucun fournisseur n’est connecté, le formulaire s’ouvre directement. Sinon, sélectionnez **Connect a new provider**.
2. Choisissez un type de fournisseur, par exemple OpenAI ou Anthropic. Saisissez sa clé API, puis sélectionnez **Connect provider**.
3. Choisissez un modèle dans le catalogue ou sélectionnez **Custom model** pour saisir l’identifiant du modèle chez le fournisseur.
4. Nommez le modèle, vérifiez son identifiant chez le fournisseur et l’API choisie, puis sélectionnez **Add model**. Pour un serveur compatible OpenAI, sélectionnez l’API que ce serveur prend en charge, par exemple **OpenAI Chat Completions**.

Choisissez un modèle auquel votre compte fournisseur a accès. Les requêtes sortantes exigent HTTPS par défaut. Avant d’utiliser un serveur en HTTP, autorisez son origine exacte dans les [paramètres des requêtes sortantes](configuration.md#outbound-requests). Le guide [Modèles](models.md) détaille les types de fournisseurs disponibles.

## Créer et tester un agent

1. Ouvrez **Agents → Create manually**.
2. Nommez l’agent `Notes de projet`, sélectionnez votre modèle et saisissez ces instructions : `Propose deux prochaines étapes concrètes à partir de notes de projet. Réponds brièvement.`
3. Sélectionnez **Create agent**. Console enregistre la configuration initiale comme révision immuable dans **Versions**.
4. Sélectionnez **Try agent** et envoyez : `Le brouillon est prêt, la relecture est en attente et la publication est prévue vendredi. Quelles sont les prochaines étapes ?`
5. Attendez la réponse, puis demandez : `Peux-tu préciser la première étape ?`

Vous disposez maintenant d’un agent enregistré et d’un fil qui conserve la discussion. La formulation dépend du modèle. Vérifiez que l’agent répond aux notes et s’appuie sur les échanges précédents quand vous lui demandez une précision. Cette procédure utilise uniquement un modèle et des instructions. Ajoutez des outils, des environnements et de la mémoire selon les besoins de vos tâches.

Poursuivez avec [Utiliser Console](use-platform.md) pour revenir à votre fil, créer des branches et traiter les questions ou les approbations.

## Utiliser l’API

Dans le menu de l’agent, choisissez **Connect to app**. Copiez l’URL de Service et l’identifiant de l’agent. Suivez [Connecter votre application](connect-application.md) pour créer une clé API d’espace de travail, envoyer un message depuis un SDK ou via HTTP, puis examiner cette exécution dans Console.

## Arrêter, redémarrer ou réinitialiser la stack

Exécutez les commandes suivantes dans le répertoire qui contient `a13n-service.yaml` :

```sh
# Stop containers and keep the data volumes.
docker compose -f a13n-service.yaml down

# Start again with the same accounts, conversations, credentials, and files.
docker compose -f a13n-service.yaml up -d --wait
```

Conservez le même projet Compose et les mêmes volumes. Pour une mise à niveau, choisissez la version cible et suivez la [procédure de sauvegarde et de mise à niveau Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#backups-and-upgrades).

Pour réinitialiser la stack, [supprimez d’abord les environnements managés](environments.md#stop-rename-and-delete) depuis Service. Leurs conteneurs vivent hors de la stack Compose : Service a besoin de leurs enregistrements pour les supprimer. Lancez ensuite `docker compose -f a13n-service.yaml down --volumes` pour **supprimer définitivement toutes les données de la stack**. Au prochain démarrage, vous devrez créer un nouveau compte administrateur.

## Dépannage

| Symptôme                                | Action                                                                                                                                                                                                         |
| --------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Le port 8080 est occupé                 | Lancez `A13N_PORT=8081 docker compose -f a13n-service.yaml up -d --wait`, puis ouvrez <http://127.0.0.1:8081>. Réutilisez ce réglage de port aux démarrages suivants.                                          |
| Le démarrage n’aboutit pas              | Examinez `docker compose -f a13n-service.yaml ps -a` et `docker compose -f a13n-service.yaml logs service`. Service doit terminer la migration avant de passer à l’état prêt.                                  |
| La sonde renvoie `"degraded":["redis"]` | Vérifiez le conteneur Redis et la connexion. Service reste disponible, mais les accélérations qui s’appuient sur Redis fonctionnent en mode dégradé.                                                           |
| Console vous demande de vous connecter  | Le déploiement est déjà initialisé. Utilisez le compte enregistré, qui est conservé après redémarrage.                                                                                                         |
| Le modèle ne répond pas                 | Vérifiez la clé fournisseur, l’identifiant du modèle, l’API choisie et les droits du compte. Pour un endpoint en HTTP, vérifiez l’[autorisation explicite de son origine](configuration.md#outbound-requests). |

## Déployer Service

Pour un déploiement partagé, configurez l’URL publique et les accès avant d’exposer Service. Fournissez PostgreSQL, Redis, un stockage objet partagé et une clé de chiffrement comme indiqué dans les [prérequis d’infrastructure](configuration.md#required-infrastructure).

Choisissez un guide de déploiement :

- [Hôte unique avec Docker Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#single-host-deployment-with-native-docker) : exécutez la stack sur une seule machine et utilisez son moteur Docker pour les environnements.
- [Kubernetes avec Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes) : utilisez des Deployments distincts pour le contrôle et les workers, avec un Job de migration. Le guide fournit des valeurs pour un cluster kind local.

Service est distribué sous forme de paquet Python `a13n-service`, d’image `ghcr.io/converge-ai-labs/a13n-service` pour `linux/amd64` et `linux/arm64`, et de chart Helm `oci://ghcr.io/converge-ai-labs/charts/a13n-service`. Suivez le guide choisi jusqu’à ce que `/readyz` signale que Service est prêt.

## Initialiser un déploiement partagé

Utilisez `bootstrap` pour créer le compte administrateur avant d’ouvrir l’accès à un déploiement non initialisé. Pour la stack Compose ci-dessus, attendez le démarrage de Service, puis exécutez les commandes suivantes depuis le répertoire qui contient son fichier YAML :

```sh
docker compose -f a13n-service.yaml exec service \
  a13n-service --config /app/service.toml bootstrap --email admin@example.com
docker compose -f a13n-service.yaml restart service
```

Remplacez `admin@example.com` par votre adresse e-mail. La commande vous demande un mot de passe et affiche les identifiants d’organisation, d’espace de travail et d’utilisateur en JSON. Le redémarrage prépare les paramètres par défaut de l’espace de travail créé par la CLI. Pour un autre type de déploiement, lancez la même commande `a13n-service` dans le conteneur Service configuré, puis redémarrez-le avec les outils habituels de ce déploiement.

Connectez-vous à l’URL publique configurée et [ajoutez un modèle](#add-a-model). Les requêtes d’authentification du navigateur utilisent l’origine publique de Service. Si cette URL pointe vers la boucle locale, `localhost` et `127.0.0.1` sont interchangeables.
