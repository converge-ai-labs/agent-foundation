---
title: Wie wir a13n mit a13n entwickeln
description: Wir entwickeln öffentlich, arbeiten mit gemeinsamen Spezifikationen und verbessern die Werkzeuge für unsere Zusammenarbeit im täglichen Einsatz.
date: '2026-11-05'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

## Grundsätze unserer Entwicklung

Bei der Entwicklung von a13n folgen wir zwei Grundsätzen:

- Wir entwickeln und diskutieren öffentlich.
- Wir arbeiten in einem Kreislauf aus Nachdenken, Diskutieren, Umsetzen und Überprüfen.

### Öffentlich entwickeln und diskutieren

In Issues und PRs machen wir Probleme, Entwurfsdiskussionen, anstehende Aufgaben und die Ergebnisse der Umsetzung öffentlich. Die Community kann sich jederzeit beteiligen: Bedarf anmelden, Entwürfe hinterfragen, Informationen beisteuern, Änderungen umsetzen und Ergebnisse überprüfen.

Wir besprechen uns auch persönlich. Die Ergebnisse und die Überlegungen dahinter veröffentlichen wir in Issues. So können alle im Entwicklungsteam und in der Community, die nicht dabei waren, den Fortschritt nachvollziehen und mit demselben Kenntnisstand weiterarbeiten. Auch die nächsten Schritte halten wir im Issue fest. So bleibt die Diskussion mit der Arbeit verknüpft.

### Nachdenken, diskutieren, umsetzen, überprüfen

In diesem Kreislauf arbeiten wir über Issues und PRs zusammen. In Issues analysieren wir Probleme, führen Diskussionen fort und halten neue Aufgaben fest. In PRs zeigen wir die Umsetzung und prüfen sie im Review. Beim Nachdenken und Diskutieren legen wir Ziele, Rahmenbedingungen und Zuständigkeiten für eine Iteration fest. Die Umsetzung und die anschließende Prüfung zeigen, ob unsere Einschätzungen stimmen.

Sobald wir in der Diskussion zu einem Ergebnis kommen, weisen wir das Issue einer konkreten Person zu. Sie bringt die Arbeit voran und wählt die passenden Tools und Agenten selbst aus. Innerhalb ihres Verantwortungsbereichs hat sie Zeit, ungestört nachzudenken, die Lösung umzusetzen und zu prüfen. Dabei hat sie den nötigen Spielraum für eigene Entscheidungen. Bei Fragen kann sie die Diskussion im Issue fortsetzen oder sich über Slack oder Lark austauschen.

Probleme, die bei der Arbeit auftauchen, bringen wir zurück ins Issue. Zeigt sich in der Praxis, dass eine frühere Einschätzung falsch war, greifen wir die Diskussion wieder auf und passen unser Vorgehen an die neuen Erkenntnisse an. Jede Diskussionsrunde sollte das aufgreifen, was wir bei der Arbeit gelernt haben, und zum nächsten konkreten Schritt führen.

Die Umsetzung prüfen wir im PR-Review. Entweder wird der PR gemergt und wir testen die Änderung weiter und setzen sie im Alltag ein, oder wir verweisen sie zur weiteren Diskussion zurück ins Issue. Die Erkenntnisse und neuen Aufgaben aus der Überprüfung fließen in die nächste Runde ein, in der wir wieder nachdenken, diskutieren und umsetzen.

![Der Entwicklungszyklus mit Issues und PRs](development-cycle.svg "Abbildung 1. Diskussionen aus der Community und Ergebnisse persönlicher Besprechungen fließen in ein Issue ein. Die zuständige Person wählt Tools und Agenten aus, setzt die Änderung um, prüft sie und reicht einen PR ein. Im Review kann eine Änderung zurück in die Diskussion gehen. Tests und der Einsatz nach dem Merge liefern neue Erkenntnisse und Aufgaben.")

## Spezifikationen und Zuständigkeiten

Wir sichern die Codequalität mit Spezifikationen und klaren Zuständigkeiten. Die Spezifikationen legen das Verhalten des Systems, die Verantwortlichkeiten und die Grenzen fest. Die Verantwortlichen treffen Entwurfsentscheidungen und prüfen Änderungen in ihrem Bereich. In diesem Rahmen arbeiten Menschen und Agenten.

