---
title: Mémoire d’agent et exécution durable
description: Suivez la reprise après la panne d’un worker à partir d’un checkpoint, reconstituez l’affichage en direct et décidez quoi conserver dans le contexte, les notes de session ou la mémoire partagée.
date: '2026-12-18'
authors: [a13n team]
---

Un agent passe deux heures à cerner la cause d’un échec de build. Il ouvre un ticket, puis le worker s’arrête brutalement avant d’enregistrer le numéro. Lorsque le worker de remplacement démarre, la conversation indique « Je vais ouvrir le ticket. » Dans l’outil de suivi, le ticket existe déjà. À quelle source l’agent doit-il se fier ?

Pour cette question, l’outil de suivi fait foi. Un checkpoint indique au worker où reprendre. La mémoire d’agent peut lui indiquer comment l’équipe ouvre ses tickets. Chaque source répond à une question différente et peut être à jour alors que les autres ne le sont pas.

## Suivre la panne à partir d’un checkpoint

Dans [Service](/docs/a13n-service/), une exécution correspond à un travail accepté dans un fil. Une tentative est la prise en charge de cette exécution par un worker. Accordez au worker un bail renouvelable et considérez la séquence suivante :

1. Le worker A valide un checkpoint qui contient les éléments attestant l’échec. L’outil de suivi accepte ensuite sa demande d’ouverture de ticket.
2. A téléverse un nouvel objet d’état contenant le résultat, puis perd son bail avant de valider le nouveau pointeur de checkpoint.
3. Après la récupération de la tentative expirée, le worker B peut reprendre la même exécution s’il reste des tentatives et qu’aucune annulation n’est intervenue. B lit le dernier checkpoint **validé**. Il y trouve les éléments attestant l’échec, mais aucun numéro de ticket.
4. A revient et tente de publier son état plus récent. La base de données refuse l’écriture du worker dont le bail a expiré.

Ce [verrouillage par bail (lease fencing)](/docs/a13n-service/architecture/) fonctionne ainsi : chaque tentative téléverse son état sous une nouvelle clé d’objet. Une courte transaction PostgreSQL vérifie le bail actif avant de modifier le pointeur. L’ancien worker peut terminer son téléversement sans écraser l’état de B. Chercher le fichier le plus récent dans le stockage d’objets contournerait cette protection.

L’outil de suivi ne participe pas à cette transaction. Donnez à l’opération d’ouverture du ticket un identifiant stable, par exemple en combinant le dépôt, le commit en échec et le nom du test. Utilisez une clé d’idempotence côté outil de suivi si celui-ci en accepte une. Sinon, inscrivez cet identifiant dans le ticket et recherchez-le avant de réessayer. Si la recherche n’offre qu’une cohérence à terme, l’absence de résultat juste après l’expiration d’un délai laisse l’issue de l’opération incertaine. Vérifiez ce qui s’est passé auprès de l’outil de suivi ou demandez une vérification avant toute nouvelle écriture.

La [reprise des appels d’outil dans Harness](/docs/a13n-harness/state-and-resume/) peut relancer les appels restés sans réponse et déclarés sûrs, en appliquant la politique de reprise sélectionnée et les autorisations à jour. Pour décider si un appel peut être déclaré sûr, testez une panne **après** la réussite de l’écriture distante et **avant** l’enregistrement du résultat. C’est dans cet intervalle qu’un doublon devient possible.

## Reconstituer l’affichage séparément

Supposons maintenant que seul le navigateur s’est déconnecté. Renvoyer le message d’origine déclencherait un nouveau travail. Un observateur doit reconstituer sa vue du travail en cours, qui a pu se poursuivre pendant toute la coupure.

| Qu’est-ce qui s’est arrêté ?        | Quoi récupérer ?                                   | Quoi vérifier ?                                        |
| ----------------------------------- | -------------------------------------------------- | ------------------------------------------------------ |
| Connexion du navigateur             | Affichage actuel et éléments enregistrés           | Flux de session et statut de l’exécution               |
| Processus du worker                 | Exécution à partir du checkpoint validé            | Tentatives rattachées au même identifiant d’exécution  |
| Exécution en attente d’une décision | Une exécution qui prend la suite avec les réponses | Appels en attente et accusé de réception de la reprise |

Une application qui utilise directement [Stream Protocol](/docs/a13n-stream-protocol/) peut enregistrer les éléments affichés et l’état de reprise de l’analyseur à la même position. [`DisplayFold.restore(snapshot)`](/docs/a13n-stream-protocol/replay/) reconstitue cet affichage ; transmettez-lui exactement la portion du flux qui suit la position enregistrée. Rejouer un seul fragment de texte peut dupliquer une partie d’une phrase. En omettre un peut laisser un argument d’outil incomplet.

Le [flux de session de Service](/docs/a13n-service/stream-and-read-results/) gère autrement la reconnexion. Chaque connexion repart de l’état courant. Écartez les affichages incomplets, remplacez la plage concernée à la réception de `items` et laissez une nouvelle trame `items` combler une lacune signalée par `gap`. Récupérez les éléments enregistrés des exécutions terminées pendant la déconnexion. Pour le numéro du ticket, consultez le résultat de l’exécution et l’outil de suivi. Même un affichage parfaitement reconstitué peut s’arrêter à « Je vais ouvrir le ticket. »

