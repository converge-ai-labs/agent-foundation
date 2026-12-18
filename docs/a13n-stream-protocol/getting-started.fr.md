---
title: Démarrage rapide avec Stream Protocol
sidebarTitle: Démarrage rapide
description: Convertissez en Python un flux d’exécution Harness en événements AG-UI typés et examinez les fragments de texte, les appels d’outils et les résultats finaux.
---

Cet exemple exécute Harness avec un modèle de test et affiche un objet JSON par événement. Vous verrez ce qui relève de l’exécution et ce que votre application prend en charge pour le stockage ou le transport. Prévoyez Python 3.13 et `uv` : le modèle de test ne demande aucun identifiant d’accès.

## Préparer la copie locale du dépôt

Clonez le dépôt et installez les versions verrouillées des dépendances de Stream Protocol :

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-stream-protocol
```

Effectuez les étapes suivantes depuis ce répertoire. Dans une application existante, installez le paquet publié `a13n-stream-protocol` et suivez la documentation qui correspond à sa version. Le paquet fixe la version de Harness à utiliser.

## Convertir le flux d’une exécution

Enregistrez le code suivant dans `stream_example.py` :

```python
import asyncio

from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent
from a13n_stream_protocol import HarnessAguiObserver
from ag_ui.core import Event
from pydantic import TypeAdapter
from pydantic_ai.models.test import TestModel


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=TestModel(custom_output_text="Hello from the stream"),
    )
    observer = HarnessAguiObserver()
    adapter = TypeAdapter(Event)
    terminal = None

    # This example has no children: every item belongs to the same Run.
    async with executable.stream("Say hello") as stream:
        async for item in stream:
            for event in observer.observe(item):
                print(adapter.dump_json(event, by_alias=True).decode())
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None
    assert terminal.output_or_raise() == "Hello from the stream"
    assert observer.snapshot()


if __name__ == "__main__":
    asyncio.run(main())
```

Exécutez le script :

```console
uv run python stream_example.py
```

Le programme se termine une fois les assertions vérifiées. Dans la sortie, repérez `RUN_STARTED`, le texte qui contient `Hello from the stream` et `RUN_FINISHED`. Vous y trouverez aussi les observations publiques `CUSTOM`. Les identifiants et les horodatages varient d’une exécution à l’autre.

La boucle se lit en trois étapes :

1. `executable.stream()` lance l’agent et fournit les éléments du flux public de Harness. Son gestionnaire de contexte libère les ressources à la sortie du bloc.
2. `observer.observe(item)` convertit chaque élément en zéro, un ou plusieurs événements AG-UI typés.
3. `dump_json(..., by_alias=True)` écrit les noms de champs utilisés par le protocole, comme `messageId`. Votre application hôte peut stocker ou transmettre l’événement que l’exemple affiche.

La sortie est au format JSON Lines. Un point de terminaison SSE encapsulerait ces événements dans ses propres trames.

## Ajouter des exécutions enfants ou concurrentes

Passez à `HarnessAguiStreamObserver` lorsque le flux racine relaie les observations des exécutions enfants intégrées à ce même flux. L’observateur suit la sortie de chaque enfant. Utilisez un observateur distinct pour chaque exécution racine ou enfant asynchrone lancé de manière indépendante, y compris dans le même fil.

Si vous déléguez du travail, suivez [l’exemple d’observateur de flux](events.md#observe-a-harness-run). L’observateur utilisé dans ce démarrage rapide couvre une seule exécution et rejette les observations des autres exécutions.

## Configurer le transport et la reconnexion

Pour une intégration en temps réel, remplacez l’affichage par la fonction de stockage et de diffusion de votre application hôte. Publiez chaque nouveau lot une seule fois, puis déterminez ce qu’un client peut récupérer après une reconnexion :

| Besoin du client                               | Configuration de l’hôte                                                                                                       |
| ---------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| Stocker les événements en direct ailleurs      | Définissez `retain_events=False` et stockez de façon persistante les lots renvoyés par `observe()`                            |
| Examiner les événements dans le même processus | Conservez le journal par défaut et consultez `snapshot()`                                                                     |
| Restaurer les messages et les appels d’outils  | Utilisez `DisplayFold` et enregistrez des [points de contrôle de l’affichage](replay.md#restore-a-compact-display-checkpoint) |

Prévoyez des identifiants durables, des règles d’ordre et de conservation, et un point de bascule entre la relecture et le flux en direct. Définissez comment les clients sont informés des événements manquants. Appliquez vos règles de visibilité avant de publier. Votre application prend en charge ces choix ; Stream Protocol fournit la conversion des événements et l’état d’affichage.

## Étapes suivantes

Consultez [Événements et fonctions de traitement](events.md) pour connecter le flux en direct et filtrer le contenu. Suivez [Relecture et récupération](replay.md) pour restaurer un message incomplet et vérifier que son contenu final correspond à celui d’une transmission sans interruption.