Im Repository stehen die verabschiedeten Produkt- und Architekturentwürfe unter `spec/`. Vorschläge und Diskussionen gehören in Issues, das Review der Umsetzung in PRs. Ändern sich verbindliche Entwurfsvorgaben, aktualisieren wir die betroffenen Spezifikationen, die Implementierung, die Tests und die Dokumentation gemeinsam. So stimmen die Vorgaben mit dem tatsächlichen Verhalten überein. Wer später zum Projekt beiträgt, kann auf dieser Grundlage das System verstehen, ändern und überprüfen.

In `MAINTAINERS.md` steht, welche Maintainer für welchen Bereich zuständig sind. Wer eine Änderung prüft, richtet sich nach ihrem Zweck und den betroffenen Architekturgrenzen. Dateipfade dienen als zusätzliche Anhaltspunkte. Betrifft eine Änderung mehrere Bereiche, müssen die jeweils zuständigen Maintainer sie prüfen. Verschieben sich Modulgrenzen, verschieben sich auch die Zuständigkeiten.

`DEVELOPMENT.md` hält unsere Anforderungen an die Codequalität fest: Verwende einheitliche Fachbegriffe, trenne Verantwortlichkeiten klar und gib gemeinsamen Regeln einen festen Platz. Halte Ausführungspfade direkt, damit sich Zustand, Seiteneffekte, Lebenszyklen von Ressourcen und Fehlerbehandlung leicht nachvollziehen lassen. Führe Abstraktionen für den aktuellen Bedarf ein und begrenze, wie viel ein Maintainer auf einmal verstehen oder ändern muss. Behebe ein Problem dort, wo die betreffende Regel hingehört, und prüfe anschließend die betroffenen Aufrufer.

Für Code von Menschen und von Agenten gelten dieselben Anforderungen. Eine Änderung muss zum Entwurf passen, ein echtes Problem lösen und die Kosten für Laufzeit und Wartung rechtfertigen. Diese Beurteilung nimmt uns KI nicht ab. Wenn wir technische Schulden bewerten, schauen wir zuerst darauf, welche Kompromisse wir beim Entwurf eingegangen sind, wie klar die Zuständigkeiten sind und ob sich weiterhin jemand um die Wartung kümmert.

![Wie Spezifikationen, Zuständigkeiten und Reviews zusammenspielen](spec-owner.svg "Abbildung 2. Spezifikationen bilden die gemeinsame Grundlage für Umsetzung und Review. Wer eine Änderung prüft, richtet sich nach Zuständigkeiten und Architekturgrenzen. Ändert sich eine verbindliche Entwurfsvorgabe, ändern sich die betroffenen Spezifikationen, der Code, die Tests und die Dokumentation gemeinsam. Für Code von Menschen und Agenten gilt derselbe Qualitätsmaßstab.")

## Werkzeuge für die Zusammenarbeit entwickeln und a13n im Alltag verbessern

Für diesen Entwicklungszyklus nutzen wir [a13n Harness UI](/docs/a13n-harness-ui/). Der Begleitartikel darüber, [wie wir die Aufmerksamkeit in einem Repository aufteilen](/blog/de/partitioning-attention-in-one-repository/), begleitet eine Änderung vom Entwurf über die Umsetzung bis zum Review mit frischem Blick.

Um besser zusammenzuarbeiten, haben wir mit a13n einen eigenen Bot entwickelt und ihn mit Lark, Slack und GitHub verbunden. Wir nutzen ihn im Entwicklungsalltag und sehen dabei, wo wir a13n verbessern müssen.

Wir wollen von überall auf dieselbe Weise auf unseren Projektkontext zugreifen. Diskussionen finden an verschiedenen Orten statt. Beim Plattformwechsel wollen wir laufende Gespräche und Arbeiten fortsetzen können, ohne den Hintergrund noch einmal erklären zu müssen. Unser Bot verknüpft den Projektkontext über diese Diskussionen hinweg. Damit die Informationen dort ankommen, wo die Arbeit weitergeht, verbessern wir in a13n laufend den gemeinsamen Zugriff auf den Kontext und die Kommunikation zwischen Threads.[^shared-context]

