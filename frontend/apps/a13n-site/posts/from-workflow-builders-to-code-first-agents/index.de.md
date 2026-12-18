---
title: Von Workflow-Buildern zu Code-First-Agenten
description: Welche Schritte bleiben in n8n oder Dify? Wann braucht eine Tool-Schleife einen Python-Harness, eine Sandbox oder eine selbst gehostete Laufzeit mit ausfallsicheren Runs?
date: '2026-12-18'
authors: [a13n team]
---

Ein fehlgeschlagener CI-Job löst einen Workflow aus. Der Workflow ruft das Log ab, ermittelt, wer für das betroffene Paket zuständig ist, und postet einen Link im Teamkanal. Jetzt wünscht sich jemand einen weiteren Schritt: „Finde die kleinste Änderung, mit der sich der Fehler reproduzieren lässt.“ Welchen Teil des Workflows würdest du dafür neu schreiben?

Lass den Auslöser, die Ermittlung der Zuständigkeit und die Benachrichtigung, wie sie sind. Grenze die Fehlersuche als eigene Aufgabe ab. Im Workflow steht der nächste Schritt fest. Der Agent muss dagegen zunächst die erste Fehlermeldung lesen. Dann kann er entscheiden, ob er eine geänderte Abhängigkeit prüft, einen gezielteren Test ausführt oder eine fehlende Fixture anfordert.

## Was willst du ersetzen?

Oft beginnt die Suche nach einer Alternative zu n8n oder Dify mit einem einzigen Knoten, der Probleme macht. Bevor du den ganzen Graphen migrierst, skizziere die Arbeit vor und nach diesem Knoten. Wer ändert den Ablauf, wer führt ihn aus und wer muss ihn nachts um zwei wieder zum Laufen bringen?

| Was einfach bleiben soll                                              | Sinnvoller Ausgangspunkt            | Wann es sich lohnt, die Aufteilung zu überdenken                                                                 |
| --------------------------------------------------------------------- | ----------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| Ereignisse zwischen Systemen weiterleiten                             | Ein n8n-Workflow                    | Ein einzelner Schritt verwaltet inzwischen eine eigene Tool-Schleife und ein eigenes Wiederherstellungsprotokoll |
| Die Abfolge von Informationsabruf, Generierung und Prüfung optimieren | Ein Dify-Workflow                   | Änderungen am Ablauf müssen zusammen mit eigenen Tools und Integrationstests ausgeliefert werden                 |
| Eine Person im Betrieb bei der Fehlersuche per Chat unterstützen      | Ein persönlicher Agent wie OpenClaw | Verschiedene Teams brauchen unterschiedliche Zugangsdaten und Ausführungsrichtlinien                             |
| Entscheidungen über Modelle und Tools in den Anwendungscode einbetten | Ein Framework wie LangChain         | Das Anwendungsteam übernimmt Worker-Leases, dauerhafte Zustandsspeicherung und Mandantenverwaltung               |

Hier geht es um Zuständigkeiten. Wer nach einer Alternative zu LangChain sucht, hat bereits eine Code-First-Lösung. Funktioniert der Code für Modelle und Tools gut, dann kalkuliere den Aufwand für den Betrieb des Hosts getrennt vom Aufwand für eine neue Implementierung der Schleife. Wer eine Alternative zu OpenClaw prüft, sollte sich ebenfalls zuerst fragen: Brauchen wir einen persönlichen Assistenten oder einen Ausführungsdienst, den andere Anwendungen aufrufen?

Lässt sich der ursprüngliche Workflow im Betrieb reparieren, indem jemand die Routing-Regel ändert und eine bekannte Eingabe erneut durchlaufen lässt, dann belass die Regel dort. Verschiebst du sie nach Python, braucht eine Änderung, die bisher gefahrlos im Betrieb möglich war, zusätzlich ein Code-Review und ein Deployment.

## Wo entscheidet der Befund über den nächsten Schritt?

Nimm zwei Fehler mit derselben letzten Logzeile: `test_export failed`. Im ersten Fall stimmt ein Snapshot wegen eines geänderten Datumsformats nicht mehr. Im zweiten erreicht der Test die Assertion gar nicht, weil beim Download einer Fixture das Zeitlimit abläuft. Pauschal die ganze Testsuite noch einmal auszuführen ist in beiden Fällen teuer und kann den zweiten Fehler verdecken.

