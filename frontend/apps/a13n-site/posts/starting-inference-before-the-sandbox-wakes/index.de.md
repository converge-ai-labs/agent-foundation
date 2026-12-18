---
title: Die Inferenz starten, bevor die Sandbox aufwacht
description: a13n Service greift auf ausgewählte Daten aus dem Workspace zurück, um die Inferenz schon beim Aufwachen der Sandbox zu starten. Ein Rechenbeispiel vergleicht die Latenz bei sofortiger Vorbereitung, parallelem Warmup und Aktivierung bei Bedarf.
date: '2026-12-11'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Nur Vorgänge, die eine Sandbox brauchen, sollten auf sie warten müssen. Bei rechenintensiven Jobs, die auf schnelle Ein- und Ausgabe im Workspace angewiesen sind, lässt sich mit lokalem NVMe-Speicher in der Sandbox die Netzwerklatenz eines NFS-Mounts vermeiden. Damit ist der Workspace allerdings erst zugänglich, wenn die Sandbox bereit ist. Wer den Startkontext direkt aus dem Dateisystem lädt, verzögert die erste Modellanfrage um die gesamte Aufwachzeit. In den Beispielen unten sind das 0,5 bis 5 Sekunden.

[a13n Service](/docs/a13n-service/) kann die Inferenz mit den zuletzt erfassten Workspace-Daten starten, auf die der Zugriff erlaubt ist. Parallel dazu bereitet Service die Sandbox vor. Das erste Tool, das die Sandbox braucht, wartet nur noch, bis die Vorbereitung abgeschlossen ist. Kommt ein Run mit einer reinen Textantwort aus, kann die Sandbox im Modus „Bei Bedarf“ ausgeschaltet bleiben.

## Die Sandbox vorbereiten, wenn der Run sie braucht

Der [Leitfaden zu Ausführungsumgebungen](/docs/environments/) beschreibt, wie sich Umgebungen vorbereiten und wiederverwenden lassen. Was nach der Vorbereitung passiert, erfährst du im Beitrag [Wie eine Ausführungsumgebung einen Befehl ausführt](/blog/de/how-an-execution-environment-runs-a-command/).

Service legt die Mounts der Ausführungsumgebungen für die Dauer des Runs fest und prüft die Auswahl, bevor er die Quellen für Harness anlegt. Wann Service die Instanzen vorbereitet, hängt vom effektiven Wert von `lazy_environment` ab. Sobald Harness direkten Zugriff braucht, öffnet es über die jeweilige Quelle eine Ausführung.

| `lazy_environment` | Wann die Vorbereitung beginnt                                                                                                                                                                              | Woher der Workspace-Kontext für die erste Modellanfrage kommt                      |
| ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `eager`            | Vor dem Start von Harness. Service wartet, bis alle für den Run festgelegten Instanzen bereit sind.                                                                                                        | Direkt aus dem Dateisystem.                                                        |
| `warmup`           | Parallel zur Inferenz, wenn Files, Shell oder Computer beim Hauptagenten oder einem seiner Inline-Sub-Agenten aktiviert ist. Ein Tool wartet auf denselben dauerhaft protokollierten Vorbereitungsvorgang. | Aus den zulässigen Snapshot-Daten, solange die Ausführung noch nicht geöffnet ist. |
| `on_demand`        | Beim ersten Vorgang, der die Instanz braucht. Müssen Eingabedaten an einem bestimmten Ort bereitliegen, kann das die Vorbereitung schon vor der Inferenz auslösen.                                         | Aus den zulässigen Snapshot-Daten, solange die Ausführung noch nicht geöffnet ist. |

Die Standardeinstellung ist `on_demand`. Hat das Warmup bereits einen Vorgang beim Provider für sich reserviert, kann es weiterlaufen, nachdem ein reiner Text-Run endgültig abgeschlossen ist. Die geringere Latenz hat also ihren Preis: Service kann schon Sandbox-Ressourcen verbrauchen, bevor feststeht, ob das Modell überhaupt ein Tool aufruft.

