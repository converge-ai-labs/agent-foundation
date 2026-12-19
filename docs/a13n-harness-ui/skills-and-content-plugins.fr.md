---
title: Compétences et plugins de contenu
description: Étendez votre agent avec des procédures réutilisables et distribuez des sous-agents et des workflows via des plugins de contenu dans Git.
---

Une **compétence** (Skill) regroupe une procédure réutilisable dans un dossier qui contient un fichier d’instructions `SKILL.md`. Les compétences se chargent à la demande : le modèle voit d’abord des descriptions courtes dans un catalogue et lit le fichier `SKILL.md` complet lorsqu’une tâche correspond.

Un **plugin de contenu** (Content Plugin) regroupe plusieurs compétences et rôles de sous-agents spécialisés dans un dépôt Git versionné que chaque membre de l’équipe peut installer avec une seule commande.

## Activer les compétences

Vérifiez que l’Agent actif déclare la capacité `skills` dans son fichier YAML (sous `agents/`) :

```yaml title="agents/default.yaml"
capabilities:
  - capability: dynamic_environment
  - capability: skills
    configuration:
      roots: []  # Automatically discover from project and user directories
```

Validez la configuration :

```bash
a13n-harness-ui config validate
```

Démarrez le TUI (`a13n-harness-ui`). Dans la zone de saisie, tapez `$` pour ouvrir le sélecteur de compétences, ou invoquez directement une compétence par son nom :

```text
Use $harness-ui-configuration to review how Model configuration files are structured.
```

Au début de l’exécution, l’Agent inspecte le catalogue sélectionné, lit le fichier `SKILL.md` complet avec ses outils de fichiers, puis suit la procédure.

### Rédiger votre première compétence

Un dossier et un fichier Markdown suffisent. Créez `~/.agents/skills/change-summary/SKILL.md` sur l’hôte :

```markdown title="~/.agents/skills/change-summary/SKILL.md"
---
name: change-summary
description: Summarize code changes and git commits cleanly for pull request reviews.
---

When asked to summarize code changes, structure your output into three distinct sections:

1. **Architectural Intent**: High-level summary of what changed and why.
2. **Key Modifications**: Grouped bullet points covering altered modules and interfaces.
3. **Validation & Risks**: List of tests executed, edge cases considered, and potential regressions.

Ask clarifying questions if git diff context is incomplete rather than assuming behavior.
```

Démarrez un nouveau Run dans le TUI, saisissez `$change-summary` et fournissez un diff Git. L’Agent s’appuie sur vos consignes pour structurer sa réponse.

Pour limiter la compétence à un dépôt, placez-la dans `<project-root>/.agents/skills/change-summary/SKILL.md`.

## Installer un plugin de contenu

Les plugins de contenu regroupent des compétences et des sous-agents Markdown dans un dépôt Git.

1. Repérez un dépôt Git contenant un manifeste de plugin valide.
2. Installez le plugin avec la CLI :

```bash
a13n-harness-ui plugin install https://github.com/example-org/team-agent-plugins.git
```

Pendant le développement d’un plugin, vous pouvez l’installer à partir d’un répertoire local en indiquant son chemin :

```bash
a13n-harness-ui plugin install /path/to/my-plugin-repo
```

Vérifiez l’installation :

```bash
a13n-harness-ui plugin list --format json
```

Les compétences du plugin apparaissent aussitôt dans le menu d’autocomplétion `$` du TUI et de la WebUI.

## Utiliser des sous-agents fournis par un plugin

Les plugins de contenu peuvent aussi fournir des sous-agents Markdown spécialisés, par exemple pour l’audit de sécurité, la rédaction de documentation ou la revue de code. Pour mettre un sous-agent à la disposition de l’Agent principal, référencez son identifiant dans le YAML de cet Agent :

```yaml title="agents/default.yaml"
subagents:
  - markdown: subagent-security-reviewer
```

Validez avec `a13n-harness-ui config validate`. L’Agent principal peut alors déléguer des tâches spécialisées à ce sous-agent.

## Supprimer un plugin de contenu

Pour désinstaller un plugin et retirer ses fichiers de votre environnement local :

```bash
a13n-harness-ui plugin uninstall plugin-review
```

Vérifiez que le plugin ne figure plus dans `a13n-harness-ui plugin list`.

## Créer un dépôt de plugin de contenu

Trois fichiers suffisent pour créer un dépôt de plugin de contenu distribuable :

1. Créez `.agents/plugins/marketplace.yaml` à la racine du dépôt Git :

```yaml title=".agents/plugins/marketplace.yaml"
schema_version: "1"
name: Team Workflows
plugins:
  - path: ./plugins/engineering
```

