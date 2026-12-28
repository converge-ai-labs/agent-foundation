---
title: Comment exploiter une plateforme d’agents IA auto-hébergée
description: Démarrez a13n Service avec Docker Compose, séparez le plan de contrôle des workers et suivez la reprise d’une exécution depuis son point de contrôle après une panne de worker.
date: '2026-12-18'
authors: [a13n team]
---

Avec une plateforme d’agents IA auto-hébergée, vous gérez les règles d’exécution, les identifiants d’accès et l’état persistant des tâches. L’inférence et l’exécution des outils peuvent avoir lieu ailleurs. Même déployée dans votre cluster, la plateforme peut envoyer des prompts à un modèle externe et exécuter des commandes sur une machine distante. Cartographiez ces flux de données avant de décider quelles tâches lui confier.

Dans la stack open source a13n, [Harness](/docs/a13n-harness/) exécute la boucle d’appels au modèle et aux outils dans un processus Python. [Harness UI](/docs/a13n-harness-ui/) offre un espace de travail interactif à une personne ou à une petite équipe de confiance. [Service](/docs/a13n-service/) y ajoute une API partagée, la Console, le contrôle d’accès aux espaces de travail et des workers capables de reprendre une tâche interrompue. Le guide [Choisir son point de départ](/docs/overview/choose-your-path/) présente les options de déploiement.

## Valider la configuration de base en local

Commencez par une conversation avec le modèle seul. Vous pourrez ainsi tester l’inscription, le stockage des identifiants, l’inférence et un deuxième échange à partir de l’historique enregistré avant d’ajouter les autorisations propres au sandbox.

Le [guide de démarrage rapide de Service](/docs/a13n-service/get-started/) utilise l’image publiée sur une machine de développement de confiance équipée de Docker Compose et de `curl`. Examinez le fichier Compose avant de lancer la stack : il monte le socket Docker de l’hôte, ce qui donne à Service le contrôle du moteur Docker de la machine.

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

Vérifiez que la réponse contient `"status":"ready"`. Ouvrez la Console à l’adresse `http://127.0.0.1:8080`. Limitez l’accès à l’interface de bouclage : la première personne à s’inscrire devient administratrice. Pour un déploiement partagé, suivez la procédure d’initialisation destinée aux opérateurs avant d’ouvrir l’accès au réseau. Le fichier Compose fourni utilise `latest` par défaut. Pour rendre le déploiement reproductible, fixez la version de l’image.

Dans **Modèles → Ajouter un modèle**, connectez un fournisseur. Sous **Agents → Créer manuellement**, sélectionnez le modèle et demandez à l’agent d’extraire deux actions à mener à partir de notes de projet. Cliquez sur **Tester l’agent** pour lui soumettre un exemple, puis demandez-lui de préciser la deuxième action. Rouvrez le fil dans la Console et vérifiez que les deux échanges y figurent. Le fournisseur peut facturer les appels au modèle sur le compte connecté.

## Séparer le traitement des requêtes de l’exécution

La stack Compose utilise le rôle `all`. Pour un déploiement sur plusieurs hôtes, placez les réplicas `control` derrière l’ingress de l’application et exécutez les réplicas `worker` sur un réseau privé. Donnez aux deux rôles accès à la même base PostgreSQL, à la même instance Redis, au même stockage objet compatible S3 et aux mêmes clés de chiffrement. Exécutez ces commandes dans des conteneurs distincts avec la [configuration commune](/docs/a13n-service/configuration/) :

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

| Composant      | Responsabilités                                                                                 | Points à vérifier                                                                                                       |
| -------------- | ----------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| Control        | API, Console, événements envoyés par le serveur (SSE) et contrôles périodiques en arrière-plan  | Les clients accèdent à l’URL publique prévue et peuvent se reconnecter à un flux.                                       |
| Worker         | Tentatives d’exécution sous bail via Harness                                                    | Le worker peut joindre le modèle et l’environnement d’exécution choisi. Gardez ses sondes de santé sur le réseau privé. |
| PostgreSQL     | Affectation des entrées, tentative active, pointeur vers le checkpoint validé et résultat final | Un worker de remplacement retrouve le même état validé.                                                                 |
| Stockage objet | Contenu des checkpoints, transcriptions, ressources et paquets de compétences                   | Chaque réplica peut lire les objets référencés dans la base de données.                                                 |
| Redis          | Signaux de réveil et suivi de la progression en temps réel                                      | Surveillez séparément les dégradations de l’état de disponibilité et la lecture des données persistantes.               |

