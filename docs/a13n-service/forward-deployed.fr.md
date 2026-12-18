---
title: Ingénierie de déploiement chez le client (FDE)
sidebarTitle: Déploiement chez le client (FDE)
description: 'Livrez de bout en bout un déploiement Service auto-hébergé dans le cloud d’un client : infrastructure, connexion des modèles et de MCP, règles d’approbation des outils et transfert de l’exploitation.'
---

Livrez un premier workflow client de bout en bout avant d’étendre la plateforme. Vous pouvez, par exemple, créer un agent qui lit les notes d’un projet et propose des actions de suivi. Demandez ensuite à l’équipe du client de tester le résultat et d’approuver toute modification de ses systèmes. Ce guide couvre le déploiement, l’intégration, la recette et le transfert de l’exploitation.

Service exécute Console, l’API HTTP et les workers sur l’infrastructure du client, où il gère aussi son stockage. Choisissez des fournisseurs de modèles et d’outils, ainsi que des systèmes de stockage des traces et des enregistrements de mémoire, qui respectent les exigences du client en matière de données : chacun reçoit les données que vous lui transmettez. Si le client souhaite exécuter les agents dans le même processus qu’une application Python existante, intégrez directement [Harness](../a13n-harness/index.md).

```mermaid
flowchart TB
    Deploy["Déployer Service"] --> Models["Connecter les modèles"]
    Models --> Systems["Connecter les systèmes"]
    Systems --> Build["Créer les agents"]
    Build --> Control["Contrôler les appels d’outils"]
    Control --> Review["Examiner les exécutions"]
    Review --> Build
    Review --> Handover["Transférer l’exploitation"]

    class Deploy,Build,Control,Review a13n
    class Models,Systems ext
    class Handover success
```

## Déployer dans le cloud du client

Partez d’un compte de déploiement appartenant au client, d’une URL publique convenue et de responsables désignés pour PostgreSQL, Redis, le stockage objet et les clés de chiffrement. Tous les processus Service doivent utiliser les mêmes stockages persistants et le même trousseau de clés. Pour le stockage objet, utilisez un compartiment compatible S3 ou un volume partagé.

