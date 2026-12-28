---
title: 'Terminal-Bench 4.0: a13n Harness im Test'
description: a13n bestand 36 von 62 Aufgaben in Terminal-Bench 4.0. Die Inferenzkosten wurden für 61 Aufgaben anhand der aufgabenspezifischen Cache-Trefferraten von Codex geschätzt.
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × Terminal-Bench 4.0: Comparable pass rate and inference cost'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1015
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Wir haben [a13n Harness](/docs/a13n-harness/) mit GPT-6.1 Sol und maximalem Reasoning-Aufwand an 62 Aufgaben aus Terminal-Bench 4.0 getestet. a13n löste **36 Aufgaben (58,06 %)**. Für **Codex 0.159.0 ergaben sich 58,77 %**, als wir die Erfolgsquote anhand der veröffentlichten Ergebnisse für dieselben Aufgaben neu berechneten. Die gemessenen Quoten lagen rund **0,7 Prozentpunkte** auseinander.

Für die 61 Aufgaben mit vollständigen offiziellen Verbrauchsdaten schätzen wir die Inferenzkosten auf **98,73 US-Dollar für a13n** und **97,70 US-Dollar pro Durchgang mit Codex**. **Für die Kostenschätzung von a13n haben wir pro Aufgabe die Cache-Trefferquote von Codex angesetzt.** Wie oft a13n tatsächlich den Cache nutzen konnte und welche Kosten in Rechnung gestellt wurden, haben wir damit nicht gemessen. [Evaluationsbericht](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

![Erfolgsquoten und Inferenzkosten von a13n und Codex](results.svg "Abbildung 1. Die Erfolgsquoten beziehen sich auf dieselben 62 Aufgaben, die Kosten auf die 61 mit vollständigen offiziellen Verbrauchsdaten. Für a13n haben wir die Kosten anhand der offiziellen Cache-Trefferquote je Aufgabe geschätzt. Weitere Versuche und die Kosten für die Rechner sind nicht eingerechnet.")

Die Kosten beziehen sich auf die ausgewählten oder abschließenden Runs. Weitere Versuche und die Kosten für die Rechner sind nicht eingerechnet.

## Dieselben 62 Aufgaben im Vergleich

| Bedingung                  | a13n Harness                                                     | Codex (offizielle Ergebnisse)              |
| -------------------------- | ---------------------------------------------------------------- | ------------------------------------------ |
| Modell und Reasoning-Stufe | GPT-6.1 Sol, `max`                                               | GPT-6.1 Sol, `max`                         |
| Aufgaben                   | 62 der 66 Aufgaben aus Terminal-Bench 4.0.0                      | Dieselben 62 Aufgaben                      |
| Gewertete Ergebnisse       | 36 Aufgaben gelöst, 26 nicht gelöst                              | 181 Erfolge bei 308 gewerteten Ergebnissen |
| Berücksichtigte Runs       | Ein Endergebnis pro Aufgabe                                      | Fünf abschließende Datensätze pro Aufgabe  |
| Build                      | Entwicklungsbuild auf Basis von `4eb06e8` mit lokalen Änderungen | Codex 0.159.0                              |

Von den 310 offiziellen Abschlussdatensätzen enthielten 308 eine gültige Bewertung. Für die Erfolgsquote von Codex haben wir daher mit 308 statt 310 Ergebnissen im Nenner gerechnet. Alle 62 Aufgaben blieben im Vergleich. Da wir für die beiden Systeme unterschiedlich viele Runs berücksichtigt haben, lässt sich aus den Ergebnissen keine statistische Gleichwertigkeit ableiten.

## Was die Kostenschätzung aussagt

Für einen der fünf offiziellen Runs von `cumulative-layout-shift` fehlen die Verbrauchsdaten. Deshalb haben wir diese Aufgabe auf beiden Seiten aus dem Kostenvergleich genommen. Für die verbleibenden 61 Aufgaben liegen die geschätzten Kosten von a13n **pro Durchgang um 1,03 US-Dollar höher**. Das entspricht rund **1,1 %**.

Wir haben die Zahl der Eingabe- und Ausgabetokens von a13n übernommen, für jede Aufgabe die entsprechende offizielle Cache-Trefferquote angesetzt und die so berechneten Gebühren addiert. Damit gelten für beide Systeme dieselben Annahmen zur Cache-Nutzung. Der Vergleich zeigt, was der jeweilige Tokenverbrauch bei diesen Trefferquoten kostet. Unter dieser Annahme liegen die Kosten fast gleichauf. Ob auch die tatsächlichen Cache-Trefferquoten und Inferenzkosten gleich waren, lässt sich daraus nicht ableiten. [Methodik der Kostenberechnung](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

Für alle 62 Aufgaben zusammen schätzen wir die Kosten von a13n auf 106,88 US-Dollar. Für Codex sind pro Durchgang 102,53 US-Dollar belegt. Da die offiziellen Verbrauchsdaten für diese größere Aufgabenauswahl unvollständig sind, decken die beiden Summen nicht denselben Umfang ab.

## Vier Aufgaben wegen fehlender Host-Ressourcen ausgeschlossen

Terminal-Bench 4.0 umfasst 66 Aufgaben. Unser Host hatte 12 CPU-Threads, rund 32 GiB Arbeitsspeicher und keine NVIDIA-GPU, die den Anforderungen der ausgeschlossenen Aufgaben entsprach. Diese vier Aufgaben haben wir auf beiden Seiten aus dem Vergleich genommen:

| Ausgeschlossene Aufgabe | Fehlende Ressourcen                                     |
| ----------------------- | ------------------------------------------------------- |
| `fp8-rmsnorm-gemm`      | Benötigte GPU-Funktion nicht verfügbar                  |
| `jax-speedrun-gpu`      | Benötigte GPU-Funktion nicht verfügbar                  |
| `math-eval-grader`      | Benötigte GPU-Funktion nicht verfügbar                  |
| `live-database-cutover` | 16 CPUs erforderlich, der Host hatte nur 12 CPU-Threads |

## So liefen die Aufgaben ab

Harbor 0.23.0 bereitete für jede Aufgabe einen Docker-Container vor. Die reguläre Harness UI App steuerte das Modell mit den nativen Datei- und Shell-Tools und band bei Bedarf die in der Aufgabe angegebenen Skills und MCP-Server ein. Der Prüfer der jeweiligen Aufgabe entschied, ob sie gelöst war. Der getestete a13n-Build enthielt lokale Änderungen gegenüber dem Basis-Commit `4eb06e8`. **Der öffentliche Bericht enthält weder den Patch noch ein vollständiges Build-Manifest für diese Änderungen.** Mit dem Basis-Commit allein lässt sich der getestete Build nicht rekonstruieren. Um den Test exakt zu wiederholen, brauchst du die fehlenden Build-Informationen und die Ausführungskonfiguration.

Als Datensatz haben wir Terminal-Bench 4.0.0 verwendet. Da sich Ressourcenanforderungen, Umgebungen, Anweisungen und Prüfer geändert haben, kommt es beim Vergleich auch auf die Benchmark-Version an. [Versionshinweise zu Terminal-Bench 4.0](https://www.tbench.ai/news/terminal-bench-4-0)

## a13n ausprobieren

Bearbeite eine Aufgabe interaktiv mit [Harness UI](https://a13n.dev/docs/a13n-harness-ui/) oder folge der [Harness-Dokumentation](https://a13n.dev/docs/a13n-harness/), um einen Agenten in deine Python-Anwendung einzubetten.

Im [vollständigen Evaluationsbericht](https://github.com/converge-ai-labs/agent-foundation/discussions/1015) findest du die Ergebnisse, die ausgeschlossenen Aufgaben und die Kostenberechnung. Einen Test mit einem anderen Modell und anderen Aufgaben findest du unter [a13n Harness mit Kimi K3 im FrontierHarness Eval](/blog/de/frontierharness-eval-kimi-k3/).

Die [Workbench für Coding-Agenten (Englisch)](/use-cases/coding-agent-workbench/) zeigt den interaktiven Ablauf. [Was ist Harness Engineering?](/blog/de/what-is-harness-engineering/) erläutert, wie ein Harness die Modellschleife ausführt, Tool-Aufrufe prüft und unterbrochene Arbeit fortsetzt.
