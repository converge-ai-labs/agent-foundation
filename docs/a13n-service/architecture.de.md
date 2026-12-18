---
title: 'Unter der Haube: Verteilte Ausführung, Lease-Fencing und dauerhaft gespeicherte Daten'
sidebarTitle: Architektur im Detail
description: So funktioniert Service intern – vom vierstufigen Zustandsautomaten über Lease-geschützte S3-Checkpoints, die Bereinigung per Outbox und vorläufige SSE-Daten aus Redis bis zur Verbrauchserfassung in Deltas.
---

`a13n-service` verteilt die Ausführung von Agenten mehrerer Mandanten auf zustandslose `control`-Replikate und `worker`-Replikate mit zeitlich begrenzten Leases. So skaliert Service horizontal, hält die Mandanten strikt getrennt und kann die Arbeit nach einem Absturz ohne lang laufende Datenbanktransaktionen fortsetzen. Befehle für den Betrieb und Hinweise zur API findest du unter [Service betreiben](operations.md) und [Agenten, Unterhaltungen und Runs](agents-and-runs.md).

## Die vier Phasen eines Runs (`accept` → `claim` → `execute` → `seal`)

Die einzelnen Schritte einer Unterhaltung führt Service außerhalb der HTTP-Request-Handler auf `worker`-Replikaten mit einer Lease aus. PostgreSQL-Sitzungen und -Transaktionen bleiben auf vier kurze, atomare Zustandsübergänge beschränkt. LLM-Inferenz, Wartezeiten auf Tools, Objekt-Uploads und SSE-Streams liegen außerhalb der Transaktionen:

```mermaid
sequenceDiagram
    participant Client
    participant Control as control-Replikat
    participant PG as PostgreSQL (maßgebliche Daten)
    participant Redis as Redis (Wecksignale und SSE)
    participant Worker as worker-Replikat
    participant S3 as Objektspeicher (zstd)

    Client->>Control: POST /api/v1/threads/{id}/inbox (Idempotency-Key)
    Control->>PG: 1. ACCEPT: inbox_entry anlegen und Run festschreiben (Revision, Mounts, Richtlinie)
    Control->>Redis: Wecksignal für Worker senden
    Control-->>Client: 201 {thread, entry, run}
    Worker->>PG: 2. CLAIM: Lease für Attempt anfordern (Heartbeat zur Verlängerung und Token)
    loop 3. EXECUTE (außerhalb von DB-Transaktionen)
        Worker->>Redis: Vorläufige AG-UI-Frames veröffentlichen
        Worker->>S3: Zustand, Tail und Anzeigeseiten unveränderlich mit zstd speichern
        Worker->>PG: Kurze Transaktion mit Fencing: Checkpoint-Verweis wechseln und Bereinigung in Outbox eintragen
    end
    Worker->>PG: 4. SEAL: Endstatus, Ausgabe, usage_at_seal und Webhook-Outbox des Runs festschreiben
```

1. **Annehmen (Accept):** Service prüft die rollenbasierte Berechtigung des Aufrufers (RBAC-Verb `run`) und die Idempotenz anhand von `(workspace_id, principal_id, request_key)`. Dann legt Service einen Eintrag in `inbox_entries` an (`message`, `child_result`, `child_message`, `tool_result`, `browser_handback` oder `desktop_handback`). Kann der Thread einen Run starten, schreibt Service `agent_revision_id`, `app_activation`, die Richtlinie `execution`, `RunConfiguration` und `RequestContext` in der neuen Zeile von `runs` fest.
2. **Übernehmen (Claim):** Ein `worker`-Replikat übernimmt einen verfügbaren Run, indem es eine nummerierte `Attempt`-Zeile mit einer verlängerbaren Lease anlegt. Es gibt die Datenbankverbindung sofort wieder frei, noch bevor es `ExecutableAgent` erzeugt.
3. **Ausführen (Execute):** Der Worker führt Harness im Arbeitsspeicher aus, streamt vorläufige Ereignisse an Redis und lädt mit zstd komprimierte Checkpoint-Objekte nach S3 hoch. Jeder Versuch verwendet eigene, eindeutige Zufallsschlüssel. Zum Wechseln der Verweise nutzt der Worker PostgreSQL-Transaktionen, die nur Millisekunden dauern und prüfen, ob er noch die aktive Lease für den Attempt hält.
4. **Abschließen (Seal):** Service schreibt das Endergebnis unveränderlich fest (`completed`, `waiting`, `failed` oder `cancelled`), markiert berücksichtigte Posteingangseinträge als `consumed` (`incorporated_checkpoint_seq`), hält den Verbrauch in `usage_at_seal` fest und stellt Webhooks für Lebenszyklusereignisse in die transaktionale Outbox.

