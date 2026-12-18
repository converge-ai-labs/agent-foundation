---
title: Référence de l’API publique et des données d’événement
sidebarTitle: Référence API et données
description: Référence des observateurs Stream Protocol, des checkpoints d’affichage, des schémas d’événements AG-UI personnalisés et des règles de remplacement dans les processeurs.
---

Utilisez cette page pour implémenter un consommateur. Pour un exemple exécutable, suivez le [démarrage rapide](getting-started.md). Pour l’ordre des étapes et les checkpoints, consultez [Événements et processeurs](events.md) et [Relecture et reprise](replay.md).

## Symboles publics

Importez les symboles suivants depuis `a13n_stream_protocol` :

| Symbole                      | Utilité                                                                                                      |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `HarnessAguiObserver`        | Convertir une source limitée à une seule exécution                                                           |
| `HarnessAguiStreamObserver`  | Convertir un flux racine et attribuer les événements aux sous-agents intégrés correspondants                 |
| `AguiEventProcessor`         | Typer un callback synchrone `(source, event) -> event or None`                                               |
| `AguiObservationError`       | Traiter une observation, une corrélation, une relecture ou un remplacement invalide                          |
| `AUTHORED_INPUT_EVENT_NAMES` | Sélectionner les entrées rédigées par l’utilisateur et les consignes de pilotage                             |
| `ContentMetadata`            | Lire les métadonnées d’affichage, de source, de média et d’application                                       |
| `tool_result_content`        | Projeter les valeurs publiques des outils en texte ou en éléments de contenu ordonnés, sans accès aux médias |
| `fragment_custom_event`      | Fragmenter un événement CUSTOM trop volumineux                                                               |
| `CustomEventAssembler`       | Réassembler des événements CUSTOM à partir de trames ordonnées                                               |
| `__version__`                | Lire la version de la distribution installée                                                                 |

Les deux classes d’observateurs acceptent `processor=None` et `retain_events=True` :

| Membre                                 | Comportement                                                                            |
| -------------------------------------- | --------------------------------------------------------------------------------------- |
| `observe(item)`                        | Renvoie les nouveaux événements convertis dans un tuple indépendant                     |
| `event_count`                          | Compte les trames conservées après passage dans le processeur                           |
| `snapshot(*, start=0, stop=None)`      | Renvoie une copie indépendante des trames de l’intervalle semi-ouvert `[start, stop)`   |
| `await resume(history)`                | Reconstruit un observateur vierge à partir d’un préfixe de source asynchrone fini       |
| `export()`                             | Renvoie une copie de l’état de reprise de la conversion, sans le journal des événements |
| `restore(continuation, processor=...)` | Crée un observateur sans rétention à partir d’un état de conversion sauvegardé          |
| `thread_id`, `run_id`                  | Expose l’identité de la source liée ; vaut `None` au départ                             |

### API d’affichage

Importez `DisplayFold`, `DisplaySnapshot`, `DisplayContinuation`, `Item` et `StreamPosition` depuis `a13n_stream_protocol.display`.

| Opération                                                               | Résultat                                                                                        |
| ----------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `DisplayFold(run_id, *, attempt=0, full_content=False, processor=None)` | Crée un accumulateur qui convertit les événements et construit l’affichage                      |
| `fold.events(source)`                                                   | Convertit un élément source natif en événements AG-UI sérialisés                                |
| `fold.fold(events, source=None)`                                        | Accumule les événements et renvoie le numéro de séquence et le correctif des éléments           |
| `fold.export()`                                                         | Renvoie une copie de tous les éléments et de leur état de reprise                               |
| `DisplayFold.restore(snapshot, processor=None)`                         | Restaure ce checkpoint                                                                          |
| `fold.capture_delta()`                                                  | Renvoie une copie des éléments modifiés depuis la dernière capture et l’état de reprise courant |
| `fold.export_continuation()`                                            | Renvoie séparément une copie de l’état de l’analyseur                                           |

