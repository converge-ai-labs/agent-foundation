---
title: Wie Agent-Sandboxes ausgehenden Netzwerkzugriff steuern
description: Ein HTTPS-Upload mit envd zeigt, wie ein Linux-Netzwerk-Namespace, ein DNS-Dienst pro Sitzung und ein Rust-Proxy die Domain-Freigabeliste einer Sandbox durchsetzen.
date: '2026-11-27'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Im [vorigen Beitrag](/blog/de/how-an-execution-environment-runs-a-command/) hat envd den Befehl `python analyze.py` in einer Ausführungsumgebung gestartet. Python hat die Verkaufsdaten eingelesen, die Beträge pro Monat addiert und das Diagramm unter `/workspace/chart.png` gespeichert. Das ging alles offline.

Jetzt soll der Agent das Diagramm auf Wunsch des Nutzers beim Reporting-Dienst des Unternehmens hochladen. Nehmen wir an, der öffentliche Hostname des Dienstes lautet `reports.example.com`. Wenn Python nun versucht, eine HTTPS-Verbindung aufzubauen, wer entscheidet dann, ob sie zustande kommt?

## Warum den ausgehenden Netzwerkzugriff einer Sandbox einschränken?

Das Diagramm zeigt für jeden Monat eine Summe. Das Skript, das es erstellt hat, kann jeden einzelnen Verkauf einsehen. Ein Fehler im Upload-Code oder eine Drittanbieterbibliothek, die einen anderen Dienst kontaktiert, könnte vertrauliche Datensätze an ein Ziel senden, das der Nutzer nie freigegeben hat.

Bevor Python startet, kann Harness prüfen, ob der Agent den Befehl ausführen darf. Der laufende Prozess baut seine Netzwerkverbindungen aber selbst auf. Die Befehlszeile `python analyze.py` verrät wenig darüber, welche Dienste das Skript kontaktieren wird. Mit einer **Egress-Richtlinie** legt die Anwendung fest, welche Ziele die Prozesse in der Umgebung erreichen dürfen.

Für diese Aufgabe kann die Anwendung den Zugriff allein auf den Reporting-Dienst beschränken. Damit steht fest, wer den Upload empfangen darf. Die richtige Datei muss das Skript weiterhin selbst auswählen.

## Welche Egress-Richtlinien unterstützt envd?

Wenn du noch entscheidest, wo deine Sandbox laufen soll, fang mit dem Überblick über [Ausführungsumgebungen](/docs/environments/) an. Die [Envd-Dokumentation](/docs/a13n-envd/) erklärt, wie sich die Laufzeitumgebung mit der Sandbox verbindet, die die Netzwerkrichtlinie durchsetzt.

Beim Öffnen einer Ausführungssitzung wählt die Anwendung einen der Netzwerkmodi, die das Deployment zulässt. Die Wahl gilt für die gesamte Sitzung und erfasst sowohl die Skripte als auch deren Kindprozesse.

| Modus        | Netzwerkzugriff                                                       | Einsatzbeispiel                                                                                        |
| ------------ | --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `deny`       | Aus der Sitzung führt keine Route zu externen Zielen.                 | Das Diagramm lokal erstellen.                                                                          |
| `controlled` | envd prüft die Ziele anhand der Sitzungsrichtlinie.                   | Das Diagramm bei einem freigegebenen Dienst hochladen.                                                 |
| `inherit`    | Die Sitzung übernimmt den vorhandenen Netzwerkzugriff ihrer Umgebung. | Bestehende Einschränkungen des Deployments beibehalten, etwa die `allow_out`-Regeln einer E2B-Sandbox. |

Im Modus `controlled` gibt es zwei Möglichkeiten, Ziele festzulegen. Nehmen wir an, sowohl der Reporting-Dienst als auch die Dokumentationswebsite haben öffentliche Hostnamen:

- **`public`** erlaubt dem Skript, beide Websites und andere öffentliche Dienste über ihren Namen zu erreichen, ohne sie vorab einzeln aufzuführen. Sämtliche Adressen, die die Namensauflösung für einen Hostnamen liefert, müssen öffentlich sein.
- **`allowlist`** lässt nur die aufgeführten Ziele zu. Steht lediglich `reports.example.com` auf der Liste, ist der Upload des Diagramms erlaubt, eine Verbindung zur Dokumentationswebsite dagegen nicht. Hostnamen müssen exakt übereinstimmen. Platzhalter sind nicht zulässig, und auch hier müssen alle Adressen öffentlich sein.

Verbindet sich ein Skript direkt mit einer numerischen IP-Adresse, muss diese öffentliche IP ausdrücklich auf der Freigabeliste stehen. Für unseren Upload reicht der Hostname des Reporting-Dienstes.

## Wie steuert envd die Verbindungen eines Prozesses in der Sandbox?

Das Skript nutzt eine HTTP-Bibliothek für Python. Der Upload-Code ruft envd an keiner Stelle auf. Wie greift die Richtlinie dann?

Auf Linux-Systemen, die kontrollierten Egress unterstützen, führt envd die Prozesse der Sitzung in einem eigenen **Netzwerk-Namespace** aus. Für diesen HTTPS-Upload leiten **nftables**-Regeln in diesem Namespace die ausgehende TCP-Verbindung an einen lokalen Listener um. Der envd-Broker, ein in Rust geschriebener Proxy auf derselben Maschine, nimmt die Verbindung an und kann seinerseits eine Verbindung zu einem freigegebenen Ziel aufbauen.

