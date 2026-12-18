---
title: Relecture et reprise
description: Exportez des checkpoints d’affichage compacts pendant la diffusion et relisez ou restaurez de façon déterministe l’état de l’interface AG-UI après la reconnexion du client.
---

Si le consommateur d’un flux redémarre en cours de tour, un checkpoint lui permet de reprendre le message là où il s’était arrêté. Sauvegardez le contenu affiché et l’état de son analyseur à la même position, puis fournissez le suffixe intact. Les exemples suivants couvrent la restauration de l’affichage, la relecture du flux source et leur lien avec la reprise d’un Agent.

## Choisir la méthode de reprise

Choisissez selon les données conservées par votre hôte :

| Données sauvegardées                    | API                                                              | Résultat                                                       |
| --------------------------------------- | ---------------------------------------------------------------- | -------------------------------------------------------------- |
| Éléments d’affichage et état de reprise | `DisplayFold.restore(snapshot)`                                  | Restaure les messages, les appels d’outils et l’état d’analyse |
| État de reprise de l’observateur        | `HarnessAguiStreamObserver.restore(continuation, processor=...)` | Poursuit la conversion du même flux racine                     |
| Préfixe fini exact de la source Harness | `await observer.resume(history)`                                 | Reconstruit la conversion en relisant les observations source  |
| `HarnessState`                          | Démarrer une exécution Harness                                   | Poursuit l’exécution de l’Agent                                |

Stockez le checkpoint avec la position que l’hôte utilise pour sélectionner son suffixe. Reprenez immédiatement après cette position, sans trou ni chevauchement. Gardez les mêmes versions de Harness et du protocole, ainsi que la même politique du processeur lors de la reconstruction.

## Restaurer un checkpoint d’affichage compact

Exécutez cet exemple complet dans l’[environnement du démarrage rapide](getting-started.md). Il coupe un message après `Hello`, sérialise le checkpoint et le restaure avant de recevoir ` world` :

```python
from a13n_stream_protocol.display import DisplayFold, DisplaySnapshot

prefix = [
    {"type": "TEXT_MESSAGE_START", "messageId": "message-1", "role": "assistant", "timestamp": 1000},
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": "Hello", "timestamp": 1001},
]
suffix = [
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": " world", "timestamp": 1002},
    {"type": "TEXT_MESSAGE_END", "messageId": "message-1", "timestamp": 1003},
]
fold = DisplayFold("run-example")
fold.fold(prefix)
checkpoint_json = fold.export().model_dump_json()

restored = DisplayFold.restore(DisplaySnapshot.model_validate_json(checkpoint_json))
restored.fold(suffix)

uninterrupted = DisplayFold("run-example")
uninterrupted.fold(prefix + suffix)
assert restored.export() == uninterrupted.export()
item = next(iter(restored.items.values()))
assert item.content["text"] == "Hello world"
assert item.state == "completed"
```

Les assertions vérifient l’intégralité de l’instantané restauré, le texte final et l’état terminé. `export()` renvoie une copie indépendante et laisse ouverts les messages et les appels d’outils en cours. Dans l’hôte, stockez `checkpoint_json` avec la position de livraison correspondante. Passez le même `processor=` lors de la construction et de la restauration d’un accumulateur qui utilise un processeur.

Pour un flux Harness natif, utilisez le convertisseur intégré à l’accumulateur. Cet extrait suppose que `run_id`, `run_stream` et la méthode de stockage et de diffusion de l’hôte existent déjà :

```python
fold = DisplayFold(run_id)
async for source in run_stream:
    observed = fold.fold(fold.events(source), source)
    await host.persist_and_publish(observed)
```

Passez `source` pour que l’accumulateur marque aussi les résultats d’outils en échec et normalise les événements convertis. Exportez après le traitement d’un élément source. Le checkpoint comprend l’état de conversion natif ; un accumulateur restauré peut donc accepter l’élément source suivant dans la même boucle.

