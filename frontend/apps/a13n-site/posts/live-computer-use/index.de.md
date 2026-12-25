---
title: 'Live Computer Use in a13n: atomare Werkzeuge, CodeAct und eine DSL'
description: Wir haben computer_batch aus Live Computer Use entfernt und in 72 Sitzungen mit drei Echtzeitmodellen atomare Werkzeuge und CodeAct mit einer zeilenbasierten DSL verglichen.
date: '2026-12-25'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

In Agent Foundation (a13n) erfasst `a13n-envd` den Bildschirm und übermittelt native Eingaben. `a13n-harness` steuert den Echtzeitstream und regelt, welche Werkzeuge auf den Desktop zugreifen dürfen. `a13n-harness-ui` übernimmt die lokale Interaktion, `a13n-service` die Ausführung verwalteter Sitzungen.[^live-arch]

Nach der Einführung von Live Computer Use beschäftigte uns eine konkrete Frage: Wie soll ein multimodales Echtzeitmodell Desktopaktionen angeben? Wir haben zunächst `computer_batch` entwickelt und später wieder entfernt. Geblieben sind die atomaren Werkzeuge und die vorhandene CodeAct-Laufzeit. Ob sich daneben eine zeilenbasierte Befehlssprache lohnt, haben wir mit denselben Aufgaben für beide Varianten getestet.

## So funktioniert die Desktopsteuerung

Die Laufzeit besteht aus drei Schichten:

- **Bildaufnahme und Eingabe (`a13n-envd`).** `computer.open_screen_stream` sendet binäre `ESF1`-Frames. Vor der Kodierung prüfen wir Stichproben auf einem Raster von 64×36 Punkten. Unveränderte Bilder überspringen wir, nach fünf Sekunden ohne Änderung senden wir ein neues Bild. Der Produzent hält höchstens ein kodiertes Bild vor und überspringt verpasste Takte, wenn der Empfänger nicht nachkommt. Die Eingabeoperationen sind `click`, `move`, `drag`, `scroll`, `type_text` und `press_keys`. Dazu kommen `zoom`, Lese- und Schreibzugriff auf die Zwischenablage und der native Accessibility-Baum (macOS AX, Windows UIA oder Linux AT-SPI).
- **Gemeinsame Steuerung (`a13n-harness`).** Mensch und Modell arbeiten auf demselben Desktop. Im Modus `Guide` darf das Modell beobachten und mit `overlay_set` vorübergehende Markierungen auf dem Host zeichnen. In `Control` hält die Validierung für jeden schreibenden Aufruf `(share_epoch, control_epoch, mount_execution, geometry)` fest. Unmittelbar vor der Ausführung werden die Werte erneut geprüft. Bewegt der Benutzer die Maus, wechselt das Ziel, drückt zweimal `Esc` oder unterbricht per Sprache, steigt der Epochenzähler. `LiveControlGate` verwirft wartende Aktionen, ohne sie erneut auszuführen. `normalized_1000` verwendet ganzzahlige Koordinaten von 0 bis 1000. Bei `observation_id="live"` erfolgt die Umrechnung bei Bedarf anhand der aktuellen Bildgröße.
- **Ausführung (atomare Werkzeuge und Inline-CodeAct).** Eine Einzelaktion ruft das Modell direkt auf. Für Folgen, Schleifen, Verzweigungen nach dem Lesen der Zwischenablage oder das Filtern des Accessibility-Baums vor einem Klick nutzt es `run_code` aus `CodeActCapability`.

![Bilddaten gehen von envd zum Modell. Direkte Aufrufe und CodeAct durchlaufen dieselbe Zugriffskontrolle.](control-boundary.svg "Abbildung 1. Guide erlaubt Beobachtungen und Markierungen. Control prüft jede Eingabe vor der Ausführung. Unterbrochene Aktionen bleiben abgebrochen.")

So gehen wir auch bei Browser Use vor. Die nativen Werkzeugdeklarationen enthalten bereits die Argumentschemata. Für die Kombination von Aufrufen steht eingeschränktes Python zur Verfügung. Mit der Voreinstellung `catalog_argument_schemas=False` von `CodeActConfig` enthält der Katalog in den Anweisungen nur die Funktionsnamen und belegt rund 1 KB.

## Warum wir `computer_batch` entfernt und auf eine DSL verzichtet haben

Um zwischen Klicks und Tastatureingaben seltener zum Modell zurückkehren zu müssen, nahm `computer_batch` ein bis acht Schritte entgegen. Jeder Schritt war eine mit einem Typfeld gekennzeichnete Union aus sechs Aktionen. In der Praxis gab es drei Probleme.