![Python und nftables laufen im Netzwerk-Namespace der Sitzung. Der envd-Broker läuft auf demselben Sandbox-Host und verbindet sich mit dem externen Reporting-Dienst.](connection-path.svg "Abbildung 1. Auf dem Weg zum Broker überquert der HTTPS-Upload die Netzwerkgrenze der Sitzung.")

Dieselben Regeln greifen, wenn das Skript die HTTP-Bibliothek wechselt oder für den Upload einen Kindprozess startet. Der Proxy nimmt aber eine TCP-Verbindung zu einer IP-Adresse an, während auf der Freigabeliste eine Domain steht. Woher weiß der Proxy, welchen Namen das Skript angefragt hat?

## Warum ein eigener DNS-Server für die Sitzung?

Wer den Upload einrichtet, kennt den Reporting-Dienst unter `reports.example.com`. Dieser Name kann gleich bleiben, selbst wenn der Dienst auf eine neue IP-Adresse umzieht. Umgekehrt können sich zwei Websites eine öffentliche IP-Adresse teilen. Die Adresse allein verrät dem Proxy also wenig darüber, welche Website der Nutzer freigegeben hat.

envd stellt Sitzungen mit kontrolliertem Egress einen eigenen DNS-Dienst bereit. Wenn Python den Hostnamen des Reporting-Dienstes auflöst, prüft der DNS-Dienst der Sitzung zunächst, ob der Name zulässig ist. Falls ja, vergibt er eine Adresse **innerhalb der Sitzung**, speichert die Zuordnung zum Hostnamen und gibt die Adresse an Python zurück. Anfragen für Namen außerhalb der Freigabeliste lehnt er schon an dieser Stelle ab.

![Der DNS-Dienst prüft reports.example.com und weist dem Hostnamen eine sitzungsinterne Adresse zu.](session-dns.svg "Abbildung 2. Der DNS-Dienst der Sitzung merkt sich, welcher Hostname zu der Adresse gehört, die er an Python zurückgibt.")

Python verbindet sich anschließend mit der erhaltenen Adresse. Anhand der Zuordnung kann der Broker den angefragten Hostnamen ermitteln. Erst wenn er die Verbindung zum Reporting-Dienst aufbauen will, löst er den Namen in die tatsächliche öffentliche Adresse des Dienstes auf.

## Wie setzt der Rust-Proxy die Domain-Freigabeliste durch?

Auf dem Weg zum Reporting-Dienst durchläuft der Upload drei Prüfungen:

1. **Wohin sollte diese TCP-Verbindung ursprünglich gehen?** Wenn der Broker die umgeleitete Verbindung annimmt, liest er über die Linux-Socket-Option `SO_ORIGINAL_DST` die ursprüngliche Ziel-IP und den Zielport aus. Für diesen Upload ist es Port 443. Anhand der IP findet der Broker in der DNS-Zuordnung der Sitzung den Namen `reports.example.com`. Dann gleicht er den Hostnamen mit der aktuellen Freigabeliste ab.
2. **Nennt die HTTP-Anfrage dieselbe Website?** Nach dem TLS-Handshake mit dem Skript liest der Broker den HTTP-Header `Host` aus. Er vergleicht ihn mit dem Namen, den er anhand der ursprünglichen Ziel-IP ermittelt hat. In unserem Fall passen sowohl `Host: reports.example.com` als auch `Host: reports.example.com:443`. Nennt die Anfrage eine andere Website, lehnt der Broker sie ab.
3. **Auf welche Adressen verweist der Hostname jetzt?** Der Broker löst den Hostnamen selbst auf. Enthält auch nur eine Antwort eine nicht öffentliche Adresse, verweigert er die Verbindung. Andernfalls verbindet er sich über eine der geprüften Adressen, verifiziert das TLS-Zertifikat des Reporting-Dienstes und leitet den Upload weiter.

![Der Broker vergleicht den aus dem TCP-Ziel ermittelten Hostnamen mit dem HTTP-Header Host, bevor er die Verbindung zum Zielserver aufbaut.](broker-checks.svg "Abbildung 3. Die DNS-Zuordnung der Sitzung und die HTTP-Anfrage liefern den Hostnamen unabhängig voneinander.")

## Kann die Anwendung den Zugriff während eines Uploads entziehen?

Angenommen, der Nutzer bricht die Freigabe während des Uploads ab. Die Anwendung kann den Hostnamen des Reporting-Dienstes von der Freigabeliste der Sitzung entfernen. envd lehnt dann neue Verbindungen zu diesem Ziel ab und schließt bestehende Verbindungen, die von der Änderung betroffen sind. Python kann am lokalen Bericht weiterarbeiten. Alle Bytes, die der Reporting-Dienst schon empfangen hat, bleiben dort.

Die Berechtigung richtet sich nach der jeweiligen Aufgabe: Das Diagramm lässt sich offline erstellen. Für den Upload kann die Anwendung den Zugriff auf eine einzelne Website erlauben und ihn wieder entziehen, sobald die Freigabe endet.