Par défaut, les aperçus limitent chaque champ de texte, d’arguments ou de résultat à 262 144 caractères et signalent la troncature. Pour les observations volumineuses, ces aperçus retiennent uniquement le nom de l’événement. `full_content=True` conserve tout le contenu affiché ; la taille de la conversation conservée continue de croître avec le nombre et la taille des éléments. Suivez la [procédure de checkpoint](replay.md#restore-a-compact-display-checkpoint) pour associer contenu, état de reprise et sélection du suffixe.

## Fragmenter un événement personnalisé complet

Exécutez cet aller-retour en mémoire pour vérifier le traitement des trames côté consommateur :

```python
from ag_ui.core.events import CustomEvent
from a13n_stream_protocol import CustomEventAssembler, fragment_custom_event

original = CustomEvent(name="example.document", value={"text": "x" * 60_000})
frames = fragment_custom_event(original, identity="document-1")
assembler = CustomEventAssembler()
complete = None
for frame in frames:
    complete = assembler.accept(frame.model_dump(mode="json", by_alias=True))
assert complete is not None
assert complete["name"] == "example.document"
assert complete["value"] == original.value
assert not assembler.gap
```

Passez l’enveloppe CUSTOM sérialisée complète à `accept()`. Les événements dont le JSON tient dans 48 Kio en UTF-8 restent intacts. Les événements plus volumineux sont divisés en trames `a13n.stream.fragment` qui contiennent `id`, `index`, `count` et une chaîne `data`. Utilisez des identifiants distincts si des événements peuvent s’entrelacer.

Par défaut, l’assembleur autorise 64 Mio d’octets en attente et huit identifiants en cours. Les deux limites doivent être positives. `accept()` renvoie un événement complet ou `None` quand il attend ou rejette une séquence. Les fragments invalides, incohérents, désordonnés, imbriqués ou hors budget activent l’indicateur `gap`, qui reste actif pour cet assembleur.

Créez un nouvel assembleur à chaque nouvel abonnement. Pour une reprise depuis un checkpoint, `export()` et `restore(state)` préservent les fragments en attente ; `DisplayFold` inclut cet état dans son checkpoint. L’hôte gère la fermeture du transport et les délais d’attente, notamment pour détecter une dernière trame manquante en l’absence de nouvel événement.

## Métadonnées d’entrée et médias

Lisez les rôles d’entrée et les identifiants de messages dans `value.event.role` et `value.event.message_id` de l’événement CUSTOM. Les métadonnées restent au premier niveau. `ContentMetadata` vaut par défaut `display=True`, `source_id=None` et `media=False`. `from_native()` lit un dictionnaire et utilise ces valeurs par défaut pour les autres types d’entrée. Les métadonnées supplémentaires de l’application restent disponibles pour la présentation.

Masquez les contenus portant `display=False` dans l’affichage normal. Utilisez `AUTHORED_INPUT_EVENT_NAMES` pour le texte utilisateur et les consignes de pilotage. Les marqueurs de cache n’ont pas de contenu à afficher. Les observations de médias utilisent `a13n.input.media` et `media=True` :

| Entrée native          | Descripteur public                                          |
| ---------------------- | ----------------------------------------------------------- |
| Données binaires       | Nature, type de média, taille et `payload_omitted=True`     |
| URL HTTP(S) de fichier | URL et type de média, s’il est disponible                   |
| Autres schémas d’URL   | Données omises                                              |
| Fichier téléversé      | Identifiant du fichier, nom du fournisseur et type de média |

Résolvez les références selon la politique d’accès actuelle de votre hôte. La projection ne récupère pas les médias et n’accorde aucun droit d’accès aux fichiers. Si votre application doit restaurer l’entrée originale du modèle, conservez-la séparément.

## Événements terminaux

Lisez l’issue de l’exécution pour choisir l’action suivante dans l’interface :

| Événement                                                 | Interprétation                                                                     |
| --------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `RUN_FINISHED`, succès                                    | Afficher le résultat final et l’utilisation                                        |
| `RUN_FINISHED`, `outcome.type="interrupt"`                | Soumettre les appels différés ou les approbations au workflow de réponse de l’hôte |
| `RUN_FINISHED`, `outcome.type="cancelled"`                | Afficher l’annulation                                                              |
| `RUN_ERROR`                                               | Afficher le code ou le message d’erreur prévu pour l’utilisateur et l’utilisation  |
| `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR` | Mettre à jour l’affichage du sous-agent intégré correspondant                      |

En cas d’interruption, `id` identifie la cible différée pour les réponses, tandis que `toolCallId` identifie l’appel du modèle pour le rapprocher de la transcription. Les appels directs utilisent le même identifiant pour les deux. L’hôte reste maître de la validation des réponses. Un résultat final non sérialisable sans risque en JSON est omis et signalé par `result_omitted` dans `rawEvent`.

Les métadonnées de la source conservent le fil, l’exécution, le numéro de séquence et l’heure de l’événement. Les événements terminaux pilotent l’affichage de l’interface. La base de données de l’hôte reste la référence pour le stockage durable et la facturation.

## Limites de remplacement par le processeur

Le processeur reçoit l’événement complet avant fragmentation. Renvoyez `None` pour l’omettre ou remplacez l’un des champs de contenu suivants en préservant tous les champs structurels :

| Famille d’événements                                        | Champ modifiable  |
| ----------------------------------------------------------- | ----------------- |
| Fragments de texte, de raisonnement et d’arguments d’outils | `delta`           |
| Raisonnement chiffré                                        | `encrypted_value` |
| Résultat d’outil                                            | `content`         |
| Fin de l’exécution                                          | `result`          |
| Erreur d’exécution                                          | `message`         |
| CUSTOM et événements non listés                             | Aucun             |

Conservez le type, les identifiants, les horodatages, le cycle de vie et la corrélation avec la source. Si la politique exige de masquer les données d’un événement CUSTOM, omettez-le en entier. La validation se termine avant que l’élément source soit enregistré. Gardez le processeur déterministe et sans effet de bord. Attendez le retour de `observe()` avant de stocker ou de publier le lot.
