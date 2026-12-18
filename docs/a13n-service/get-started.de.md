---
title: Service mit Docker Compose selbst hosten
sidebarTitle: Schnellstart
description: Starte a13n Service lokal mit Docker Compose, richte das Administratorkonto ein, verbinde einen LLM-Anbieter und führe deinen ersten Agenten in Console aus.
---

Diese Anleitung führt dich vom leeren Verzeichnis bis zum ersten Gespräch mit einem Agenten in Console. Halte Docker mit Docker Compose, `curl` und einen API-Schlüssel deines Modellanbieters bereit. Der Stack nutzt veröffentlichte Images. Du brauchst weder Python noch Node.js und musst nichts aus dem Quellcode bauen. Modellaufrufe laufen über dein Anbieterkonto und können Kosten verursachen.

Du hast bereits Zugriff auf Service? Dann starte mit [Console verwenden](use-platform.md) oder [Deine Anwendung anbinden](connect-application.md).

## Mit Docker Compose starten

Führe die folgenden Befehle im Terminal aus. Sie legen ein Verzeichnis an, laden die Compose-Datei herunter und warten, bis der Stack betriebsbereit ist:

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

Die Antwort auf die Bereitschaftsprüfung sollte `"status":"ready"` enthalten. Öffne <http://127.0.0.1:8080>, um Console zu nutzen. Falls der Start fehlschlägt, lies zuerst den Abschnitt [Fehlerbehebung](#troubleshooting).

Der Stack umfasst Service, Console, PostgreSQL und Redis. Er ist nur über die oben genannte Loopback-Adresse erreichbar. Der Stack bindet den Docker-Socket des Hosts ein und gibt Service damit die Kontrolle über Docker auf dem Host. Wenn die Docker Engine erreichbar ist, richtet Service für jeden Workspace einen Docker-Anbieter und die Umgebungsvorlage `Linux Sandbox` ein. Für dein erstes Gespräch brauchst du nur ein Modell und keine Sandbox.

