---
title: Was ist Harness Engineering?
description: Ein Agent-Harness steuert, was das Modell sieht, welche Aktionen ausgeführt werden und wie die Arbeit nach einer Unterbrechung weitergeht. Am Beispiel eines Releases zeigen wir, wie Modellschleife, Prüfung von Tool-Aufrufen, Checkpoints und Evaluation zusammenspielen.
date: '2026-12-18'
authors: [a13n team]
---

Ein **Agent-Harness** ist eine Software, die ein Modell in einer Schleife aufruft, ihm Kontext liefert, die Ausführung von Aktionen steuert und den Zustand von einer Entscheidung zur nächsten weitergibt. Beim **Harness Engineering** gestaltest du diese Rahmenbedingungen und misst, wie sie sich darauf auswirken, ob der Agent eine Aufgabe erfolgreich abschließt.

Nimm einen Agenten, der ein Paket veröffentlicht. Bevor er das Tool zum Veröffentlichen aufruft, muss er den Release-Ablauf kennen. Beim Upload braucht er Zugriff auf die richtige Registry. Nach einem Timeout muss er feststellen können, ob die Version dort schon vorliegt. Jede dieser Anforderungen greift an einer anderen Stelle der Schleife. Schreibst du alle drei in den Systemprompt, hat das Modell eine Anleitung. Was tatsächlich passiert, entscheiden der Harness und sein Host.

## Wie ein Agent-Harness aufgebaut ist

Für jeden Modellaufruf stellt der Harness die Anweisungen, die relevanten Teile des bisherigen Verlaufs und die Definitionen der verfügbaren Tools zusammen. Das Modell kann daraufhin eine Aktion vorschlagen. Die Laufzeitumgebung validiert die Argumente, wendet die geltenden Richtlinien an, leitet den zulässigen Aufruf an das Tool weiter und liefert das Ergebnis für die nächste Entscheidung. Die Schleife kann auch mit einer validierten Ausgabe enden, auf eine Eingabe warten oder abbrechen, wenn ein Fehler auftritt oder ein Limit erreicht ist.

In [a13n-harness](/docs/a13n-harness/) ändern sich drei Werte zu unterschiedlichen Zeitpunkten:

| Wert           | Lebensdauer                                      | Beim Release-Agenten                                                                                      |
| -------------- | ------------------------------------------------ | --------------------------------------------------------------------------------------------------------- |
| `AgentSpec`    | Wiederverwendbare Definition                     | Anweisungen, Modellauswahl und Nutzungslimits                                                             |
| `RunBindings`  | Vom Host für diesen Run bereitgestellt           | Ausführungsumgebung, ausgewählte Skills und aktive Integrationen                                          |
| `HarnessState` | Übertragbarer Zustand zum Fortsetzen des Threads | Nachrichtenverlauf, Zustand der Capabilities und vom Provider definierter Zustand der Ausführungsumgebung |

Die Unterscheidung wird wichtig, wenn sich Berechtigungen während der Arbeit ändern. Du kannst den Build freigeben und vor dem nächsten Run den Zugriff auf die Registry entziehen. Der Agent soll weiterhin wissen, welches Artefakt er gebaut hat. Um es zu veröffentlichen, braucht er aber eine aktuell gültige Berechtigung.

Das folgende Beispiel zeigt die Übergabe zwischen zwei erfolgreichen Runden. Zum Einsatz kommen ein bereits erstelltes Executable und zwei verschiedene Sätze von Host-Bindings. Wo das Beispiel den Zustand als JSON serialisiert und wieder einliest, würde der Host einen Checkpoint speichern und abrufen.

```python
from a13n_harness import HarnessState

first = await executable.run("Inspect the release candidate.", bindings=build_bindings)
first.output_or_raise()
saved = first.state.model_dump_json()

second = await executable.run(
    "Check whether this version is already in the registry.",
    previous_state=HarnessState.model_validate_json(saved),
    bindings=inspection_bindings,
)
assert first.thread_id == second.thread_id
assert first.run_id != second.run_id
```

Im [Offline-Schnellstart](/docs/a13n-harness/getting-started/) durchläuft ein deterministisches Modell diese beiden Runden. Für eine Live-Oberfläche übersetzt [a13n-stream-protocol](/docs/a13n-stream-protocol/) Beobachtungen wie Textdeltas und Tool-Aufrufe in AG-UI-Ereignisse. So kann der Browser schon den Start eines Uploads anzeigen, während der Host noch auf eine Bestätigung des Ergebnisses wartet.

