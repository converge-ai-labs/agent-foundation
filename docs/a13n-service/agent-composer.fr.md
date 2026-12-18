---
title: Agent Composer
description: Créez, testez et ajustez des agents en langage naturel grâce à des formulaires sécurisés de saisie des identifiants et aux outils MCP de la plateforme.
---

**Agent Composer** est l’assistant de création d’agents intégré à Service. Décrivez en langage naturel le rôle d’un agent, les outils dont il a besoin et les consignes à suivre. Composer examine les modèles et outils disponibles dans votre espace de travail, vous propose une configuration complète et vous demande votre accord avant d’enregistrer les modifications dans une révision immuable.

Composer peut aussi configurer des fournisseurs et des planifications, analyser les données d’utilisation et de coût des modèles, gérer les webhooks et les identifiants de trafic sortant des environnements, et diagnostiquer les exécutions.

## Ouvrir Agent Composer

Sous le sélecteur d’espace de travail, ouvrez **Demander à Composer** pour discuter sans quitter la page en cours. Le champ de saisie indique à quelle page ou ressource votre prochain message fera référence. Survolez ou sélectionnez le libellé de la référence pour voir les champs qui seront envoyés. Retirez la référence pour poser une question générale ou, après avoir changé de page, sélectionnez **Référencer la page actuelle**. À côté du bouton de pièce jointe, ouvrez **Options d’exécution** pour changer le modèle, les instructions ou l’environnement de la prochaine exécution. Le premier message démarre une conversation. Vous pouvez modifier ces options avant chaque nouveau message. Dans le panneau, vous pouvez répondre aux questions, approuver ou refuser des actions et remplir les formulaires de configuration privés. Une fois que vous avez répondu à toutes les demandes, sélectionnez **Envoyer les réponses** pour continuer sur la même page. Si vous fermez puis rouvrez le panneau, vous retrouvez la même conversation.

Dans le panneau ou dans une conversation d’agent en plein écran, collez une capture d’écran dans le champ de saisie. Une miniature apparaît à côté du nom du fichier. Sélectionnez l’un ou l’autre pour agrandir l’aperçu. Vous pouvez envoyer l’image seule ou l’accompagner d’une question.

Pour lancer Composer, vous devez disposer de l’autorisation `write` sur l’espace de travail et d’au moins un modèle configuré et activé.

1. Dans Console, ouvrez **Agents → Créer avec l’IA**.
2. Décrivez votre besoin, par exemple :
   > *« Créez un agent qui examine les pull requests GitHub à la recherche de failles de sécurité. Il doit vérifier les manifestes de dépendances et la validation des entrées, et signaler les contrôles d’authentification manquants. Utilisez un modèle rapide parmi ceux disponibles et montrez-moi les instructions avant de les enregistrer. »*
3. Vérifiez la configuration proposée dans la carte interactive.
4. Approuvez l’écriture. Une fois l’opération confirmée, Composer enregistre la configuration dans une première révision immuable.
5. Cliquez sur **Essayer l’agent** pour ouvrir un fil de test, envoyez quelques exemples et vérifiez que l’agent se comporte comme prévu.
6. Pour effectuer des ajustements ultérieurs, ouvrez l’agent et sélectionnez **Modifier avec l’IA**. Composer charge la révision active, prend en compte les paramètres existants et applique les modifications sans toucher aux autres champs.

## Configurer un fournisseur

Lorsqu’un agent a besoin d’un nouveau fournisseur de modèles, d’une connexion MCP externe ou d’un environnement cloud, Composer vous guide dans la configuration sans exposer vos secrets :

1. Demandez à Composer de configurer un fournisseur, par exemple : *« Connectez un compte Anthropic pour les tâches qui demandent un raisonnement poussé. »*
2. Composer affiche un **formulaire privé de configuration du fournisseur** directement dans la conversation.
3. Saisissez votre clé API ou votre jeton secret dans le formulaire, puis cliquez sur **Enregistrer le fournisseur**.
4. Le formulaire chiffre vos identifiants et les transmet directement à l’endpoint de gestion des fournisseurs de Service. Les secrets restent en dehors du contexte envoyé au modèle, des arguments d’outils et de l’historique de la conversation.
5. Une fois les identifiants enregistrés, Composer reçoit l’ID du fournisseur et termine la configuration de l’agent.

## Analyser l’utilisation et les coûts