## Mit einem begrenzten Ausschnitt aus dem Workspace starten

Ein `EnvironmentBootstrapSnapshot` in Harness ist ein eigenständiger, providerunabhängiger Datensatz. Seine Pfade beziehen sich auf das Stammverzeichnis eines einzelnen Mounts. Service speichert ihn in PostgreSQL für die ausgewählte Umgebungsinstanz und das kanonische Arbeitsverzeichnis. Harness leitet jede Abfrage über den regulären Dateizugriff und berücksichtigt dabei die maximalen Berechtigungen des Mounts. Für Kontext aus dem Snapshot gelten damit dieselben Zugriffsregeln wie beim direkten Lesen.

Eine `FileBootstrapObservation` hält den Anfang einer Textdatei bis zu einer festgelegten Länge fest und vermerkt, ob der Text gekürzt wurde. Alternativ hält sie fest, dass die Datei nachweislich fehlt. Ein gespeicherter Textanfang gilt für den jeweiligen Pfad und die zugehörigen Leselimits. Fehlt die Datei nachweislich, gilt das für alle Leselimits dieses Pfads. Gibt es keinen Eintrag, ist der Zustand **unbekannt**. Eine `ProjectGuidanceObservation` erfasst bei einer Suche mit geringer Verzeichnistiefe die Pfade zu `AGENTS.md` und die Skill-Verzeichnisse. Sie vermerkt auch, ob der Index unvollständig ist. Eine `WorkspaceOutlineObservation` speichert eine Übersicht für ein bestimmtes Scanprofil.

Bei unbekanntem Zustand wartet die Erfassung optionaler Daten bis zur Aktivierung. Ist eine Datei ausdrücklich als Kontext erforderlich und liegt kein brauchbarer Textanfang vor, kann Harness den Mount schon vor der Inferenz öffnen. Ist im Cache vermerkt, dass eine solche Datei fehlt, prüft Harness das direkt im Dateisystem nach. Für optionalen Kontext kann Harness sofort auf den letzten bekannten Stand zurückgreifen und ihn nach der Aktivierung mit dem aktuellen Workspace abgleichen.

Service erstellt auch den Skill-Katalog für den Hauptagenten der Unterhaltung aus den in PostgreSQL festgeschriebenen Manifesten. So kann der erste Prompt neben den Workspace-Daten bereits den Katalog enthalten, obwohl der primäre Mount noch geschlossen ist. Die Skill-Dateien werden angelegt, sobald sich dieser Mount zur Nutzung öffnet.

## Die zeitliche Überlappung berechnen

Für das folgende Rechenbeispiel nehmen wir eine einzelne Sandbox an. In beiden Modi mit verzögerter Aktivierung steht der gesamte Kontext für die erste Anfrage zur Verfügung, ohne die Sandbox zu öffnen. Die Zeit läuft ab dem Moment, in dem die Vorbereitung beginnen oder die Modellanfrage abgeschickt werden könnte. Wir rechnen mit **0,7 s bis zum ersten Token des Modells (TTFT)** und **1,5 s vom Absenden der Anfrage bis zum ersten vollständigen Tool-Aufruf des Modells für die Sandbox**. `W` ist die Zeit vom Beginn der Vorbereitung bis zur Einsatzbereitschaft der Sandbox. Unberücksichtigt bleiben der in allen Modi anfallende Aufwand für den Versand der Anfrage, das Öffnen der Ausführung, die Prüfung des Arbeitsverzeichnisses und die Laufzeit des Tools selbst. Die Zeitangabe für den Tool-Start markiert den Zeitpunkt, zu dem sowohl der Modellaufruf vorliegt als auch die Sandbox bereit ist.

