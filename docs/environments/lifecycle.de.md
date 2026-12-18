---
title: Lebenszyklus und Zustand
description: Trenne Zielbereitstellung mit EnvironmentProvider, inerte Verbindungsbeschreibungen mit EnvironmentConnector und Ausführungsbereiche pro Run mit EnvironmentExecution.
---

Damit du einen Workspace über mehrere Runs wiederverwenden kannst, verwalte das Ziel getrennt von den einzelnen Ausführungen. Der Host erstellt oder startet das Ziel und speichert seine Referenz. Harness öffnet eine Ausführung für dieses Ziel und schließt sie am Ende des Runs.

## Drei Objekte

| Objekt                 | Aufgabe                                                                                                                            |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `EnvironmentProvider`  | Ziele über einen kontogebundenen Service-Client erstellen, starten, prüfen, stoppen, verlängern oder löschen                       |
| `EnvironmentConnector` | Ein festes Ziel zur Wiederverwendung beschreiben, ohne beim Erstellen einen aktiven Client anzufordern                             |
| `EnvironmentExecution` | Nach `await connector.open()` auf unterstützte Operationen mit eigenen Clients, Handles und einer eigenen `execution_id` zugreifen |

Verwende einen Connector über mehrere Runs hinweg und öffne für jeden Verantwortlichen eine eigene Ausführung. Beim Öffnen verbindet sich die Ausführung direkt mit dem bereits vorbereiteten Ziel. Wenn das gespeicherte Ziel verloren geht, gleiche es über die Lebenszyklusverwaltung des Hosts ab oder stelle dort einen Ersatz bereit.

Das Schließen einer Ausführung gibt je nach Backend unterschiedliche Ressourcen frei. Natives Docker und E2B trennen die Beobachtung, Direct Local räumt zugehörige Prozesse auf, und Envd bereinigt Session-Ressourcen. Das Schließen des Verwaltungsclients gibt nur diesen Client frei. Das Schließen der Ausführung oder Laufzeit gibt lokale Verbindungs-Handles frei und erhält das zugrundeliegende Ziel für spätere Runs.

## Vor der Ausführung verwalten und veröffentlichen

Für ein verwaltetes Ziel gehst du so vor:

1. Reserviere die Lebenszyklusoperation nach der Nebenläufigkeitsrichtlinie des Hosts und lade den aktuellen Zustand.
2. Erstelle ein Ziel, wenn noch keines ausgewählt wurde, oder starte das gespeicherte Ziel.
3. Veröffentliche den resultierenden Zustand einschließlich des Zustands, der vor einem Fehler beobachtet wurde.
4. Erstelle aus dem veröffentlichten Zustand einen Connector mit festem Ziel und übergib ihn an den Run.