Für die Fehlersuche braucht der Agent eine Schleife: dem ersten Fehler auf den Grund gehen, ein Tool auswählen und ausführen, die Hypothese anpassen und entscheiden, ob sich die Suche nach weiteren Belegen lohnt. Wie viele Schritte das erfordert, steht beim Entwurf noch nicht fest. Gib der Schleife ein Budget für Anfragen und eine Abbruchregel. In diesem Fall sind ein kleines reproduzierbares Beispiel, ein Hinweis auf eine fehlende Voraussetzung und die Meldung, dass das Budget aufgebraucht ist, allesamt nützliche Ergebnisse.

Leg die Schnittstelle fest, bevor du dich für eine Laufzeit entscheidest. So könnte zum Beispiel ein Ergebnis auf Anwendungsebene aussehen, das der Benachrichtigungsschritt verarbeiten kann:

```json
{
  "commit": "c18",
  "test": "test_export",
  "outcome": "blocked",
  "evidence": ["build 82: fixture download timed out"],
  "next_action": "Check access to the fixture host"
}
```

Der Workflow kann `blocked` an die für die Infrastruktur zuständige Person weiterleiten und ein geprüftes Fehlerbeispiel an die Person, die das Paket betreut. Lass das Recht, im Teamkanal zu posten, beim Workflow. So kann der Agent parallel zur bisherigen Routing-Logik arbeiten, ohne doppelte Benachrichtigungen zu verschicken.

## Entscheide, wie viel von der Laufzeit du selbst verwalten willst

Mit [Harness](/docs/a13n-harness/) kann eine Python-Anwendung den Agenten in `AgentSpec` definieren, über `RunBindings` die Abhängigkeiten für jeden Run bereitstellen und den portablen Zustand `HarnessState` speichern. Das passt zu einer Anwendung, die sich bereits um Authentifizierung, Jobplanung und Persistenz kümmert. Wenn du in einem vertrauenswürdigen Repository selbst Hand anlegen willst, kannst du in [Harness UI](/docs/a13n-harness-ui/) interaktiv einen Diff prüfen und die Fehlersuche steuern.

Wähle [Service](/docs/a13n-service/), wenn Anwendungen Aufträge an eine selbst gehostete Laufzeit übergeben sollen, die Workspace-Berechtigungen, Zugangsdaten und Agentenrevisionen verwaltet und nach einem Worker-Ausfall die Arbeit wieder aufnimmt. Du kümmerst dich um Deployment, Upgrades und den Betrieb der zugrunde liegenden Datenspeicher. Der [Vergleich der drei Ansätze](/docs/overview/choose-your-path/) zeigt die genaue Aufgabenverteilung.

### Prüfe die Änderung, die tatsächlich ausgeliefert wird

Versioniere den Tool-Code, die Agentenkonfiguration und eine kleine Auswahl von Fehlerfällen in Git. Prüfe in der CI, dass ein Timeout beim Abruf der Fixture zu `blocked` führt, bei einem geänderten Snapshot die fehlgeschlagene Assertion im Ergebnis steht und die Untersuchung bei einem fehlenden Commit endet. Teste, welche Belege der Agent liefert und welche Auswirkungen seine Aktionen haben dürfen. Zwei korrekte Untersuchungen können auf unterschiedlichen Wegen zum Ziel kommen.

Validiere bei Service die Konfiguration und veröffentliche eine nummerierte [Agentenrevision](/docs/a13n-service/agents-and-runs/). Halte den Git-Commit und die Revision zusammen im Deployment-Log fest. Lege für eine erste Gruppe von Testaufträgen die Revision fest. Änderst du die Standardrevision, gilt das für künftige Aufträge ohne feste Vorgabe. Ein aktiver Run behält die bei seinem Start erfasste Revision. Wird das Tool als separater Dienst bereitgestellt, protokolliere auch dessen Version. Ein Rollback der Anweisungen setzt diesen Dienst nicht zurück.

### Führe Code aus dem Repository unter einer eigenen Identität aus

