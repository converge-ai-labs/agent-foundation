---
title: Environnements et Projects
description: Regroupez plusieurs dépôts dans un Project, passez du contrôle total au sandbox Envd et rattachez des appareils Envd distants à Harness UI.
---

Un **environnement** détermine où l’Agent lit les fichiers et exécute des commandes. Un **Project** regroupe des conversations et fournit des répertoires de travail et des réglages par défaut.

## Sélectionner un environnement

Depuis le répertoire de votre projet, lancez Harness UI dans l’un des deux modes d’exécution :

```console tab="Full Control"
a13n-harness-ui --environment-mode full-control
```

```console tab="Sandbox"
a13n-harness-ui --environment-mode sandbox
```

- Utilisez `/environment` dans le TUI ou **Environments** dans la zone de saisie de la WebUI pour changer de mode pour les prochains tours.
- Utilisez `--environment-profile <id>` pour choisir un profil personnalisé (`a13n-harness-ui environment list --format json`).

## Permissions d’exécution

| Profil intégré        | Runtime et permissions                                                                                       |
| --------------------- | ------------------------------------------------------------------------------------------------------------ |
| `environment-native`  | Exécution directe sous votre compte hôte (sans démon Envd).                                                  |
| `environment-envd`    | Contrôle total via Envd local, sans Computer Use.                                                            |
| `environment-desktop` | Contrôle total via Envd local avec Computer Use activé.                                                      |
| `environment-sandbox` | Processus Envd avec isolation du système de fichiers et des processus par l’OS ; hérite du réseau de l’hôte. |

- **Full Control** hérite du `PATH` et des variables exportées par le terminal, ainsi que des permissions de votre compte. Dans les Threads locaux ordinaires, les outils de fichiers et le répertoire de travail initial du shell acceptent les chemins absolus et `..` autorisés par le compte, même depuis le répertoire temporaire du Thread sans Project. Les lectures explicites suivent les liens symboliques. Commencez dans le répertoire de travail et respectez le périmètre de la tâche. Désactiver le shell ou soumettre ses commandes à approbation ne limite pas les chemins accessibles aux outils de fichiers. Choisissez Sandbox pour faire appliquer les limites du système de fichiers.
- **Sandbox** limite les écritures aux racines du Project et au répertoire `tmp/` du Thread. Linux et macOS limitent aussi les lectures. Sous Windows, le mode MXC expérimental restreint les écritures tout en autorisant une lecture étendue du disque local. Un échec du sandbox est signalé et n’entraîne pas de bascule en contrôle total. Voir l’[isolation Envd](../a13n-envd/isolation.md) pour les limites propres à chaque OS.

### Gérer Envd en local

Ouvrez **Settings → Environments → Local runtime** ou utilisez la CLI pour installer, démarrer, vérifier ou arrêter le binaire Envd géré, nécessaire au sandbox et à Computer Use en local :

```console
a13n-harness-ui environment status
a13n-harness-ui environment check --profile environment-envd
a13n-harness-ui environment configure --profile environment-envd
```

Pour activer Computer Use en local, activez **Desktop capability** dans **Settings → Environments**, redémarrez Harness UI, puis lancez **Check permissions** sur l’hôte.

## Référence du fichier Project

Pour un Project à plusieurs répertoires ou des réglages par défaut réutilisables, enregistrez `projects/work.yaml` à côté de votre configuration racine :

```yaml title="projects/work.yaml"
schema_version: "1"
kind: project
id: project-work
name: Work
position: 0
roots:
  - path: /absolute/path/to/code
  - path: /absolute/path/to/notes
```

Validez avec `a13n-harness-ui config validate`. La première racine sert de répertoire de lancement du TUI et de répertoire de travail par défaut.

### Valeurs par défaut des nouvelles conversations

Ajoutez un bloc `defaults` au fichier Project ou utilisez **Project settings** dans la WebUI :

```yaml
defaults:
  agent: agent-reviewer
  environment_profile: environment-native
  harness_plugins: []
  environment_run_extensions: []
  mcp_servers: []
```

Ordre de priorité pour une nouvelle conversation : choix explicite au lancement ou dans l’interface → valeurs par défaut du Project → valeurs par défaut de l’Agent → valeurs par défaut du YAML racine. Les conversations existantes conservent leurs sélections, sauf si vous choisissez **Apply Project defaults**.

## Rattacher des appareils distants

Connectez un autre ordinateur via Envd pour que les Agents puissent y lire des fichiers et exécuter des commandes.

### Connecter et approuver Envd

1. Sur l’ordinateur distant, exécutez :

```console
a13n-envd connect https://your-webui-host.example.com --host work
```

2. Ouvrez dans la WebUI l’URL d’approbation affichée et validez le code de vérification.
3. Dans **Project settings → Environments** ou **Conversation details → Configuration**, rattachez l’appareil approuvé, choisissez un répertoire de travail et autorisez les opérations voulues.

Pour conserver la mise en veille habituelle pendant le travail à distance, ajoutez `--keep-awake off` à la commande. Voir [mise en veille automatique](../a13n-envd/configuration.md#idle-sleep-during-remote-work).

Pour définir manuellement un appareil HTTP ou WebSocket inverse, enregistrez un fichier `devices/*.yaml` avec des références aux identifiants, sans y inscrire de jetons en clair.

Si un appareil se déconnecte, la conversation peut continuer sans les compétences ni le contexte facultatifs de cet appareil. Les demandes qui nécessitent ses fichiers ou ses commandes ciblent toujours le même appareil. Pour le réutiliser, reconnectez-le et envoyez un nouveau message.

Si le même appareil a redémarré sans changement de configuration, le prochain tour qui en a besoin ouvre une nouvelle session et affiche un avis dans la conversation. Les commandes précédentes ne sont pas relancées automatiquement. Vérifiez le résultat de la commande initiale avant de réessayer.

### Révoquer un appareil

Ouvrez **Settings → Environments → Devices** et sélectionnez **Revoke** pour invalider immédiatement l’identifiant d’un appareil. La révocation empêche les nouvelles connexions. Oublier sa configuration locale supprime son entrée sans toucher aux fichiers distants.

## Profils d’environnement personnalisés

Créez des profils dans `environment_profiles/*.yaml` (avec `schema_version: "1"`, `kind: environment_profile`, `id` et `name`) pour rattacher des fournisseurs de sandbox cloud (Docker, E2B, Modal, Daytona, Vercel, Sprites) ou définir des politiques Envd personnalisées de trafic sortant et d’isolation. Consultez la [présentation des environnements](../environments/index.md) pour des exemples par fournisseur.