Ouvrez **Utilisation**, sélectionnez une période et, si nécessaire, filtrez par membre ou par agent, puis choisissez **Demander à Composer**. La conversation reprend exactement ces filtres et utilise le fuseau horaire du navigateur. Vous pouvez demander des totaux, une ventilation par modèle ou par agent, les sessions les plus coûteuses, l’utilisation du contexte ou la latence des requêtes. Seuls les administrateurs de l’espace de travail peuvent consulter les statistiques par membre. Composer indique les coûts en USD des tokens de modèle enregistrés ainsi que le nombre de requêtes sans prix connu. Les factures des fournisseurs et les frais de calcul des sandboxes relèvent de la facturation séparée de chaque prestataire.

## Configurer les webhooks et les identifiants

Sélectionnez **Demander à Composer** dans **Paramètres → Webhooks** ou **Identifiants**, y compris depuis les pages de détail. La lecture et l’écriture des webhooks requièrent le rôle d’administrateur de l’espace de travail. La configuration des identifiants requiert l’autorisation d’écriture ; dialoguer avec Composer nécessite aussi l’autorisation d’exécution.

- Webhooks : consultez les abonnements et les livraisons, modifiez les filtres d’événements ou les endpoints, activez ou désactivez les abonnements, supprimez-les et relancez les livraisons en échec définitif. La création d’un webhook et le remplacement de sa clé de signature passent par un formulaire privé. À la création, enregistrez la clé affichée dans votre système destinataire, puis sélectionnez **J’ai enregistré le secret**. Vérifiez `webhook-signature` et dédupliquez les livraisons à l’aide de `webhook-id`. Les livraisons déjà en file d’attente conservent leur endpoint et leur clé d’origine.
- Identifiants d’environnement : utilisez un formulaire privé pour créer des identifiants, modifier leurs métadonnées, les renouveler, les révoquer ou demander leur synchronisation. La liste des domaines autorisés est fixe après la création. Pour modifier des identifiants gérés par une application, passez par cette application. Dans Service, la révocation est définitive ; seul le fournisseur peut révoquer le jeton d’origine.

Le formulaire envoie les jetons et les clés de signature directement aux API existantes de Service. Composer ne reçoit en retour que l’état de l’opération, les ID et les versions des ressources. Après l’enregistrement d’identifiants, consultez **Application aux sessions** pour suivre leur déploiement : les sessions actives se mettent à jour de façon asynchrone et les sessions inactives, à leur prochaine utilisation.

En cas de conflit, relisez la ressource et préparez une nouvelle proposition. Si vous ignorez si l’enregistrement a abouti, consultez la page de la ressource avant de demander une nouvelle écriture. Une fois l’enregistrement confirmé, envoyer ou renvoyer la réponse depuis le formulaire resté ouvert ne répète pas l’action. Après un rechargement, vérifiez l’état réel de la ressource avant de relancer une création.

## Fonctionnalités

Composer s’appuie sur les outils MCP authentifiés de la plateforme et respecte les autorisations de votre espace de travail :

| Ressources                  | Opérations de Composer                                                                                                               |
| :-------------------------- | :----------------------------------------------------------------------------------------------------------------------------------- |
| **Agents**                  | Créer, consulter, renommer et étiqueter des agents, publier leurs révisions et définir les valeurs par défaut actives.               |
| **Modèles**                 | Découvrir les modèles existants, enregistrer de nouveaux fournisseurs et ajuster la température ou les budgets de tokens.            |
| **Connexions**              | Découvrir et tester des serveurs MCP distants, choisir les outils à activer et vérifier l’état des connexions.                       |
| **Compétences**             | Importer et valider des dépôts publics de compétences sur GitHub ou des paquets de compétences téléversés.                           |
| **Modèles d’environnement** | Créer et configurer des modèles de conteneur Docker ou de sandbox pour exécuter du code de façon isolée.                             |
| **Planifications**          | Préparer des expressions cron, configurer les fuseaux horaires, prévisualiser les prochaines échéances et tester les déclencheurs.   |
| **Diagnostic et exécution** | Interroger les fils des sessions, examiner les tentatives d’exécution brutes, analyser les traces de pile et consigner les constats. |

Toute opération d’écriture, comme créer un agent, mettre à jour un modèle ou enregistrer une planification, requiert une approbation humaine explicite dans une carte avant toute modification de la base de données.

## Initialiser Composer via l’API

Vous pouvez appeler Composer depuis votre code via l’API HTTP de Service avec une clé API d’espace de travail :

```bash
curl --fail-with-body -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/agent-composer" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -o composer.json

jq '{id, source, preset_kind, default_revision_id}' composer.json
```

