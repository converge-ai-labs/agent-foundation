---
title: Événements et processeurs
description: Transformez, filtrez et regroupez les événements AG-UI des exécutions Harness avec des processeurs personnalisés et des projections d’affichage structurées.
---

Une fois le [démarrage rapide hors ligne](getting-started.md) opérationnel, remplacez l’affichage de l’exemple par le canal de diffusion de votre application. Convertissez chaque élément public de la source dans l’ordre, sérialisez le lot obtenu, puis stockez-le ou envoyez-le via votre hôte.

## Observer une exécution Harness

Cet extrait suppose que `executable`, `input_value`, `bindings` et la méthode `persist_and_publish()` de l’hôte existent déjà :

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
async with executable.stream(input_value, bindings=bindings) as run_stream:
    async for item in run_stream:
        new_events = observer.observe(item)
        await host.persist_and_publish(new_events)
```

`new_events` contient uniquement les événements produits par l’élément en cours. Un segment de texte qui contient déjà du contenu peut produire un événement de début et un événement de contenu. Une observation omise peut produire un lot vide. Publiez chaque nouveau lot dès sa réception.

Créez un observateur de flux par exécution indépendante, qu’elle soit racine ou celle d’un sous-agent asynchrone. À la première observation réussie, il lie `thread_id` et `run_id` et suit séparément les sous-agents intégrés dont les événements sont relayés. Pour une source strictement limitée à une exécution, utilisez `HarnessAguiObserver`.

La sortie d’un sous-agent intégré porte `subagentRunId` tout en conservant les identifiants natifs des messages et appels d’outils. Faites figurer cette attribution dans vos clés d’affichage. La fin du sous-agent intervient après l’acceptation du résultat de délégation, y compris la projection de la sortie et la conservation de l’état. L’affichage du parent reflète ainsi le résultat effectivement accepté par Harness.

### Sérialiser les événements

L’observateur renvoie des modèles AG-UI typés. Sérialisez-les avec les alias du protocole avant de remettre les données compatibles JSON à la base de données ou au transport :

```python
from ag_ui.core import Event
from pydantic import TypeAdapter

EVENT_ADAPTER = TypeAdapter(Event)

payloads = [
    EVENT_ADAPTER.dump_python(event, mode="json", by_alias=True)
    for event in new_events
]
```

Conservez l’identifiant de livraison durable et le curseur dans une enveloppe de l’hôte autour de l’événement. Cela préserve la corrélation du protocole avec sa source et donne au consommateur une position stable pour se reconnecter.

### Correspondance des événements

Utilisez les types d’événements standard pour les messages, les appels d’outils et les issues d’exécution. Traitez les événements CUSTOM selon leur nom et leurs données :

| Observation source                             | Sortie AG-UI                                                                                          |
| ---------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| Début logique de l’exécution                   | `RUN_STARTED` avec `protocolVersion: "1.0"`                                                           |
| Début, contenu et fin du texte                 | `TEXT_MESSAGE_START`, `TEXT_MESSAGE_CONTENT`, `TEXT_MESSAGE_END`                                      |
| Contenu de raisonnement et signature           | Événements de message de raisonnement et `REASONING_ENCRYPTED_VALUE`                                  |
| Arguments complets d’un appel d’outil          | `TOOL_CALL_START`, `TOOL_CALL_ARGS`, `TOOL_CALL_END`                                                  |
| Résultat d’outil réussi                        | `TOOL_CALL_RESULT`                                                                                    |
| Exécution terminée, annulée ou suspendue       | `RUN_FINISHED` avec l’issue correspondante                                                            |
| Échec de l’exécution                           | `RUN_ERROR`                                                                                           |
| Délégation au sein du tour                     | `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR`                                             |
| `CapabilityEvent` natif                        | `CUSTOM` avec son `kind` natif                                                                        |
| Autre observation publique sans correspondance | `CUSTOM` avec espace de noms, par exemple `a13n.harness.lifecycle` ou `a13n.pydantic_ai.final_result` |

`TOOL_CALL_END` marque la fin de la transmission des arguments d’entrée. `TOOL_CALL_RESULT` ou un événement terminal indique l’issue de l’exécution. La section [Événements terminaux](api-reference.md#terminal-events) décrit les issues et les identifiants d’appels différés.

### Contenu et événements personnalisés volumineux

Les données personnalisées conservent leur sens : les modifications de fichier indiquent les états avant et après, les résumés de compactage contiennent le résumé et les observations shell précisent le statut. Affichez chaque type selon sa fonction. Un résumé de compactage peut arriver avant la publication du checkpoint. Affichez « checkpoint sauvegardé » seulement après l’acceptation et la sauvegarde du résultat par l’hôte.

Les observations d’entrée portent le rôle et l’identifiant de message dans `value.event` et les métadonnées de présentation au premier niveau. Respectez `display: false` dans l’affichage courant. Les résultats d’outils peuvent contenir des éléments ordonnés de texte, d’image, d’audio, de vidéo ou de document. La projection publique omet les données binaires et réserve au modèle les médias supplémentaires des outils ; consultez [Métadonnées d’entrée et médias](api-reference.md#input-metadata-and-media).

Un événement CUSTOM de plus de 48 Kio est divisé en trames `a13n.stream.fragment`. Conservez un assembleur par abonnement et transmettez-lui chaque enveloppe CUSTOM sérialisée complète :

```python
from a13n_stream_protocol import CustomEventAssembler