## Choisir ce dont le modèle a besoin pour la prochaine requête

Deux heures de journaux de build peuvent noyer les quelques lignes qui comptent. Au début d’une nouvelle requête au modèle, le contexte utile peut se résumer au commit en échec, à un cas de reproduction minimal, à un lien vers le journal et à une note indiquant que l’ouverture du ticket reste à confirmer. Conservez le journal d’origine dans un emplacement accessible au prochain worker. Le worker de remplacement peut utiliser un autre [environnement d’exécution](/docs/environments/) et ne pas avoir accès au disque local de A.

L’ingénierie de contexte comporte ici deux volets. La **projection** sélectionne ce que le modèle verra pour cette requête. La **compaction** remplace une partie de l’historique de la conversation par un résumé. Harness peut conserver des tâches et des notes structurées dans `HarnessState` lors de la compaction. Gardez « vérifier le numéro du ticket » dans cette liste jusqu’à ce que quelqu’un puisse fournir le numéro.

### Et si le résumé arrive en retard ?

Supposons qu’un processus en arrière-plan commence à résumer les messages 1 à 40. Pendant ce temps, un développeur ajoute le message 41 : « Le cas de reproduction est différent sur la branche de release. » Remplacer tout l’historique par le résumé ferait disparaître cette correction.

Harness enregistre la longueur et l’empreinte du préfixe en cours de synthèse. À la réception d’un résultat compatible, il remplace ce préfixe et conserve les messages suivants. Si le préfixe a changé, Harness ignore le remplacement devenu obsolète. Le [guide du contexte](/docs/a13n-harness/context/) explique comment l’hôte transmet un résumé terminé. Pour les procédures utiles uniquement lors d’un appel d’outil précis, l’[injection de compétences à la demande](/blog/fr/just-in-time-skill-injection/) évite d’inclure les consignes dans les requêtes précédentes.

## Décider qui doit garder le résultat en mémoire

« Le build 82 a échoué » et « les builds de release utilisent la suite de tests de compatibilité » ne s’adressent pas aux mêmes personnes. Le premier constat relève de l’enquête. Le second pourrait faire gagner une heure à la prochaine personne qui s’en occupera, à condition de vérifier à quelles branches il s’applique.

### Mémoire sur fichiers et mémoire de session

La [mémoire sur fichiers](/docs/a13n-harness/memory/) donne à l’agent une arborescence nommée de fichiers texte dont les modifications sont soumises à un contrôle de version. Une application peut monter la même arborescence dans plusieurs fils. Dans Service, une mémoire sur fichiers autonome peut être rattachée à certains fils. Si un autre auteur modifie un fichier après votre lecture, lisez la nouvelle version et conciliez les modifications.

Dans Service, le réglage facultatif **Mémoire de session** détermine les [Memory Spaces](/docs/a13n-service/memory/) auxquels une session accède et les droits dont elle dispose. Chaque espace repose sur une mémoire sur fichiers. Une exécution ordinaire peut voir `global/` et sa propre sous-arborescence `sessions/{session_id}/`. Une branche créée dans la même session peut s’appuyer sur ces notes. Une autre session qui utilise le même espace voit les consignes partagées et ses propres notes.

Pour cette enquête, consignez le cas de reproduction et l’URL confirmée du ticket dans les notes de session. Gardez `global/MEMORY.md` concis : ajoutez un lien vers un guide des tests de release qui indique la règle applicable aux branches et sa source. Un outil d’organisation de la mémoire peut examiner les notes de plusieurs sessions et proposer des modifications dans une arborescence candidate. Relisez le diff avant de l’appliquer. Un seul échec intermittent ne justifie pas une règle permanente.

## Transmettre une décision avec les éléments à l’appui

Le [coordinateur de Harness UI](/docs/a13n-harness-ui/webui/) peut répartir une longue enquête entre des fils de travail indépendants. Les workers qui s’en chargent sont des agents aux conversations distinctes. Un worker de Service qui prend en charge une tentative sous bail est un processus d’exécution. La distinction compte quand vous attribuez la responsabilité du ticket.

Confiez le cas de reproduction à un agent et la comparaison des branches à un autre. Donnez à une seule personne la responsabilité d’ouvrir le ticket. Demandez à chaque worker de fournir un résultat que le coordinateur peut vérifier auprès d’une source :

> Au commit c18, `test_export` échoue sur la branche de release. Le même test passe au commit c17. Le build 82 contient le journal de l’échec. L’outil de suivi a accepté une demande, mais je n’ai pas pu confirmer le numéro du ticket. Vérifiez qu’aucun ticket n’existe déjà avant d’en ouvrir un.

Le coordinateur peut désormais lever une incertitude sans refaire deux heures d’enquête. L’article [Répartir l’attention dans un même dépôt](/blog/fr/partitioning-attention-in-one-repository/) détaille cette répartition du travail.

Un bon exercice de reprise se termine en vérifiant trois choses séparément : un seul ticket dans l’outil de suivi, un résultat d’exécution enregistré qui pointe vers ce ticket, et une nouvelle session qui connaît la règle de release sans hériter des tâches inachevées de l’incident précédent.
