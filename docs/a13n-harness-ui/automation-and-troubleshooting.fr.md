---
title: Automatisation et dépannage
description: Exécutez des tâches ponctuelles sans interface depuis la CI ou un script shell, consultez les journaux, mettez à jour Harness UI et reprenez les Threads interrompus.
---

Utilisez `a13n-harness-ui run` pour les tâches ponctuelles sans interface dans vos scripts et vos jobs CI. Avant de relancer une tâche interrompue, consultez l’état de l’opération et les points de contrôle enregistrés.

## Automatisation et diagnostics

Après la [configuration initiale](setup.md), lancez les tâches non interactives depuis le répertoire du Project cible. Placez les options globales avant la sous-commande :

```console
# Print final text answer
a13n-harness-ui run "Review the current diff"

# Emit structured JSON operation receipt (exit 0 = completed, nonzero = failed/suspended)
a13n-harness-ui run "Review the current diff" --format json

# Continue a saved Thread or force Sandbox mode
a13n-harness-ui run "Summarize the next step" --resume thread-id --format json
a13n-harness-ui --environment-mode sandbox run "Inspect the repository"
```

Les exécutions ponctuelles se font toujours sans supervision. Les outils qui nécessitent une intervention externe ou une approbation statique sont masqués. La revue des commandes shell et les autres vérifications qui dépendent des arguments s’appliquent toujours ; un appel qui requiert une approbation échoue sans suspendre le Run. `run --resume` conserve le Project et les racines enregistrés du Thread. Si une décision en attente bloque l’admission, traitez-la avec `a13n-harness-ui --resume thread-id` dans un terminal interactif.

| Symptôme                                         | Résolution                                                                                                                                                               |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Une modification de configuration semble ignorée | Exécutez `a13n-harness-ui config validate` puis `config show`. Une modification invalide laisse la configuration précédente active.                                      |
| L’Agent ne démarre pas                           | Vérifiez les identifiants des Models et de la liste de sous-agents, les clés de capacités et les éventuels doublons de noms entre sous-agents personnalisés et intégrés. |
| Le sandbox ne passe pas la vérification          | Exécutez `a13n-harness-ui doctor` et corrigez les prérequis signalés.                                                                                                    |
| Envoi refusé ou brouillon fermé                  | Récupérez la saisie mise en mémoire tampon avec `/recover`, corrigez le problème signalé, puis renvoyez-la.                                                              |
| `[System] Retrying model request…`               | Interruption temporaire du fournisseur (jusqu’à 5 tentatives par tour, sans rejouer les outils terminés).                                                                |
| Erreurs d’import depuis le dépôt source          | Exécutez `make sync` (ou `make a13n-harness-ui`) après avoir changé de branche Git.                                                                                      |

Pour piloter une session depuis un éditeur ou un autre programme, utilisez [ACP](agent-client-protocol.md).

Consultez le [guide de traçage](observation.md) pour la télémétrie OTLP, la [WebUI](webui.md) pour la reprise après redémarrage du serveur et la [référence des commandes](command-reference.md) pour la syntaxe complète de la CLI.

## Journaux, mises à jour et arrêt

### Rapports de diagnostic et reprise à partir d’un point de contrôle

1. **Journaux et rapports d’incident :** en cas d’échec inattendu, Harness UI écrit `a13n-harness-ui-error-*.json` dans le répertoire temporaire du système. Relisez le fichier avant de le partager ; rien n’est envoyé automatiquement. Les journaux interactifs sont conservés dans `<data-root>/logs/terminal.log` avec rotation (5 Mio, 3 copies) et corrélés par identifiant de Run.
2. **Reprendre après un arrêt ou un incident :** rouvrez le Thread avec la commande `a13n-harness-ui --resume <thread-id>` affichée, puis consultez `/status` et `/history`. Les résultats d’outils terminés sont conservés. Les appels restés sans réponse qui peuvent être rejoués suivent la politique [`tool_recovery="declared"`](../a13n-harness/state-and-resume.md#resume-unanswered-tool-calls) et font l’objet de nouveaux contrôles de permissions.

### Mettre à jour Harness UI et le runtime Envd

Fermez les sessions TUI et WebUI actives avant de mettre à jour une installation `uv tool` :

```console
a13n-harness-ui update
```

Si uv signale `Failed to clone` lors de la mise à jour d’un répertoire d’outil sur ZFS sous Linux, utilisez le mode copie. `a13n-harness-ui update` le sélectionne automatiquement à moins que `UV_LINK_MODE` ne soit défini et non vide. Si un script ou une ancienne version rencontre encore cette erreur, lancez uv directement en mode copie :

```bash
UV_LINK_MODE=copy uv tool upgrade a13n-harness-ui
```

Dans la WebUI, ouvrez **Settings → Diagnostics → About** pour voir la version installée, les versions disponibles et les avis de sécurité applicables. Dans le terminal, un avis système annonce les nouvelles versions. Faites la mise à jour avec le gestionnaire de paquets qui a installé Harness UI.

Pour ignorer la vérification au prochain lancement uniquement, passez `--no-update-check` avant `webui` ou au démarrage du TUI. Pour désactiver la vérification dans les deux interfaces, ajoutez ce réglage à `a13n-harness-ui.yaml` :

```yaml title="a13n-harness-ui.yaml"
process:
  update_check: false
```

Utilisez `process.terminal_update_check: false` pour désactiver uniquement l’avis dans le terminal.

Pour vérifier ou récupérer le binaire `a13n-envd` correspondant au mode Sandbox, ou pour mettre à jour un démon autonome, arrêtez d’abord les instances qui utilisent le même répertoire de données :

```console
a13n-harness-ui envd update --check
a13n-harness-ui envd update
a13n-harness-ui envd update --executable /absolute/path/to/a13n-envd
```

Sous macOS, si les autorisations d’enregistrement de l’écran ou d’accessibilité doivent être rétablies après le remplacement du binaire, suivez la procédure de [rétablissement des autorisations macOS](../a13n-envd/computer-use.md#restore-macos-permissions-after-an-upgrade).