assembler = CustomEventAssembler()

# payload is a complete serialized CUSTOM event from this subscription.
complete = assembler.accept(payload)
if complete is not None:
    render_custom(complete["name"], complete["value"])
```

Interprétez uniquement l’événement complet. Consultez `assembler.gap` pour signaler des fragments rejetés ou manquants et réinitialisez l’assembleur à chaque nouvel abonnement. Si la dernière trame n’arrive pas, appuyez-vous sur la gestion de fin de flux ou de délai côté hôte. L’[exemple de fragmentation](api-reference.md#fragment-a-complete-custom-event) montre un aller-retour hors ligne et précise les limites.

## Appliquer un processeur côté hôte

Fournissez un processeur synchrone pour masquer un événement ou modifier un champ de contenu autorisé. Cet exemple élimine les observations de diagnostic et retire les caractères nuls en début ou en fin des fragments de texte :

```python
from typing import Any

from ag_ui.core import Event
from ag_ui.core.events import CustomEvent, TextMessageContentEvent
from a13n_harness import HarnessStreamEvent
from a13n_stream_protocol import HarnessAguiStreamObserver


def process_event(
    source: HarnessStreamEvent[Any],
    event: Event,
) -> Event | None:
    del source
    if isinstance(event, CustomEvent) and event.name == "a13n.harness.diagnostic":
        return None
    if isinstance(event, TextMessageContentEvent):
        return event.model_copy(update={"delta": event.delta.strip("\x00")})
    return event


observer = HarnessAguiStreamObserver(processor=process_event, retain_events=False)
```

L’observateur applique le processeur avant la fragmentation et valide chaque remplacement. Conservez l’identité, la corrélation et la structure de l’événement. La [table de remplacement](api-reference.md#processor-replacement-limits) indique les champs modifiables. Pour masquer le contenu d’un événement CUSTOM, omettez l’événement entier.

Faites du processeur une fonction pure de ses entrées et de la configuration stable de l’hôte. Relire la même source doit produire les mêmes événements. Stockez et publiez après le retour de `observe()`, hors du processeur. Un remplacement invalide ne pourra ainsi pas valider partiellement l’élément source en cours.

## Lire l’instantané accumulé

Pour le débogage ou l’inspection dans le même processus, construisez l’observateur avec `retain_events=True`, la valeur par défaut. Relevez le nombre courant d’événements, puis lisez un préfixe fixe par lots :

```python
stop = observer.event_count
for start in range(0, stop, 100):
    events = observer.snapshot(start=start, stop=min(start + 100, stop))
    inspect_batch(events)
```

Les événements renvoyés sont des copies indépendantes. Les modifier ne change pas l’observateur. Le journal croît en mémoire sans limite et ses indices locaux commencent à zéro. Suivez les curseurs de reconnexion du protocole dans l’enveloppe de transport de votre hôte.

Avec `retain_events=False`, `observe()` convertit les mêmes événements, `event_count` reste à zéro et `snapshot()` lève `AguiObservationError`. Préférez les [checkpoints DisplayFold](replay.md#restore-a-compact-display-checkpoint) pour accumuler le contenu à afficher sans conserver chaque événement de token.