Im Modus `eager` verzögert sich das Absenden der Modellanfrage um `W`. Das erste Token trifft also bei `W + 0.7 s` ein, das Tool kann bei `W + 1.5 s` starten. Bei `warmup` beginnen beide Vorgänge gleichzeitig: Das erste Token trifft bei `0.7 s` ein und das Tool kann bei `max(W, 1.5 s)` starten. Bei `on_demand` kommt das erste Token ebenfalls bei `0.7 s`. Das Tool stößt die Vorbereitung aber erst bei `1.5 s` an und kann bei `1.5 s + W` laufen.

| Sandbox im Beispiel        | Aufwachzeit | Sofort: Token / Tool | Warmup + Snapshot: Token / Tool | Bei Bedarf: Token / Tool |
| -------------------------- | ----------- | -------------------- | ------------------------------- | ------------------------ |
| Warmer Container           | 0,5 s       | 1,2 / 2,0 s          | 0,7 / 1,5 s                     | 0,7 / 2,0 s              |
| Pausierte MicroVM          | 2,0 s       | 2,7 / 3,5 s          | 0,7 / 2,0 s                     | 0,7 / 3,5 s              |
| Kaltstart nach einer Pause | 5,0 s       | 5,7 / 6,5 s          | 0,7 / 5,0 s                     | 0,7 / 6,5 s              |

![Drei beispielhafte Aufwachzeiten bei sofortiger Vorbereitung, parallelem Warmup mit Snapshot und Vorbereitung bei Bedarf. Jede Zeile zeigt, wann das erste Modell-Token eintrifft und das erste Tool starten kann.](startup-timeline.svg "Abbildung 1. Beim parallelen Warmup fallen in diesem Beispiel bis zu 1,5 s der Sandbox-Vorbereitung in die erste Modellrunde.")

Wie lange sich die beiden Vorgänge überlappen, hängt davon ab, was zuerst eintritt: Die Sandbox ist bereit oder das Modell fordert das erste Sandbox-Tool an. Bei einer Aufwachzeit von 2,0 s wartet das Tool in diesem Rechenbeispiel noch 0,5 s, bei 5,0 s noch 3,5 s. Fordert das Modell schon nach 0,5 s ein Tool an, spart das Warmup in beiden Fällen höchstens 0,5 s Wartezeit. Bei reinen Textaufgaben ohne Bedarf an aktuellen Workspace-Daten startet die Inferenz im Modus „Bei Bedarf“ genauso früh und die Vorbereitung entfällt ganz.

## Daten am Ende eines Runs erfassen und in späteren Runs wiederverwenden

Harness merkt die beim Start verwendeten Pfade und Profile zur erneuten Erfassung vor. Ist eine Ausführung geöffnet, liest Harness die Daten am Ende des Runs erneut aus, solange Sandbox und Dateiclient noch aktiv sind. Dabei gelten die üblichen Dateiberechtigungen und die Befugnisse des aktuellen Ausführungsversuchs (Attempt). Für die Erfassungsschleife gilt ein **gegen Abbruch abgeschirmtes Zeitlimit von 2 s**. Beim anschließenden Aufräumen prüft Service die Schreibberechtigung erneut und versucht, die erfassten Daten in PostgreSQL zu speichern. Wenn der Provider die Sandbox später wegen Inaktivität pausiert oder stoppt, ist das ein eigener Vorgang im Lebenszyklus. Waren Erfassung und Speicherung erfolgreich, liegt der Datensatz schon vor Beginn dieses Vorgangs in PostgreSQL.

