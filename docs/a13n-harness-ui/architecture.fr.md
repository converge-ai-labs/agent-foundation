---
title: 'Architecture de Harness UI : moteur App, stockage hybride et collaboration'
sidebarTitle: Architecture détaillée
description: Découvrez le moteur local HarnessUiApp, les cinq niveaux de stockage YAML, SQLite et par adressage de contenu, les verrous POSIX protégeant le WAL et les brouillons collaboratifs CRDT.
---

`a13n-harness-ui` alimente le TUI, WebUI, l’adaptateur ACP sur stdio, l’API HTTP, le MCP d’administration, le Bot et le Coordinator avec un même moteur local. Il fonctionne sans PostgreSQL, Redis ni démon worker en arrière-plan. Pour la configuration courante et l’intégration, consultez la [référence de configuration](configuration.md) et [Intégrer l’application Python](embedding.md).

## Un même moteur `HarnessUiApp` pour toutes les interfaces

Toutes les interfaces interactives et programmatiques appellent le même composant asynchrone `HarnessUiApp` au sein du processus :

```mermaid
flowchart TB
    subgraph Surfaces["Interfaces interactives et programmatiques"]
        TUI["Terminal (TUI)"]
        WebUI["Navigateur WebUI (HTTP + WS)"]
        ACP["ACP (stdio)"]
        MgmtMCP["MCP d’administration (/api/automation/mcp)"]
        Bot["Bot et connecteurs"]
    end

    App["HarnessUiApp (coordination dans le processus)"]

    subgraph Storage["Cinq niveaux de stockage local"]
        YAML["1. Configuration souhaitée, YAML et Markdown<br/>(models/, agents/, mcp/, subagents/)"]
        Plugins["2. Content Plugins dans le répertoire de données<br/>(lots de compétences et d’agents sur Git)"]
        SQLite["3. Pointeurs d’état dans SQLite WAL<br/>(fils, sélections, brouillons, boîte de réception, OAuth)"]
        Objects["4. Objets immuables adressés par contenu<br/>(générations, compositions de Run, HarnessState)"]
        Memory["5. Mémoire du processus<br/>(RootRunReceipt, tâches actives, PTY, présence)"]
    end

    Surfaces --> App
    App --> YAML & Plugins & SQLite & Objects & Memory

    class TUI,WebUI,ACP,MgmtMCP,Bot app
    class App a13n
    class YAML,Plugins,SQLite,Objects,Memory store
```

Alors que [Service](../a13n-service/architecture.md) répartit et reprend le travail entre des workers, Harness UI laisse chaque processus superviser ses propres tâches, sans bail distribué ni sondage de PID. Les processus TUI et WebUI peuvent partager le même répertoire de données : les mises à jour des pointeurs modifiables vérifient la version ou la référence attendue dans de courtes transactions SQLite en mode WAL. Les handles `RootRunReceipt` actifs appartiennent au processus qui exécute l’opération.

## Stockage hybride à cinq niveaux et instantanés de configuration

La séparation des fichiers de configuration souhaitée, des pointeurs modifiables et des instantanés immuables protège à la fois les Runs en cours contre les changements de configuration et le dernier état valide d’une conversation en cas d’échec ou d’annulation d’un tour :

| Niveau et emplacement                                  | Contenu                                                                                                                                                                              | Règle de concurrence et de persistance                                                                                                               |
| ------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. Configuration souhaitée (`~/.a13n-harness-ui/`)** | `a13n-harness-ui.yaml`, `models/`, `agents/`, `projects/`, `devices/`, `mcp/`, `subagents/*.md`                                                                                      | La validation produit une **génération acceptée** et immuable. Si une modification YAML est invalide, la génération précédente reste active.         |
| **2. Content Plugins (`<data>/plugins/`)**             | Arborescences de plugins clonées ou locales (`SKILL.md`, sous-agents Markdown, déclarations MCP)                                                                                     | Sont indexées dans la génération acceptée sans modifier les YAML rédigés par l’utilisateur.                                                          |
| **3. SQLite WAL (`<data>/metadata.db`)**               | Métadonnées modifiables et pointeurs de configuration persistants des Threads ; `last_execution`, `webui_draft`, `inbox_item`, `coordinator`, autorisations MCP OAuth, clés Web Push | Transactions WAL courtes et non bloquantes, hors des appels aux modèles, des opérations d’E/S des outils et des flux.                                |
| **4. Objets immuables (`<data>/objects/`)**            | Générations de configuration normalisées, **compositions résolues** par Run, points de contrôle `HarnessState` racines et enfants                                                    | Objets immuables adressés par leur contenu. Les pointeurs SQLite avancent de manière atomique une fois tous les octets de l’objet écrits sur disque. |
| **5. Identifiants et mémoire**                         | Clés API locales en mode `0600`, magasins d’abonnements CLI partagés (`~/.codex`, `~/.copilot`), `RootRunReceipt` actifs                                                             | Les secrets restent dans les fichiers d’identifiants et la mémoire propre au Run, séparés de `HarnessState` et des transcriptions.                   |

