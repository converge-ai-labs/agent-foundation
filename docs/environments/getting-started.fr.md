---
title: Démarrage rapide des environnements
sidebarTitle: Démarrage rapide
description: Ouvrez un espace de travail Direct Local en Python, écrivez et lisez des fichiers via l’interface unifiée EnvironmentExecution, puis libérez les ressources à la fermeture.
---

Cet exemple utilise Direct Local pour manipuler des fichiers dans un répertoire temporaire. Il vous faut Python 3.13 et `uv`. Aucun modèle, daemon, compte cloud ni installation de Docker n’est nécessaire.

## Installer depuis le dépôt

Clonez le dépôt et installez Harness à partir de son fichier de verrouillage. Si vous avez déjà cloné le dépôt, lancez la dernière commande depuis sa racine :

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-harness
```

Les API d’exécution font partie de `a13n-harness`. Les extras `docker`, `e2b` et `modal` fournissent les SDK facultatifs des fournisseurs. L’exemple local n’en utilise aucun.

## Exécuter un exemple complet de lecture et d’écriture

1. Enregistrez le programme suivant sous le nom `environment_example.py` à la racine du dépôt.
2. Lancez `uv run python environment_example.py`.
3. Vérifiez que le programme affiche `Hello from Environment` et se termine sans erreur.

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL


async def main() -> None:
    with TemporaryDirectory(prefix="a13n-workspace-") as temporary:
        workspace = Path(temporary).resolve()
        connector = DIRECT_LOCAL.execution_connector(
            {"root": {"path": str(workspace)}},
            environment_id="env-example",
        )
        async with await connector.open() as execution:
            files = execution.operations.files
            assert files is not None
            await files.write_text("/hello.txt", "Hello from Environment", mode="upsert")
            assert (await files.read_text("/hello.txt")).text == "Hello from Environment"
            print("Hello from Environment")
        assert (workspace / "hello.txt").is_file()
        assert connector.state is None


asyncio.run(main())
```

Le programme se déroule en trois étapes :

1. `TemporaryDirectory` crée le répertoire sur l’hôte. Le connecteur le décrit sans effectuer d’E/S.
2. `await connector.open()` ouvre une exécution prête à l’emploi. L’interface de fichiers associe le chemin logique `/hello.txt` à `workspace / "hello.txt"`.
3. La sortie du bloc asynchrone ferme l’exécution. L’assertion suivante vérifie que le fichier existe toujours. Le bloc externe `TemporaryDirectory` le supprime ensuite.

Direct Local s’exécute sous le compte système de l’hôte et résout les chemins logiques dans le répertoire de travail. Pour une sandbox isolée par le système d’exploitation, consultez le [choix du backend](index.md#choose-a-backend).

## Utiliser le connecteur avec Harness

Pour donner accès à cet espace de travail à un agent, suivez l’[exemple complet de source pour Harness](../a13n-harness/environments.md#supply-a-source). Il fournit un `PreparedSource` géré par l’hôte et active `DynamicEnvironmentCapability` pour les outils de fichiers.

Si votre application asynchrone définit déjà ces objets, transmettez la source à l’exécution :

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

Conservez le répertoire cible jusqu’à la fin de l’exécution de l’agent. Dans le programme ci-dessus, lancez l’agent à l’intérieur du bloc `TemporaryDirectory`. Harness ouvre une nouvelle exécution d’environnement au premier accès et la ferme quand l’agent a terminé. La capacité met à disposition les outils que le modèle peut appeler.

Consultez ensuite les [opérations](operations.md) pour découvrir les API de fichiers, le [cycle de vie et l’état](lifecycle.md) pour réutiliser les cibles, ou l’[intégration à Harness](../a13n-harness/environments.md) pour suivre le workflow complet d’un agent.
