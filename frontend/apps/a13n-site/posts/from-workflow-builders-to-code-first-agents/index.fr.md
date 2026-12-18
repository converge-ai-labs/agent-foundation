---
title: Des outils de création de workflows aux agents définis dans le code
description: Déterminez quelles étapes garder dans n8n ou Dify et quand une boucle d’appels d’outils nécessite un harness Python, un sandbox ou un runtime auto-hébergé avec exécution durable.
date: '2026-12-18'
authors: [a13n team]
---

Un job de CI échoue et déclenche un workflow. Celui-ci récupère le journal, identifie le responsable du paquet concerné et publie un lien dans le canal de l’équipe. Quelqu’un demande une étape de plus : « Trouvez la plus petite modification qui reproduit l’échec. » Quelle partie du workflow réécririez-vous ?

Gardez le déclencheur, la recherche du responsable et la notification. Isolez l’investigation dans une étape distincte. Le workflow sait quelle étape vient ensuite. L’agent chargé de l’investigation doit d’abord examiner le premier échec pour décider s’il faut inspecter une modification de dépendance, lancer un test plus ciblé ou demander une fixture manquante.

## Que cherchez-vous à remplacer ?

La recherche d’une alternative à n8n ou Dify commence souvent par un nœud qui pose problème. Avant de migrer le graphe, esquissez ce qui se passe de part et d’autre de ce nœud. Qui le modifie, qui l’exécute et qui doit le remettre en service à deux heures du matin ?

| Ce que vous voulez garder simple                                                       | Un bon point de départ            | Quand revoir la séparation des responsabilités                                                                      |
| -------------------------------------------------------------------------------------- | --------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Acheminer des événements entre systèmes                                                | Un workflow n8n                   | Une seule étape gère désormais sa propre boucle d’appels d’outils et son journal de reprise                         |
| Ajuster une séquence d’étapes de recherche d’information, de génération et de révision | Un workflow Dify                  | Les modifications de la séquence doivent être livrées avec des outils personnalisés et des tests d’intégration      |
| Aider un opérateur à enquêter depuis une interface de chat                             | Un agent personnel comme OpenClaw | Plusieurs équipes ont besoin d’identifiants et de politiques d’exécution distincts                                  |
| Intégrer au code de l’application les décisions relatives au modèle et aux outils      | Un framework comme LangChain      | L’équipe applicative prend en charge les baux des workers, la persistance de l’état et l’administration des tenants |

Ces choix portent sur la répartition des responsabilités. Une équipe qui cherche une alternative à LangChain dispose déjà d’une solution centrée sur le code. Si le code qui pilote le modèle et les outils fonctionne bien, chiffrez séparément l’effort nécessaire pour exploiter le runtime hôte et celui qu’exigerait la réécriture de la boucle. De même, une équipe qui évalue une alternative à OpenClaw doit d’abord déterminer si elle veut un assistant personnel ou un service d’exécution que d’autres applications peuvent appeler.

Si un opérateur peut corriger le workflow d’origine en modifiant la règle de routage et en rejouant une entrée connue, laissez la règle là où elle est. La déplacer dans du code Python impose une revue de code et un déploiement pour une modification que l’opérateur pouvait déjà faire en toute sécurité.

## Repérez l’étape où les constats dictent l’action suivante

Prenez deux échecs dont la dernière ligne est identique : `test_export failed`. Dans le premier cas, un changement de format de date fait échouer un test de snapshot. Dans le second, le test n’atteint jamais l’assertion, car le téléchargement d’une fixture dépasse le délai imparti. Relancer systématiquement toute la suite coûte cher dans les deux cas et peut masquer le second échec.

L’agent chargé de l’investigation a besoin d’une boucle : examiner la première cause d’échec, choisir un outil, l’exécuter, actualiser son hypothèse et décider si cela vaut la peine de recueillir d’autres éléments. Au moment de la conception, le nombre d’étapes est inconnu. Donnez à la boucle un budget de requêtes et une règle d’arrêt. Dans ce cas, un exemple minimal qui reproduit l’échec, un prérequis manquant ou un budget épuisé sont autant de résultats utiles.

Définissez le contrat avant de choisir un runtime. Voici par exemple un résultat au niveau applicatif que l’étape de notification pourrait exploiter :

```json
{
  "commit": "c18",
  "test": "test_export",
  "outcome": "blocked",
  "evidence": ["build 82: fixture download timed out"],
  "next_action": "Check access to the fixture host"
}
```

Le workflow peut transmettre un résultat `blocked` au responsable de l’infrastructure et une reproduction vérifiée au responsable du paquet. Laissez au workflow le droit de publier dans le canal de l’équipe. L’agent peut alors mener son investigation en parallèle de l’ancienne logique de routage sans envoyer de notifications en double.

## Choisissez quelle part du runtime prendre en charge

Avec [Harness](/docs/a13n-harness/), une application Python peut définir l’agent dans `AgentSpec`, fournir les dépendances propres à chaque exécution via `RunBindings` et conserver un `HarnessState` portable. Cette approche convient à une application qui gère déjà l’authentification, la planification des tâches et la persistance. Pour intervenir directement dans un dépôt de confiance, [Harness UI](/docs/a13n-harness-ui/) offre aux développeurs un espace interactif pour examiner un diff et orienter l’investigation.