Uns ist wichtig, dass sich der Bot gut bedienen lässt: Die zentrale Anlaufstelle soll schnell reagieren, Antworten sollen zeitnah kommen und die Ergebnisse der Aufgaben sollen überzeugen. Deshalb verbessern wir die asynchrone Ausführung und die Kontextverwaltung. Lang laufende Tools wechseln automatisch in den Hintergrund, weitere Eingaben können während der Ausführung eintreffen und der Kontext wird im Hintergrund verdichtet. Die zentrale Anlaufstelle bleibt für Gespräche erreichbar, während die mit einzelnen Aufgaben betrauten Agenten den nötigen Freiraum und Kontext für ihre Arbeit bekommen.[^responsive-entry]

Das System soll außerdem mit unseren Projekten und Aufgaben wachsen und dauerhaft laufen. Deshalb entwickeln wir den Agent-Speicher sowie die Verwaltung von Umgebungen und Threads laufend weiter. So sammeln wir Projektwissen, weisen Aufgaben ausdrücklich eine Ausführungsumgebung zu und können die Arbeit über mehrere Threads hinweg organisieren, nachverfolgen und wieder aufnehmen. Diese Funktionen helfen uns täglich bei der Zusammenarbeit über den Bot und stehen in a13n als wiederverwendbare Bausteine zur Verfügung.[^long-running]

![Wo Diskussionen mit dem Bot beginnen, wie er Aufgaben koordiniert und wie er den Projektkontext teilt](bot-architecture.svg "Abbildung 3. Die Diskussionen finden in Lark, Slack und GitHub statt. Jede Diskussion hat einen Main, der seine eigenen Work-Threads plant und koordiniert. Ein gemeinsamer Core auf Projektebene verknüpft das Wissen der einzelnen Mains und pflegt den gemeinsamen Speicher. Jeder Thread behält seinen eigenen Arbeitskontext und kann über das gemeinsame Projektwissen mit anderen Threads zusammenarbeiten.")

So funktioniert bei uns Dogfooding. Was wir für die Zusammenarbeit brauchen, gibt die Ziele vor. Im täglichen Einsatz zeigt sich, ob der Entwurf funktioniert. Probleme landen wieder zur Diskussion in Issues, die jeweils Verantwortlichen treiben Verbesserungen voran und nach dem PR-Review kommen diese wieder zum Einsatz. Der Kreislauf aus Nachdenken, Diskutieren, Umsetzen und Überprüfen gilt auch für unsere eigenen Tools und unseren Entwicklungsprozess.

![Wie die Anforderungen an die Zusammenarbeit, Verbesserungen an a13n und der tägliche Einsatz ineinandergreifen](dogfooding-workflow.svg "Abbildung 4. Für die Zusammenarbeit brauchen wir durchgängigen Kontext, zeitnahe Antworten und einen stabilen Dauerbetrieb. In Issues besprechen wir Probleme und leiten Aufgaben daraus ab. Die zuständige Person wählt Tools und Agenten für die Umsetzung aus und legt das Ergebnis den jeweiligen Verantwortlichen per PR zum Review vor. Die verbesserte Version von a13n fließt wieder in den Bot und in die tägliche Entwicklung ein. Im Einsatz ergeben sich neue Erkenntnisse und Fragen.")

[^shared-context]: Gemeinsamer Speicher: [PR #711](https://github.com/converge-ai-labs/agent-foundation/pull/711). Koordination von Threads: [PR #672](https://github.com/converge-ai-labs/agent-foundation/pull/672).

[^responsive-entry]: Asynchrone Ausführung und Steuerung: [Issue #1130](https://github.com/converge-ai-labs/agent-foundation/issues/1130), [PR #1140](https://github.com/converge-ai-labs/agent-foundation/pull/1140), [PR #1162](https://github.com/converge-ai-labs/agent-foundation/pull/1162). Kontextverdichtung im Hintergrund: [PR #1241](https://github.com/converge-ai-labs/agent-foundation/pull/1241), [PR #1250](https://github.com/converge-ai-labs/agent-foundation/pull/1250).

[^long-running]: Speicherbudgets: [Issue #873](https://github.com/converge-ai-labs/agent-foundation/issues/873), [PR #874](https://github.com/converge-ai-labs/agent-foundation/pull/874). Lebenszyklen von Umgebungen: [PR #584](https://github.com/converge-ai-labs/agent-foundation/pull/584). Freigabe von Thread-Ressourcen: [PR #1339](https://github.com/converge-ai-labs/agent-foundation/pull/1339).