## `Run`, `Attempt` und Schutz vor veralteten Workern

Service trennt den logischen **Run** von den einzelnen Ausführungsversuchen (**Attempts**) der Worker. So kann nach einem Absturz ein anderer Worker nahtlos übernehmen, ohne dass zwei Worker konkurrierende Zustände festschreiben:

- **Absturz oder Verdrängung eines Workers:** Fällt ein Worker aus und läuft die Lease seines Attempts ab, gibt ein Prüflauf den Run erneut zur Übernahme frei (`attempts < max_attempts`). Ein neuer Worker übernimmt `Attempt N+1` und lädt den zuletzt festgeschriebenen `runs.checkpoint` aus S3. Er übergibt erneut alle zugewiesenen Posteingangseinträge und `resume`-Entscheidungen, die `incorporated_checkpoint_seq` noch nicht erfasst hat. Der Run läuft mit **derselben** `run_id` und der ursprünglich festgelegten Agentenrevision weiter.
- **Lease-Prüfung vor dem Upload und Schutz der Verweise:** Ein Attempt startet keinen Checkpoint-Upload nach S3, wenn die lokale Lease noch weniger als `objects.timeout` Sekunden gültig ist. Selbst wenn eine Netzwerkstörung den Upload eines inzwischen abgelösten Workers verzögert, schreiben parallele Worker unter verschiedenen S3-Schlüsseln. Jeder Schlüssel wird nur einmal beschrieben (`orgs/{org}/runs/{run}/state/{attempt}/{128-bit-random}`). PostgreSQL weist den anschließenden Versuch des abgelösten Workers zurück, den Verweis zu ändern, da `runs.current_attempt_id` bereits auf den nächsten Attempt zeigt.

## Objektverwaltung über Referenzen und getrennte Verbindungspools für die Bereinigung

Service schreibt Objekte mit bedingungslosen S3-`PUT`-Operationen und führt keine separate veränderliche Tabelle als Objektkatalog. Ein Objekt gilt genau dann als erreichbar, wenn ein festgeschriebener Verweis darauf existiert: im `checkpoint` oder `tail` eines Runs, im Katalog der Anzeigeseiten (`pages`) oder in einer Zeile von `compactions`.

| Objektpräfix                                                 | Inhalt                                                                                                                         | Wann die Bereinigung greift                                                                                                                         |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `orgs/{org}/runs/{run}/state/{attempt}/{random}`             | Komprimierter `HarnessState` ohne `a13n.usage`                                                                                 | Beim Wechsel des Verweises landen die ersetzten Schlüssel für Zustand und Tail in der Outbox `checkpoint_cleanup`.                                  |
| `orgs/{org}/runs/{run}/tail/{attempt}/{random}` und `pages/` | Laufend aktualisiertes Ende der Anzeige und abgeschlossene Seiten des AG-UI-Protokolls                                         | Bei der Übernahme durch einen neuen Attempt und beim endgültigen Abschluss des Runs werden ersetzte oder verwaiste Schlüssel der Attempts entfernt. |
| `orgs/{org}/runs/{run}/contents/` und `subagents/`           | Ausgelagerte große Binärdaten und abschließende Checkpoints von Inline-Sub-Agenten                                             | Beim Abschluss des Runs wird festgeschrieben, welche Objekte für spätere Verzweigungen und Fortsetzungen erhalten bleiben.                          |
| `compactions/{workspace}/{hash}/{kind}.json`                 | Vollständig aufgelöste, eigenständige Eingabedaten für die Hintergrundkomprimierung und die daraus erzeugten Zusammenfassungen | Die Bereinigung über `checkpoint_cleanup` erfolgt, sobald `disposition` feststeht und die Leases abgelaufen sind.                                   |

