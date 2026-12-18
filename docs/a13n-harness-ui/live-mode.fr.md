---
title: Mode vocal Live
description: Configurez les conversations vocales Codex dans la WebUI, coordonnez des tâches via le Thread Live et écoutez les résultats pendant que le travail se poursuit.
---

Le **mode vocal Live** permet de dialoguer avec un agent en audio bidirectionnel via WebRTC tout en naviguant dans la WebUI. Codex Live gère l’échange vocal. Un Thread Live persistant exécute les tâches déléguées ou coordonne le travail dans d’autres Threads. Les tâches continuent après la fin de l’appel ; consultez les résultats dans le Thread qui a exécuté chaque tâche.

## Activer Live

Configurez un [Model natif avec un abonnement Codex](models-and-authentication.md#codex-model-example) et connectez-vous à un compte qui donne accès à Codex Live. Ouvrez la WebUI en HTTPS ou sur `localhost` dans un navigateur qui prend en charge le microphone.

1. Ouvrez **Settings → Chats → Live voice** (`/settings/chats#live`) et activez **Live**.
2. Dépliez **Voice settings** et choisissez un **Codex model** existant. Live requiert `authentication.kind: codex_subscription`.
3. Choisissez une voix compatible, telle que `cove` ou `juniper`. Réglez **Workspace files** pour autoriser ou non le moteur d’exécution Live à lire et modifier les fichiers de son espace de travail.
4. Enregistrez les réglages et sélectionnez **Open Live**, ou ouvrez **Live** depuis le menu de l’espace de travail.
5. Sélectionnez **Start voice** et autorisez le microphone. Attendez l’état **Connected**, puis parlez naturellement. Vous pouvez interrompre la réponse orale.
6. Essayez une courte demande, par exemple : *« Crée une tâche pour examiner les dernières modifications de mon projet. »* Vérifiez les sous-titres et écoutez la réponse.
7. Pour terminer l’appel, sélectionnez **Stop** dans l’en-tête de l’espace de travail ou **Stop voice** sur la page Live.

Vous pouvez aussi configurer Live dans le fichier racine `a13n-harness-ui.yaml` :

```yaml title="a13n-harness-ui.yaml"
live:
  enabled: true
  model: model-codex
  voice: cove
  files_enabled: true
  instructions: "Keep spoken answers concise and natural."
```

Remplacez `model-codex` par l’identifiant de votre Model avec abonnement Codex, puis exécutez `a13n-harness-ui config validate`. Le Model choisi assure l’exécution des tâches Live et fournit le groupe de comptes d’abonnement pour la voix. La synthèse vocale utilise le préréglage du runtime Codex Live. Le microphone reste coupé tant que vous ne sélectionnez pas **Start voice**.

## Parler et travailler en parallèle

Les demandes qui nécessitent des outils, des fichiers, une connaissance du projet ou une coordination sont confiées au Thread Live. Il démarre un Run s’il est au repos ou transmet des instructions supplémentaires au Run actif s’il est compatible.

1. Décrivez la tâche et précisez le Project ou le Thread cible si le travail relève d’un projet existant.
2. Le moteur d’exécution Live utilise les notes, les tâches, la collaboration entre Threads, les fichiers de son espace de travail si autorisés et la mémoire globale sur fichiers si activée. Son espace de travail est `<configuration-directory>/live-workspace`. Il n’hérite ni du Project, ni du shell, ni des serveurs MCP, plugins, compétences, accès CodeAct ou sous-agents de l’Agent par défaut. Les tâches plus larges sont coordonnées via d’autres Threads racine ou des coordinateurs dotés des outils nécessaires.
3. Sélectionnez **Open tasks & decisions** pour ouvrir le Thread Live, suivre la coordination et traiter les décisions en attente. Ouvrez le Thread d’une tâche déléguée pour voir le détail de son exécution et ses résultats.
4. Continuez à naviguer dans le même onglet de la WebUI tout en parlant. L’indicateur **Microphone on** et la commande **Stop** restent accessibles dans l’en-tête.
5. Arrêtez le mode vocal quand vous le souhaitez. Pour arrêter aussi une tâche, annulez-la séparément dans son Thread.

Chaque processus de l’application confie la session vocale à un seul navigateur. Le rechargement de la page, la fermeture de la WebUI ou la perte de connexion met fin à l’appel. Sélectionnez à nouveau **Start voice** pour vous reconnecter. Si vous modifiez les réglages Live pendant l’appel, redémarrez le mode vocal avant de soumettre une autre tâche.

## Résultats et comptes rendus

Lorsque le moteur d’exécution Live enregistre un résultat de réussite, il transmet le texte final à Codex Live pour la réponse orale. Lorsqu’une décision est en attente, la réponse vous renvoie vers le Thread Live. Les sorties partielles, le raisonnement privé et l’activité des outils ne sont pas lus automatiquement.

Les autres Threads racine et les coordinateurs peuvent transmettre un compte rendu à un appel actif avec l’outil de messagerie entre Threads :

```python
send_thread_message(
    thread_id="live",
    message="The requested unit tests passed. Review the results in this Thread.",
    kind="report",
)
```

- `kind="report"` envoie au modèle vocal un texte avec sa source pour préparer une mise à jour orale.
- `kind="task"` soumet une tâche à l’exécuteur Live, sous réserve de l’exécution en cours et des décisions en attente.
- Les workers gérés et les Threads enfants transmettent leurs résultats à leur Thread propriétaire ou à leur coordinateur ; ils ne peuvent pas écrire directement à la destination Live.
- Si le mode vocal est hors ligne, le message est ignoré avec `live_offline`. Il n’est pas rejoué à la reconnexion ; les résultats restent disponibles dans le Thread d’origine.

Les transcriptions finales des échanges vocaux sont conservées séparément de l’historique des tâches. Un nouvel appel peut s’appuyer sur les échanges vocaux récents. Consultez le Thread d’origine pour le résultat complet de la tâche.

## Confidentialité et erreurs de connexion

L’audio circule directement entre votre navigateur et OpenAI via WebRTC chiffré. Harness UI gère la connexion, les sous-titres et la délégation des tâches. Les identifiants d’abonnement restent dans le backend. OpenAI traite les paroles et le contexte de conversation transmis. Le contenu lu par un exécuteur peut entrer dans ses requêtes au modèle, et les résultats à lire à voix haute entrent dans le contexte vocal. Réglez les accès aux fichiers et les permissions des tâches en conséquence.

| Problème courant                             | Solution                                                                                                                          |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| **Bouton Start voice désactivé**             | Activez Live dans **Settings → Chats → Live voice** et choisissez un Model avec abonnement Codex.                                 |
| **Accès au microphone bloqué**               | Autorisez le microphone et utilisez HTTPS ou `localhost`.                                                                         |
| **Session Live détenue par un autre onglet** | Arrêtez le mode vocal dans l’onglet propriétaire avant de le lancer dans un autre onglet ou navigateur.                           |
| **Connexion Codex refusée**                  | Vérifiez le compte d’abonnement sélectionné, son accès à Codex Live et la connectivité à ChatGPT et à OpenAI.                     |
| **Voix non prise en charge**                 | Choisissez une voix actuelle, telle que `cove`. Les anciennes valeurs `marin` et `cedar` ne permettent plus de démarrer un appel. |
| **Connexion perdue**                         | Vérifiez l’accès au réseau et lancez manuellement un nouvel appel.                                                                |
| **Une tâche attend une décision**            | Sélectionnez **Open tasks & decisions** et traitez la décision dans le Thread Live.                                               |
| **Audio coupé pendant une tâche**            | Consultez le Thread de la tâche : elle continue après l’arrêt ou la perte du mode vocal.                                          |
