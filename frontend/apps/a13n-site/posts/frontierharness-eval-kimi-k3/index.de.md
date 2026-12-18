---
title: a13n Harness mit Kimi K3 im FrontierHarness Eval
description: 21 von 30 ausgewählten Aufgaben gelöst. Wir zeigen die Ergebnisse pro Aufgabe, zwei Kennzahlen für die Inferenzkosten und die Grenzen des lokalen Vergleichs bei unterschiedlichen Laufzeiten.
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × FrontierHarness Eval: 21/30 tasks with Kimi K3'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1064
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Wir haben a13n Harness mit Kimi K3 an allen 30 Aufgaben von FrontierHarness Eval getestet. Das System löste **21 Aufgaben (70,0 %)**. Der Bericht weist im Median **0,41 US-Dollar** pro Aufgabe aus. Teilt man die angegebenen Gesamtkosten durch die Zahl der gelösten Aufgaben, ergibt das **2,93 US-Dollar** pro Erfolg. Für **22 der 30 Aufgaben** liegen vollständige Rohdaten zum Verbrauch vor. [Evaluationsbericht](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

Eine Frage bleibt beim Vergleich der Laufzeiten offen: Aus den öffentlichen Daten geht nicht hervor, ob für DeepSWE bei unserem lokalen Run dieselben Zeitlimits galten wie bei den veröffentlichten Referenzmessungen. Deshalb zeigen wir die gemessenen Ergebnisse, ohne a13n einen Platz in der Rangliste zuzuweisen.

Die für Version 1.0 festgelegte Aufgabenauswahl umfasst **21 Aufgaben aus Terminal-Bench 2.1** und **neun aus DeepSWE v1.1**. Davon löste a13n **15/21** bzw. **6/9**. Diese Auswahl unterscheidet sich von den Aufgaben aus Terminal-Bench 4.0, die wir in unserem anderen Bericht ausgewertet haben. [Benchmark-Manifest der festgelegten Version](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/benchmark.json)

## Welche Zeitlimits galten für die Messungen?

Im festgehaltenen Stand der Referenzdaten dauerten **20 fehlgeschlagene DeepSWE-Versuche exakt 3.600 Sekunden**. Alle anderen erfassten Referenzversuche endeten früher. Das spricht für einen Abbruch nach einer Stunde. Aus den Laufzeiten allein lässt sich aber nicht ablesen, für welche Ausführungsphasen dieses Limit gilt. Laut Methodik des Benchmark-Projekts protokolliert der Watchdog einer Testzelle das für ihn konfigurierte Limit. [Referenzdaten](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/results/eval-data.json) · [Definition der Zeitmessung](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/SKILL.md)

Drei lokale DeepSWE-Versuche mit a13n dauerten länger als 3.600 Sekunden:

| Aufgabe                           | Gewertetes Ergebnis | Gesamtdauer |
| --------------------------------- | ------------------- | ----------: |
| Arktype JSON schema refs          | Gelöst              |   4.902,6 s |
| Meriyah resource declarations     | Nicht gelöst        |   4.834,6 s |
| Python statemachine state scoping | Nicht gelöst        |   5.555,7 s |

Die lokalen Laufzeiten umfassen auch Einrichtung und Prüfung auf Apple Silicon mit amd64-Emulation. Für einen Abgleich mit den Referenzwerten bräuchten wir die Dauer der einzelnen Phasen und die konfigurierten Zeitlimits. Beides fehlt im öffentlichen Bericht. Die Emulation erklärt möglicherweise einen Teil des Mehraufwands. Ob dem Agenten genauso viel Zeit zur Verfügung stand, bleibt offen.

Wie stark hängt das Ergebnis davon ab? Werten wir die gelöste Arktype-Aufgabe als Fehlschlag, kommen wir auf **20/30 (66,7 %)** und damit auf genauso viele gelöste Aufgaben wie Codex in den Referenzdaten. Bei unveränderten Gesamtkosten von 61,4333 US-Dollar laut Bericht ergäben sich **3,07 US-Dollar pro gelöster Aufgabe**. Das ist eine hypothetische Neuberechnung. Wir haben weder den Test wiederholt noch einen nachgewiesenen Timeout korrigiert. Bevor wir den Unterschied von einer Aufgabe auf den Harness zurückführen können, müssen wir das Zeitlimit und die Dauer der einzelnen Phasen klären.

## Erfolgsquote und zwei Kostenkennzahlen

Das Diagramm zeigt den **Median der Kosten pro Aufgabe**. Er umfasst gelöste und ungelöste Aufgaben. Für a13n liegt der gemeldete Median bei 0,4137 US-Dollar, für Codex in den Referenzdaten bei 0,2305 US-Dollar. Bei elf der zwölf veröffentlichten Referenzkonfigurationen liegt der Median unter dem für a13n gemeldeten Wert. Die Vollständigkeit der Daten und die Ausführungsbedingungen unterscheiden sich allerdings.

![Erfolgsquote und gemeldete Mediankosten pro Aufgabe für a13n und die 12 veröffentlichten Referenzkonfigurationen](comparison.svg "Abbildung 1. Der Median pro Aufgabe basiert auf den verfügbaren Kosten nach First-Cold-Normalisierung und schließt Fehlschläge ein. Für den lokalen Run mit a13n gibt es keine Platzierung: Die Verbrauchsdaten sind unvollständig und die Vergleichbarkeit der Zeitlimits ist ungeklärt. Leere Kreise markieren Referenzkonfigurationen, bei denen für einzelne Aufgaben Kostenangaben fehlen. Die Kostenachse ist logarithmisch.")

Die Tabelle zeigt neben dem Median auch die **Kosten pro gelöster Aufgabe**. Diese Kennzahl beantwortet eine andere Frage: Wie verteilen sich die gemeldeten Gesamtkosten einschließlich der Fehlschläge auf die gelösten Aufgaben?

<details>
<summary>Alle 13 Konfigurationen und die Vollständigkeit der Kostendaten</summary>

| Harness                 |    Gelöst | Median je Aufgabe | Kosten je Erfolg | Kostendaten                        |
| ----------------------- | --------: | ----------------: | ---------------: | ---------------------------------- |
| **a13n Harness, lokal** | **21/30** |      **0,4137 $** |     **2,9254 $** | 30 Schätzwerte; **22 vollständig** |
| Codex                   |     20/30 |          0,2305 $ |         3,4683 $ | 30/30 Aufgaben                     |
| Claude Code             |     19/30 |          0,3941 $ |        18,3368 $ | 29/30 Aufgaben                     |
| DSH Creator             |     19/30 |          0,1697 $ |         3,2849 $ | 27/30 Aufgaben                     |
| DSH PTC                 |     18/30 |          0,1648 $ |         4,5774 $ | 27/30 Aufgaben                     |
| DSH Standard            |     18/30 |          0,3088 $ |         3,4589 $ | 27/30 Aufgaben                     |
| Pi                      |     18/30 |          0,2347 $ |         2,4330 $ | 30/30 Aufgaben                     |
| DSH Minimal             |     17/30 |          0,3385 $ |         4,7180 $ | 26/30 Aufgaben                     |
| Kimi Code               |     17/30 |          0,2564 $ |         3,6471 $ | 30/30 Aufgaben                     |
| Oh My Pi                |     17/30 |          0,2392 $ |         4,7455 $ | 30/30 Aufgaben                     |
| Exo Harness             |     16/30 |          0,3142 $ |         1,0452 $ | 30/30 Aufgaben                     |
| Hermes                  |     15/30 |          0,4331 $ |         2,9043 $ | 28/30 Aufgaben                     |
| OpenCode                |     15/30 |          0,0870 $ |         3,2443 $ | 29/30 Aufgaben                     |

Für die Referenzkonfigurationen haben wir die Mediane aus den vorhandenen Werten des maßgeblichen Felds `cost_first_cold_usd` im festgelegten Datenstand neu berechnet. Fehlschläge zählen mit, Aufgaben ohne Kostenangabe bleiben außen vor. Der Median für a13n beruht auf den 30 Schätzwerten aus dem Bericht. Bei acht davon sind die Rohdaten zum Verbrauch unvollständig. Neun Anfragen mit unbekannten Gebühren fehlen in der Gesamtsumme und bei den Kosten pro gelöster Aufgabe. Die Teilbeträge erfassen nur den dokumentierten Verbrauch und sind daher weniger vollständig als die Werte in den lückenlos erfassten Zeilen.

Pi, Exo Harness und Hermes weisen niedrigere Kosten pro gelöster Aufgabe aus als a13n, haben aber auch weniger Aufgaben gelöst. Für Hermes liegen Kostendaten zu 28 von 30 Aufgaben vor. Die Gesamtdauer erfolgreicher Versuche lag beim lokalen Run im Median bei 7 Min. 03 Sek., bei Codex waren es 6 Min. 43 Sek. Darin sind Einrichtung und Prüfung enthalten.

Die hier verwendete Fassung der Benchmark-Anleitung enthält widersprüchliche Vorgaben zur Benennung der Kostenkennzahlen. Eine spätere Regel zur Angleichung an die Website teilt etwa die Gesamtkosten durch die Zahl der gelösten Aufgaben. Hier bezeichnet **Median** immer den statistischen Median der Kosten pro Aufgabe. **Kosten pro gelöster Aufgabe** sind immer die gemeldeten Gesamtkosten geteilt durch die Zahl der gelösten Aufgaben. [Anleitung des Benchmark-Projekts](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/SKILL.md)

</details>

Auf die neun DeepSWE-Aufgaben entfiel der Großteil der gemeldeten Kosten. Je nach Aufgabengruppe schnitt mal das eine, mal das andere System günstiger ab:

| Aufgabenauswahl                 | a13n laut Bericht | Codex laut Referenzdaten |
| ------------------------------- | ----------------: | -----------------------: |
| DeepSWE, 9 Aufgaben             |           54,80 $ |                  64,51 $ |
| Terminal-Bench 2.1, 21 Aufgaben |            6,63 $ |                   4,86 $ |

Die Referenzmessungen liefen mit den von Runta wiederhergestellten Umgebungen und Fireworks. Für a13n nutzten wir lokal OrbStack, andere Runner-Versionen und die Route `bailian-kimi-k3` über ein internes Gateway. Einen Kontrolllauf unter identischen Bedingungen gab es nicht. Diese Unterschiede wirken sich auch auf Geschwindigkeit, Cache-Nutzung und Kosten aus.

## Drei Aufgaben und ihre gewerteten Ergebnisse

**SCC bounded-memory spilling war nach rund 3.065 Sekunden gelöst.** a13n löste `datacurve/scc-bounded-memory-spilling`. In den veröffentlichten Referenzdaten gelang das keiner der zwölf Konfigurationen. Die oben genannten Einschränkungen zu Zeitlimits und Umgebung gelten auch hier. [Ergebnisse je Aufgabe](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

**Merge-diff zählte trotz eines späteren erfolgreichen Versuchs als Fehlschlag.** Beim ersten Versuch überschritt der Agent sein Zeitlimit von 900 Sekunden. Ein Fehler beim Aufräumen verdeckte den Timeout in den Statusrohdaten des Runners. Wir haben dieses erste gültige Ergebnis gewertet und den späteren erfolgreichen Versuch ausgeschlossen.

**Bei Meriyah zählte der erste gültige Wiederholungslauf unter sauberen Bedingungen.** Bei einem früheren Versuch hatte der Agent eine Referenzlösung aus dem Ursprungsprojekt abgerufen. Diesen Versuch haben wir isoliert. Nach einem weiteren Versuch, der schon bei der Einrichtung scheiterte, bestand der saubere Wiederholungslauf 48 von 49 Fail-to-Pass-Tests und alle 51.469 Pass-to-Pass-Tests. Der verbleibende Fehler betraf eine `for-of`-Schleife mit `using` und `of` als Variablennamen. Wir haben den Fehlschlag gewertet, ohne einen weiteren Versuch zur Ergebnisverbesserung auszuwählen.

Beim Wiederholungslauf für Meriyah kamen ein Offline-Cache für Abhängigkeiten und ein separater Offline-Prüfer zum Einsatz. Der Agent durfte ausgehend nur auf das Modell-Gateway zugreifen. Für die übrigen Aufgaben galten weiterhin die jeweiligen Regeln der Aufgabe oder Testsuite. [Prüfung der Auswahl und des sauberen Wiederholungslaufs](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

## So berechnen wir die ausgewiesenen Kosten

Für die Tokenpreise haben wir die festgelegte Fassung der [Preistabelle für `kimi-k3-2026-08-20`](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/scripts/pricing.json) des Benchmark-Projekts verwendet. Pro Million Tokens setzen wir 3,00 US-Dollar für neue Eingaben oder Schreibzugriffe auf den Cache an, 0,30 US-Dollar für Lesezugriffe auf den Cache und 15,00 US-Dollar für die Ausgabe. Das sind standardisierte Tarife für die Evaluation, keine tatsächlich vom Anbieter abgerechneten Beträge.

Bei der First-Cold-Normalisierung berechnen wir für die erste berücksichtigte Generierung auf der obersten Ebene jeder Aufgabe auch die aus dem Cache gelesenen Tokens zum Preis für neue Eingaben. Dadurch steigt die ausgewiesene Summe von 60,91 auf **61,4332878 US-Dollar**. Geteilt durch 21 Erfolge ergibt das **2,9254 US-Dollar pro gelöster Aufgabe**. Der Median der 30 Schätzwerte aus dem Bericht beträgt **0,4137 US-Dollar pro Aufgabe**.

Die Berechnung berücksichtigt **1.110 der 1.119 in die Auswertung aufgenommenen Anfragedatensätze**. Für neun Anfragen lagen weder eine Antwort noch Verbrauchsdaten vor. Ihre Kosten sind daher unbekannt. Frühere Smoke-Tests, wegen Infrastrukturproblemen ungültige Versuche, isolierte Versuche, durch spätere Runs ersetzte Wiederholungen und die Kosten für die Rechner sind nicht eingerechnet. Für **22/30 Aufgaben** liegen vollständige Rohdaten zum Verbrauch vor. Die veröffentlichten Summen berücksichtigen die verfügbaren Verbrauchsdaten aller 30 Aufgaben. [Detaillierte Kostenaufstellung](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

<details>
<summary>Ausführungsbedingungen und Grenzen der Reproduzierbarkeit</summary>

| Einstellung         | Lokaler Run mit a13n                                                                                                                      |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| Foundation-Commit   | [`c7e2871`](https://github.com/converge-ai-labs/agent-foundation/commit/c7e287142188dd581ef37daea8fdcfa59f310857)                         |
| Benchmark-Version   | FrontierHarness Eval v1.0, Stand [`e837a70`](https://github.com/frontier-harness-eval/eval/tree/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63) |
| Aufgabenquellen     | Auswahl aus Terminal-Bench 2.1 und DeepSWE v1.1                                                                                           |
| Modellzugriff       | Kimi K3 via `bailian-kimi-k3` über ein internes OpenAI-kompatibles Gateway, ohne explizite Änderungen an den Modelleinstellungen          |
| Anwendung           | Reguläre Harness UI App mit nativen Tools für Dateien, Shell und das Lesen von Bildern                                                    |
| Runner              | Harbor 0.23.0 für Terminal-Bench, Pier 0.3.1 für DeepSWE                                                                                  |
| Host                | Apple Silicon/macOS mit OrbStack, emulierte Linux-amd64-Images für die Aufgaben                                                           |
| Evaluationszeitraum | 15. und 16. Oktober 2026                                                                                                                  |

Wir haben die allgemeinen Anweisungen von Harness UI für alle Aufgaben mit denselben festen Adaptervorgaben kombiniert. Wir haben die Anweisungen nicht eigens für den Benchmark auf einen geringeren Tokenverbrauch oder niedrigere Inferenzkosten optimiert. Die jeweilige Aufgabenstellung ging als Nutzerauftrag an den Agenten. Der Adapter ließ die Agentenschleife unverändert. Der [Leitfaden des Benchmark-Projekts zur Reproduktion](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/README.md) sieht einen Kontrolllauf unter gleichen Bedingungen vor, um die Vergleichbarkeit zu prüfen.

Der öffentliche Bericht enthält die ausgewählten Ergebnisse, die Kostenaufstellung und die Kennungen der Artefakte. Die Rohartefakte der lokalen Ausführung bleiben privat. Die Zeitmessungen, die für einen Vergleich unter gleichen Bedingungen nötig wären, sind ebenfalls nicht veröffentlicht. Der Bericht ist damit kein öffentliches Paket zur Reproduktion der Ergebnisse.

</details>

## a13n ausprobieren

Bearbeite eine Aufgabe interaktiv mit [Harness UI](https://a13n.dev/docs/a13n-harness-ui/) oder folge der [Harness-Dokumentation](https://a13n.dev/docs/a13n-harness/), um einen Agenten in deine Python-Anwendung einzubetten.

Wie GPT-6.1 Sol mit einer anderen Benchmark-Version abgeschnitten hat, liest du in [Terminal-Bench 4.0: a13n Harness im Test](/blog/de/terminal-bench-4-benchmark/).
