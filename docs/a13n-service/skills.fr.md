---
title: Compétences
description: Importez des paquets SKILL.md réutilisables depuis des archives ou des dépôts GitHub dans les espaces de travail de Service, épinglez leurs révisions aux agents et choisissez leur mode de publication.
---

Utilisez une compétence pour fournir à un agent des instructions réutilisables et des fichiers d’accompagnement. L’agent voit une brève entrée de catalogue et lit le `SKILL.md` correspondant selon ses besoins. Ce guide décrit comment créer une compétence de rédaction de notes de version à partir d’un fichier local, puis l’utiliser dans une exécution d’agent.

Pour importer une compétence, vous devez disposer du droit `write` dans l’espace de travail. L’agent a besoin d’un [environnement principal](environments.md) pour charger une compétence importée dans cet espace. Configurez séparément les [outils](tools.md) nécessaires au workflow. Consultez les [compétences de Harness](../a13n-harness/skills.md) pour comprendre le catalogue et la lecture à la demande.

## Compétences intégrées

Pour apprendre à un agent à utiliser Service, sélectionnez **platform-operations** dans sa section **Compétences**, puis enregistrez une révision. Voici le fragment de configuration correspondant :

```json
{"builtin_skills": ["platform-operations"]}
```

Activez aussi les [outils de la plateforme](tools.md#platform-tools) nécessaires. La compétence fournit la procédure à suivre ; les jeux d’outils autorisent son exécution.

`GET /api/v1/builtin-skills` liste les compétences livrées avec la version de Service. Dans Console, ouvrez-en une pour parcourir le `SKILL.md`, ses références et le catalogue du déploiement, afficher le code source ou télécharger le ZIP. Les compétences intégrées sont mises à jour avec le déploiement et n’ont ni identifiant d’espace de travail ni historique de révisions propre. Le paquet de la plateforme inclut `schemas/agent-config.json` et `instance/catalog.json`.

Tous les agents, y compris les copies personnalisées et les sous-agents dynamiques, lisent les compétences intégrées sélectionnées sur les montages en lecture seule de l’hôte, `/platform-skills` et `/platform-instance`, à l’aide des outils de fichiers autorisés. Aucun environnement principal n’est requis. Les compétences importées dans l’espace de travail sont synchronisées dans l’environnement principal via `skill_sync`. Chaque compétence sélectionnée doit déclarer un nom distinct, qu’elle soit intégrée ou importée.

## Format du paquet

Créez un répertoire pour le paquet et enregistrez le fichier suivant sous le nom `SKILL.md` :

```markdown title="SKILL.md"
---
name: release-notes
description: Write release notes from a supplied list of merged pull requests.
---

# Release notes

1. Read the supplied pull-request titles and descriptions.
2. Group changes under Features, Fixes, and Maintenance; omit empty groups.
3. Write one concise bullet per change and include its supplied PR number.
4. Ask for missing source details instead of inventing changes or PR numbers.
```

Depuis ce répertoire, utilisez Python 3 pour créer le ZIP :

```sh
python -m zipfile -c release-notes.zip SKILL.md
```

Vous pouvez inclure des fichiers d’accompagnement et les référencer depuis `SKILL.md` par des chemins relatifs. Placez `SKILL.md` à la racine de l’archive ou dans son unique répertoire de premier niveau. Le document doit être encodé en UTF-8 et comporter des métadonnées YAML en tête de fichier avec `name` et `description`.

Le nom déclaré est celui que voit le modèle et qui sert à nommer le répertoire. Choisissez un nom portable comme `release-notes` : il peut faire au plus 255 octets en UTF-8, sans séparateurs, noms de périphériques ni caractères de nom de fichier réservés, et doit être différent de `.` et `..`.

| Élément             | Limite      |
| ------------------- | ----------- |
| Nombre de fichiers  | 1000        |
| Taille d’un fichier | 8 Mio       |
| Paquet décompressé  | 32 Mio      |
| `SKILL.md`          | 256 Kio     |
| Chemin relatif      | 1024 octets |

Les entrées de l’archive doivent utiliser des chemins relatifs et être stockées sans compression ou compressées avec Deflate. Les liens et les entrées chiffrées sont refusés. Le point d’accès de téléversement impose une limite distincte, `objects.upload_bytes`, de 8 Mio par défaut.

## Ajouter une compétence

1. Ouvrez **Compétences → Importer une compétence** dans Console et choisissez `release-notes.zip`. Vous pouvez aussi importer un répertoire d’un dépôt GitHub public.
2. Ouvrez l’agent, sélectionnez la compétence importée et enregistrez une révision. L’enregistrement épingle la révision exacte de la compétence.
3. Démarrez une conversation avec un [environnement principal](environments.md). Fournissez les descriptions de quelques PR fusionnées et demandez à l’agent d’utiliser `release-notes`.
4. Examinez l’exécution : l’agent doit lire `SKILL.md`, puis produire des notes de version regroupées par catégorie à partir des informations fournies.

Pour une intégration HTTP, commencez par [téléverser le ZIP](files-and-webhooks.md#uploads) et conservez le `upload_id` renvoyé. Envoyez le corps suivant à `POST /api/v1/skills` en remplaçant `upl_...` par cet identifiant :

```json
{"source": {"kind": "upload", "upload_id": "upl_..."}}
```

Vous pouvez aussi envoyer ce corps en indiquant votre dépôt public, votre référence Git et votre répertoire :

```json
{"source": {"kind": "github", "repository": "owner/repo", "ref": "main", "path": "skills/release-notes"}}
```

Service accède à GitHub de façon anonyme et consigne le commit résolu. Omettez `ref` pour utiliser la branche par défaut, ou `path` pour utiliser la racine du dépôt. Si vous renseignez `commit`, la valeur doit correspondre exactement au commit résolu. Sinon, l’API renvoie `409 conflict` avec le motif `commit_mismatch`. Chaque requête GitHub est soumise au délai `control.import_timeout`.

Pour vérifier une source avant de créer la compétence, envoyez le même corps à `POST /api/v1/skills/validate`. Cette opération renvoie le manifeste validé (nom, description, fichiers, tailles, empreinte et source résolue) sans stocker le paquet. La validation d’une source GitHub compte aussi dans le quota de téléversement de l’appelant.

Conservez l’`id` (`sk_...`) de la compétence créée pour les URL et la configuration des agents. Par défaut, le nom et la description de la ressource reprennent les métadonnées YAML du paquet ; vous pouvez les personnaliser pour l’affichage. Le nom présenté au modèle provient toujours du `SKILL.md` épinglé. Changer le nom d’affichage ne renomme pas la compétence dans le catalogue du modèle.

## Révisions

Pour mettre à jour le workflow :

1. Modifiez le paquet et importez-le via `POST /api/v1/skills/{skill_id}/revisions` avec `{source, note?, make_default?}` et la valeur actuelle d’`If-Match` pour la compétence.
2. Conservez `make_default: true` (par défaut) pour que les futures sélections utilisent cette révision. Définissez-le sur `false` pour préparer une révision sans changer celle par défaut.
3. Enregistrez une nouvelle révision de l’agent en sélectionnant la révision souhaitée de la compétence. Les révisions d’agent existantes conservent leurs références épinglées.
4. Relancez la même petite tâche et vérifiez les nouvelles instructions ainsi que le résultat.

La configuration d’un agent sélectionne `{"skill_id": "sk_...", "revision_id": "rev_..."}` dans `skills`. Omettez `revision_id` pour épingler la révision par défaut de la compétence au moment de l’enregistrement. Si le paquet est identique à la révision par défaut actuelle, l’API renvoie celle-ci avec le statut `201`, sans créer de révision, quelle que soit la valeur de `make_default`.

| Tâche                                                       | API                                                                                          |
| ----------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| Lister les révisions, les plus récentes en premier          | `GET /api/v1/skills/{skill_id}/revisions`                                                    |
| Modifier la révision par défaut                             | `POST /api/v1/skills/{skill_id}/revisions/{revision_id}/set-default`                         |
| Télécharger le ZIP                                          | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/content`                              |
| Lire un fichier du paquet                                   | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/files/{path}`                         |
| Modifier le nom d’affichage, la description ou les libellés | `PATCH /api/v1/skills/{skill_id}`                                                            |
| Rechercher les agents qui épinglent la compétence           | `GET /api/v1/agents?skill_id=sk_...` ; ajoutez `skill_revision_id` pour une révision précise |

Filtrez les listes de compétences avec `label`, `q`, `archived` et `source`. Le filtre `source` porte sur la révision par défaut. Archivez une compétence pour empêcher sa sélection dans de nouvelles révisions d’agent. Les références existantes continuent de fonctionner ; désarchivez la compétence pour la modifier ou la sélectionner à nouveau. Plusieurs compétences d’un espace de travail peuvent déclarer le même nom, mais les révisions de compétence sélectionnées pour un agent doivent chacune déclarer un nom distinct.

## Configurer la visibilité du catalogue et la revue

Lorsqu’un agent utilise de nombreuses compétences spécialisées, masquez les compétences liées aux outils ou à la CLI dans le prompt initial. Vous pouvez déclencher un point de contrôle pour examen à chaque appel correspondant à une règle.

### Configurer dans Console

Ouvrez la section **Compétences** de l’agent pour gérer la politique générale et les déclencheurs par compétence sans saisir les identifiants bruts des outils :

1. Développez **Visibilité dans le prompt et revue** pour choisir ce que le catalogue affiche dans le prompt (**Suivre le réglage de chaque compétence**, **Afficher toutes les compétences**, **Masquer les compétences à déclenchement** ou **Tout masquer**) et comment la revue présente les instructions (**Suspendre et lier SKILL.md**, **Suspendre et insérer les SKILL.md courts** avec une taille maximale, ou **Désactivé**).
2. Cliquez sur **Configurer** sur la ligne d’une compétence intégrée ou d’espace de travail pour redéfinir sa visibilité dans le prompt et ses déclencheurs (**Utiliser les réglages par défaut**, **Désactiver les déclencheurs**, **Compléter les réglages par défaut** ou **Remplacer les réglages par défaut**).
3. Ajoutez des règles par **Outil** (outil, jeu d’outils, connexion ou groupe proxy configuré dans **Groupes Tool Search**), par **Commande** (exécutable et sous-commandes littérales facultatives) ou par **Chemin de fichier** (`docs/**`).

### Associer les compétences aux exécutables CLI et aux connexions MCP

[Ajoutez `expose-in-instructions` et `triggers` à `SKILL.md`](../a13n-harness/skills.md#show-skills-on-demand) pour définir des valeurs par défaut portables, par exemple des commandes CLI (`- shell: [site-cli, publish]`, `- shell: [site-cli, build]`) ou des chemins dans le dépôt (`- path: docs/**`). Service enregistre ces valeurs à l’importation dans le manifeste immuable de la révision.

Dans Service, les connexions MCP rattachées identifient leurs outils à l’aide du `connection_id` de l’espace de travail (`mcp/<connection_id>/*` pour les serveurs MCP, `tool/<connection_id>/*` pour les connecteurs). Cet identifiant ne dépend ni du préfixe d’affichage ni du mode proxy de Tool Search. Gardez les paquets `SKILL.md` partagés indépendants des connexions, puis associez la connexion de l’espace de travail dans l’entrée `skills` de l’agent avec `trigger_override` :

```json
{
  "connection_tools": [
    {"connection_id": "conn_01JLINEAR"}
  ],
  "skill_policy": {
    "instruction_catalog": "untriggered",
    "gate_mode": "reject_and_inline",
    "max_inline_bytes": 12000
  },
  "skills": [
    {
      "skill_id": "sk_01JRELEASE",
      "expose_in_instructions": false,
      "trigger_override": {
        "mode": "append",
        "rules": [
          {"kind": "tool", "tool_id": "mcp/conn_01JLINEAR/*"}
        ]
      }
    }
  ]
}
```

Avec `"mode": "append"`, l’agent conserve les déclencheurs de commande et de chemin déclarés dans le paquet et y ajoute la connexion MCP Linear de l’espace de travail. Utilisez `"inherit"` pour suivre les valeurs par défaut du paquet, `"none"` pour désactiver les déclencheurs de cet agent, ou `"replace"` pour fournir une liste explicite de règles.

Pour couvrir plusieurs outils associés avec une seule règle, définissez un groupe proxy Tool Search personnalisé et utilisez `{"kind": "tool_group", "group": "site-release"}`. Si vous réutilisez le même nom de groupe d’une installation à l’autre, ajoutez `- tool_group: site-release` à côté de vos règles `shell` dans le paquet. Un groupe resserré ne fait généralement correspondre qu’une ou deux compétences par appel. Si une seule compétence courte correspond, son contenu peut être inséré directement sans lecture supplémentaire. Associer des dizaines de compétences au même groupe multiplie les cycles de revue et peut dépasser le nombre de cibles de lecture autorisé au point de contrôle.

Chaque compétence prend en charge jusqu’à 128 déclencheurs effectifs. Ajustez la revue via `skill_policy.max_blocks_per_skill` (valeur par défaut : 4) ou `skill_policy.max_skills_per_checkpoint` (valeur par défaut : 8). Les deux acceptent des entiers de 1 à 32. Pour les compétences intégrées, placez `expose_in_instructions` et `trigger_override` sous `skill_policy.builtin_overrides`, dans une entrée nommée d’après la compétence sélectionnée. Une exécution peut remplacer `skill_policy` via `options.overrides`. Les points de contrôle de revue renvoient `skill_review_required` avec `executed: false` avant l’approbation et l’exécution de l’outil. L’agent peut ainsi examiner les consignes avant de relancer ou d’adapter son appel.

## Synchronisation à l’exécution

<span id="shared-directories"></span> <span id="isolated-packages"></span> <span id="override-one-run"></span> <span id="publication-and-cleanup"></span>

Par défaut, Service accepte jusqu’à 2 048 compétences intégrées et d’espace de travail cumulées par agent. Définissez `A13N_CONTROL__MAX_AGENT_SKILLS` pour relever la limite jusqu’à 10 000. Utilisez `instruction_catalog: "untriggered"` ou `"none"` pour réduire la taille du prompt initial.

Si le catalogue est volumineux et stable, intégrez les paquets à l’image de l’environnement principal ou montez un volume préparé à la racine partagée des compétences. Définissez `skill_sync` sur `{"mode": "shared", "overwrite": false, "cleanup": false}` pour que Service vérifie les répertoires par lots et ne récupère que les archives manquantes. Utilisez un volume persistant avec `{"mode": "isolated"}` si les agents ont besoin de faire coexister des révisions précises : un cache déjà alimenté permet de réutiliser les paquets sélectionnés. Consultez la [publication des compétences](skill-publication.md) pour les chemins et les réglages du cache.

Service construit le catalogue de la conversation racine à partir des manifestes de révision avant l’inférence. `environment_preparation: "warmup"` peut lancer l’instance d’environnement en parallèle de l’inférence. La première opération qui dépend de cette instance ouvre sa connexion et attend la publication des compétences. Intégrer les paquets à l’image ou préchauffer leur cache réduit le délai à la première utilisation.
