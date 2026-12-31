---
title: Utiliser la WebUI
description: Collaborez avec des agents dans le navigateur grâce à l’espace de conversation, à l’explorateur de fichiers, aux diffs Git, aux terminaux intégrés et aux workers du coordinateur.
---

La WebUI est l’atelier Harness UI dans le navigateur. Elle partage la même application et les mêmes conversations enregistrées que le TUI. Elle ajoute les Projects, la revue de fichiers et de diffs, des terminaux intégrés, le pilotage du navigateur de l’hôte et des fonctions de collaboration.

| Je veux…                                              | Par où commencer                                                                                                                 |
| ----------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| Obtenir une première réponse                          | [Démarrer le serveur](#start-the-server)                                                                                         |
| Changer d’Agent, de Model ou de répertoire de travail | [Réglages de l’Agent et du Model](#agent-and-model-settings)                                                                     |
| Piloter un travail en cours ou répondre à une demande | [Pilotage](#tool-executions-and-immediate-steering) et [décisions en attente](#pending-questions-approvals-and-external-results) |
| Examiner un fichier ou un diff avec l’Agent           | [Fichiers et modifications](#read-and-capture-host-files-and-git-changes)                                                        |
| Laisser l’Agent naviguer ou annoter une page          | [Navigateur de l’hôte](host-browser.md#browse-on-the-host)                                                                       |
| Inviter un collaborateur ou coordonner des workers    | [Partage](#share-a-thread-or-project) et [coordinateur](#work-with-a-coordinator)                                                |
| Exécuter la WebUI à distance ou derrière un proxy     | [Exploiter et redémarrer la WebUI](running-webui.md)                                                                             |

## Démarrer le serveur

Installez Harness UI en suivant le [guide d’installation](installation.md), puis lancez :

```bash
a13n-harness-ui webui
```

1. Attendez **WebUI ready** (`http://127.0.0.1:8765` par défaut) et ouvrez le lien de connexion affiché.
2. Au premier lancement, connectez un Model dans l’assistant de configuration, choisissez **Full Control** ou **Sandbox**, puis sélectionnez **Save and start chatting**.
3. Envoyez une courte requête de test pour vérifier la connexion au modèle de bout en bout.

Pour changer le port ou désactiver les outils natifs de l’hôte (**Files**, **Changes**, **Terminal**, **Browser**) :

```bash
a13n-harness-ui webui --host 127.0.0.1 --port 9000
a13n-harness-ui webui --no-share-computer
```

```mermaid
flowchart TB
    Browser["Navigateur"] -->|Fichiers, modifications, terminal| Host["Compte du serveur WebUI"]
    Browser -->|Envoyer une requête| App[HarnessUiApp]
    App --> Agent["Run de l’Agent"]
    Agent --> Environment["Environnement ou appareil sélectionné"]

    class Browser app
    class App,Agent a13n
```

La clé de connexion de l’instance donne un accès complet à l’atelier et à l’hôte. Pour les invités, utilisez un [lien de partage](#share-a-thread-or-project). Pour des identités managées et le RBAC, utilisez [Service](../a13n-service/index.md).

## Organiser les Projects et travailler dans une conversation

Le menu latéral permet de passer de **Projects** (regroupement par répertoire) à **Conversations** (liste **Recent** commune à tous les Projects).

1. Sélectionnez **Add project**, nommez le Project et rattachez un ou plusieurs répertoires du serveur.
2. Sélectionnez **Home** ou **+** sur un Project pour démarrer une conversation. Vous pouvez aussi démarrer une conversation sans Project.
3. Vérifiez **Agent & Model settings**, rédigez votre requête et appuyez sur **Send**.

### Actions courantes dans une conversation

Faites un clic droit sur une conversation de la barre latérale ou ouvrez son menu à trois points pour accéder aux mêmes actions. La liste des conversations archivées propose de restaurer ou supprimer chaque conversation éligible.

| Action                                          | Procédure                                                                                                                                                                                                                                                                                     |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Envoyer ou insérer un saut de ligne             | Par défaut, `Enter` envoie et `Shift+Enter` insère une nouvelle ligne                                                                                                                                                                                                                         |
| Joindre des fichiers                            | Joignez, collez ou déposez des fichiers dans la zone de saisie                                                                                                                                                                                                                                |
| Chercher des conversations                      | Sélectionnez **Search** ou appuyez sur `Cmd/Ctrl+F`                                                                                                                                                                                                                                           |
| Renommer, mettre en favori, archiver, supprimer | Ouvrez le menu **…**. **Delete chat** est définitif : arrêtez d’abord le travail actif                                                                                                                                                                                                        |
| Dupliquer ou créer une branche                  | Choisissez **… → Fork conversation**, ou survolez une réponse puis choisissez **Branch in new chat**                                                                                                                                                                                          |
| Modifier un message envoyé                      | Survolez le message et choisissez **Edit message**. Sélectionnez la coche pour le renvoyer dans la conversation                                                                                                                                                                               |
| Parcourir l’historique                          | Accédez à l’une des 12 dernières entrées depuis la colonne de gauche. L’**Historique des entrées** affiche les plus récentes en premier. Choisissez **Charger les entrées précédentes** pour remonter plus loin. Sur écran étroit, faites défiler la conversation pour afficher l’historique. |
| Examiner la consommation et le coût             | Ouvrez les statistiques de la conversation pour voir le total de jetons et le coût estimé en USD par modèle                                                                                                                                                                                   |

Une modification remplace le message sélectionné et tout ce qui suit. Pendant la modification, gardez ou retirez les pièces jointes existantes. Si un Run est actif, **Stop & send** l’arrête avant d’envoyer le nouveau message. Appuyez sur `Escape` pour annuler la modification et laisser le Run se poursuivre.

Pour exiger `Ctrl+Enter` (`⌘+Enter` sur les appareils Apple), ouvrez **Settings → Chats → Chat input**, modifiez **Send messages with** et enregistrez. Le réglage est stocké dans la configuration de l’instance sous `webui.send_shortcut` et s’applique à tous les navigateurs. Dans ce mode, `Enter` et `Shift+Enter` insèrent tous deux une nouvelle ligne. Sur les appareils principalement tactiles, la touche Entrée du clavier à l’écran insère une nouvelle ligne dans les deux modes.

Pour inciter les Agents à résumer les historiques longs avant de démarrer une tâche, ouvrez **Settings → Chats → Context & follow-ups** et activez **Suggest summarizing before a new task**. Le **New-task summary threshold (%)** vaut par défaut 50 % de la fenêtre de contexte du Model. Ajustez-le si besoin et enregistrez. Le rappel peut apparaître lorsqu’une conversation native ou un worker de coordinateur au repos démarre un nouveau Run, ou lorsqu’une reprise liée donne une nouvelle tâche à un sous-agent existant. Le pilotage d’un Run actif ne déclenche pas ce rappel.

Ce réglage est désactivé par défaut dans l’instance. Dans le YAML, définissez `webui.new_run_summary_reminder` sur `{ enabled: true, threshold: 0.75 }` pour l’activer à 75 %. Vous pouvez [surcharger ce seuil par Agent](extensions-and-mcp.md#context-management).

Pour personnaliser les raccourcis de l’atelier, ouvrez **Settings → Chats → Keyboard shortcuts**, attribuez une combinaison à chaque action et enregistrez. Par défaut, `Ctrl+F` (`⌘F` sur les appareils Apple) ouvre la recherche de conversations. Le terminal utilise `` Ctrl+` `` pour s’ouvrir ou se fermer, et `` Ctrl+Shift+` `` pour créer une session. Les autres raccourcis sont désactivés au départ. Choisissez **Off** pour désactiver un raccourci tout en gardant sa commande visible. L’atelier du propriétaire lit ces choix dans `webui.shortcuts`. Si vous éditez le YAML, mettez la valeur `"off"` entre guillemets.

Pour ouvrir une nouvelle conversation dans un onglet, utilisez `Ctrl+Shift+O` (`⌘⇧O`). Depuis une conversation de Project, le raccourci présélectionne le même Project. Les navigateurs réservent généralement `Ctrl+N` (`⌘N`) à une nouvelle fenêtre. Utilisez-le dans une application installée ou un shell de bureau. De même, sous macOS, réservez `⌘,` à une fenêtre d’application installée ou à un shell de bureau : le navigateur utilise ce raccourci pour ses propres paramètres. Les éditeurs gardent leur recherche locale, et le navigateur de l’hôte et le terminal conservent leur propre saisie clavier.

Les messages et les aperçus Markdown rendent les formules LaTeX (`$inline$` et `$$display$$`). Les brouillons partagés survivent au rechargement ; une icône de crayon les signale dans la barre latérale jusqu’à leur envoi ou leur effacement.

## Réglages de l’Agent et du Model

Cliquez sur le Model actuel au bas de la zone de saisie pour sélectionner l’**Agent**, le **Model** et les commandes prises en charge, comme **Thinking** ou **Fast**. Les choix sont enregistrés pour cette conversation et s’appliquent au Run suivant. Choisissez **Agent default** pour suivre le Model de l’Agent, ou **Default** sur un réglage pour hériter de la valeur du Model. Changer d’Agent ou de Model réinitialise les réglages enregistrés.

Ouvrez **Chat options → Environments** pour choisir le mode d’exécution local et les répertoires de travail. **Follow Project** suit les répertoires du Project. Les workers gérés peuvent choisir **Follow Coordinator**. Choisissez **Custom** pour modifier une copie des réglages dans cette conversation, puis **Save**. **Chat Details → Configuration** affiche les mêmes options. Vous pouvez les modifier pendant un Run ; il conserve ses réglages d’origine. Les options de l’agent ACP distant, comme son Model, restent modifiables au repos.

## Exécutions d’outils et pilotage immédiat

- **Piloter :** envoyez une consigne pendant que l’Agent travaille. Par défaut (`input.steering_mode: immediate`), elle interrompt la génération du modèle ou libère les attentes d’outils compatibles. Définissez `queued` dans la [configuration](configuration.md#built-in-tools-and-subagents) pour attendre le prochain point sûr.
- **Travail en arrière-plan :** ouvrez **Background work → View all** pour inspecter ou annuler les exécutions d’outils conservées et encore actives.
- **Stop :** annule le Run actif et suspend les réveils automatiques de fin de tâche jusqu’à votre prochain message.

## Questions, approbations et résultats externes en attente

Lorsqu’un Agent pose une question asynchrone, une carte apparaît au-dessus de la zone de saisie. Choisissez les options ou saisissez une réponse libre, puis sélectionnez **Send answer**. Vous pouvez poursuivre la conversation, parcourir plusieurs questions, replier la carte sans perdre votre brouillon ou sélectionner **Dismiss** pour la fermer sans réveiller l’Agent. Les questions asynchrones survivent à un redémarrage et seul le propriétaire les voit.

Dans **Settings → Chats**, choisissez **Sync (blocking)** pour suspendre le Run à chaque question.

Répondez dans les cartes les plus récentes de la conversation pour traiter les décisions en attente et les sollicitations ACP ou MCP. Si vous consultez d’anciens messages, sélectionnez **Response needed** pour revenir au bas de la conversation et examiner la demande. Envoyez votre réponse depuis la carte elle-même.

| Demande             | Action                                                                                |
| ------------------- | ------------------------------------------------------------------------------------- |
| Question            | Choisissez une option ou saisissez une réponse libre                                  |
| Approbation d’outil | Vérifiez la commande et les arguments, puis sélectionnez **Approve once** ou **Deny** |
| Résultat externe    | Saisissez le résultat JSON sous **Provide a result**                                  |
| Plusieurs demandes  | Traitez tous les éléments du lot, puis sélectionnez **Submit responses**              |

### Délais des questions et des approbations

Chaque lot de décisions bloquantes partage un compte à rebours côté serveur (`tools.interaction_timeout_seconds`, 120 secondes par défaut). À son expiration, les approbations sont refusées et les questions sans réponse invitent l’Agent à avancer sur la base d’hypothèses raisonnables.

## Lire et capturer des fichiers et des modifications Git de l’hôte

Avec un Project rattaché et le partage de l’ordinateur activé :

- **Files :** parcourez les répertoires, prévisualisez du Markdown, recherchez (`Cmd/Ctrl+F`), renommez, téléversez ou supprimez des fichiers. Sélectionnez des lignes et cliquez sur **Add to chat** pour joindre un instantané.
- **Changes :** inspectez les diffs Git et joignez les portions sélectionnées directement à la zone de saisie.
- **Terminal :** ouvrez un terminal natif partagé, exécuté sous le compte du serveur.
- **Navigateur de l’hôte :** laissez l’Agent naviguer ou annotez des captures ensemble. Voir le [navigateur de l’hôte](host-browser.md#browse-on-the-host).
- **MCP Apps interactives :** les [MCP Apps](mcp-apps.md) activées s’affichent à côté des résultats d’outils. Utilisez **Open App** puis **Activate interactions** pour interagir.

### Travailler dans un worktree Git séparé

Dans un Project Git en **Full Control** avec le partage de l’ordinateur activé, ouvrez **Chat options** près de la zone de saisie, activez **Worktree** et envoyez votre tâche. L’Agent suit les conventions du projet pour créer et enregistrer un worktree Git isolé. Vous pouvez aussi lui demander de lier un worktree, une pull request, une issue ou toute URL HTTP(S) dans une conversation existante.

Ouvrez **Activity** dans l’en-tête de la conversation. Des icônes de worktree et de lien y apparaissent lorsque des références existent. **Worktrees** et **Links** y côtoient **Tasks** et **Notes**. **View all** ouvre un onglet dédié. Utilisez **Changes**, **Files** ou **Terminal** pour ouvrir le worktree à son emplacement. **Unlink** retire le raccourci et laisse les fichiers sur disque. Les liens suivent les duplications et branches de conversation ; les invités à accès limité ne voient ni les worktrees ni les liens.

## Saisie vocale

1. Ouvrez **Settings → Chats → Dictation**, choisissez **Codex subscription** ou un Model à entrée audio et activez **Voice input**.
2. Cliquez sur le microphone dans la zone de saisie ou dans un commentaire **Add to chat**, parlez, puis sélectionnez **Stop**.
3. La transcription finale est insérée au curseur sans être envoyée. La capture du microphone exige `localhost` ou HTTPS.

Avec un **abonnement Codex**, le texte des enregistrements longs s’affiche pendant que vous parlez. Si un segment audio échoue, sélectionnez **Réessayer**. Après l’arrêt, sélectionnez **Utiliser le texte brut** pour insérer la transcription sans attendre la correction. Lorsque les commandes de dictée ont le focus, **Entrée** arrête l’enregistrement et **Échap** annule la dictée.

## Consulter la boîte de réception

La boîte **Inbox** rassemble les livrables demandés, les jalons importants et les alertes de décision de vos conversations. Si un élément est marqué **Needs you**, ouvrez sa conversation d’origine pour répondre à la question structurée ou écrire une réponse.

1. Ouvrez **Inbox** sous la recherche des conversations. Les éléments **Needs you** précèdent **Updates**.
2. Cliquez sur une ligne pour la lire sur place, choisissez **Open in chat** pour rejoindre le tour d’origine ou **Mark as done** pour la classer comme terminée.
3. Utilisez les deux icônes à côté de **Needs you** ou **Updates**. **Mark all as read** marque les éléments comme lus et les laisse dans **Open**. **Mark all as done** déplace toute la section vers **Done**. Les deux actions incluent les éléments non chargés.
4. Dans une conversation, utilisez l’enveloppe et la coche de la carte **Sent to Inbox** pour modifier l’état de lecture ou de traitement sans quitter la conversation. Sur une carte terminée, choisissez **Move back to Open** pour la rouvrir.

Par défaut, consulter la dernière sortie enregistrée dans une conversation au premier plan, envoyer un message ou répondre à une décision marque les éléments précédents de la boîte comme lus. Désactivez **Settings → Chats → Inbox → Automatically mark Inbox items as read in chats** (`inbox.auto_mark_read: false`) pour empêcher le marquage automatique. Ouvrir un élément directement le marque toujours comme lu. Le réglage distinct **Let agents post to Inbox** autorise la publication pour les nouveaux Runs (`inbox.enabled`).

## Partager un fil ou un projet

1. Sélectionnez **Partager** dans un fil ou dans le menu d’un projet. Sous **Inclure**, choisissez le fil actuel ou tous les fils du projet.
2. Choisissez **Lecture seule** ou **Envoyer des messages**, puis la durée de validité du lien : **1 heure**, **1 jour** (par défaut), **7 jours** ou **N’expire jamais**. Un lien sans date d’expiration reste utilisable tant que le fil ou le projet partagé est disponible et que le lien n’a pas été révoqué.
3. Sélectionnez **Créer un lien**, puis **Copier le lien**. Le secret n’est affiché qu’une fois. Gérez ou révoquez les liens sous **Gérer les liens**.

Si plusieurs processus WebUI partagent un répertoire de données, mettez à niveau et redémarrez tous les processus qui gèrent le partage avant de créer le premier lien avec l’option **N’expire jamais**. Les versions antérieures ne peuvent ni lister ni ouvrir ces liens. Les liens existants et les nouveaux liens à durée limitée restent utilisables pendant la mise à niveau.

> [!IMPORTANT]
> Réservez les liens **Envoyer des messages** aux collaborateurs de confiance. Leurs requêtes utilisent les outils configurés de l’Agent et les permissions de son environnement. Les invités ne peuvent pas changer les réglages, approuver des outils ni utiliser les fonctions natives Fichiers et Terminal.

## Travailler avec un coordinateur

Un coordinateur (Coordinator) planifie le travail, en délègue des parties à des conversations de worker indépendantes et examine leurs résultats. Les workers signalent les blocages à leur coordinateur. Si la prochaine action dépasse le périmètre convenu, le coordinateur vous demande de l’autoriser, de la restreindre ou de l’arrêter.

1. Choisissez un Project, activez **Coordinate agents** dans **Chat options**, puis envoyez votre objectif. Vous pouvez aussi convertir une conversation de Project au repos avec **Make Coordinator**.
2. Dépliez le coordinateur dans la barre latérale pour inspecter ses workers, ou sélectionnez **New worker** pour leur attribuer directement une tâche.
3. Utilisez **Pause/Enable automatic follow-up** dans le menu du coordinateur pour choisir si la fin d’un worker réveille automatiquement le coordinateur.

Pour présélectionner **Coordinate agents** dans les nouvelles conversations d’un Project, activez **Settings → Chats → New chats → Coordinate agents by default**, puis enregistrez. Le réglage d’instance est `webui.coordinator_by_default` (désactivé par défaut). Vous pouvez encore désactiver **Coordinate agents** avant le premier message.

## Collaboration entre Agents

Les conversations racines indépendantes, dont les coordinateurs, Bot et Live, peuvent rechercher et consulter les conversations racines visibles dans tous les Projects. Les workers gérés ne voient que leur propre conversation et celle de leur coordinateur, et écrivent uniquement à ce dernier.

| Outil                        | Création ou destination                                                                                                                                    | Qui peut l’appeler                                                                        |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| `list_threads`, `get_thread` | Rechercher les conversations visibles ou consulter leur historique et leur Run en cours                                                                    | Conversations racines indépendantes et workers, dans le périmètre décrit ci-dessus        |
| `create_thread`              | Créer une conversation indépendante dans un Project quelconque ou sans Project ; `coordinator=true` crée un coordinateur dans un Project                   | Conversations racines indépendantes                                                       |
| `create_worker`              | Conversation de worker gérée dans le Project du coordinateur                                                                                               | Coordinateurs uniquement                                                                  |
| `spawn_subagent`             | Exécution enfant dans la conversation courante                                                                                                             | Conversations racines autorisées à créer des sous-agents dynamiques                       |
| `send_thread_message`        | Envoyer un message de suivi ou réorienter un Run en cours                                                                                                  | Conversations racines indépendantes ; les workers écrivent uniquement à leur coordinateur |
| `stop_thread`                | Demander l’arrêt du Run en cours d’une autre conversation à partir du reçu obtenu avec `get_thread` ; pour Live, utiliser les commandes de la session Live | Conversations racines indépendantes                                                       |

Demandez par exemple à un coordinateur d’ouvrir une conversation distincte pour préparer une sortie dans le Project QA. Le coordinateur vous envoie le lien. Pour déléguer du travail et recevoir les comptes rendus par son intermédiaire, demandez-lui un worker. Si la création par les Agents est désactivée, utilisez le bouton **+** à côté du Project.

Ouvrez **Settings → Agents** pour régler la politique de création :

- **New chats & workers :** autorisez tous les Agents configurés ou une sélection, ou désactivez la création à l’initiative des agents. La création manuelle reste disponible.
- **Subagents :** activez la création dynamique, sélectionnez les rôles intégrés et fixez le nombre maximal d’exécutions concurrentes.
- **Allowed models :** ajoutez des Models pour les délégations et les remplacements de modèle dans les conversations ou chez les workers. Les sous-agents peuvent toujours utiliser **Current chat model**. Sélectionnez son étoile pour effacer une valeur par défaut fixe.

Utilisez **When to use** dans l’éditeur d’un Agent ou d’un Model pour décrire les tâches auxquelles il convient. Vous pouvez aussi modifier la description depuis la ligne de la politique sélectionnée.

## Consulter la mémoire et configurer l’atelier

- **Mémoire :** ouvrez **Memory** en bas à gauche pour consulter les fichiers de mémoire globale ou du Project et les exécutions automatiques de rangement. Gérez les réglages sous **Settings → Memory**.
- **Paramètres :** utilisez **Settings** pour configurer **Agents**, **Models**, **Accounts & API keys**, **Connections** (MCP et plugins), **Environments**, **General** (Live, notifications, diagnostics) et les **Configuration files** bruts. Voir les [exemples de configuration](configuration-recipes.md) pour les réglages par fichiers.
- **Notifications et PWA :** activez les notifications du navigateur et des tâches sous **Settings → Preferences → Notifications**, puis choisissez **Entire workspace** ou **My runs only** pour les alertes dans l’application et en arrière-plan. **My runs only** inclut les travaux lancés dans tous les onglets de ce profil de navigateur. Les autres appareils ont leur propre réglage. Vous pouvez aussi installer la WebUI via le menu du navigateur en tant qu’application de bureau ou mobile.
- **Exploitation à distance :** consultez [Exploiter et redémarrer la WebUI](running-webui.md) pour les clés d’authentification, les proxys inverses, les redémarrages et les journaux du serveur.
