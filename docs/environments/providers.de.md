---
title: Provider und Laufzeit konfigurieren
sidebarTitle: Provider und Laufzeit
description: Konfiguriere Host-Laufzeiten für Local Envd und Docker, verwalte gemeinsame Daemon-Pools und trenne Laufzeitbereinigung vom Löschen des Ziels.
---

Konfiguriere einen Provider in drei Teilen: Ein Rezept beschreibt das Ziel, Kontoeinstellungen und Zugangsdaten ermöglichen den Backend-Zugriff, und die Laufzeit hält gemeinsame Clients. Beginne mit der [Backend-Auswahl](index.md#choose-a-backend) und folge dann der passenden Einrichtung unten. Einen eigenen Adapter fügst du über [Provider-Plugins](provider-plugins.md) hinzu.

## Integrierte Provider

Wähle in der [Backend-Tabelle](index.md#choose-a-backend) ein Backend und native oder Envd-Ausführung. Erstellen, Stoppen, Fortsetzen und Löschen gehören zur Zielverwaltung. Diese Seite behandelt Host-eigene Laufzeitclients. Für Cloud-Konten, Desktop-Vorbereitung und Backend-Limits siehe [Cloud-Provider](cloud-providers.md), für Katalogerweiterungen [Provider-Plugins](provider-plugins.md).

Halte gemeinsam genutzte Device-Laufzeiten offen, bis alle Nutzer fertig sind. Jede Envd-Ausführung öffnet eine eigenständige Session mit festem Arbeitsverzeichnis. Die Sessions verwalten ihre Ausführungsressourcen. Mandantenautorisierung und Containerzuteilung bleiben beim Host. Prüfe vor dem Einsatz von Sandbox oder kontrolliertem Egress die [aktuellen Voraussetzungen und das Image](../a13n-envd/egress.md#verify-a-sandbox-image).

## Local-Envd-Laufzeit

Installiere eine kompatible `a13n-envd`-Binärdatei und erstelle dann eine Laufzeit unter Kontrolle des Hosts:

```python
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)

runtime = LocalEnvdProviderRuntime(
    executable=resolve_a13n_envd_executable(),
    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(),
)
```

Die Auflösung prüft zuerst einen expliziten Pfad, dann `A13N_ENVD_EXECUTABLE` und schließlich die plattformspezifische `a13n-envd`-Binärdatei im `PATH`. Setze die Umgebungsvariable im Host-Prozess. Die Bibliothek lädt keine `.env`, installiert keine Binärdatei und weicht nicht auf Direct Local aus.

Übergib `runtime` an den Local-Envd-Connector. Bei der ersten Anforderung startet die Laufzeit ein gemeinsames Device und prüft, ob Daemon und Client exakt zusammenpassen. Jede geöffnete Ausführung bekommt eine unabhängige Session. Schließe Ausführungen nach Gebrauch und rufe beim Herunterfahren des Hosts `await runtime.close()` auf.

Wähle die Sandbox- und Egress-Starteinstellungen vor der Anforderung. Envd setzt sie innerhalb der äußeren Grenze durch, die das Host-Konto, der Container oder die VM bereitstellt. Die Laufzeiterstellung prüft die native Isolation nicht. Folge dem [Local-Envd-Beispiel](examples.md#local-envd) oder teste den echten Provider-Pfad mit `make local-envd-test`.

## Docker-Laufzeit

Für ein verwaltetes Docker-Ziel:

1. Setze `DockerConnectionConfiguration.docker_host` auf die vom Host erreichbare Engine. Für die spätere Wiederverbindung brauchst du Zugriff auf dieselbe Engine. Das [Compose-Deployment](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose) von Service zeigt den Socket-Zugriff für einen Prozess ohne Root-Rechte.
2. Wähle den Ausführungsweg. `DockerRecipe` verwendet standardmäßig `execution="native"` (Docker exec). Für den Envd-Daemon im Image wählst du `execution="envd_http"`.
3. Prüfe das [Standard-Image](../a13n-service/environments.md#docker-image-versions). In stabilen Releases und RCs von Service verwendet `DockerRecipe` standardmäßig `ghcr.io/converge-ai-labs/a13n-sandbox:1.0.0`. Bei Service-Builds aus dem Quellcode, Entwicklungsversionen und der `DockerEnvironmentConfiguration` von Harness ist `:dev` der Standard-Tag.
4. Lege Ressourcenlimits und optionale Host-Bind-Mounts fest. `source`-Pfade müssen auf dem Rechner der Engine bereits existieren. `read_only` ist standardmäßig wahr. Benannte Docker-Volumes werden nicht unterstützt. Halte `/workspace` und private Befehlsmetadaten im Dateisystem des Containers.
5. Erstelle das Ziel, speichere seinen Zustand und öffne einen Connector. Das Ziehen oder Neubauen eines Image-Tags ersetzt keinen vorhandenen Container.

Standardmäßig lädt `pull_policy="if_missing"` nur fehlende Images. Mit `"never"` meldet ein fehlendes Image `environment_image_missing`. Für eine exakte Image-Identität verwende einen unveränderlichen Digest. Der native Ausführungspfad wählt den Benutzer in dieser Reihenfolge: explizites `user` im Rezept, `ai.a13n.environment.user`, dann USER des Images. Das Standard-Sandbox-Image wählt UID/GID 1000.

Eigene native Images benötigen Linux, Python ab 3.10, die konfigurierte Shell und beschreibbare Verzeichnisse `/workspace` und `/tmp/a13n`. Abfragen anhand von git-ignore-Regeln erfordern Git. `init_script` läuft bei neuen Containern. Eine fehlgeschlagene Initialisierung wird nicht automatisch wiederholt, und der Anfrage-Timeout ihres Helfers ist von der regulären Shell-Laufzeit getrennt. Lege reguläre Variablen in `environment` ab und halte Geheimnisse aus Rezeptfeldern heraus. `memory_gb` verwendet dezimale GB, `cpus` zählt Kerne. `disable_network=true` wählt das Docker-Netzwerk `none`. Das Löschen erhält extern eingebundene Daten.

Konfiguriere für HTTP-EIP `envd_http` der Verbindung mit einem für den Worker erreichbaren Host und einer Bind-Adresse. Service erhält den Image-Entrypoint und veröffentlicht Container-Port 8888 auf einem von Docker zugewiesenen Host-Port. Verwende ein kompatibles Envd-Image mit aktiviertem Netzwerk. Das Image legt die Ausführungsidentitäten fest; dieser Pfad lehnt daher `user`-Overrides im Rezept ab. Mit `desktop: true` umfasst die Bereitschaftsprüfung auch einen sichtbaren Desktop, der Eingaben annimmt. Unverschlüsseltes HTTP erfordert Loopback oder eine ausdrücklich vertrauenswürdige private Verbindung. Die Console-Schritte stehen unter [Docker-Desktop erstellen](../a13n-service/computer-use.md#create-a-docker-desktop).

Wähle für Envd ohne Desktop ein zur Installation passendes offizielles `-slim`-Sandbox-Tag sowie `execution="envd_http"` und `desktop=false`. Die Verwaltungsinitialisierung und das Lesen der Zugangsdaten benötigen nur POSIX-Shell und grundlegende Hilfsprogramme. Native Docker-Dateioperationen benötigen zusätzlich Python im Container.

Baue für eine eigene Basis ein ausdrücklich kompatibles Wrapper-Image: Installiere eine passende Envd-Binärdatei und den gemeinsamen `a13n-sandbox-entrypoint`, richte den Session-Benutzer und den beschreibbaren Workspace ein und lege im Dockerfile den Wrapper und den Daemon-Befehl fest. Service startet das Image als Root mit dessen Entrypoint und Befehl; Envd muss bereits im Image installiert sein. Beachte Architektur und Userspace-Anforderungen der Binärdatei. Für glibc-Binärdateien brauchst du zum Beispiel einen glibc-Userspace. Desktop-Wrapper liefern zusätzlich den Desktop-Launcher und seine Abhängigkeiten.

Ein einbettender Host kann seinen eigenen Engine-Client zur Verfügung stellen:

```python
import docker
from a13n_harness.providers.environment.docker.runtime import DockerProviderRuntime, DockerSDKEngine

engine = DockerSDKEngine(docker.from_env())
runtime = DockerProviderRuntime(engine=engine)
# Construct and use Environment instances with this runtime, then:
# await engine.close()
```

Halte die gemeinsam genutzte Engine offen, bis alle Nutzer fertig sind, und schließe sie beim Herunterfahren des Hosts. Registry-Authentifizierung, Zugangsdaten-Helfer, Mirrors und Proxys nutzen die Docker-Client-Konfiguration.

Native Ausführung überschreibt den Image-Entrypoint, aktiviert Docker init und hält den Container zwischen Runs am Leben. Relative Tool-Pfade beginnen in `/workspace`. Absolute Pfade beziehen sich auf den Container; Harness ergänzt sein Mount-Präfix. Beim Schließen gibt die Ausführung lokale Beobachtungen frei und erhält den Container sowie Hintergrundprozesse. Re-entry nutzt den gespeicherten Container. Fehlt er nachweislich, ist eine explizite Verwaltungsentscheidung nötig. Wiederhole bei einem vorübergehenden Netzwerkfehler die Statusabfrage, bevor du das Ziel für gelöscht hältst.

Natives Docker bietet Dateioperationen, Shell, Prozesssteuerung und Ausgabebeobachtung. Ports und Computer Use erfordern `envd_http`. Die Änderung eines vorhandenen nativen Rezepts installiert keinen Daemon. Bei HTTP-EIP lässt das Schließen der Session den Desktop bestehen; Stopp und Neustart erhalten Dateien und bauen die grafische Sitzung neu auf. Siehe [Vertrag für das verwaltete Desktop-Image](../a13n-envd/sandbox.md#managed-docker-desktop-in-service) zu Start und Berechtigungen.

## Cloud-Provider

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#cloud-providers).

### Wiederverbindung und Lebenszyklus

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#reconnection-and-lifecycle).

### E2B-Laufzeit

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#e2b-runtime).

### E2B-Desktop vorbereiten

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#e2b-desktop-preparation).

### Daytona

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#daytona).

### Modal

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#modal).

### Vercel Sandbox

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#vercel-sandbox).

### Fly.io Sprites

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#flyio-sprites).

### boxd

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#boxd).

### kosa8

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#kosa8).

### Konfiguration für eingebettete Anwendungen

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#embedded-configuration).

### Cloud-Anbindung prüfen

Weiter zu [Einrichtung und Limits der Cloud-Provider](cloud-providers.md#cloud-validation).

## Provider-Katalog und Plugins

Unter [Provider-Katalog und Plugins](provider-plugins.md#provider-catalog-and-plugins) kannst du ein vertrauenswürdiges Plugin auswählen oder veröffentlichen.