- **Schema und Validierung.** Alle sechs Schritttypen hatten einen Standardwert für `kind`. Deshalb fehlte das Feld in `required` bei Gemini Live. Ließ das Modell es weg, folgte `union_tag_not_found`.[^pr-2547] Ohne `extra="forbid"` für Schritte und Koordinaten wurde `mouse_button: "right"` stillschweigend ignoriert und ein Linksklick ausgeführt.[^pr-2557] Nur `computer_press_keys` beschrieb kleingeschriebene Tastennamen wie `enter`, `control` und `meta`. Im Stapel fehlte dem Modell bei `Return` oder `Enter` der Hinweis zur Korrektur.[^pr-2569]
- **Zwei Ausführungswege.** Auch nach den Korrekturen blieben `computer_batch` und `run_code` nebeneinander bestehen. Ab Schritt neun oder für Entscheidungen anhand der Zwischenablage oder des Accessibility-Baums brauchten wir weiterhin CodeAct.
- **Pflege über mehrere Komponenten hinweg.** Auch die Anweisungen von Harness UI, der Werkzeugkatalog von Service und die gespeicherten Einstellungen mussten die Stapelverarbeitung berücksichtigen.

Mit [PR #2570](https://github.com/converge-ai-labs/agent-foundation/pull/2570) entfernten wir `computer_batch` und die sechs `*Step`-Modelle. Service ignoriert alte Einträge für `computer.tools.batch` nur beim Lesen vertrauenswürdiger gespeicherter Einstellungen. Neue Anfragen mit diesem Schlüssel weist Service als unbekanntes Werkzeug zurück.

Wäre eine domänenspezifische Sprache (DSL) wie `commands: list[str]` für feste Abläufe sinnvoll? Wir untersuchten eine Rekonstruktion des Skydive-Protokolls und die offenen Implementierungen `freefall` und `MiniSkydive`. `freefall` hat keine allgemeine Python-Sandbox und bündelt Befehle mit `act(lines)`. Harness hat bereits eine Sandbox. Eine DSL bräuchte einen eigenen Parser, Aliasregeln und Fehlermeldungen. Für Lesezugriffe mit anschließenden Verzweigungen bräuchten wir weiterhin einen anderen Mechanismus. Deshalb haben wir gemessen, ob Echtzeitmodelle die DSL zuverlässiger schreiben als Python für `run_code`.

## Der core12-Benchmark mit 72 Sitzungen

Die Tests lassen sich offline nachspielen. Sie liegen im separaten Branch [`bench/live-computer-formats`](https://github.com/converge-ai-labs/agent-foundation/tree/bench/live-computer-formats/dev/harness/live_computer_bench) unter `dev/harness/live_computer_bench/`.

- **Vier synthetische Desktops mit 1280×720 Pixeln.** Chrome im Headless-Modus lieferte feste PNGs und die Pixelgrenzen der DOM-Elemente. Die Szenen zeigen eine SaaS-Tabelle mit 16×16 großen Kontrollkästchen und ähnlichen Schaltflächen für Wiederholungen, eine dunkle IDE mit sechs ähnlichen Dateinamen, ein dreispaltiges Kanban-Board mit ähnlichen Karten und einem Scrollbereich sowie ein halbtransparentes Freigabeformular.
- **Zwölf Aufgaben (`core12`), drei pro Stufe.**
  - **L1:** Rechtsklick auf die richtige Datei, Ziehen über genau 350 ms und wortgetreue Eingabe von Anführungszeichen, Backslashes, Zeilenumbrüchen und chinesischen Schriftzeichen.
  - **L2:** vorgegebene Folgen von vier und acht Schritten sowie eine Zielvorgabe auf dem Board.
  - **L3:** fünf `Failed`-Zeilen markieren und die richtige Schaltfläche zum Wiederholen wählen, ein Formular in zehn Schritten ausfüllen und mehrere Felder bearbeiten.
  - **L4:** anhand der Zwischenablage über eine Freigabe entscheiden, vor einem Klick den Accessibility-Baum durchsuchen und vor der Eingabe zwei Bereiche mit `overlay_set` markieren.
- **Bewertung bei der Übergabe.** Das Bild bleibt unverändert. Die Auswertung prüft die tatsächlich übergebenen nativen Aktionen, ihre Reihenfolge, halboffene Pixelintervalle, Tasten und exakten Text. Sie protokolliert Abstände zum Ziel, abweichende Argumentnamen und zusätzliche oder vertauschte Aktionen. Die sprachliche Antwort zählt nicht.

Beide Varianten liefen auf `a54dd07dc`, dem Merge von PR #2570:

- **`atomic_codeact`** entspricht dem Produktivbetrieb: atomare Werkzeuge und Inline-CodeAct mit `catalog_argument_schemas=False`, ohne `computer_batch`.
- **`dsl_batch_v2`** ersetzt die sechs Eingabewerkzeuge durch `computer_batch(observation_id, commands: list[str])`. Mehr als zwölf Befehle führen zur Ablehnung des gesamten Stapels (`none ran`). `type <literal>` erhält alles nach dem ersten Leerzeichen. Der Parser akzeptiert `click(x, y)`, `double X Y`, `right_click X Y`, `press ctrl+shift+p` und übliche Tastenaliase. Vor der Ausführung über dasselbe `LiveControlGate` wird der gesamte Stapel geprüft.

Ein Erfolg in der ersten Runde setzt den Abschluss im ersten Austausch ohne Werkzeugfehler voraus. Dabei sind mehrere Aufrufe möglich. Für das Endergebnis zählt die gesamte Aktionsfolge. Wir zählen Arbeitsaufrufe auf oberster Ebene ohne interne CodeAct-Aufrufe. Die E2E-Latenz reicht von der geöffneten Sitzung bis zum Ende des Austauschs.

Wir führten **72 reale Sitzungen** durch, 24 pro Modell, eine pro Aufgabe und Variante. Wir wiederholten keine Sitzung und behielten drei `RealtimeError`-Startfehler im Nenner.

| Modell                  | Variante         | L1 / L2 / L3 / L4     | Erste Runde | Endergebnis | P50 E2E |
| ----------------------- | ---------------- | --------------------- | ----------: | ----------: | ------: |
| `gemini-4-live` (`low`) | `atomic_codeact` | 2/3 · 3/3 · 3/3 · 2/3 |       83.3% |       10/12 |  16.74s |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   | 3/3 · 3/3 · 2/3 · 3/3 |       83.3% |       11/12 |  14.38s |
| `gemini-3.8-live`       | `atomic_codeact` | 2/3 · 2/3 · 2/3 · 1/3 |       58.3% |        7/12 |   9.76s |
| `gemini-3.8-live`       | `dsl_batch_v2`   | 1/3 · 3/3 · 2/3 · 2/3 |       33.3% |        8/12 |   5.82s |
| `gpt-realtime-2.1`      | `atomic_codeact` | 1/3 · 0/3 · 0/3 · 0/3 |        8.3% |        1/12 |   9.75s |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   | 1/3 · 0/3 · 0/3 · 0/3 |        0.0% |        1/12 |   9.21s |

Cache-Tokens stehen separat und werden nicht zur Eingabe addiert. Klammern nach der Ausgabe nennen die Zahl der Sitzungen mit Verbrauchsdaten. Ein Strich steht für fehlende Angaben.

| Modell                  | Variante         | CodeAct-Nutzung | Ø Arbeitsaufrufe | Beobachtete Eingabe (Cache) / Ausgabe in Tokens |
| ----------------------- | ---------------- | --------------: | ---------------: | ----------------------------------------------: |
| `gemini-4-live` (`low`) | `atomic_codeact` |             75% |             1.17 |                     416,326 (—) / 6,307 (11/12) |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   |              0% |             1.42 |                     342,287 (—) / 4,781 (12/12) |
| `gemini-3.8-live`       | `atomic_codeact` |             50% |             2.50 |                      917,999 (219,136) / 23,514 |
| `gemini-3.8-live`       | `dsl_batch_v2`   |              0% |             2.42 |                      761,505 (217,088) / 19,438 |
| `gpt-realtime-2.1`      | `atomic_codeact` |             25% |             3.58 |               455,740 (373,682) / 8,774 (10/12) |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   |              0% |             1.58 |                       228,101 (154,047) / 7,653 |

![Endergebnisse, Erfolgsquote der ersten Runde, mediane Latenz und beobachtete Eingabetokens für drei Modelle.](core12-results.svg "Abbildung 2. Mit der DSL lösten beide Gemini-Modelle am Ende je eine Aufgabe mehr. In der ersten Runde lagen beide Varianten bei Gemini 4 gleichauf. Bei Gemini 3.8 lösten atomare Werkzeuge mit CodeAct drei Aufgaben mehr.")

- **Ähnliche Endergebnisse, mehr Erfolge in der ersten Runde mit atomaren Werkzeugen und CodeAct.** `atomic_codeact` erreichte 18/36 (ohne Startfehler 18/33 oder 54,5 %), `dsl_batch_v2` 20/36 (55,6 %). In 16 Paaren hatten beide Erfolg, in 14 keine der Varianten. Zweimal gelang die Aufgabe nur mit atomaren Werkzeugen, viermal nur mit der DSL. In der ersten Runde stand es 18/36 (50,0 %) zu 14/36 (38,9 %). Fünf der sechs `dsl_validation`-Fehler entfielen auf `gemini-3.8-live`. Korrekturen schlossen die Lücke. Auf 33 erfolgreiche Starts der atomaren Variante kam ein `codeact_runtime`-Fehler.
- **`gemini-4-live` wählte je nach Aufgabe.** In allen gestarteten L1-Sitzungen rief es Werkzeuge direkt auf, in L2 bis L4 immer `run_code`. Es löste alle sechs L2- und L3-Aufgaben ohne Fehler oder Korrekturen und insgesamt 10 der 11 gestarteten Aufgaben. Im Mittel benötigte es 1,17 Aufrufe gegenüber 1,42 mit der DSL.
- **Die DSL reduzierte Kontext und Latenz.** Bei Gemini schrumpften die Deklarationen von 22,7 KB auf 13,1 KB. Die beobachtete Eingabesumme sank bei Gemini 4 um 17,8 % (11 gegenüber 12 Sitzungen mit Angaben), bei Gemini 3.8 um 17,0 %. Die mediane Latenz sank um 2,4 bzw. 3,9 Sekunden. Der Gewinn rechtfertigte für uns keine zweite Sprache neben CodeAct.

Alle drei Startfehler (zwei bei OpenAI, einer bei Gemini 4) traten mit den 20 Werkzeugen von `atomic_codeact` auf, keiner mit den 11 der DSL. Drei Fälle reichen nicht aus, um die Werkzeugzahl als Ursache zu bestimmen. Zeitüberschreitungen beim Verbindungsaufbau und erneute Verbindungen sollten wir weiter beobachten.

## Wo Modelle und Protokoll an Grenzen stoßen

1. **Zielerkennung bei hoher Auflösung.** `gpt-realtime-2.1` erreichte in beiden Varianten 1/12. Nur `l1_extreme_literal` gelang, die Aufgabe ohne Koordinaten. Wir zählten 15 `point_miss`-Fehler. Bei der Suche in vier Schritten verfehlte der erste Klick das Ziel um 116 bzw. 58 px. Einige Anwendungen nutzen dafür Accessibility-Referenzen oder ein separates Modell zur Positionsbestimmung.
2. **Ein- und Ausgabe sowie Steuerung im Stream.** Die getesteten Realtime- und Live-APIs nutzen rundenbasierte `function_call`-Aufrufe. Skydive streamt `computer.commands` über einen WebRTC-Datenkanal. Jeder Befehl trägt den Aufnahmezeitpunkt des Bilds. Mit `begin`, `delta`, `ready` und `cancel` kann der Client den entstehenden Befehl vorab anzeigen und die Vorschau bei einer Unterbrechung zurückziehen.
3. **Planung und Wiederaufnahme.** Dichte Oberflächen, Folgen von zehn Aktionen und die Wiederherstellung des Zustands über mehrere Werkzeuge hinweg bleiben schwierig. `gemini-3.8-live` klickte in beiden Varianten nach der Auswahl der fünf fehlgeschlagenen Zeilen und dem erneuten Start einmal zu viel. Bei der Baumsuche übersprang es `find` und klickte direkt.

Diese drei Probleme erfordern, dass wir Modelltraining und Streamingprotokolle gemeinsam entwickeln. Mit den heutigen Live-APIs bleiben wir bei atomaren Werkzeugen und der vorhandenen CodeAct-Laufzeit.

[^live-arch]: `a13n-envd` [PR #2313](https://github.com/converge-ai-labs/agent-foundation/pull/2313) · Harness Live Desktop [PR #2321](https://github.com/converge-ai-labs/agent-foundation/pull/2321) · Harness UI `/computer` [PR #2323](https://github.com/converge-ai-labs/agent-foundation/pull/2323) · Service / Console [PR #2325](https://github.com/converge-ai-labs/agent-foundation/pull/2325) · [Issue #2391](https://github.com/converge-ai-labs/agent-foundation/issues/2391).

[^pr-2547]: Pflichtfeld zur Unterscheidung der Schritte: [PR #2547](https://github.com/converge-ai-labs/agent-foundation/pull/2547).

[^pr-2557]: Strikte Prüfung von Schritten und Koordinaten: [PR #2557](https://github.com/converge-ai-labs/agent-foundation/pull/2557) ersetzte [PR #2552](https://github.com/converge-ai-labs/agent-foundation/pull/2552).

[^pr-2569]: Kleingeschriebene Tastennamen in Schema und Hinweisen: [PR #2569](https://github.com/converge-ai-labs/agent-foundation/pull/2569).