La réponse contient un objet agent avec `preset_kind: "composer"` et l’`id` attribué. Vous pouvez ensuite envoyer des messages à cet agent avec l’API standard `/api/v1/sessions` pour créer des agents dans des pipelines automatisés.

## Choisir le modèle de Composer

À la première initialisation de Composer, Service choisit un modèle dans votre espace de travail :

1. Service compare les modèles configurés à la liste de modèles privilégiés par le déploiement, par exemple des modèles récents de pointe pour le raisonnement.
2. Si aucun ne correspond à cette liste, Service choisit le premier modèle activé disponible dans l’espace de travail.

Si l’espace de travail ne contient aucun modèle configuré, l’initialisation renvoie une erreur `409 conflict` : ajoutez d’abord un modèle.

## Règles de l’agent intégré

Composer est un agent intégré dont la configuration est versionnée. Vous pouvez personnaliser ses paramètres de fonctionnement :

- Dans la page des paramètres de l’agent Composer, ajustez l’effort de raisonnement, la température ou le nombre maximal de tokens.
- Pour donner à tous les membres de l’espace de travail un environnement par défaut, enregistrez une instance partagée ou un modèle dans les paramètres de Composer. Les fils qui n’ont pas de montage principal utilisent cet environnement par défaut. Composer peut y lire les fichiers du projet, dont `AGENTS.md`. Pour ignorer cet environnement le temps d’une exécution, sélectionnez **Aucun environnement principal** dans les options d’exécution.
- Dans **Préparation de l’environnement**, choisissez à quel moment Composer prépare l’environnement. Développez **Configuration de session par défaut** pour régler des options telles que l’accès réseau sortant des nouvelles liaisons à un environnement principal. Les liaisons existantes gardent leurs paramètres enregistrés.
- Ajoutez des **Instructions supplémentaires** dans l’éditeur de configuration pour faire respecter les règles de votre organisation, par exemple : *« Utilisez toujours snake_case pour les identifiants d’outils. »*
- À l’exécution, les règles supplémentaires sont combinées aux consignes système officielles.
- Pour conserver une configuration vérifiable tout en modifiant librement le prompt, dupliquez Composer en tant qu’agent personnalisé dans votre espace de travail.

## Utiliser ces outils dans vos propres agents

Vous pouvez associer les outils MCP de la plateforme utilisés par Composer à vos agents personnalisés, par exemple pour créer des méta-agents spécialisés dans la supervision avec correction automatique ou dans l’audit des espaces de travail :

1. Ouvrez la configuration de l’agent et développez **Avancé / Fonctionnalités de la plateforme**.
2. Activez les groupes d’outils nécessaires, par exemple `agents`, `models`, `schedules` ou `execution`.
3. Associez la compétence intégrée `platform-operations` pour donner à l’agent les consignes d’exploitation standard.
4. Activez les outils de consultation de fichiers (`view`, `ls`, `glob`) pour permettre à l’agent de lire les schémas opérationnels :

```json title="agent_config.json"
{
  "toolsets": {
    "agents": {
      "enabled": true,
      "tools": {
        "archive_agent": { "enabled": false }
      }
    },
    "models": { "enabled": true },
    "execution": { "enabled": true }
  },
  "builtin_skills": ["platform-operations"]
}
```

Les appels aux outils de la plateforme s’exécutent dans le périmètre de sécurité de l’appelant actif, ce qui garantit une isolation stricte entre les locataires.

### Mode de coordonnées pour Computer Use

Si votre agent personnalisé combine l’automatisation du bureau (Computer Use) et des opérations sur la plateforme, choisissez dans les paramètres de l’environnement entre des coordonnées normalisées en pourcentage et des coordonnées brutes en pixels.

## Préparation du préréglage intégré

Avant le premier envoi dans une nouvelle conversation Composer sans révision épinglée, Console prépare le préréglage si l’utilisateur courant dispose de l’autorisation d’écriture. Si la définition a changé, la préparation crée une révision candidate en conservant la révision par défaut sélectionnée, les paramètres du modèle et les instructions supplémentaires. Sélectionnez explicitement la nouvelle révision pour utiliser ses nouveaux outils. Les conversations existantes et la reprise des appels en attente conservent la configuration déjà acceptée.

Déployez Control, Worker et Console ensemble avant de préparer la nouvelle définition. Les groupes d’outils `usage`, `subscriptions` et `egress_credentials` sont activés dans la nouvelle révision candidate de Composer et désactivés par défaut pour les agents ordinaires. Aucune migration de base de données ni reprise de données n’est nécessaire ; les anciens binaires peuvent ne pas reconnaître les nouvelles clés de groupes d’outils.
