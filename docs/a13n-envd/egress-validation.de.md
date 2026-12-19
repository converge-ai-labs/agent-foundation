---
title: Historische Egress-Validierung in der Cloud
sidebarTitle: Historische Egress-Validierung
description: Referenzergebnisse der Envd-Tests für Egress-Proxys und Betriebssystem-Sandboxes auf Cloud-Plattformen im September 2026.
---

Dieser Bericht dokumentiert eine frühere Testreihe. Prüfe bei einem neuen Deployment die [aktuellen Egress-Voraussetzungen und Prüfschritte](egress.md#verify-a-sandbox-image), bevor du Workloads zulässt.

## Prüfbericht zu Cloud-Plattformen

Dieser historische Bericht fasst die bis zum **22. September 2026** abgeschlossenen Prüfungen mit einer Linux-x86_64-Binärdatei auf fünf Cloud-Plattformen zusammen. Die Tests verwendeten erzeugte Zugangsdaten. Provider-Zugangsdaten blieben außerhalb der Sessions.

**Die Matrix stammt aus der Zeit vor den Änderungen an nativer Identität und sudo vom 22. September 2026. Für diese Implementierung wurden die Tests nicht wiederholt.** Verwende für neue Deployments die [aktuellen Anforderungen an den Root-Launcher](egress.md). Die aufgeführten Starts ohne Root, Schreibschutzprüfungen des Systemverzeichnisbaums und Sperren für benannte Sockets beziehen sich auf die getestete Binärdatei. Das aktuelle Verhalten steht unter [Dateien, Sockets und Lebensdauer](egress.md#files-sockets-and-lifetime). Auf jeder Cloud-Laufzeit wurden direkte Envd-Sandbox-Tests durchgeführt.

Im ursprünglichen Bericht fehlen eine vollständige Quellrevision und der Image-Digest. Damit lässt sich die getestete Binärdatei nicht exakt reproduzieren. Erfasse beim Wiederholen der Testreihe Revision, Binärprüfsumme, Image-Digest und Laufzeitdetails zusammen.

### Cloud-Ergebnisse für die getestete Binärdatei

| Plattform/Laufzeit        | Beobachteter Kernel       | Getestete Envd-Startidentität | Ergebnis und Abdeckung                                                                                                                                                            |
| ------------------------- | ------------------------- | ----------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| E2B                       | `6.1.158+`                | Standardkonto, UID 1000       | Vollständige HTTPS-Fixture und Lebenszyklus der kontrollierten Session bestanden.                                                                                                 |
| Runloop                   | `6.18.32`                 | Standardkonto, UID 1000       | Vollständige HTTPS-Fixture und Lebenszyklus der kontrollierten Session bestanden.                                                                                                 |
| Vercel Sandbox            | `6.18.49`                 | Root über `sudo`              | Vollständige HTTPS-Fixture und Lebenszyklus der kontrollierten Session bestanden.                                                                                                 |
| Daytona                   | `6.8.0-138-generic`       | Root über `sudo`              | GitHub-Header-Fixture und Lebenszyklus der kontrollierten Session bestanden; externe Echo-Dienste waren blockiert.                                                                |
| Modal mit Standard-gVisor | Gemeldet: `4.19.0-gvisor` | Root                          | Reguläre Session samt Bereitschaftsprüfung, Shell-Ausführung sowie Lesen und Schreiben von Dateien bestanden. Kontrollierte Sessions ließen sich nicht erstellen (`unsupported`). |
| Modal VM Sandbox          | `7.2.6`                   | Root                          | Regulärer Envd-Ablauf, vollständige HTTPS-Fixture, Lebenszyklus der kontrollierten Session und TCP/UDP-Echo innerhalb der VM bestanden.                                           |

Die **vollständige HTTPS-Fixture** prüfte den Austausch von Basic-Auth-Headern, die gezielte Schwärzung von Geheimnissen in Echo-Antworten und Session-Metadaten ohne Geheimnisse. Die Prüfung des **kontrollierten Session-Lebenszyklus** umfasste Richtlinienänderungen, Replay, Datei- und Socket-Beschränkungen der Binärdatei, die Wiederverwendung von Quoten und die Bereinigung abgekoppelter `setsid`-Nachkommen nach dem Ausfall des Brokers. Auf beiden Modal-Laufzeiten liefen zusätzlich einfache Shell- und Dateitests in regulären Sessions; die übrigen Plattformen nutzten die kontrollierte Fixture.

Der TCP/UDP-Echo-Test mit `--local-network-fixture` war in einem privilegierten lokalen Linux-Container und einer Modal-VM erfolgreich. Die Echo-Dienste liefen innerhalb der äußeren Testumgebung. TCP/UDP über das öffentliche Internet sowie auf E2B, Runloop, Vercel oder Daytona wurde nicht getestet. Sprites und andere nicht aufgeführte Plattformen waren nicht Teil der Testreihe.

### Netzwerkbeschränkungen bei Daytona

Direkte Anfragen außerhalb von Envd erreichten `api.github.com`. Anfragen an `httpbin.org`, `httpbingo.org` und `example.com` scheiterten. Die Envd-Allowlist kann die von der Plattform freigegebenen Ziele nicht erweitern.

Die GitHub-Fixture erhielt für einen nicht unterstützten `Accept`-Wert HTTP 415. Nachdem sie den Platzhalter durch `application/json` ersetzt hatte, kam HTTP 200 zurück; der Wert wurde anschließend aus dem Antwort-Header `Content-Type` geschwärzt. Damit waren Header-Ersetzung und Header-Schwärzung nachgewiesen. Echo-Anfragen für Basic Auth und den Body blieben blockiert.

### Laufzeit bei Modal auswählen

Die getestete Standard-gVisor-Laufzeit lehnte das kontrollierte `session.open` mit `unsupported` und `unshare: Operation not permitted` ab. Ein separater Aufruf von `nft list ruleset` gab `Protocol not supported` zurück. Ein Start als Root stellte die fehlenden Funktionen nicht bereit.

Die getestete VM-Sandbox-Laufzeit bestand den Test mit folgender Auswahl im Modal SDK:

```python
sandbox = modal.Sandbox.create(
    app=app,
    image=image,
    experimental_options={"vm_runtime": True},
)
```

Diese Modal-SDK-Option wählt beim direkten Erstellen der Sandbox die äußere VM-Laufzeit. Stelle für ein neues Image oder eine neue Binärdatei die aktuellen Voraussetzungen her und wiederhole die [Image-Prüfung](egress.md#verify-a-sandbox-image).

### Testvorbereitung und Grenzen

Die Tests installierten fehlende Netzwerkwerkzeuge und CA-Zertifikate. Vercel nutzte einen vom Konto akzeptierten Timeout; bei Daytona blieben die mit dem Standard-Snapshot inkompatiblen Ressourcen-Overrides aus. Der Host-seitige Python-Client für Modal verwendete Proxy-Abhängigkeiten und ein explizites CA-Bundle. Diese Änderungen galten nur für den Testaufbau; der Produktionscode der Provider blieb unverändert.

Alle temporären Sandboxes wurden beendet. Die Überprüfung bestätigte, dass die nativen Provider-Instanzen entfernt und alle fünf Modal-Instanzen einschließlich der Diagnoseversuche gestoppt waren. Erfasse beim Wiederholen der Testreihe Datum, Image, Laufzeit, Kernel, Startidentität und Testabdeckung zusammen. Notiere auch Verhaltensänderungen, für die noch ein Test fehlt.
