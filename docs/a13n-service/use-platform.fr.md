---
title: Exécuter et déboguer un agent dans Console
description: Testez les agents de votre espace de travail, créez des branches de conversation, traitez les approbations d’outils et examinez les traces d’exécution et les coûts en tokens.
---

Utilisez ce guide si votre équipe dispose déjà d’un déploiement Service. Munissez-vous de l’URL de Console, d’un compte et du droit d’exécuter un agent. Vous allez envoyer une requête, poursuivre dans le même fil, puis apprendre à examiner le travail ou à créer une branche. Pour déployer Service vous-même, suivez le [démarrage rapide](get-started.md). Console est l’interface web de Service ; Harness UI est un atelier distinct.

## Se connecter

1. Ouvrez l’URL de Console fournie par votre administrateur.
2. Connectez-vous ou acceptez une invitation et créez votre compte.
3. Sélectionnez l’espace de travail de votre équipe.

Le rôle **runner** autorise l’exécution d’agents ; le rôle **builder** autorise aussi la création de ressources. Les permissions d’organisation et d’espace de travail s’appliquent à l’espace sélectionné. Demandez à un administrateur les autorisations nécessaires. Voir les [rôles](identity.md#roles).

Si vous ne trouvez pas votre espace de travail ou votre agent, donnez à l’administrateur votre adresse e-mail de connexion, le nom de l’espace et celui de l’agent que vous souhaitez exécuter. Demandez-lui de vérifier vos droits dans cet espace.

Pour changer la langue d’affichage, ouvrez votre menu utilisateur et sélectionnez **Language → Display language**. L’option **System** utilise la langue du navigateur si elle est prise en charge, sinon l’anglais. Votre choix est enregistré dans ce navigateur.

## Tester un agent

1. Ouvrez **Sessions → New session**, puis **Choose an agent**.
2. Envoyez une requête adaptée au rôle de l’agent. Avec un agent généraliste, essayez : `Propose deux prochaines étapes à partir de ces notes : le brouillon est prêt, la relecture est en attente et la publication est prévue vendredi.`
3. Lisez la réponse au fil de sa génération. Les appels d’outils et le raisonnement peuvent s’afficher à côté.
4. Poursuivez avec `Peux-tu préciser la première étape ?` Le même fil conserve l’historique des échanges.

Pendant que l’agent travaille, vous pouvez lui envoyer une consigne pour réorienter l’exécution en cours. Pour préparer l’exécution suivante, ouvrez **Run options** à côté du bouton de pièce jointe. Attendez la fin de l’exécution en cours, puis envoyez un nouveau message pour appliquer ces réglages.

Pour revenir plus tard, ouvrez **Sessions** et sélectionnez **Continue thread**. Si la session comporte plusieurs fils principaux, choisissez celui à reprendre ; rechercher un identifiant de fil ouvre directement le fil correspondant. Utilisez **Chat** pour continuer la conversation et **Debug** pour examiner l’exécution.

### Parler à un agent

Dans **Sessions**, choisissez un agent dont le modèle principal fonctionne en temps réel, ou sélectionnez un modèle temps réel dans les options d’exécution. Cliquez sur **Start voice chat** et autorisez l’accès au microphone. Pendant l’appel, vous pouvez parler, écrire, joindre des images si le modèle les accepte et répondre aux demandes d’approbation d’outils. Sélectionnez **End call** pour enregistrer la conversation et revenir au fil. Pour revenir à un échange textuel classique après l’appel, sélectionnez un modèle qui ne fonctionne pas en temps réel. Pour les intégrations applicatives, voir [l’API Realtime (alpha)](realtime.md).

## Créer une branche de conversation

Créez une branche pour explorer une autre piste tout en conservant la conversation d’origine :

1. Sélectionnez **Create branch from here** sous une réponse, ou **Create branch** à côté d’une exécution dans **Debug**.
2. Saisissez le premier message de la branche, par exemple `Propose un plan qui repousse la publication d’une semaine.`
3. Vérifiez le choix d’environnement, puis sélectionnez **Create branch and send**.

La branche reste dans la même session et utilise la révision de l’agent et les options de l’exécution sélectionnée. Changez de fil depuis l’en-tête. Le lien d’origine vous ramène à l’exécution dont la branche a hérité l’historique.

Vous devez avoir le droit d’exécuter l’agent et l’exécution sélectionnée doit avoir cessé de tourner. Vous pouvez créer une branche à partir d’une exécution en attente : la branche refuse les approbations en suspens et marque en échec les appels restés sans réponse, tandis que l’original continue d’attendre. Si l’exécution a échoué ou a été annulée, la branche repart de son dernier point de contrôle enregistré : le travail non enregistré peut manquer.

Par défaut, les deux fils partagent les environnements de fichiers et la mémoire. Pour partir d’un environnement de fichiers neuf, sélectionnez **Environment options → Use a new environment**. Ce choix utilise l’environnement par défaut de l’agent s’il existe et ne copie aucun fichier. La mémoire reste partagée.

## Créer votre propre agent

Avec le rôle builder ou administrateur, utilisez [Agent Composer](agent-composer.md) pour décrire votre agent et examiner la configuration proposée. Pour le configurer manuellement :

1. Vérifiez qu’un modèle utilisable est disponible dans **Models**, ou [ajoutez-en un](get-started.md#add-a-model).
2. Ouvrez **Agents → Create manually**, nommez l’agent, choisissez le modèle et saisissez `Transforme des notes de projet en prochaines étapes concrètes. Réponds brièvement.` dans les instructions.
3. Sélectionnez **Create agent**, puis **Try agent**.
4. Envoyez les notes de la section [Tester un agent](#try-an-agent), lisez la réponse et affinez les instructions si nécessaire.

Après modification, sélectionnez **Save changes**. Chaque modification de configuration crée une révision sous **Versions**. Les nouvelles tâches utilisent la version enregistrée par défaut. Les tâches actives et celles qui reprennent après une approbation gardent leur version d’origine, et les messages épinglés explicitement à une version conservent ce choix. Consultez la [sélection des révisions](agents-and-runs.md#agents) avant de modifier un agent utilisé par une application.

Pour utiliser cet agent depuis une application, ouvrez son menu **Connect to app**. Reportez l’identifiant de l’agent et l’URL de Service affichés dans le [guide d’intégration applicative](connect-application.md).

Ajoutez des [outils](tools.md), des [compétences](skills.md) ou des [sous-agents](agent-configuration.md#subagents) selon les besoins de la tâche.

## Guider le travail

| Situation                                                         | Action                                                                                                                                                                                                                                                                                        |
| ----------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| L’agent pose des questions ou demande votre approbation.          | Répondez à chaque question et choisissez **Approve once** ou **Deny** pour chaque demande. Traitez tous les éléments en attente, puis sélectionnez **Submit responses**. L’exécution reprend une fois le lot de réponses accepté ; un message ordinaire ne lève pas la suspension.            |
| Vous devez changer l’orientation du travail en cours.             | Envoyez un autre message pendant que l’exécution est active, ou arrêtez-la.                                                                                                                                                                                                                   |
| La tâche requiert des fichiers ou des commandes.                  | Sélectionnez un environnement dans **Run options** ou définissez un [modèle d’environnement](environments.md#templates) par défaut pour l’agent.                                                                                                                                              |
| Plusieurs conversations doivent partager les mêmes connaissances. | Sélectionnez des [Memory Spaces](memory.md#memory-spaces) dans les réglages par défaut de l’agent ou avec **Memory** dans la session. Utilisez les [montages autonomes](standalone-memory.md#mount-a-memory-on-a-thread) pour les stockages existants de fichiers ou de souvenirs structurés. |

## Examiner une réponse

Sélectionnez **Inspect execution** dans **Sessions** ou basculez la conversation dans **Debug**. Repérez la vue qui répond à votre question :

| Question                                       | Où chercher                                                                                                                                                                                                                                                                                                                         |
| ---------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Pourquoi l’exécution a-t-elle échoué ?         | Ouvrez ses détails pour examiner l’erreur. Au besoin, transmettez l’identifiant d’exécution à l’administrateur. Voir [Dépanner une requête ou une exécution](monitoring.md#troubleshoot-a-request-or-run).                                                                                                                          |
| Quelle configuration a produit cette réponse ? | Sélectionnez le modèle dans **Chat**, ou **Agent** ou **Configuration** dans **Debug**. La vue en lecture seule combine la révision de l’agent utilisée pour l’exécution et ses réglages spécifiques. Les sections modifiées portent la mention **Overridden**. Les modifications ultérieures de l’agent n’affectent pas cette vue. |
| Combien la conversation a-t-elle coûté ?       | Cliquez sur le coût de la session dans l’en-tête de **Debug** pour obtenir le détail par modèle et par exécution. Dans **Details**, retrouvez la consommation, la configuration, les tentatives et l’origine d’une exécution.                                                                                                       |
| Qui a envoyé le message ?                      | Sélectionnez le nom de l’expéditeur pour afficher ou copier son e-mail ou son identifiant de compte. Le message affiche l’heure d’envoi d’origine et le profil actuel de l’expéditeur. Vos messages portent la mention **You** ; ceux d’un compte de service, **Service account**.                                                  |

Les mesures d’usage couvrent les tokens d’entrée, les tokens d’entrée en cache, le taux de succès du cache, les tokens de sortie, le délai avant le premier token (TTFT), le débit de sortie et le coût. Les tokens en cache font partie des tokens d’entrée. Dépliez un appel au modèle pour consulter ses temps propres. Chaque réponse indique aussi le modèle et le nombre de réglages spécifiques. Les messages en file d’attente, les consignes en cours d’exécution et l’historique hérité dans une branche conservent leurs expéditeurs respectifs.

Vous pouvez ensuite affiner l’agent dans [Agent Composer](agent-composer.md), le [connecter à votre application](connect-application.md) ou consulter les [concepts de base](core-concepts.md) pour comprendre le modèle des conversations.