Ajouter des workers augmente le nombre d’appels aux modèles et d’opérations dans les sandboxes que le système peut mener en parallèle. Dimensionnez le parc en fonction des quotas des fournisseurs et de la capacité des environnements. Ajouter des réplicas Control répond à un autre besoin : traiter davantage de requêtes et maintenir davantage de connexions clientes ouvertes.

## Suivre une exécution lors d’une panne de worker

Une **exécution (Run)** correspond à la tâche logique. Une **tentative (Attempt)** donne à un worker le droit de la faire avancer pendant la durée d’un bail. Pour une exécution classique en mode texte, le [protocole d’exécution](/docs/a13n-service/architecture/) distingue quatre étapes :

1. **Acceptation.** Dès que l’exécution peut démarrer, Service lui affecte les entrées et fige la révision de l’agent ainsi que les paramètres d’exécution.
2. **Prise en charge.** Un worker obtient un bail renouvelable, puis libère la connexion à la base de données avant d’appeler le modèle.
3. **Exécution.** Le worker enregistre un checkpoint sous une nouvelle clé dans le stockage objet. Une courte transaction PostgreSQL vérifie la tentative active et met à jour le pointeur de checkpoint.
4. **Clôture.** Service enregistre le résultat, les entrées consommées et la consommation à cet instant.

En préproduction, forcez l’arrêt d’un worker jetable après l’envoi de l’objet, mais avant la mise à jour du pointeur. Le nouvel objet existe, mais c’est toujours le checkpoint précédent qui fait foi. Une fois le bail expiré, dès que l’exécution peut faire l’objet d’une nouvelle tentative, un autre worker peut la reprendre avec le même identifiant d’exécution. Une écriture tardive de la tentative précédente ne peut pas faire avancer le pointeur.

Ce mécanisme protège l’historique de la conversation. Mais au moment de la panne, une API de gestion de tickets peut déjà avoir accepté une requête. Attribuez une clé métier stable à la création de chaque ticket. Si vous ignorez si l’écriture a abouti, interrogez le système de gestion de tickets avant de réessayer. Conservez la même clé d’une tentative à l’autre.

| Interruption                                                     | Source de référence                                               | Action de reprise                                                                                                                    |
| ---------------------------------------------------------------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| Point de contrôle téléversé, mise à jour du pointeur non validée | Pointeur validé dans PostgreSQL                                   | Après expiration du bail, une nouvelle tentative éligible reprend au point de contrôle validé.                                       |
| Résultat incertain d’une écriture externe                        | Enregistrement du système externe associé à une clé métier stable | Consultez le résultat avant de réessayer et conservez la même clé d’une tentative à l’autre.                                         |
| Le client perd le flux de progression                            | Nouvel instantané de session et éléments d’exécution persistés    | Reconnectez-vous, reconstruisez l’affichage en direct et lisez les éléments enregistrés des exécutions terminées pendant la coupure. |

## Distinguer la connexion des utilisateurs, l’accès des applications et les identifiants des outils

Pour les utilisateurs, utilisez [OIDC et le contrôle d’accès par rôle](/docs/a13n-service/identity/). Enregistrez l’URL de rappel du déploiement auprès du fournisseur d’identité, associez les attributs d’identité aux rôles et faites un test avec un compte utilisateur ordinaire. Les droits accordés à l’échelle de l’organisation s’appliquent à tous les espaces de travail et s’ajoutent aux droits propres à chacun. Un rôle plus restrictif dans un espace de travail ne peut pas retirer un droit accordé par l’organisation.

Pour une application qui soumet des tâches, créez un compte de service dans l’espace de travail, attribuez-lui le rôle `runner` et conservez sa clé API côté backend. Le rôle `builder` permet de modifier les définitions d’agents et les fournisseurs ; le rôle `admin` permet de gérer les membres et les clés. Pour tester la clé de l’application, lancez un agent, puis vérifiez qu’une opération d’administration est refusée.

Séparez les trois types d’identifiants : la clé qui authentifie l’application auprès de Service, les identifiants du compte auquel le fournisseur du modèle facture l’inférence et ceux dont un outil a besoin pour accéder à un système tiers. La rotation de la clé de l’application doit laisser les deux autres intégrations intactes.

## Contrôler les accès sortants et les dépenses