| Beobachteter Fehler                                                          | Schicht im Harness               | Prüfung                                                                                            |
| ---------------------------------------------------------------------------- | -------------------------------- | -------------------------------------------------------------------------------------------------- |
| Das Release geht an die falsche Registry.                                    | Prompt und Kontext               | Prüfe in der Modellanfrage die Releaseregeln und die ermittelte Ziel-Registry.                     |
| Ein Run, der nur bauen darf, schlägt eine Veröffentlichung vor.              | Tool-Autorisierung               | Prüfe die Ablehnung und stelle fest, dass keine Veröffentlichungsanfrage bei der Registry einging. |
| Der Worker stoppt, nachdem die Registry die Veröffentlichung angenommen hat. | Checkpoint und Wiederherstellung | Prüfe vor dem erneuten Versuch die Version und den Digest des Artefakts in der Registry.           |

## Die Aufmerksamkeit des Modells bei jeder Entscheidung gezielt einsetzen

Context Engineering bestimmt, was beim Modell ankommt. Dabei zählen zwei Kostenfaktoren: Wie viel Platz belegt die Eingabe im Kontextfenster? Und wie viel irrelevantes Material muss das Modell für die anstehende Entscheidung durchforsten? Auch ein Katalog aus dem Cache belegt Platz im Kontextfenster. In einer knappen Zusammenfassung eines fehlgeschlagenen Builds kann ausgerechnet die Zeile fehlen, die auf die falsche Zielarchitektur hinweist.

Halte für die aktuelle Entscheidung den Namen des Artefakts, die Version, den Digest und die fehlgeschlagene Prüfung direkt im Kontext. Das vollständige Build-Log sollte zum gezielten Nachlesen verfügbar bleiben. Unterscheide bei einer großen Sammlung von Anleitungen zwischen den Skills, die an den Run gebunden sind, und der Teilmenge, die du in den anfänglichen Anweisungen beschreibst.

Ein Release-Skill kann in `SKILL.md` einen Befehl als Trigger festlegen. Die folgende Regel greift zum Beispiel beim Aufruf des fiktiven CLI-Befehls `site-cli publish`:

```yaml
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
```

Schlägt das Modell diesen Befehl vor, ohne den Skill gelesen zu haben, hält Harness den Aufruf vor der Ausführung an. Das Modell kann die Anleitung lesen, das Ziel prüfen und die Argumente ändern. Wer [Skills bei Bedarf lädt](/blog/de/just-in-time-skill-injection/), hält den ersten Prompt klein, hat dafür aber beim ersten Treffer zusätzlichen Aufwand. Lädt ein zu weit gefasster Trigger gleich ein Dutzend Anleitungen, taucht das gleiche Aufmerksamkeitsproblem beim Tool-Aufruf wieder auf.

Ein anderes Problem entsteht, wenn ein Agent seinen eigenen Patch prüft. Auch wenn du den Gesprächsverlauf aus der Entwicklung des Patches komprimierst, bleiben die Annahmen erhalten, auf denen der Patch beruht. Wer das Review übernimmt, kann stattdessen mit dem vereinbarten Verhalten, dem Diff und den Testergebnissen beginnen. In [Aufmerksamkeit innerhalb eines Repositorys aufteilen](/blog/de/partitioning-attention-in-one-repository/) beschreiben wir, wie wir dafür in [Harness UI](/docs/a13n-harness-ui/) voneinander unabhängige Gespräche führen.

## Gib dem Tool nur die nötigen Rechte

Die Release-Anleitung kann das Modell auffordern, die URL einer Registry zu prüfen. Das Tool entscheidet, welche Argumente gültig sind. Der Host legt fest, ob der Aufruf eine Freigabe erfordert. Die [Ausführungsumgebung](/docs/environments/) bestimmt, auf welche Dateien und Netzwerkziele der Befehl tatsächlich zugreifen kann.

Angenommen, der Build führt Paketskripte aus einem Pull Request aus. Selbst eine sorgfältige Prüfung des Aufrufs zur Veröffentlichung schützt kaum, wenn diese Skripte bereits Zugriff auf das Token zum Veröffentlichen haben. Führe den Build ohne dieses Token aus. Übergib das geprüfte Artefakt samt Digest an einen separaten Veröffentlichungsschritt. Auf unterstützten Linux-Systemen kann [Envd den ausgehenden Netzwerkzugriff steuern](/docs/a13n-envd/egress/) und außerhalb des Prozesses, der den Befehl ausführt, ein Secret in eine freigegebene HTTPS-Anfrage einfügen.

