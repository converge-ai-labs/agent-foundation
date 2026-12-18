---
title: Journalisation
description: Configurez une seule fois au démarrage la journalisation structurée en JSON ou la sortie console, et associez des champs de contexte pour corréler les journaux avec a13n-logging.
---

Utilisez `a13n-logging` pour envoyer les journaux Python vers un terminal, un collecteur JSON ou un fichier JSON avec rotation. Configurez la sortie dans votre exécutable, puis utilisez des loggers organisés par espaces de noms dans toute l’application.

## Exécuter un exemple en local

1. Dans une application qui utilise Python 3.13 ou une version ultérieure, installez le paquet avec `uv add a13n-logging`.
2. Enregistrez le code suivant dans `logging_example.py`.
3. Exécutez `uv run python logging_example.py`.

```python
from a13n_logging import LogFormat, configure_logging, get_logger, log_context

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")

with log_context(job_id="job-example"):
    logger.info("job_started", extra={"attempt": 1})
```

Vous obtenez une entrée JSON sur la sortie standard, avec `job_started` dans `message`, `job-example` dans `job_id` et `1` dans `attempt`. L’entrée contient aussi un horodatage UTC (`timestamp`), un niveau (`level`) et le nom du logger (`logger`). Passez à `LogFormat.pretty` pour un affichage lisible dans le terminal avec Rich.

## Configurer la journalisation dans l’exécutable

Appelez `configure_logging()` une seule fois dans votre exécutable. Indiquez chaque espace de noms de loggers Python que vous souhaitez configurer, comme `my_application` ou `a13n_harness`. Les modules de bibliothèque utilisent `get_logger(__name__)` et laissent l’exécutable configurer les gestionnaires de journaux.

| Argument nommé                | Valeur par défaut  | Utilisation                                                                                            |
| ----------------------------- | ------------------ | ------------------------------------------------------------------------------------------------------ |
| `level: str`                  | `"INFO"`           | Choisissez un niveau standard. La casse est ignorée. Un niveau invalide fait échouer la configuration. |
| `log_format: LogFormat`       | `LogFormat.pretty` | Sélectionnez la valeur d’énumération `pretty` ou `json` pour la sortie standard.                       |
| `logger_names: Sequence[str]` | `()`               | Sélectionnez les espaces de noms. La valeur vide par défaut n’en configure aucun.                      |
| `stdout: bool`                | `True`             | Envoyez les entrées vers la sortie standard.                                                           |
| `file: LogFile \| None`       | `None`             | Ajoutez un fichier JSON avec rotation, quel que soit le format de la sortie standard.                  |

La configuration prend effet immédiatement via `logging.config.dictConfig()`. Les espaces de noms sélectionnés reçoivent les gestionnaires et le paramètre `propagate=False`. Les autres loggers restent actifs.

Pour réserver la sortie standard à un protocole comme MCP sur stdio, écrivez les journaux uniquement dans un fichier. Créez son répertoire parent avant de configurer la journalisation.

`LogFile` définit le chemin du fichier soumis à rotation, sa taille maximale en octets et le nombre de copies à conserver. Les entrées écrites dans ce fichier sont toujours au format JSON. `LogFormat` définit séparément le format de la sortie standard.

```python
from pathlib import Path
from a13n_logging import LogFile, LogFormat, configure_logging

Path("logs").mkdir(exist_ok=True)
configure_logging(
    stdout=False,
    logger_names=("my_application",),
    file=LogFile(path=Path("logs/app.jsonl"), max_bytes=10_000_000, backups=5),
)
```

Dès qu’une nouvelle entrée ferait dépasser `max_bytes`, le fichier actif est renommé avec le suffixe `.1` et les copies précédentes sont décalées. `backups` compte les copies conservées, hors fichier actif. Les valeurs de `max_bytes` et de `backups` doivent être strictement positives. Attribuez un chemin de journal distinct à chaque processus. Activez la sortie standard, l’écriture dans un fichier ou les deux. Pour toute autre destination, configurez un gestionnaire de la bibliothèque standard.

## Champs de contexte et exceptions

Encadrez le traitement d’une tâche ou d’une requête par un bloc `log_context(**fields)` pour ajouter ses identifiants à chaque entrée prise en charge par les gestionnaires configurés. Dans le premier exemple, le bloc ajoute `job_id` et l’appel de journalisation ajoute `attempt`.

Un contexte imbriqué remplace les champs de même nom du contexte parent. Les champs passés explicitement dans `extra` et les attributs standard d’une entrée priment sur les champs de contexte. Les tâches concurrentes ont des contextes distincts. Les tâches lancées dans un bloc héritent de ses valeurs. Ajoutez `a13n_logging.context.ContextFilter` à un gestionnaire personnalisé pour y inclure les champs de contexte.

`JsonFormatter` produit un objet JSON compact avec les champs standard indiqués plus haut et les champs supplémentaires non réservés. Les valeurs que JSON ne peut pas encoder sont converties via `str(value)`. Avec Rich, `PrettyFormatter` affiche le nom du logger, le message et les champs `key=value` dans l’ordre de leurs clés.

### Choisir le niveau de détail des exceptions

Utilisez `logger.exception(...)` si vous souhaitez afficher le message de l’exception et la trace de la pile. Pour diagnostiquer un échec à partir du type de l’exception et des emplacements dans la pile, sans inclure les données d’exécution, utilisez `exception_details(error)` :

```python
from a13n_logging import LogFormat, configure_logging, exception_details, get_logger

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")
try:
    raise ValueError("private execution payload")
except ValueError as error:
    logger.warning("job_failed", extra={"exceptions": exception_details(error)})
```

Cette entrée contient le type `ValueError` et les emplacements dans la pile, sans la chaîne `private execution payload`. La fonction parcourt les causes, les contextes et les groupes d’exceptions. Elle conserve les indices des exceptions parentes et, lorsqu’ils sont disponibles, les codes d’état ou les valeurs `errno` de type entier, à raison de 32 exceptions et de 64 cadres de pile par exception au maximum. Elle exclut les messages, les variables locales, les lignes de code source et les corps de réponse. Les chemins de fichiers et les noms de fonctions restent visibles. Choisissez vous-même les autres champs de votre application à journaliser : la fonction ne les masque pas.

Pour les gestionnaires personnalisés, le paquet exporte `JsonFormatter` et `PrettyFormatter`, en plus des fonctions de configuration et de contexte utilisées plus haut. Pour les traces et les événements sémantiques de Harness, consultez [Observation](../a13n-harness/observation.md).

## Valider

Si vous travaillez dans une copie locale du dépôt, lancez les tests de journalisation depuis sa racine :

```console
uv run --locked pytest packages/a13n-logging/tests
```

`a13n-logging` est publié indépendamment de Harness et de Service. Consultez le [README du paquet](https://github.com/converge-ai-labs/agent-foundation/blob/main/packages/a13n-logging/README.md) et le [modèle de publication](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md).