Quand les exports complets deviennent coûteux, utilisez `capture_delta()` :

1. Conservez les éléments des captures précédentes.
2. Fusionnez les modifications capturées par identifiant d’élément. Une correction conserve l’identifiant en place.
3. Sauvegardez les éléments fusionnés avec l’état de reprise de la nouvelle capture et la position correspondante de l’hôte.

Le delta ne contient que les éléments modifiés : il s’ajoute au préfixe antérieur pour former un checkpoint complet. La capture du checkpoint et le suivi de la diffusion en direct sont indépendants. Pour paginer, retirez uniquement les éléments immuables et conservez l’indice ordinal suivant. Les types d’affichage et les limites de contenu figurent dans la [référence de l’API](api-reference.md#display-apis).

## Reprendre depuis l’historique source

Relisez la source si votre hôte stocke les observations brutes de Harness. Créez un observateur vierge, reconstruisez-le à partir d’un préfixe fini, puis reprenez au prochain élément source. Ici, `source_journal`, `cursor` et `host` relèvent de l’application :

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
await observer.resume(source_journal.read_prefix(run_id=run_id, through=cursor))

async for item in source_journal.tail(run_id=run_id, after=cursor):
    await host.persist_and_publish(observer.observe(item))
```

`resume()` consomme un itérable asynchrone et renvoie `None`. Il reconstruit l’état sans publier les événements historiques. Avec `retain_events=True`, ces événements figurent aussi dans `snapshot()`. L’exemple évite de conserver ce journal supplémentaire.

### Garanties à fournir par l’hôte

Fournissez le préfixe exact et ordonné d’un flux racine et de ses sous-agents intégrés, décodé en éléments source publics de Harness. `observer.resume()` accepte ces éléments natifs. Pour les enregistrements d’événements AG-UI sérialisés, utilisez `DisplayFold.fold()`.

Sélectionnez la limite du préfixe et le suffixe en direct avec le même curseur de l’hôte. Éliminez les doublons de livraison et détectez les trous avant la conversion. Attendez la fin de la relecture avant d’envoyer les observations en direct : les appels à un même observateur doivent être séquentiels.

Si vous avez sauvegardé `observer.export()`, restaurez directement l’état avec `HarnessAguiStreamObserver.restore(saved, processor=process_event)`. Vous obtenez un observateur sans rétention. Fournissez à nouveau le processeur : les callbacks exécutables ne sont pas compris dans l’état sauvegardé.

### Échec et nouvelle tentative

Si `resume()` échoue ou est annulé, l’observateur reste vierge. Corrigez la source de l’historique, puis réessayez avec le préfixe complet. Une fois l’observation ou la relecture réussie, continuez avec `observe()`. Un nouvel appel à `resume()` sur cet observateur est refusé.

## Reprise de l’observateur et reprise de l’Agent

Consultez [État et reprise de Harness](../a13n-harness/state-and-resume.md) pour poursuivre l’exécution du modèle ou des outils. Cette opération crée une nouvelle exécution et un nouvel observateur. Conservez séparément l’affichage de l’ancienne exécution. Cette séparation s’applique aussi au compactage déclenché par l’hôte : son checkpoint d’exécution et l’affichage du résumé se sauvegardent séparément.

## Erreurs et atomicité

`AguiObservationError` indique une corrélation, une relecture ou un remplacement par le processeur invalide. `TypeError` indique un type d’entrée Python invalide. Si `observe()` échoue, l’élément source n’est pas validé dans l’observateur. L’hôte peut donc corriger la cause avant de relancer la conversion.

Après une conversion réussie, le stockage et la livraison suivent le contrat transactionnel de votre hôte. S’ils échouent, l’état de conversion de l’observateur a déjà avancé. Récupérez la livraison à partir du lot de sortie conservé ou d’un checkpoint sauvegardé avec son suffixe, pour observer chaque élément source une seule fois.