Bei Deployments mit S3 richten `control`- und `all`-Replikate einen eigenen Verbindungspool für die Bereinigung ein (`objects.cleanup_max_pool_connections`, Standard `4`). Für Lesezugriffe im Vordergrund gibt es einen separaten Pool (`objects.max_pool_connections`, Standard `32`). So bleibt die Lesekapazität der Nutzer-API auch dann verfügbar, wenn die Garbage Collection Objektpräfixe durchsucht.

## Zwei Ebenen der Beobachtung, monotone Verbrauchserfassung über Deltas und Volltextsuche

Service trennt **unveränderliche Datenbankeinträge** von **daraus abgeleiteten Echtzeitansichten**. PostgreSQL-Trigger vom Typ `BEFORE UPDATE/DELETE` schützen die Einträge in `audit_events`, `agent_revisions`, `skill_revisions`, `uploads`, `usage_records` und die abgeschlossenen Einträge in `runs` vor Änderungen.

- **Vorläufige Sitzungsstreams aus Redis und verbindliche Anzeigeseiten:** `GET /api/v1/sessions/{id}/stream` liest fortlaufend aus Redis Streams. So kann jedes `control`-Replikat Tokens sofort streamen. Nach einem Verbindungsabbruch lesen Clients ebenso wie die Debug-Ansichten in Console die festgeschriebenen Anzeigeseiten und Tail-Verweise aus PostgreSQL und S3. So zeigen alle auch nach einem Redis-Neustart wieder denselben Stand an.
- **Reservierungen in `model_dispatches` und Verbrauchsdeltas in `usage_records`:** Vor jedem LLM-Aufruf reserviert der Worker in einer kurzen Transaktion mit `model_dispatches(call_id, ...)` einen Aufruf aus dem Kontingent `max_usage.requests`. Für jeden Bereich mit genau einem schreibenden Prozess erfasst Service die Verbrauchsdeltas in monotoner Reihenfolge (`after_sequence <= stored_sequence`). Dabei gilt der beim Absenden festgeschriebene `price_snapshot`. Auch verspätete Verbrauchsmeldungen eines Attempts mit abgelaufener Lease fließen noch ein. Der Attempt kann aber keine Checkpoints mehr ändern.
- **Run-Suche mit Jieba und `tsvector` ohne Erweiterungen:** Der Filter `text_query` auf `/sessions`, `/threads` und `/runs` nutzt eine interne PostgreSQL-Spalte vom Typ `tsvector` mit GIN-Index (`runs.search_vector`). Python befüllt sie außerhalb von Datenbanksitzungen mit einer festgelegten Version des deterministischen Tokenizers `jieba`. Dieser zerlegt auch Bezeichner in camelCase und snake_case. In die Suche fließen Anfang und Ende jeder Nachricht ein, insgesamt bis zu 8 KiB pro Nutzernachricht und 16 KiB pro Assistentennachricht. Damit der Vektor höchstens 512 KiB belegt, entfallen bei Bedarf zuerst die ältesten Gesprächsschritte zwischen Anfang und Ende (FIFO). Die Suche kommt ohne eigene C-Erweiterungen für PostgreSQL aus.