Die [Compose-Datei im Repository](https://github.com/converge-ai-labs/agent-foundation/blob/main/deploy/docker/compose/a13n-service.yaml) verwendet das veröffentlichte Image mit dem Tag `latest`. Die Dateien eines Releases legen die jeweilige Release-Version fest. In einem lokalen Checkout des Repositorys startet `make compose-up` denselben Stack und gibt die URL von Console aus.

## Dein Administratorkonto registrieren

1. Öffne Console und registriere dich mit deiner E-Mail-Adresse und einem Passwort mit mindestens **8 Zeichen**. Es gibt kein voreingestelltes Administratorkonto.
2. Nach der automatischen Anmeldung arbeitest du in der neu erstellten Organisation und im zugehörigen Workspace weiter.
3. Bewahre die Zugangsdaten für spätere Anmeldungen auf. Dein Konto und deine Daten bleiben bei Neustarts erhalten. Weitere Nutzer treten über [Einladungen](identity.md#invitations) bei.

Wer sich zuerst registriert, erhält Administratorrechte. Lass den lokalen Stack während der Einrichtung nur über die Loopback-Adresse erreichbar. Wenn andere schon vor deinem ersten Aufruf von Console Zugriff auf die Instanz hätten, [initialisiere sie per CLI](#initialize-a-shared-deployment), bevor du sie freigibst.

## Ein Modell hinzufügen

1. Öffne **Models → Add model**. Wenn noch kein Anbieter verbunden ist, öffnet sich direkt das Verbindungsformular. Wähle andernfalls **Connect a new provider**.
2. Wähle einen Anbietertyp wie OpenAI oder Anthropic, gib den API-Schlüssel ein und wähle **Connect provider**.
3. Wähle ein Modell aus dem Katalog oder wähle **Custom model** und gib die Modell-ID des Anbieters ein.
4. Gib dem Modell einen Namen und überprüfe die Modell-ID des Anbieters und die API. Wähle dann **Add model**. Wähle bei einem OpenAI-kompatiblen Server eine API, die er unterstützt, etwa **OpenAI Chat Completions**.

Wähle ein Modell, für das dein Anbieterkonto freigeschaltet ist. Ausgehende Anfragen setzen standardmäßig HTTPS voraus. Für einen Server mit unverschlüsseltem HTTP musst du zuerst dessen exakten Origin in den [Einstellungen für ausgehende Anfragen](configuration.md#outbound-requests) zulassen. Die verfügbaren Anbietertypen findest du unter [Modelle](models.md).

## Einen Agenten erstellen und ausprobieren

1. Öffne **Agents → Create manually**.
2. Gib dem Agenten den Namen `Project notes`, wähle dein Modell aus und gib diese Anweisungen ein: `Turn project notes into two concrete next steps. Keep the answer brief.`
3. Wähle **Create agent**. Console speichert die erste Konfiguration unter **Versions** als unveränderliche Revision.
4. Wähle **Try agent** und sende diese Nachricht: `Draft ready; review pending; release planned for Friday. What should I do next?`
5. Warte auf die Antwort und frage dann nach: `Make the first step more specific.`

Dein Agent ist jetzt gespeichert und der Thread enthält den Gesprächsverlauf. Der genaue Wortlaut hängt von deinem Modell ab. Prüfe, ob die Antwort auf deine Notizen eingeht und ob der Agent bei der Rückfrage den bisherigen Kontext berücksichtigt. Für dieses Beispiel genügen ein Modell und Anweisungen. Füge Tools, Ausführungsumgebungen und Agent-Speicher hinzu, sobald deine Aufgabe sie erfordert.

Unter [Console verwenden](use-platform.md) erfährst du, wie du zum Thread zurückkehrst, Verzweigungen erstellst und auf Fragen oder Freigabeanfragen reagierst.

## Die API verwenden

Wähle im Menü des Agenten **Connect to app**. Kopiere die Service-URL und die Agenten-ID. Die Anleitung [Deine Anwendung anbinden](connect-application.md) zeigt dir, wie du einen API-Schlüssel für den Workspace erstellst, über ein SDK oder per HTTP eine Nachricht sendest und den zugehörigen Run in Console prüfst.

## Den Stack stoppen, neu starten oder zurücksetzen

Führe diese Befehle im Verzeichnis mit der Datei `a13n-service.yaml` aus:

```sh
# Stop containers and keep the data volumes.
docker compose -f a13n-service.yaml down

# Start again with the same accounts, conversations, credentials, and files.
docker compose -f a13n-service.yaml up -d --wait
```

Verwende weiterhin dasselbe Compose-Projekt und dieselben Volumes. Wähle für ein Upgrade das gewünschte Release und folge der [Anleitung für Backups und Upgrades mit Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#backups-and-upgrades).

Um den Stack zurückzusetzen, [lösche zuerst die verwalteten Ausführungsumgebungen](environments.md#stop-rename-and-delete) über Service. Ihre Container laufen außerhalb des Compose-Stacks. Service braucht die zugehörigen Datensätze, um die Container zu entfernen. Führe anschließend `docker compose -f a13n-service.yaml down --volumes` aus, um **alle Daten des Stacks dauerhaft zu löschen**. Beim nächsten Start musst du ein neues Administratorkonto registrieren.

## Fehlerbehebung

| Problem                                                | Lösung                                                                                                                                                                                                                                                |
| ------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Port 8080 ist belegt                                   | Starte den Stack mit `A13N_PORT=8081 docker compose -f a13n-service.yaml up -d --wait` und öffne <http://127.0.0.1:8081>. Behalte diese Porteinstellung bei späteren Starts bei.                                                                      |
| Der Start wird nicht abgeschlossen                     | Prüfe die Ausgabe von `docker compose -f a13n-service.yaml ps -a` und `docker compose -f a13n-service.yaml logs service`. Service muss die Migration abschließen und Betriebsbereitschaft melden.                                                     |
| Die Bereitschaftsprüfung meldet `"degraded":["redis"]` | Prüfe den Redis-Container und die Verbindung. Service bleibt betriebsbereit, die Beschleunigung durch Redis ist jedoch eingeschränkt.                                                                                                                 |
| Console fordert dich zur Anmeldung auf                 | Die Instanz ist bereits initialisiert. Melde dich mit deinem registrierten Konto an. Ein Neustart setzt das Konto nicht zurück.                                                                                                                       |
| Das Modell antwortet nicht                             | Prüfe den API-Schlüssel des Anbieters, dessen Modell-ID, die gewählte API und die Berechtigungen deines Kontos. Prüfe bei einem unverschlüsselten HTTP-Endpunkt, ob du den [Origin ausdrücklich zugelassen](configuration.md#outbound-requests) hast. |

## Service bereitstellen

Richte für eine gemeinsam genutzte Instanz die öffentliche URL und die Zugriffsrechte ein, bevor du Service freigibst. Stelle PostgreSQL, Redis, gemeinsamen Objektspeicher und einen Verschlüsselungsschlüssel bereit, wie unter [Erforderliche Infrastruktur](configuration.md#required-infrastructure) beschrieben.

Wähle eine Anleitung für die Bereitstellung:

- [Einzelner Host mit Docker Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#single-host-deployment-with-native-docker): Betreibe den Stack auf einem Rechner und nutze dessen Docker Engine für die Ausführungsumgebungen.
- [Kubernetes mit Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes): Nutze getrennte Deployments für Steuerung und Worker sowie einen Job für die Migration. Die Anleitung enthält auch Konfigurationswerte für einen lokalen kind-Cluster.

Service ist als Python-Paket `a13n-service`, als Image `ghcr.io/converge-ai-labs/a13n-service` für `linux/amd64` und `linux/arm64` sowie als Helm-Chart `oci://ghcr.io/converge-ai-labs/charts/a13n-service` verfügbar. Folge der gewählten Anleitung, bis `/readyz` Betriebsbereitschaft meldet.

## Eine gemeinsam genutzte Instanz initialisieren

Lege mit `bootstrap` das Administratorkonto an, bevor du eine noch nicht initialisierte Instanz für andere zugänglich machst. Beim oben beschriebenen Compose-Stack führst du nach dem Start von Service diese Befehle im Verzeichnis der YAML-Datei aus:

```sh
docker compose -f a13n-service.yaml exec service \
  a13n-service --config /app/service.toml bootstrap --email admin@example.com
docker compose -f a13n-service.yaml restart service
```

Ersetze `admin@example.com` durch deine E-Mail-Adresse. Der Befehl fragt nach einem Passwort und gibt die IDs von Organisation, Workspace und Benutzerkonto als JSON aus. Beim Neustart richtet Service die Standardressourcen für den per CLI erstellten Workspace ein. Bei anderen Bereitstellungen führst du denselben `a13n-service`-Befehl im konfigurierten Service-Container aus und startest ihn anschließend mit den Werkzeugen deiner Infrastruktur neu.

Melde dich über die konfigurierte öffentliche URL an und [füge ein Modell hinzu](#add-a-model). Der Browser verwendet für die Authentifizierung den öffentlichen Origin von Service. Bei einer öffentlichen URL mit Loopback-Adresse kannst du `localhost` und `127.0.0.1` austauschbar verwenden.