Par défaut, Service impose HTTPS pour les fournisseurs, les serveurs MCP et les webhooks. Si un point de terminaison interne de confiance exige HTTP, autorisez son origine exacte dans les [paramètres des requêtes sortantes](/docs/a13n-service/configuration/#outbound-requests). Un shell exécuté dans un sandbox emprunte un autre chemin réseau. Appliquez les règles au niveau de l’[environnement d’exécution](/docs/environments/) ou à la frontière du réseau, puis testez-les depuis la tâche elle-même. [Envd](/docs/a13n-envd/) permet de contrôler le trafic sortant sur les déploiements Linux compatibles.

Dans **Analyses → Consommation → Budgets**, fixez un budget quotidien ou mensuel en dollars américains ou en tokens pour un espace de travail, un agent ou un compte de service. Choisissez un fuseau horaire et une heure de remise à zéro. Avec **Notifier uniquement**, les nouvelles exécutions restent autorisées. Avec **Bloquer et notifier**, elles sont refusées dès que la consommation enregistrée atteint le plafond.

Cette différence compte si vous soumettez un lot juste avant la remise à zéro. Les tâches admises en parallèle peuvent faire dépasser le plafond, et un budget en dollars ne comptabilise que les opérations dont le tarif est connu. Examinez séparément la consommation sans tarif connu et suivez le [guide des budgets et de la supervision](/docs/a13n-service/monitoring/) pour transmettre les alertes à l’équipe qui peut intervenir.

## Choisir ce que la prochaine session doit savoir

Un checkpoint permet de reprendre la tâche en cours. Un [Memory Space](/docs/a13n-service/memory/) permet de transmettre certaines connaissances à d’autres conversations. Pour un workflow de support, placez les règles d’escalade dans `global/` et les notes de chaque dossier dans `sessions/{session_id}/`. Les exécutions ordinaires ont accès aux fichiers partagés et aux notes de leur propre session. L’organisateur peut lire les notes de plusieurs sessions : vérifiez donc son périmètre d’accès avant d’activer l’organisation automatique.

Commencez par donner un accès en lecture aux agents qui consultent les règles. Accordez les droits d’écriture au workflow chargé de les tenir à jour. Par défaut, le fichier `global/MEMORY.md` est systématiquement chargé. Limitez-le à l’essentiel et ajoutez des renvois vers les procédures détaillées. Faites un test avec deux sessions et deux numéros de dossier fictifs distincts, puis vérifiez quels fichiers de mémoire ont servi à élaborer chaque réponse.

## Intégrer le backend et simuler une reprise

Cliquez sur **Connecter à une application** pour obtenir l’URL de Service et l’identifiant de l’agent. Les [SDK](/docs/a13n-service/sdks/) permettent de réaliser ce workflow en Python, TypeScript, Go et Rust. Si vous passez [directement par HTTP](/docs/a13n-service/connect-application/), enregistrez la clé de requête et les identifiants du fil, de l’entrée de la boîte de réception et de l’exécution dans l’enregistrement correspondant de votre application.

- Envoyez les données initiales à `POST /api/v1/threads`. Si la réponse se perd, renvoyez le même corps de requête avec la même valeur d’en-tête `Idempotency-Key`.
- Suivez l’entrée de la boîte de réception jusqu’à l’état `consumed`, puis utilisez son champ `assigned_run_id` pour appeler `GET /api/v1/runs/{run_id}`. Un résultat `waiting` indique qu’une décision ou un résultat d’outil est attendu. Envoyez les réponses avec une nouvelle clé de requête et suivez l’exécution qui prend le relais.
- Utilisez le flux en temps réel pour suivre la progression. Lorsqu’un client se reconnecte, consultez le résultat enregistré avant de proposer de soumettre à nouveau la tâche.

Avant une mise à niveau, restaurez ensemble PostgreSQL, le stockage objet et les clés de chiffrement dans un déploiement isolé. Consultez une ancienne conversation, ouvrez un artefact qu’elle référence et vérifiez la connexion à un fournisseur de test. Ces trois contrôles portent sur des éléments différents de la sauvegarde.

Par défaut, les rôles `control` et `all` effectuent les migrations sous un verrou consultatif PostgreSQL. Les workers n’effectuent jamais de migration. Si vous confiez les migrations à une tâche dédiée, désactivez `database.auto_migrate` sur les réplicas qui traitent les requêtes et lancez cette tâche en premier. Le [guide d’exploitation](/docs/a13n-service/operations/) détaille les contrôles de disponibilité, les délais de grâce à l’arrêt et l’ordre de déploiement. Intégrez le test d’interruption d’une exécution à cette répétition : il permet de vérifier le mécanisme de reprise dont dépendent les utilisateurs quand un déploiement interrompt une tâche en production.

Le [cas d’usage des agents gérés auto-hébergés (en anglais)](/use-cases/self-hosted-managed-agents/) suit une exécution de sa soumission à la lecture des résultats enregistrés. [Claude Managed Agents et a13n Service (en anglais)](/blog/claude-managed-agents-vs-a13n-service/) compare l’emplacement de l’historique et des workers selon le déploiement.