Choisissez [Service](/docs/a13n-service/) quand vos applications doivent soumettre des tâches à un runtime auto-hébergé qui gère les autorisations des espaces de travail, les identifiants, les révisions des agents et la reprise après une défaillance de worker. Vous prenez en charge le déploiement, les mises à niveau et l’exploitation des systèmes de stockage sous-jacents. Le [comparatif des trois approches](/docs/overview/choose-your-path/) détaille qui prend en charge chaque partie.

### Passez en revue ce qui sera effectivement livré

Placez dans Git le code des outils, la configuration de l’agent et quelques cas d’échec. Dans la CI, vérifiez qu’un dépassement du délai de téléchargement d’une fixture produit `blocked`, qu’en cas de snapshot modifié le résultat inclut l’assertion qui échoue, et qu’un commit manquant arrête l’investigation. Vérifiez par des assertions les éléments recueillis et les effets autorisés : deux investigations correctes peuvent suivre des chemins différents.

Avec Service, validez la configuration et publiez une [révision numérotée de l’agent](/docs/a13n-service/agents-and-runs/). Consignez ensemble le commit Git et la révision dans votre journal de déploiement. Fixez la révision pour un lot d’essai. Modifier la valeur par défaut affecte les futures tâches qui ne spécifient pas de révision ; une exécution active conserve la révision qui lui a été attribuée. Si l’outil est un service déployé séparément, consignez aussi sa version. Revenir à une version antérieure des instructions ne change pas la version de ce service.

### Exécutez le code du dépôt sous une identité distincte

Une commande de test exécute le code de la copie de travail. Même la consultation d’un build en lecture seule peut déboucher sur un test qui lit des variables d’environnement ou ouvre une connexion réseau. Examinez trois décisions séparément :

- **Qui peut lancer l’investigation ?** Utilisez le [contrôle d’accès par rôles (RBAC) de l’espace de travail](/docs/a13n-service/identity/) : un `runner` peut exécuter des agents, tandis qu’un `builder` peut aussi modifier leur configuration.
- **Où la commande s’exécute-t-elle ?** Un [environnement d’exécution](/docs/environments/) local direct utilise l’identité de l’hôte. Pour les modifications non fiables, utilisez une cible isolée, avec une copie de travail jetable, des montages limités et aucun identifiant de déploiement.
- **À quoi la commande peut-elle accéder ?** Avec une [politique de trafic sortant prise en charge par Envd](/docs/a13n-envd/egress/), autorisez l’accès à l’hôte qui sert la fixture et vérifiez qu’une destination sans rapport est bloquée. Effectuez cette vérification depuis le même sandbox que la commande de test réelle.

Le cas du dépassement de délai est utile pour tester la politique. Si l’hôte de la fixture est délibérément exclu du périmètre, renvoyez `blocked` en indiquant le prérequis manquant. C’est à l’opérateur de décider d’élargir l’accès au réseau. L’article [Comment les sandboxes d’agents contrôlent le trafic sortant](/blog/fr/how-agent-sandboxes-control-outbound-network-access/) suit le parcours d’une requête à travers le proxy.

## Déplacez une étape et répétez la procédure de retour arrière

1. **Rejouez d’anciens échecs hors ligne.** Fournissez à l’agent les données d’entrée enregistrées, sans identifiants de publication. Comparez avec l’incident d’origine le responsable proposé, les éléments recueillis et les questions en suspens.
2. **Exécutez en mode parallèle, sans effet sur la production.** Laissez le workflow d’origine aux commandes. Pour une [intégration avec Service](/docs/a13n-service/connect-application/), créez un fil avec un en-tête `Idempotency-Key` et conservez les identifiants du fil et de l’entrée dans sa boîte de réception. Si la réponse se perd, réutilisez la même clé et le même corps de requête. Notez quelle exécution a traité l’entrée.
3. **Interrompez l’exécution.** Déconnectez l’observateur, puis arrêtez séparément un worker dans un déploiement de test. Après reconnexion, vérifiez le résultat enregistré et examinez les tentatives d’exécution après la reprise. Dédupliquez les notifications à partir de l’identifiant du job de CI d’origine. Vérifiez que le workflow ne publie qu’une seule fois, même s’il lit deux fois le même résultat final. L’article [Du harness d’agent à la plateforme d’agents managés](/blog/fr/from-harness-to-agent-app/) traite de la reprise en présence d’effets de bord externes.
4. **Basculez un seul dépôt.** Acheminez les résultats vérifiés vers l’étape de notification existante. Gardez l’ancien lien vers le journal comme solution de repli si l’investigation est bloquée ou échoue. Pour revenir en arrière, faites passer les nouveaux jobs par un chemin qui contourne l’agent et régularisez les tâches déjà acceptées.

Pour décider si vous pouvez basculer, vérifiez que la personne d’astreinte peut répondre à trois questions à partir des données enregistrées : quelle révision a analysé ce commit, quels éléments a-t-elle recueillis et quelqu’un a-t-il déjà prévenu le responsable ? Si le workflow peut y répondre avec une seule nouvelle étape, le reste du graphe mérite de rester en place.