1. Choisissez [Docker Compose sur un seul hôte](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#single-host-deployment-with-native-docker) ou [Helm sur Kubernetes](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes). Service est aussi disponible sous forme de paquet Python `a13n-service`. Les images de conteneur publiées prennent en charge `linux/amd64` et `linux/arm64`. Le chart Helm crée des Deployments pour le contrôle et les workers, ainsi qu’un Job de migration. Fournissez séparément la base de données, Redis et le stockage objet du client.
2. Configurez les [prérequis d’infrastructure](configuration.md#required-infrastructure) et, au besoin, les [proxys sortants](configuration.md#outbound-proxies). Définissez les variables de proxy sur chaque processus Service qui en a besoin.
3. [Initialisez le premier compte administrateur](get-started.md#initialize-a-shared-deployment) avant d’ouvrir le déploiement à d’autres personnes.
4. Vérifiez `/readyz` sur les processus déployés et connectez-vous à Console. Une fois les processus prêts, vérifiez l’accès au modèle séparément, comme indiqué à l’étape suivante. Si la réponse indique `degraded: ["redis"]`, résolvez le problème avant de valider le déploiement partagé.

Consignez la version choisie, l’emplacement de la configuration et les responsables de l’infrastructure dans le dossier de transfert. Suivez le guide de déploiement pour configurer le réseau et le stockage propres à la plateforme du client.

## Utiliser les comptes de modèles du client

Dans l’espace de travail du client, connectez un compte de fournisseur de modèles approuvé, puis enregistrez un modèle activé. Envoyez à ce modèle un court prompt de test pour vérifier la connexion d’inférence de bout en bout.

| Configuration du client                       | Points à vérifier                                                                                                                                                                                                          |
| --------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Azure OpenAI, AWS Bedrock ou Google Vertex AI | Sélectionnez `azure_openai`, `aws_bedrock` ou `google_vertex`. Vertex AI prend en charge un compte de service Google Cloud ou une passerelle à clé API.                                                                    |
| Passerelle de modèles                         | Définissez `base_url` si le type de fournisseur le permet. Vous pouvez transmettre les valeurs de routage ou de facturation dans jusqu’à 32 en-têtes supplémentaires. Ces valeurs sont chiffrées et ne sont pas renvoyées. |
| Serveur de modèles sur le réseau du client    | Définissez `base_url` sur son origine. Si celle-ci utilise HTTP sans TLS, ajoutez-la à `providers.http_origins`.                                                                                                           |

Consultez les [fournisseurs de modèles](model-providers.md) pour connaître les champs du type choisi. Définissez les [tarifs des modèles](models.md#usage-and-prices), puis vérifiez l’utilisation enregistrée et le coût calculé après la requête de test.

## Connecter les systèmes du client

Choisissez l’intégration nécessaire à la première tâche :

| Besoin de la tâche                                           | Configuration                                                                                                                                                                     |
| ------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Consulter ou modifier un système métier via ses outils       | Une [connexion](tools.md#connections) MCP distante, authentifiée par OAuth, par jeton Bearer ou par en-têtes statiques. Sélectionnez les outils par leur nom dans `config.tools`. |
| Intervenir sur un ordinateur existant du client              | Exécutez-y `a13n-envd` et [enregistrez une cible externe](environments.md#register-an-external-target). Seule l’identité qui a enregistré la cible peut la monter.                |
| Créer des fichiers ou exécuter des commandes dans un sandbox | Un [fournisseur d’environnements](environments.md#providers) utilisant le moteur Docker du client ou son compte auprès d’un hébergeur de sandboxes.                               |

Testez une opération sans effet de bord avec l’identité qui exécutera le workflow, par exemple en lisant une note de projet connue. Vérifiez à la fois le résultat renvoyé et le système du client. Résolvez les problèmes d’authentification, de réseau ou de sélection d’outils avant d’ajouter l’intégration à l’agent.

## Créer les agents avec le client

1. Ouvrez [Agent Composer](agent-composer.md) et décrivez l’entrée et le résultat attendu : « Lisez ces notes de projet et proposez des actions de suivi en précisant qui en est responsable. Demandez confirmation avant de créer des tâches dans notre système. »
2. Vérifiez les instructions proposées, le modèle sélectionné et les outils. Approuvez les modifications de ressources qui correspondent à la tâche convenue.
3. Demandez à l’équipe du client de [tester l’agent enregistré dans Console](use-platform.md) avec des notes représentatives. Vérifiez que le résultat identifie des actions concrètes et signale celles dont le responsable est inconnu.
4. Ajustez l’agent et testez à nouveau avec le même exemple. Consignez la révision d’agent validée et le résultat du test. Chaque exécution indique la révision enregistrée qu’elle a utilisée.

Si une application doit appeler l’agent, rejouez le workflow validé avec les identifiants propres à cette application en suivant [Connecter votre application](connect-application.md).

## Contrôler les appels d’outils

Réglez d’abord sur **Ask** les outils qui peuvent modifier les systèmes du client, puis testez l’approbation et le refus. Une exécution en attente ne doit reprendre qu’une fois les réponses attendues soumises. Choisissez **Allow**, **Deny** ou **Automatic review** selon le workflow. L’examen automatique évalue le risque à l’aide d’un modèle. Les appels dont le risque est inférieur au seuil sont exécutés ; à partir du seuil, ils sont refusés ou attendent une décision humaine. Voir [Autorisations des outils](agent-configuration.md#tool-permissions).

Définissez `allowed_hosts` pour les [requêtes sortantes](configuration.md#outbound-requests) prises en charge. Appliquez les restrictions au trafic du shell et aux autres flux opaques au niveau du déploiement ou de l’environnement.

Incluez la désactivation des connexions dans la procédure d’exploitation. Service vérifie la connexion avant de transmettre un appel d’outil. Sa désactivation bloque donc les appels suivants, même pour une exécution déjà en cours. La désactivation ne peut pas annuler une requête déjà envoyée au système du client. Voir [Connexions](tools.md#connections).

## Examiner le travail de l’agent

Pour chaque cas de recette, consignez l’entrée, le résultat attendu, le résultat obtenu et l’identifiant de l’exécution. Dans Console, utilisez la vue **Debug** pour vérifier la configuration, les détails d’exécution, l’utilisation et le coût.

- Pour expliquer un appel d’outil ou un échec, ouvrez **Traces** après avoir configuré un [système de traçage](inspect-runs.md#traces). Chaque tentative exporte ses spans.
- Pour analyser un problème d’exécution récurrent, ouvrez **Insights → Findings** pour consulter les éléments observés et les changements proposés. Voir [Diagnostiquer et corriger les problèmes d’exécution](inspect-runs.md#find-and-improve-execution-issues).
- Pour examiner les modifications d’accès ou de sécurité des comptes, consultez les [événements d’audit](identity.md#audit).
- Pour mettre en place les contrôles d’exploitation, suivez [Superviser et dépanner](monitoring.md) pour les journaux, les métriques et l’utilisation de l’espace de travail.

## Vérifier une écriture dans un système du client

Pour un workflow qui crée des tickets, utilisez un dépôt de test connecté via le serveur MCP du client. Vérifiez que la connexion expose un outil de création de tickets et que ses identifiants autorisent l’écriture dans ce dépôt. Sélectionnez uniquement les outils nécessaires au test et réglez l’outil d’écriture sur **Ask**.

1. Dans Console, demandez à l’agent de créer un ticket intitulé `Service acceptance test` dans le dépôt de test. Vérifiez le nom de l’outil, le dépôt cible et le titre avant de répondre à la demande d’approbation.
2. Refusez la demande. Recherchez le titre dans le dépôt et vérifiez qu’aucun ticket n’a été créé.
3. Répétez la demande avec les identifiants de l’application. Récupérez les demandes en attente, approuvez l’écriture et [suivez l’exécution suivante](connect-application.md#handle-a-waiting-result).
4. Ouvrez le ticket dans le système du client et vérifiez son titre et son dépôt. Consignez son URL, l’identifiant du fil et celui de l’exécution suivante. Demandez au client d’ouvrir le même fil dans Console et de retrouver le résultat de l’outil dans la vue **Debug**.

## Transférer l’exploitation

Finalisez le transfert avec un administrateur du client :

1. Attribuez aux équipes du client leurs [espaces de travail et leurs rôles](identity.md#organizations-and-workspaces). Demandez à un utilisateur du client d’exécuter la tâche validée avec son propre compte.
2. Attribuez à chaque application un [compte de service](identity.md#service-accounts) et ses propres clés API. Vérifiez le fonctionnement de l’application avec ces identifiants.
3. Consignez la version, la configuration, les responsables des intégrations, la révision de l’agent validée et la marche à suivre en cas de problème. Sauvegardez ensemble PostgreSQL, le contenu du stockage objet et le trousseau de clés de chiffrement, puis vérifiez la [procédure de restauration](operations.md#backups) du client. Pour déchiffrer les identifiants stockés, il faut la clé qui a servi à les chiffrer.
4. Retirez vos [habilitations](identity.md#members-and-grants) à la fin de la mission. Vérifiez de nouveau le workflow du client après ce retrait.

Le transfert est terminé lorsque le client peut exécuter, examiner et maintenir le workflow convenu avec ses propres accès.