Ein Testbefehl führt Code aus dem Checkout aus. Selbst wenn du Build-Daten nur lesend abfragst, kann daraus ein Test folgen, der Umgebungsvariablen liest oder eine Netzwerkverbindung öffnet. Prüfe drei Fragen getrennt voneinander:

- **Wer darf die Untersuchung starten?** Nutze die [rollenbasierte Zugriffskontrolle (RBAC) im Workspace](/docs/a13n-service/identity/): Ein `runner` darf Agenten ausführen, ein `builder` zusätzlich deren Konfiguration ändern.
- **Wo läuft der Befehl?** Eine direkte lokale [Ausführungsumgebung](/docs/environments/) verwendet die Identität des Hosts. Für Änderungen aus nicht vertrauenswürdigen Quellen nutze eine isolierte Umgebung mit einem Checkout zum einmaligen Gebrauch, eingeschränkten Mounts und ohne Zugangsdaten fürs Deployment.
- **Was kann der Befehl erreichen?** Gib den Fixture-Host über eine unterstützte [Egress-Richtlinie von Envd](/docs/a13n-envd/egress/) frei und prüfe, ob der Zugriff auf ein unbeteiligtes Ziel verweigert wird. Teste das in derselben Sandbox, in der auch der eigentliche Testbefehl läuft.

Am Timeout lässt sich die Richtlinie gut testen. Ist der Fixture-Host bewusst von der Freigabe ausgenommen, gib `blocked` zurück und nenne die fehlende Voraussetzung. Ob der Netzwerkzugriff erweitert wird, entscheidet das Betriebsteam. Der Beitrag [Wie Agent-Sandboxes ausgehenden Netzwerkzugriff steuern](/blog/de/how-agent-sandboxes-control-outbound-network-access/) verfolgt den Weg einer Anfrage durch den Proxy.

## Lagere einen Schritt aus und probe den Rollback

1. **Spiele frühere Fehler offline nach.** Gib dem Agenten gespeicherte Eingaben, aber keine Zugangsdaten zum Veröffentlichen. Vergleiche die vorgeschlagene Zuständigkeit, die Belege und die offenen Fragen mit dem ursprünglichen Vorfall.
2. **Lass den Agenten im Schattenbetrieb mitlaufen.** Der bisherige Workflow bleibt federführend. Lege bei einer [Integration mit Service](/docs/a13n-service/connect-application/) einen Thread mit einem `Idempotency-Key` an und speichere die IDs des Threads und des Inbox-Eintrags. Geht die Antwort verloren, verwende denselben Schlüssel und denselben Request-Body erneut. Halte fest, welcher Run den Eintrag verarbeitet hat.
3. **Unterbrich den Run.** Trenne die Verbindung des Beobachters. Stoppe in einem separaten Versuch einen Worker in einem Test-Deployment. Prüfe nach dem erneuten Verbinden das gespeicherte Ergebnis und sieh dir nach der Wiederherstellung die Ausführungsversuche des Runs an. Verhindere doppelte Benachrichtigungen anhand der ursprünglichen CI-Job-ID. Prüfe, dass der Workflow nur einmal postet, selbst wenn er dasselbe fertige Ergebnis zweimal liest. [Vom Agent-Harness zur Agenten-App](/blog/de/from-harness-to-agent-app/) erklärt, wie die Wiederaufnahme bei Aktionen mit externen Auswirkungen funktioniert.
4. **Stelle ein Repository um.** Leite geprüfte Ergebnisse an den bestehenden Benachrichtigungsschritt weiter. Nutze bei blockierten oder fehlgeschlagenen Untersuchungen wie bisher den Link zum Log. Für einen Rollback leitest du neue Jobs am Agenten vorbei und gleichst den Stand der bereits angenommenen Aufträge ab.

Ein gutes Kriterium für die Umstellung: Kann der Bereitschaftsdienst anhand der gespeicherten Daten drei Fragen beantworten? Welche Revision hat diesen Commit untersucht, welche Belege hat sie gesammelt und hat schon jemand die zuständige Person benachrichtigt? Kann der Workflow das mit einem einzigen zusätzlichen Schritt beantworten, hat sich der Rest des Graphen bewährt.
