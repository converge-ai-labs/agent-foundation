---
title: Workspace-Bereitstellung konfigurieren
description: Stelle beim Erstellen eines Service-Workspace automatisch Standardvorlagen für Docker- oder Kubernetes-Sandboxes und vorkonfigurierte Ressourcen bereit.
---

Mit dieser Konfiguration legst du Standardressourcen für die Ausführung mit Local oder Docker in Workspaces an. Die automatische Bereitstellung läuft nur in der Rolle `all`. Wenn du Steuerungsebene und Worker getrennt betreibst, konfigurierst du die Ressourcen explizit. Richte vor der Docker-Bereitstellung den Zugriff auf die Docker Engine ein und prüfe nach dem Anlegen der Ressourcen eine tatsächlich gestartete Ausführungsumgebung.

## Workspace-Bereitstellung

Service legt Anbieter und Vorlagen für Local und Docker nur in der Rolle `all` automatisch an. In der allgemeinen Standardkonfiguration ist beides deaktiviert. Der mitgelieferte Compose-Stack mit Docker-Socket aktiviert Docker und lässt Local deaktiviert. Wenn du Steuerungsebene und Worker getrennt betreibst, konfigurierst du die Ausführungsressourcen explizit.

Gib dem Service-Prozess für die Docker-Initialisierung Zugriff auf die gewünschte Engine. Verwende dazu `environments.docker_host` oder die Docker-Umgebungsvariablen des Prozesses. Die Installation der CLI reicht für den Zugriff auf die Engine nicht aus. Aktiviere dann die Bereitstellung:

```toml
[provisioning.docker]
enabled = true
```

Die Standardvorlage verwendet das von Service geprüfte Sandbox-Image und `pull_policy = "if_missing"`. Beim Anlegen eines Workspace registriert Service den Standardanbieter und die Metadaten der Vorlage. Erst beim Start einer Umgebungsinstanz ruft Service bei Bedarf das Image ab und startet den Container. Spätere Änderungen an den Einstellungen überschreiben keine vorhandenen Vorlagen. Bearbeite vorhandene Vorlagen in Console oder über die API. Bereits angelegte Instanzen behalten ihr Image.

So verwendest du ein lokal gebautes Image in einem Repository-Checkout:

1. Führe im Stammverzeichnis des Repositorys `make image-sandbox` aus.
2. Speichere dort folgende Überschreibung als `compose.local.yaml`:

```yaml
services:
  service:
    environment:
      A13N_PROVISIONING__DOCKER: '{"enabled":true,"image":"a13n-sandbox:local","pull_policy":"never"}'
```

3. Starte den Stack mit beiden Dateien:

```sh
docker compose -f deploy/docker/compose/a13n-service.yaml -f compose.local.yaml up -d --wait
```

Wenn du Service direkt per TOML konfigurierst, setze dieselben Felder `image` und `pull_policy` in `[provisioning.docker]`. Verwende `if_missing` für Images aus einer Registry. Umgebungsvariablen überschreiben das gesamte JSON-Objekt. Die frühere Kurzform `A13N_DOCKER_ENVIRONMENT_IMAGE` wird nicht mehr ausgewertet.

Aktiviere Local nur in Entwicklungsumgebungen und gib ein absolutes Stammverzeichnis an:

```toml
[provisioning.local]
enabled = true
root = "/srv/a13n/environments"
```

Local führt Aufgaben direkt auf dem Worker-Host aus, ohne sie zu isolieren. Wenn du Local deaktivierst, bleiben die Verzeichnisse und Ressourcen erhalten. Für künftige Ausführungen steht Local dann nicht mehr zur Verfügung. Wenn du die automatische Docker-Bereitstellung deaktivierst, kannst du manuell konfigurierte Docker-Anbieter weiter verwenden. Unter [Workspace-Bereitstellung](environments.md#workspace-provisioning) findest du Details zu Wiederholungsversuchen und zur Zuständigkeit für Ressourcen.
