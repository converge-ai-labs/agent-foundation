---
title: Utiliser le TUI
description: Explorez vos dépôts, pilotez l’Agent, joignez des fichiers, traitez les demandes d’approbation d’outil et reprenez vos travaux depuis le terminal.
---

Après la [configuration](setup.md), lancez le TUI de Harness UI depuis le répertoire d’un dépôt :

```bash
a13n-harness-ui
```

Vérifiez l’Agent, le Model et l’espace de travail actifs avec `/status`, puis saisissez votre tâche. Appuyez sur **Ctrl+O** pour afficher ou masquer les arguments complets des outils, leurs sorties et les diffs.

## Saisie, raccourcis et réglages

La touche **Entrée** s’adapte à l’état du Run :

| État                 | Action de la touche Entrée                                          | Raccourcis de saisie et d’affichage                                                                                                                                     |
| :------------------- | :------------------------------------------------------------------ | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Au repos**         | Envoie le brouillon pour démarrer un tour                           | **Ctrl+J** ou **Alt+Enter** : nouvelle ligne ; **Ctrl+G** : ouvrir le brouillon dans `$VISUAL`/`$EDITOR` ; **Tab** : autocomplétion ; `$` : sélectionner une compétence |
| **Agent au travail** | Transmet une consigne de pilotage au Run actif                      | **Ctrl+O** : détails des outils ; **F2** : panneau des tâches ; **Ctrl+C** : annuler le Run ; **Ctrl+End** : atteindre la fin du flux                                   |
| **Décision ouverte** | Confirme le choix dans la carte d’approbation ou de question active | **Ctrl+T** ou `/history` : historique complet ; **Alt+E** : consulter un texte collé replié (`> 1,000` caractères) ; **Ctrl+D** ou `/exit` : quitter                    |

Changez de modèle ou de niveau de raisonnement et inspectez l’exécution à la volée (voir la [référence des commandes](command-reference.md)) :

| Tâche                           | Commande                                                                     |
| :------------------------------ | :--------------------------------------------------------------------------- |
| **Changer d’Agent ou de Model** | `/agent <agent-id>`, `/model <model-id>`, `/model default`                   |
| **Raisonnement et vitesse**     | `/thinking`, `/pro on\|off\|reset`, `/fast on\|off\|reset`                   |
| **Inspecter l’exécution**       | `/status`, `/environment`, `/subagents`, `/ps`, `/notes`, `/usage [details]` |
| **Affichage et brouillons**     | `/theme auto\|dark\|light`, `/mouse on\|off`, `/recover`                     |

## Approbations et questions

Dans une conversation enregistrée, `/model`, `/thinking`, `/fast` et `/pro` enregistrent le choix pour les prochains Runs. Utilisez `/model default` pour reprendre le Model défini par l’Agent. Une nouvelle conversation utilise le Model mémorisé dans le Project.

Les questions asynchrones apparaissent dans une indication près de la zone de saisie pendant que l’Agent continue à travailler. Appuyez sur **F3**, **Alt+Q** ou saisissez `/questions` pour ouvrir la carte. Si plusieurs demandes sont ouvertes, choisissez-en une dans la liste.

- Utilisez **Haut/Bas** pour choisir une option, **Espace** pour cocher ou décocher une option en sélection multiple, ou **Tab** pour saisir une réponse libre. **Entrée** confirme la réponse et passe à la suivante. La dernière confirmation envoie les réponses, même pendant un Run.
- Depuis la liste des choix, utilisez **Gauche/Droite** pour passer d’une question à l’autre, ou **Ctrl+P/Ctrl+N** pour changer de demande. **Échap** ramène de la saisie aux choix, puis réduit la carte. **Ctrl+C** réduit aussi la carte. Le brouillon et les réponses inachevées sont conservés.
- Appuyez sur **Ctrl+X** pour écarter la demande sans réveiller l’Agent. Dans un script, utilisez `/questions list` pour voir les demandes ouvertes et copier une commande de réponse.

Les approbations d’outil et les questions en mode `sync` suspendent l’exécution et ouvrent une carte de décision :

- **Approbations d’outil :** vérifiez le nom de l’outil, ses arguments et le résumé des risques, puis sélectionnez **Approve once**, **Deny** ou **Deny with reason**. Dans ce dernier cas, votre commentaire aide le modèle à ajuster son plan.
- **Questions structurées :** choisissez avec **Haut/Bas** (utilisez **Espace** pour basculer les options à choix multiples) puis appuyez sur **Entrée**, ou appuyez sur **Tab** pour saisir une réponse libre.

Personnalisez les réglages d’interaction intégrés dans le YAML racine ou celui du Project, puis vérifiez-les avec `a13n-harness-ui config validate` :

```yaml
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  interaction_timeout_seconds: 120
  enable_codeact: true
```

## Pièces jointes, Threads enregistrés, Goals et shell de l’hôte

- **Joindre des fichiers et des captures d’écran :** exécutez `/attach "path/to/file"` ou collez les images du presse-papiers avec **Ctrl+V** ou `/paste-image`. Les fichiers de travail du Thread se trouvent dans `attachments/` (conservé d’un tour à l’autre), `tmp/` (réutilisé d’un tour à l’autre) et `tmp/tool-results/` (nettoyé après le Run).
- **Reprendre une conversation :** exécutez `/resume` pour parcourir les Threads (**Haut/Bas**, **PageUp/PageDown**, **Ctrl+A** pour tous les Projects, **F2** pour renommer, **Entrée** pour charger).
- **Objectifs autonomes sur plusieurs tours :** préfixez un objectif itératif par `/goal`. L’agent l’exécute, vérifie ses résultats et contrôle les critères de réussite au fil des tours :
  ```text
  /goal Refactor the database connection pool, run the test suite, and resolve any regressions.
  ```
- **Lancer directement des commandes sur l’hôte :** préfixez-les avec `!` (par exemple `!git status` ou `!pytest -q`) pour les exécuter immédiatement dans le shell local sans consommer de jetons du modèle.