Bleibt die Frage, was der freigegebene Endpunkt akzeptiert. Eine Regel für Netzwerkziele kann den Zugriff auf eine Registry erlauben, die viele Pakete hostet. Beschränke die Berechtigungen des Tokens auf den vorgesehenen Vorgang und prüfe vor dem Absenden der Anfrage, ob es sich um das richtige Paket handelt.

## Nach einem Ausfall prüfen, was die Aktion bewirkt hat

Das Veröffentlichungstool lädt ein Paket hoch. Die Registry nimmt es an. Der Worker fällt aus, bevor das Tool-Ergebnis dauerhaft in einem Checkpoint gespeichert ist. Der nächste Worker sieht denselben unbeantworteten Aufruf wie in dem Fall, dass die Anfrage den Rechner nie verlassen hat.

> Ein fehlendes Tool-Ergebnis sagt dir etwas über den Wissensstand des Agenten. Was die Registry tatsächlich gespeichert hat, erfährst du daraus nicht.

Anhand der Angabe `recovery_retryable()` des Tools und der Richtlinie für die Wiederaufnahme entscheidet Harness, welche unbeantworteten Aufrufe es nach erneuter Prüfung der Berechtigungen wiederholen darf. Frage nach einer unterbrochenen Veröffentlichung die Registry nach Paket und Version ab. Stimmt der Digest überein, vermerke den Erfolg. Weicht er ab, halte an und kläre den Konflikt. Kann die Registry keine eindeutige Antwort liefern, lass den Ausgang offen.

Der Host ist dafür zuständig, [Checkpoints dauerhaft zu speichern](/docs/a13n-harness/state-and-resume/). Eine Anwendung mit nur einem Prozess kann den Zustand nach jeder Runde speichern. Ein Host mit mehreren Workern muss außerdem verhindern, dass ein Worker mit veraltetem Stand neuere Fortschritte überschreibt. Ausstehende Freigaben muss er zusammen mit dem Zustand speichern, auf den sie sich beziehen. [Vom Harness zur Agenten-App](/blog/de/from-harness-to-agent-app/) zeigt, wie diese Aufgabenteilung in [Service](/docs/a13n-service/) aussieht.

## Die gesamte Schleife evaluieren

Ein Evaluations-Harness gibt dem Agenten einen Ausgangszustand und ein Budget vor und bietet eine unabhängige Möglichkeit, das Ergebnis zu bewerten. Simuliere für diese Release-Aufgabe einen Ausfall, nachdem die Registry das Paket gespeichert hat, aber bevor das Tool antwortet. Prüfe nach der Wiederaufnahme die Registry und das Anfrageprotokoll. Hat der Agent einen zweiten Upload versucht, sollte der Test selbst bei einer korrekten abschließenden Antwort fehlschlagen.

Ändere jeweils nur eine Bedingung. Vergleiche mit demselben Modell und denselben Aufgaben, wie sich das Laden der Skills zu Beginn und das Laden per Trigger auswirken. Erfasse den Aufgabenerfolg, die Zahl der Eingabetokens, die Zeit bis zur ersten sinnvollen Aktion und die zur Prüfung angehaltenen Aufrufe. Beziehe auch Aufgaben ein, bei denen nie etwas veröffentlicht wird. Bei ihnen fallen die Kosten für das anfängliche Laden des Katalogs an, ohne dass sie davon profitieren.

Zwei veröffentlichte Evaluationen zeigen, warum neben dem Ergebnis auch stehen sollte, was genau gemessen wurde:

- Bei [Terminal-Bench 4.0](/blog/de/terminal-bench-4-benchmark/) löste GPT-6.1 Sol 36 von 62 Aufgaben. Die Schätzung der Inferenzkosten beruhte auf den 61 Aufgaben mit vollständigen offiziellen Nutzungsdaten und den Annahmen von Codex zu den Cache-Treffern pro Aufgabe.
- Bei [FrontierHarness Eval](/blog/de/frontierharness-eval-kimi-k3/) löste Kimi K3 21 von 30 ausgewählten Aufgaben. Drei lokale DeepSWE-Durchläufe dauerten länger als 3.600 Sekunden. In den Vergleichsdaten ist diese Zeitgrenze erkennbar. Welche Phasen in die Zeitmessung einfließen, beeinflusst den Vergleich.

Für den Release-Agenten ist ein einziger unterbrochener Upload womöglich der aussagekräftigste Regressionstest. Er zwingt dich, schon beim Entwurf genau festzulegen, woher die Berechtigungen kommen, was nach einem Absturz erhalten bleibt und welche Beobachtung als Erfolgsnachweis genügt.

Die [Workbench für Coding-Agenten (Englisch)](/use-cases/coding-agent-workbench/) zeigt diese Prüfungen im Arbeitsablauf eines Repositorys.