Der folgende asynchrone Integrationsausschnitt benötigt `a13n-service`, Docker-Kontoeinstellungen, deinen `state_store` und ein `executable`. `PreparedSource` ist die Host-Klasse aus der [Harness-Anleitung zu Ausführungsumgebungen](../a13n-harness/environments.md#supply-a-source). Sichere im Host die Folge aus Laden, Verwalten und Veröffentlichen gegen konkurrierende Aufrufe ab und stelle sicher, dass die Veröffentlichung auch bei Abbruch funktioniert. Führe Anbieter-I/O außerhalb von Datenbanktransaktionen aus. Die gezeigten Operations-IDs sind Beispiele; behalte die echte Identität der Lebenszyklusoperation beim Abgleich bei.

```python
from a13n_service.providers.environments.docker.definition import DOCKER
from a13n_service.providers.environment.errors import observed_environment_state

recipe = {"image": "ghcr.io/converge-ai-labs/a13n-sandbox:dev"}
state = await state_store.load(environment_key)
async with await DOCKER.open_provider(configuration=account_configuration) as provider:
    try:
        if state is None:
            state = await provider.create(recipe, environment_id="env-workspace", operation_id="op-create")
        else:
            state = await provider.start(recipe, environment_id="env-workspace", state=state, operation_id="op-start")
    except BaseException as error:
        observed = observed_environment_state(error, state)
        await state_store.publish(environment_key, observed)
        raise
    await state_store.publish(environment_key, state)
    connector = DOCKER.execution.execution_connector(
        DOCKER.execution_environment(recipe), configuration=account_configuration,
        environment_id="env-workspace", state=state
    )

result = await executable.run("Continue the task", environment=PreparedSource(connector))
```

Nach der Veröffentlichung identifiziert der Host-Eintrag das wiederzuverwendende Ziel. `EnvironmentState` enthält diese Referenz ohne Zugangsdaten, aktive Clients, Mount-Berechtigungen oder Löschrechte. Der Connector behält eine unabhängige Kopie. Die Ausführung erzeugt keinen Verwaltungszustand für die Speicherung nach dem Run. `HarnessState.environment_states` fasst Mount-Referenzen zusammen; der Host-Eintrag bleibt maßgeblich.

Ein Erstellungsversuch kann bereits ein Ziel zuweisen und danach die Bereitschaftsprüfung nicht bestehen. `EnvironmentManagementError` und `EnvironmentManagementCancelled` behalten gegebenenfalls den beobachteten Zustand. `observed_environment_state(error, previous)` folgt Ausnahmeketten und gibt diese Beobachtung oder, wenn sie fehlt, die vorherige Referenz zurück. Ein bestätigtes `None` bedeutet, dass die Referenz gelöscht wurde. Veröffentliche die Beobachtung nach der Richtlinie des Hosts für bedingte Updates, bevor du den Lebenszyklusanspruch freigibst.

## Ziel ausdrücklich löschen

Wenn der Host ein Ziel stilllegt, verwende dessen Verwaltungsprovider. Das Beispiel verwendet dieselben Host-Regeln für Veröffentlichung und Nebenläufigkeit:

```python
async with await definition.open_provider(
    configuration=account_configuration, credential=current_credential
) as provider:
    try:
        await provider.destroy(recipe, environment_id="env-workspace", state=state, operation_id="op-destroy")
    except BaseException as error:
        await state_store.publish(environment_key, observed_environment_state(error, state))
        raise
    await state_store.publish(environment_key, None)
```

Entferne die gespeicherte Referenz erst nach bestätigter Löschung oder Abwesenheit. Bei unklarem Ausgang behältst du die bekannte Referenz zur Prüfung. Das Löschen betrifft die validierte Ressource und vom Provider verwaltete Daten. Host-Verzeichnisse, Bind-Mount-Quellen und nicht zugehörige Volumes bleiben bei ihren Verantwortlichen.

## Verwaltungs- und Ausführungsmethoden

Wähle anhand dieser Tabelle die Operation für die aktuelle Phase:

| Methode                                                    | Ergebnis oder Wirkung                                                           |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------- |
| `definition.open_provider(...)`                            | Kontogebundener Verwaltungsclient ohne Zielauswahl oder Zieländerung            |
| `provider.create(recipe, ..., operation_id=...)`           | Neues Ziel oder Abgleich derselben Zuteilung                                    |
| `provider.start(recipe, ..., state=..., operation_id=...)` | Start des referenzierten Ziels gemäß seinen Fortsetzungsregeln                  |
| `provider.inspect(recipe, ..., state=...)`                 | Schreibgeschützter Status (`running`, `stopped` oder `absent`) und Zielreferenz |
| `provider.stop(...)` / `destroy(...)`                      | Explizite Änderung am Lebenszyklus, sofern unterstützt                          |
| `provider.keepalive(...)`                                  | Vom Host eingeplante Verlängerung                                               |
| `definition.execution.execution_connector(...)`            | Validierter Connector mit festem Ziel                                           |
| `connector.open()`                                         | Neue einsatzbereite Ausführung                                                  |
| `execution.check_ready(families)`                          | Schreibgeschützte Prüfung der aktuellen Ausführung                              |
| `execution.close()`                                        | Idempotente Bereinigung dieser Ausführung                                       |

Connectoren bleiben nutzbar, wenn ihr Verwaltungsclient geschlossen wird. Gemeinsam genutzte Laufzeiten haben einen eigenen Verantwortlichen im Host. Übergib bei Bedarf Kontoeinstellungen, lass beim Ausleihen Zugangsdaten weg und schließe die Laufzeit, nachdem alle Nutzer fertig sind. Local Envd benötigt diese Host-Laufzeit. HTTP- und WebSocket-Envd sind reine Verbindungsprovider.

## Fehler behandeln

Prüfe den Fehler, bevor du über den nächsten Schritt entscheidest. Verwaltung und Provider verwenden `EnvironmentProviderError`; Operationen verwenden `EnvironmentError`. Zeige Nutzern `safe_projection()` und bewahre die vollständige Ausnahme für lokale Diagnosen auf.

| Gewissheit über den Ausgang | Nächster Schritt                                                                                 |
| --------------------------- | ------------------------------------------------------------------------------------------------ |
| `not_dispatched`            | Korrigiere Eingaben oder Laufzeitbedingungen und entscheide dann über einen neuen Versuch.       |
| `known`                     | Verarbeite das bestätigte Ergebnis. Prüfe separat, ob ein erneuter Versuch unterstützt wird.     |
| `unknown`                   | Prüfe die ursprüngliche Operation und ihr Ziel oder gleiche beide vor einem erneuten Versuch ab. |

Wenn eine Prüfung der Steuerungsebene fehlschlägt, behandle den Zielzustand als unbekannt, bis der Provider erneut antwortet. Öffne für die Wiederverbindung ausdrücklich eine neue Ausführung oder ersetze den Harness-Mount. Nutze in der neuen Ausführung neue Prozess-, Ausgabe- und Computer-Referenzen.

Envd kann eine weiter bestehende Session anhand eines [Wiederherstellungshinweises des Hosts](remote-envd.md#state-concurrency-and-recovery) erneut anbinden. Dieser Hinweis ist vom portablen Zielzustand getrennt. Beim erneuten Anbinden werden weder Operationen wiederholt noch alte Ausführungsreferenzen wiederhergestellt. Der [Provider-Vergleich](cloud-providers.md#reconnection-and-lifecycle) erläutert Stopp, Erhalt von Dateisystemdaten und Ablauf.