Beim nächsten Run kann der Datensatz bereits Kontext liefern, bevor die Ausführung geöffnet ist, auch während des Warmups. Sobald ein Tool den Mount öffnet, aktualisiert Harness den Dateikontext bei der nächsten Eingabe oder beim Eintreffen der nächsten Tool-Ergebnisse direkt aus dem Dateisystem. Geänderte Blöcke hängt Harness in `REQUEST_EPILOGUE` an. Bei einem Tool-Aufruf stehen sie hinter den regulären Tool-Ergebnissen. Für unveränderte Blöcke greift Harness auf den bisherigen Verlauf zurück. So bleibt der Anfang des Prompts für das Prompt-Caching stabil. Diese einmalige Aktualisierung des Prompts und die spätere Erfassung beim Schließen erfüllen unterschiedliche Aufgaben: Die erste bringt die aktuelle Unterhaltung auf den neuesten Stand, die zweite hält den letzten Zustand des Workspace für einen künftigen Run fest.

![Run N erfasst beim Schließen der Ausführung Daten und speichert sie in PostgreSQL, bevor die Sandbox wegen Inaktivität pausiert oder stoppt. Run N+1 nutzt sie während des Warmups für die Inferenz und aktualisiert den Kontext nach dem Öffnen direkt aus den Dateien.](lifecycle-loop.svg "Abbildung 2. Die beim Schließen erfassten Daten überdauern die Ruhephase. Nach der Aktivierung wird der Kontext aktualisiert, beim nächsten Schließen kann Harness den Stand erneut erfassen.")

## Aufbewahrung begrenzen und veraltete Schreibzugriffe verhindern

Service begrenzt die Größe eines als JSON serialisierten Snapshots auf **256 KiB** und behält pro Instanz die **acht Arbeitsverzeichnisse, aus denen zuletzt Daten erfasst wurden**. Innerhalb einer Generation bleiben bei einer Teilerfassung frühere Daten erhalten, sofern der zusammengeführte Snapshot das Größenlimit einhält. Änderungen können sofort gespeichert werden. Bleiben die Nutzdaten effektiv gleich, aktualisiert Service nur `observed_at`, höchstens einmal alle **5 s**. Dieses Intervall bestimmt, wie oft sich die für die Aufbewahrung maßgebliche Zeitmarke ändert. Die gespeicherten Daten bleiben auch zwischen zwei Aktualisierungen verfügbar.

Service sperrt die übergeordnete Datenbankzeile und prüft die aktuelle Generation der Instanz. Innerhalb derselben Generation verwirft Service Erfassungen, die älter sind als der Wert `observed_at` der Zeile. Ist eine neue Erfassung zu groß oder lässt sie sich in PostgreSQL nicht als JSONB darstellen, speichert Service einen leeren Snapshot und setzt die Zeitgrenze für Schreibzugriffe herauf. Der leere Eintrag steht für **unbekannt**. Solange die Zeile erhalten bleibt, kann eine ältere Erfassung den überholten Kontext nicht wiederherstellen. Bei einem Soft Delete löscht Service die erfassten Daten in derselben Transaktion. Eine Ersatzinstanz startet ohne diese Daten.

![Die Zustände „vorhanden“, „nicht vorhanden“ und „unbekannt“ durchlaufen eine Schreibprüfung anhand von Generation und Erfassungszeitpunkt. Bei nicht darstellbaren Daten speichert Service einen leeren Snapshot und setzt die Zeitgrenze herauf.](snapshot-fencing.svg "Abbildung 3. Die Speichergrenzen gelten für die erfassten Daten. Die Schreibprüfung wahrt die Reihenfolge der Erfassungen, auch bei einem leeren Eintrag für nicht darstellbare Daten.")

[PR #1866](https://github.com/converge-ai-labs/agent-foundation/pull/1866) entkoppelt den Start der Inferenz von der Einsatzbereitschaft optionaler Ausführungsumgebungen. Für den Betrieb hast du damit die Wahl: Bei sofortiger Vorbereitung wartet jede erste Anfrage, bis die Sandbox bereit ist. Beim Warmup läuft die Vorbereitung parallel zur ersten Modellrunde. Bei Aktivierung nach Bedarf fällt erst dann Sandbox-Laufzeit an, wenn ein Vorgang sie anfordert.