### Protection des verrous consultatifs POSIX dans SQLite WAL

Sous POSIX, l’ouverture suivie de la fermeture d’un descripteur de fichier sur une base SQLite active ou sur ses fichiers annexes `-wal`, `-shm` ou `-journal` libère les verrous consultatifs `fcntl` du processus, même si le descripteur est en lecture seule. Un accès concurrent en écriture peut alors corrompre ou supprimer les fichiers annexes actifs. Avant les migrations, `HarnessUiApp` enregistre les chemins exacts de sa base et de ses fichiers annexes, liens symboliques et liens physiques compris, dans une protection de lecture native propre au processus. Les outils de fichiers Direct Local, les aperçus de fichiers de l’hôte, la lecture du presse-papiers et des pièces jointes et la création d’une branche de Thread passent par cette protection.

## Pointeurs persistants de Thread et compositions immuables de Run

Chaque Thread possède un pointeur `thread_configuration` modifiable qui désigne l’Agent sélectionné, le Model qui remplace éventuellement le défaut, le profil d’environnement, les appareils associés et les serveurs MCP. Lorsque `submit_thread()` admet un Run :

1. L’application résout les sélections du Thread à partir de la **génération de configuration acceptée** et écrit une **composition immuable de Run** qui fige les instructions, la route du Model, les capacités, les serveurs MCP et les racines de l’espace de travail.
2. `last_execution` enregistre la tentative admise dans SQLite avant l’appel au modèle.
3. Si vous modifiez `agents/*.yaml` ou utilisez `/model` pendant la diffusion du Run, celui-ci se termine avec sa composition initiale. Vos modifications s’appliquent au prochain Run.
4. En cas d’échec ou d’annulation du Run, `last_execution` enregistre l’erreur finale pour l’afficher dans l’interface. Le **pointeur de reprise** du Thread reste sur le dernier point de contrôle valide, qui peut contenir un état partiel exporté quand cet export a pu se faire en toute sûreté.
5. Les modifications de fichiers observées sont ajoutées aux métadonnées des résultats d’outils dans le point de contrôle (`a13n.harness-ui.applied_edit`, avec les instantanés exacts `before` et `after`). La visionneuse de diffs affiche ainsi la modification d’origine, même si l’espace de travail a changé depuis.

Les migrations SQLite ne s’appliquent que dans le sens des mises à niveau. Plusieurs processus TUI et WebUI ouverts peuvent donc partager la base lors d’une mise à niveau mineure, sans verrou lié à un retour en arrière du schéma.

## Sous-agents, supervision des commandes Shell et synchronisation en direct

- **Segments des tâches déléguées :** les sous-agents asynchrones (`SubagentOperator`) s’exécutent dans des Threads enfants indépendants, corrélés par `execution_id` et par un index de segment croissant. Chaque `delegate` ou `resume_subagent` ouvre un nouveau segment immuable. Si un segment de reprise échoue, la dernière réponse finale terminée reste disponible pour la pagination de l’interface.
- **Organisation du Coordinator :** promouvoir un Thread lié à un Project au rôle de Coordinator ajoute une ligne `coordinator` (`auto_followup`) et les relations de propriété `coordinator_worker` dans une seule transaction SQLite atomique, sans dupliquer les tables d’historique des Threads.
- **Reprise de la supervision Shell après redémarrage :** quand `tools.execution.mode: auto` (ou un appel Shell en arrière-plan) détache une commande longue, SQLite conserve l’enregistrement figé de l’exécution et les identifiants exacts de la session Envd et du processus. Si `HarnessUiApp` redémarre et que le démon externe `a13n-envd` et sa session sont encore actifs, la nouvelle instance reprend la supervision de la commande et récupère son résultat sans la relancer. Les appels Python internes qui n’ont pas de démon externe passent à `lost`.
- **`watch_thread` sans course et brouillons CRDT :** `app.watch_thread()` enregistre l’abonné en mémoire **avant** de lire l’instantané SQLite et le point de contrôle, pour capturer toutes les transitions entre l’affichage initial et la diffusion en direct. `LiveCursor` et `SummaryCursor` incluent un identifiant d’époque du processus qui oblige le client à relire l’état au redémarrage du serveur. Les brouillons du navigateur se synchronisent séparément via une ligne CRDT Yjs de taille limitée (`<= 512 KiB`) dans `webui_draft`. La saisie collaborative et les pièces jointes non envoyées survivent au rechargement de la page jusqu’à ce qu’un utilisateur les envoie.