2. Créez le manifeste `plugins/engineering/.a13n-plugin/plugin.yaml` :

```yaml title="plugins/engineering/.a13n-plugin/plugin.yaml"
schema_version: "1"
kind: content_plugin
id: plugin-engineering-tools
name: Engineering Workflows
version: "1.0.0"
description: Standardized engineering review skills and specialized auditor subagents.
skills: ./skills
subagents: ./subagents
```

3. Placez les répertoires de compétences sous `plugins/engineering/skills/` (par exemple `skills/change-summary/SKILL.md`) et les fichiers Markdown de sous-agents sous `plugins/engineering/subagents/`.

Enregistrez ces fichiers dans Git et communiquez l’URL du dépôt à votre équipe.

### Champs du catalogue de plugins

| Champ            | Description                                         | Exigence                     |
| :--------------- | :-------------------------------------------------- | :--------------------------- |
| `schema_version` | Version du format du manifeste                      | Doit valoir `"1"`            |
| `name`           | Nom lisible du catalogue                            | 1 à 256 caractères           |
| `plugins`        | Liste des chemins relatifs des plugins du catalogue | Au moins un chemin de plugin |

### Champs du manifeste

| Champ            | Description                                                             | Exigence                                                     |
| :--------------- | :---------------------------------------------------------------------- | :----------------------------------------------------------- |
| `schema_version` | Version du format du manifeste du plugin                                | Doit valoir `"1"`                                            |
| `kind`           | Type de plugin                                                          | Doit valoir `content_plugin`                                 |
| `id`             | Identifiant alphanumérique unique, séparé par des tirets                | Chaîne en minuscules, par exemple `plugin-engineering-tools` |
| `name`           | Nom affiché dans les menus                                              | 1 à 256 caractères                                           |
| `version`        | Chaîne de version sémantique                                            | Par exemple `"1.0.0"`                                        |
| `description`    | Résumé des fonctionnalités fournies                                     | 1 à 4 096 caractères                                         |
| `skills`         | Répertoire relatif qui contient les dossiers de compétences             | Facultatif si des sous-agents sont fournis                   |
| `subagents`      | Répertoire relatif qui contient les définitions de sous-agents en `.md` | Facultatif si des compétences sont fournies                  |

## Sources automatiques et ordre de priorité

Si plusieurs compétences portent le même nom, Harness UI applique cet ordre :

1. Chemins explicites définis dans `capabilities.skills.configuration.roots` (priorité la plus haute).
2. Répertoires de travail du Project : `<project-root>/.agents/skills/`.
3. Plugins de contenu installés, par ordre d’enregistrement.
4. Compétences globales de l’utilisateur : `~/.agents/skills/`.
5. Compétences de configuration intégrées (priorité la plus basse).

Dans un Project, les consignes propres au dépôt passent ainsi avant les valeurs par défaut de l’utilisateur ou du système.

## Déclarer explicitement des répertoires de compétences

Pour monter un répertoire de compétences en dehors des emplacements habituels, indiquez son chemin absolu dans la configuration de la capacité de l’Agent :

```yaml
capabilities:
  - capability: skills
    configuration:
      roots:
        - /shared/enterprise/team-skills
```

Harness UI indexe ce répertoire à l’exécution et ajoute ses compétences au catalogue.

## Compétence de configuration intégrée

Harness UI inclut la compétence `harness-ui-configuration`. Elle fournit à l’Agent une documentation et des index de configuration accessibles hors ligne.

Saisissez `$harness-ui-configuration` pour que l’Agent consulte les guides de la version installée lorsqu’il configure un fournisseur de modèles, modifie des réglages YAML ou ajuste des politiques d’exécution.

## Montages des fichiers utilisateur et des plugins

Lorsque les compétences sont activées, Harness UI expose automatiquement `~/.agents/skills` à l’Agent via un montage dédié en lecture seule. L’Agent peut lire les consignes dans ce dossier sans accès général à votre répertoire personnel. Les plugins de contenu installés sont également exposés dans des montages isolés en lecture seule.

## Dépanner la découverte des compétences

Si une compétence personnalisée n’apparaît pas dans le menu d’autocomplétion :

1. **Vérifiez la capacité :** assurez-vous que `capability: skills` figure dans le YAML de l’Agent actif.
2. **Validez le YAML :** exécutez `a13n-harness-ui config validate` pour afficher les erreurs de syntaxe.
3. **Vérifiez l’arborescence :** le fichier doit s’appeler `SKILL.md` en majuscules et se trouver dans un dossier nommé, par exemple `my-skill/SKILL.md`.
4. **Vérifiez la priorité :** si une autre compétence du même nom est sélectionnée, reportez-vous à l’ordre ci-dessus pour identifier le répertoire prioritaire.
