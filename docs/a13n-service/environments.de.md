---
title: Ausführungsumgebungen
description: Stelle Docker-, Kubernetes-, E2B-, Daytona-, Modal-, Vercel- und Sprites-Sandboxes in Service bereit, erstelle Instanzen direkt oder aus Vorlagen, lege Leerlaufregeln fest und binde persistente Workspaces in Threads ein.
---

Gib einem Agenten eine Ausführungsumgebung, wenn er für eine Aufgabe Dateien, Shell-Befehle oder einen Desktop braucht.

Vier Bausteine greifen dabei ineinander:

| Baustein     | Was du konfigurierst                                                                               | Ergebnis                                                             |
| ------------ | -------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| Provider     | Eine Docker Engine, einen Kubernetes-Cluster oder ein Cloud-Konto                                  | Service kann dort Instanzen anlegen                                  |
| Vorlage      | Image, CPU und Arbeitsspeicher, Umgebungsvariablen und Regeln zum Stoppen und Löschen bei Leerlauf | Optionale, wiederverwendbare Konfiguration zum Anlegen von Instanzen |
| Instanz      | Eine laufende, gestoppte oder reservierte Sandbox                                                  | Enthält Workspace-Dateien, Prozesse und die wirksame Richtlinie      |
| Thread-Mount | Eine Instanz, einen Mount-Namen, ein Verzeichnis und Berechtigungen                                | Stellt die Instanz für Runs bereit                                   |

Du kannst verwaltete Instanzen direkt bei einem Provider oder aus einer gespeicherten Vorlage anlegen. Rechner, die du bereits selbst betreibst, kannst du über eine [ausgehende Envd-Verbindung](#connect-a-client-computer) oder [direkt per HTTP](#register-an-external-target) anbinden.

## Workspaces bereitstellen

Prüfe zuerst **Environments → Templates**, bevor du manuell etwas anlegst.

- **Docker-Compose-Schnellstart (mit Docker-Socket):** Legt automatisch einen **Docker**-Provider und eine **Linux Sandbox**-Vorlage mit Python, Node.js, Git und einem beschreibbaren `/workspace` an.
- **Entwicklung aus dem Quellcode (`make dev`):** Legt einen **Local**-Provider und eine **Local Workspace**-Vorlage unter `var/dev/environments` an. Die Ausführung erfolgt direkt und ohne Isolation als Betriebssystembenutzer von Service.

Eigene Standardwerte und lokal gebaute Images sind unter [Konfiguration der Workspace-Bereitstellung](workspace-provisioning.md#workspace-provisioning) beschrieben.

## Provider

Füge unter **Workspace settings → Providers → Environment** einen Provider für Ausführungsumgebungen hinzu. Dafür brauchst du die Workspace-Berechtigung `write`:

1. Wähle eine Runtime (Docker, E2B, Daytona, Modal, Vercel, Sprites, boxd, kosa8 oder Local) und gib die Zugangsdaten ein.
2. Speichere und lass den Provider aktiviert.
3. Klicke bei Docker auf **Test connection**, um den Zugriff auf die Docker Engine zu prüfen.

![Katalog der Sandbox- und Umgebungsprovider in der Console](../../.github/assets/console-sandbox-providers.webp)

Wähle für Cloudflare Containers **Cloudflare Containers**, gib deine Account-ID und dein API-Token ein und klicke auf **Deploy provider**.

- Die [Provider-Anleitung](../environments/providers.md) beschreibt die Einrichtung je Backend. Die [Konfigurationsreferenz](../environments/configuration-reference.md) erklärt die Felder der Instanzkonfiguration (`recipe`).
- API-Clients verwalten Provider unter `/api/v1/environment-providers` und lesen die Schemas mit `GET /api/v1/provider-types/environment`.
- Entfernte Docker Engines müssen laut [Richtlinie für ausgehende Anfragen](configuration.md#outbound-requests) des Deployments zulässig sein. Host-Bind-Mounts sind auf `environments.docker_mount_roots` beschränkt.

## Vorlagen

Erstelle eine Vorlage und weise sie einem Agenten zu:

1. Öffne **Environments → Templates → Create template** und vergib einen Namen, zum Beispiel **Python sandbox**.
2. Wähle einen Provider, lege CPU- und Arbeitsspeicherlimits sowie Leerlaufregeln fest und speichere.
3. Öffne deinen Agenten, aktiviere **Files** und **Shell**, wähle die Vorlage unter **Default environment template** und speichere.
4. Starte ein Gespräch und bitte den Agenten, `hello.txt` zu schreiben. Lass ihn die Datei in einer Folgenachricht erneut lesen, um die Persistenz zu prüfen.

Wenn ein Thread keinen `workspace`-Mount hat, reserviert Service eine Instanz anhand der `default_environment_template_id` des Agents (oder verwendet `default_environment_id` erneut) und bereitet sie beim ersten Zugriff vor.

Vorlage über die API erstellen:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environment-templates" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Python sandbox","provider_id":"eprov_...",
       "config":{"recipe":{"cpus":2,"memory_gb":4},
                 "stop_after_seconds":1800,"delete_after_seconds":604800}}'
```

Diese Konfiguration stoppt inaktive Instanzen nach 30 Minuten und löscht sie nach 7 Tagen. Setze einen Wert auf `null`, um den jeweiligen Timer zu deaktivieren. Änderungen an den Leerlaufregeln einer Vorlage gelten für Instanzen, die ihre Regeln von der Vorlage erben. Instanzen mit expliziter `idle_policy` behalten ihre eigenen Timer. Änderungen an der `recipe` einer Vorlage gelten für neue Instanzen.

### Standardwerte für Umgebungsvariablen

Hinterlege nicht vertrauliche Standardwerte für Befehle unter **Environment variables** der Vorlage (`config.recipe.environment`):

```json
{"environment":{"APP_MODE":"agent","TOOL_ENDPOINT":"https://tools.example.com"}}
```

Befehle übernehmen diese Werte; über die [Ausführungsrichtlinie](execution-options.md#execution-policy) kannst du sie pro Run überschreiben. Speichere Secrets als [Zugangsdaten für ausgehende Verbindungen](#https-credentials-in-commands). Vorlagenvariablen sind für lesbare Run-Konfiguration gedacht.

### Docker-Image-Versionen

Ohne `recipe.image` verwendet Service das geprüfte Image `ghcr.io/converge-ai-labs/a13n-sandbox`:

| Service-Build                                               | Standard-Tag |
| ----------------------------------------------------------- | ------------ |
| Stabil oder RC                                              | `0.12.1`     |
| Quellcode (`0.0.0`, auch mit lokalen Suffixen) oder `.devN` | `dev`        |

Lege ein anderes Image mit einem expliziten Tag oder Digest fest und steuere mit `pull_policy` (`if_missing` oder `never`), ob es heruntergeladen wird. Bestehende Instanzen behalten das aufgelöste Image, bis sie neu angelegt werden.

## Instanzen

Prüfe Instanzen unter **Environments → Instances** oder mit `GET /api/v1/environments`.

| Status                 | Bedeutung                                                                          |
| ---------------------- | ---------------------------------------------------------------------------------- |
| `reserved`             | Einem Thread zugewiesen; startet bei der ersten Nutzung                            |
| `creating`, `starting` | Wird bereitgestellt oder wieder gestartet                                          |
| `ready`                | Für Runs verfügbar                                                                 |
| `stopping`, `stopped`  | Pausiert; Dateien bleiben erhalten. Startet beim nächsten Run oder manuell erneut. |
| `deleting`, `deleted`  | Außer Betrieb; wähle eine andere Instanz                                           |

Meldet ein Provider für einen verwalteten `workspace`-Mount `environment_lost`, erstellt der nächste Run automatisch eine Ersatzinstanz mit derselben Vorlage oder der zuvor akzeptierten Instanzkonfiguration. Wenn deine Anwendung den ursprünglichen Datenträger braucht, setze in der Sitzung `"auto_recreate_lost_environment": false`.

### Eine verwaltete Ausführungsumgebung reservieren

Lege vorab eine Instanz an, wenn du sie prüfen oder in mehreren Threads nutzen willst. Du kannst eine vorhandene Vorlage verwenden oder einen Provider direkt konfigurieren.

#### Direkt ohne Vorlage erstellen

Öffne in der Console **Environments → Instances → Create environment → Configure directly**, wähle Runtime und Provider-Konto, lege Ressourcen und Leerlaufregeln fest und klicke auf **Create environment**. Aktiviere **Save as template**, um dieselbe Konfiguration als wiederverwendbare Vorlage zu speichern.

Über die API (erfordert die Provider-Berechtigung `write`):

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Shared workbench","provider_id":"eprov_...",
       "recipe":{"cpus":2,"memory_gb":4},
       "idle_policy":{"stop_after_seconds":1800,"delete_after_seconds":null}}'
```

Direkt konfigurierte Instanzen haben eigene Lebenszyklusregeln. Sind weder `idle_policy` noch `reclamation` angegeben, gelten für Kubernetes-Instanzen die Standardwerte von `reclamation`. Andere Provider verwenden standardmäßig `{"stop_after_seconds": 1800, "delete_after_seconds": null}`.

#### Aus einer Vorlage erstellen

Erstelle eine Instanz aus einer gespeicherten Vorlage. Dafür brauchst du die Provider-Berechtigung `run`. Lässt du `idle_policy` weg, übernimmt die Instanz die jeweils aktuellen Timer der Vorlage. Gib `idle_policy` an, um sie für diese Instanz zu überschreiben:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"template_id":"envtpl_...","name":"Shared data",
       "idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}'
```

Wähle bei einer E2B-Vorlage unter **Create environment** vorhandene Volumes aus oder übergib `"recipe_overrides":{"volume_mounts":{"/data":"project-123"}}` in der Anfrage. Jeder Schlüssel ist ein absoluter Pfad in der Sandbox. Lässt du die Überschreibung weg, übernimmt die Instanz die Mounts der Vorlage. Ein leeres Objekt entfernt sie. Automatisch erstellte Ersatzinstanzen übernehmen deine Auswahl. Wenn du nach dem Löschen einer Instanz weiter auf die Dateien zugreifen willst, binde dasselbe Volume in einer neuen Instanz ein. Im E2B-Konto muss die Funktion Volumes aktiviert sein.

Wähle bei einer Daytona-Vorlage unter **Create environment** ein vorhandenes Volume aus oder übergib bei der Erstellung folgendes Fragment. Verwende die ID eines einsatzbereiten Daytona-Volumes und einen absoluten Pfad innerhalb der Sandbox. Mit dem optionalen Feld `subpath` bindest du ein einzelnes Verzeichnis des Volumes ein. Ohne `volumes` übernimmt die Instanz die Mounts der Vorlage; mit `[]` entfernst du sie. Ersatzinstanzen übernehmen die Auswahl der Instanz. Binde nach dem Löschen der Sandbox dasselbe Volume mit demselben Unterpfad in eine neue Sandbox ein, um die Dateien wieder zu lesen.

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "volume_id": "<daytona-volume-id>",
        "mount_path": "/data",
        "subpath": "projects/a"
      }
    ]
  }
}
```

Wähle bei einer Modal-Vorlage vorhandene Volumes unter **Create environment** nach Namen aus oder übergib folgende Überschreibung. Der Provider löst die Namen in seiner konfigurierten Modal-Umgebung auf. `mount_path` ist das Verzeichnis in der Sandbox. Mit `sub_path` bindest du ein Verzeichnis innerhalb des Volumes ein; `read_only: true` macht den Zugriff schreibgeschützt. Ohne `volumes` übernimmt die Instanz die Mounts der Vorlage; mit `[]` entfernst du sie. Beim Wiederanlauf und beim automatischen Ersatz bleibt die Auswahl der Instanz erhalten. Binde nach dem Löschen dasselbe Volume und Unterverzeichnis in die nächste Instanz ein, um die gespeicherten Dateien zu lesen.

```json
{
  "recipe_overrides": {
    "volumes": [
      { "volume_name": "project-files", "mount_path": "/data", "sub_path": "/projects/a" }
    ]
  }
}
```

Wähle bei einer boxd-Vorlage unter **Create environment** einen vorhandenen Datenträger anhand seiner ID aus oder übergib folgende Überschreibung. Verwende einen freien Datenträger in der Region des Providers. Jeder Datenträger kann jeweils nur an einen Rechner angeschlossen sein. Beim Stoppen des Rechners bleibt der Datenträger angeschlossen. Wenn du den Rechner löschst, binde denselben Datenträger in eine neue Instanz ein, um seine Dateien zu lesen. Ohne `volumes` übernimmt die Instanz die Mounts der Vorlage; mit `[]` entfernst du sie. Bei Vorlagen mit `from_snapshot` lassen sich beim Erstellen keine Datenträger anschließen.

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "disk_id": "<boxd-disk-id>",
        "mount_path": "/home/boxd/data",
        "read_only": false
      }
    ]
  }
}
```

### Starten, stoppen, aktualisieren und löschen

<span id="stop-rename-and-delete"></span>

Sende den aktuellen ETag der Ausführungsumgebung in `If-Match`. Dafür brauchst du `write`:

| Operation                                                                                                       | Wirkung                                                                                               |
| --------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `PATCH /api/v1/environments/{id}` mit `{"name":"New name"}`                                                     | Instanz umbenennen                                                                                    |
| `PATCH /api/v1/environments/{id}` mit `{"idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}` | Instanzspezifische Leerlauf-Timer setzen (`null` deaktiviert den jeweiligen Timer)                    |
| `PATCH /api/v1/environments/{id}` mit `{"idle_policy":null}`                                                    | Bei einer Instanz aus einer Vorlage wieder die jeweils aktuellen Einstellungen der Vorlage übernehmen |
| `PATCH /api/v1/environments/{id}` mit `{"reclamation":{...}}`                                                   | Reclamation-Timer einer bereiten oder gestoppten Instanz mit entsprechender Richtlinie aktualisieren  |
| `POST /api/v1/environments/{id}/start`                                                                          | Gestoppte verwaltete Instanz wieder starten, ohne einen Run zu starten                                |
| `POST /api/v1/environments/{id}/stop`                                                                           | Unterstützte verwaltete Instanz stoppen und ihre Dateien behalten                                     |
| `DELETE /api/v1/environments/{id}`                                                                              | Verwaltete Instanz löschen oder externe Registrierung entfernen                                       |

Schließe aktive Runs ab und entferne Thread-Mounts, bevor du eine Instanz löschst. In der Console verwaltest du die Leerlaufregeln unter **Environments → Instances → Details → Effective retention policy**. **Start**, **Stop** und **Delete** findest du im Zeilen- oder Panel-Menü.

## Ausführungsumgebungen in einen Thread einbinden

Binde eine bestehende Instanz mit dem ETag **des Threads** ein:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d "{\"name\":\"data\",\"environment_id\":\"$ENVIRONMENT\"}"
```

- `workspace` wird unter `/workspace` eingebunden. Benannte Mounts wie `data` landen unter `/mnt/data`.
- Entferne einen Mount mit `DELETE /api/v1/threads/{thread_id}/environments/{name}`.
- Standardmäßig (`lazy_environment: true`) bereitet Service reservierte oder gestoppte Mounts bei der ersten Nutzung vor. Übergib `{"options":{"overrides":{"lazy_environment":false}}}`, um alle Mounts vor der Ausführung vorzubereiten.
- Forks teilen sich die Mounts, solange `fresh_environments` nicht gesetzt ist. Asynchrone [Sub-Agenten](agent-configuration.md#subagents) folgen der Umgebungsrichtlinie ihrer Verbindung zum übergeordneten Agenten.

### Eine Instanz mit einem Projektverzeichnis wiederverwenden

Wähle in der Console **Reuse existing** (neuer Chat) oder **Environments and memory → Add environment** (bestehender Chat) und setze optional **Working directory** (in der API `working_directory`). Relative Pfade und Shell-Befehle gehen von diesem Verzeichnis aus. Mehrere Threads können eine Instanz mit unterschiedlichen Verzeichnissen verwenden. Sie teilen sich dabei denselben Prozess- und Dateisystemraum des Betriebssystems.

## Ausführungsumgebung für einen einzelnen Run auswählen

Mit `options.environment` überschreibst du den primären `workspace`-Mount für einen einzelnen Run. Die für den Thread gespeicherten Mounts bleiben unverändert:

```json
{"mode":"fresh","template_id":"envtpl_..."}
```

```json
{"mode":"existing","environment_id":"env_..."}
```

Übergib `{"mode":"none"}` oder wähle **No primary environment**, um für diesen Run `workspace` auszulassen. Benannte Mounts bleiben verfügbar.

## Einen eigenen Rechner anbinden

### Einen Client-Rechner anbinden

Nutze eine ausgehende Envd-Verbindung, wenn dein Rechner Control über HTTPS/WSS erreicht und die Service-Worker keine direkte Verbindung zu deinem Rechner aufbauen können.

**Über die Console (empfohlen):** Öffne **Environments → Instances → Connect my computer**, installiere den [macOS-Launcher](../a13n-envd/installation.md#connect-this-computer-from-console) oder führe den angezeigten Terminalbefehl aus. Gib den Bestätigungscode ein und genehmige die Verbindung.

**Über CLI oder API:** Führe `a13n-envd connect-service` aus (siehe [Mit Service verbinden](../a13n-envd/configuration.md#connect-to-service)) oder registriere den Rechner vorab mit `POST /api/v1/client-environments?workspace_id=…`:

```json
{
  "device_id": "dev-example",
  "name": "Laptop",
  "default_working_directory": "/Users/example/project",
  "permission_ceiling": {"operations": ["environment.file.list", "environment.file.read_text"]}
}
```

Speichere das zurückgegebene `token` in einer privaten Datei mit Modus `0600` und starte Envd mit `A13N_ENVD_TRANSPORT=reverse_websocket`, `A13N_ENVD_REVERSE_WS_URL` und `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE`. Benutzer mit der Workspace-Berechtigung `run` können den verbundenen Rechner auswählen. Drücke im Envd-Terminal `Ctrl+C`, um die Verbindung zu trennen.

### Ein externes Ziel registrieren

Wenn Service-Worker deinen Rechner direkt über HTTPS oder über Loopback-HTTP erreichen können:

1. Starte einen [HTTP-Envd-Daemon](../environments/remote-envd.md#connect-to-an-existing-http-daemon) mit einer stabilen Geräte-ID und einem Token.
2. Erlaube den Endpunkt in der [Richtlinie für ausgehende Anfragen](configuration.md#outbound-requests).
3. Registriere ihn mit der Workspace-Berechtigung `write`:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"endpoint":"https://build-box.example.com:8443","token":"YOUR_ENVD_TOKEN","name":"Build box"}'
```

Externe HTTP-Ziele sind nur für die registrierende Identität verfügbar. Wechsle das Token oder den Endpunkt mit `PATCH /api/v1/environments/{id}` und `If-Match`.

## Erweiterte Optionen

### Kubernetes-Sandboxes

Kubernetes führt jede Instanz als Pod aus. Envd läuft darin im dafür vorgesehenen Container.

1. Lass den Betreiber `environments.kubernetes_clusters` konfigurieren oder nutze die optionale Helm-Konfiguration unter [Kubernetes-Konfiguration für Betreiber](configuration.md#kubernetes-environments).
2. Lege unter **Workspace settings → Providers → Environment** einen Kubernetes-Provider an, wähle Cluster-Profil und Namespace und klicke auf **Check connection**.
3. Baue ein passendes `a13n-sandbox`-Image und lade es in eine Registry hoch oder mit `kind load` direkt in den Cluster:

```sh
make image-sandbox SANDBOX_IMAGE=a13n-sandbox:local
kind load docker-image a13n-sandbox:local --name my-cluster
```

4. Erstelle eine Vorlage in der Console oder über `config` in der API:

```json
{
  "recipe": {
    "execution_container": "envd",
    "envd_launcher": "non_root",
    "connection": "direct",
    "pod_template": {
      "spec": {
        "restartPolicy": "Never",
        "containers": [{"name": "envd", "image": "a13n-sandbox:local"}]
      }
    }
  },
  "reclamation": {
    "idle_delete_seconds": 1800,
    "preparation_seconds": 600,
    "failed_retention_seconds": 3600
  }
}
```

- **Startmodus (`envd_launcher`):** `non_root` (Standard) erfüllt Restricted Pod Security (UID/GID 1000, ausgehender Netzwerkzugriff per `inherit`, weder Desktop noch `sudo`). `root` erfordert einen Namespace, der Root-Container zulässt.
- **Verbindung:** `direct` verbindet direkt mit der Pod-IP. `port_forward` verwendet `kubectl` für die lokale Fehlersuche.
- **Speicher und Diagnose:** Binde persistente Volumes mit `recipe.storage` ein. Prüfe Pod-Ereignisse und Logs mit `GET /api/v1/environments/{id}/kubernetes/diagnostics` und `/kubernetes/logs`. Verschiebe bei Bedarf das Löschen im Leerlauf mit `PUT /api/v1/environments/{id}/debug-hold`.

### Ausgehender WebSocket für verwaltete Sandboxes

Setze `execution: "envd_ws"` in einer Vorlage für Docker, E2B, Daytona, Modal, Sprites oder Vercel. Envd baut dann aus der Sandbox eine ausgehende Verbindung zu Control auf, ohne einen eingehenden HTTP-Port freizugeben. Konfiguriere `server.public_url` als HTTPS-Origin, die aus der Sandbox erreichbar ist, und aktiviere die WebSocket-Weiterleitung. Die eigenständige Desktop-Vorschau der Console erfordert `envd_http`.

### Envd installieren und aktualisieren

Verwaltete Instanzkonfigurationen unterstützen `envd_management`:

| Wert           | Zuständigkeit                                                                                                                 |
| -------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `managed`      | Service installiert die festgeschriebene Envd-Version und startet Envd beim Erstellen, Wiederaufnehmen oder Aktualisieren neu |
| `preinstalled` | Du stellst Envd und den Startbefehl bereit; Service prüft die Betriebsbereitschaft                                            |

Für die automatische Vorbereitung und offizielle Docker-Images gilt standardmäßig `managed`; für eigene Images, Vorlagen und Snapshots gilt `preinstalled`. Das Upgrade einer verwalteten Instanz beendet aktive Envd-Sessions und -Prozesse. Schlägt das Upgrade fehl, verwende **Retry preparation** (`POST /api/v1/environments/{id}/retry-creation`).

### HTTPS-Zugangsdaten in Befehlen

Wenn du Secrets in HTTPS-Anfragen einfügen willst, ohne die echten Tokens über Umgebungsvariablen offenzulegen, lege [Zugangsdaten für ausgehende Verbindungen](resources.md#egress-credentials) im Workspace an und referenziere sie in der Sitzungskonfiguration:

```json
{
  "egress_mode": "controlled",
  "egress": {
    "destinations": { "mode": "allowlist", "hosts": ["api.github.com"] },
    "secrets": [
      {
        "env": "GH_TOKEN",
        "credential_id": "ecred_your_credential_id",
        "inject_hosts": ["api.github.com"]
      }
    ]
  }
}
```

Binde diese Richtlinie über `default_session_configuration` am Agent, ein Thread-Binding (`PUT /api/v1/threads/{thread_id}/session-bindings/{environment_id}/{name}`) oder `options.environment.session_configuration` ein. Envd stellt in `$GH_TOKEN` einen Platzhalter bereit und ersetzt ihn ausschließlich in HTTPS-Headern für Ziele aus `inject_hosts` durch das echte Secret.

### Envd-Einstellungen

Jede Vorlage hat ein Panel **Envd settings** (in der API `recipe.envd`). Dort stellst du Limits für parallele Vorgänge pro Gerät und Session, Datei- und Ausgabegrößen sowie Session-Timeouts ein:

```json
{
  "envd": {
    "limits": {
      "max_concurrent_file_transfers": 32
    },
    "idle_timeout_ms": 3600000
  }
}
```

Die Einstellungen werden beim Erstellen der Instanz festgeschrieben. Lege eine neue Instanz an, um Änderungen an der Vorlage zu übernehmen.

## Computer Use

<span id="create-a-docker-desktop"></span> <span id="automatic-vercel-desktops"></span> <span id="enable-observation-and-interaction"></span> <span id="computer-coordinate-mode"></span> <span id="desktop-access-prerequisites"></span> <span id="get-and-return-desktop-control"></span> <span id="upgrade-desktop-control"></span> <span id="automatic-sprites-desktops"></span>

- [Mit einem Desktop arbeiten](computer-use.md)

### Dateien in einem Thread-Mount lesen und bearbeiten

Clients können `POST /api/v1/threads/{thread_id}/environments/{mount_name}/files` mit der Workspace-Berechtigung `run` aufrufen. Gib bei jeder Anfrage die erwartete `environment_id` an. Pfade sind relativ zum eingebundenen Arbeitsverzeichnis. Sende beispielsweise `{"action":"list","environment_id":"env_example","path":""}`, um das Stammverzeichnis anzuzeigen. Die Verzeichnisliste enthält reguläre Dateien und Verzeichnisse und liefert einen Offset für die nächste Seite zurück.

Speichere das zurückgegebene `binding` beim Projekt und sende es bei späteren Aufrufen mit. `read` liefert den Inhalt, den absoluten Pfad auf dem Gerät und eine SHA-256-Revision. Mit `locate` rufst du nur den Pfad ab. Für `read` kannst du UTF-8 oder bei binären Ressourcen Base64 als Kodierung wählen. Um eine UTF-8-Datei zu ersetzen, sende `write` mit Binding, Revision und neuem Inhalt. Dateien dürfen maximal 16 MiB groß sein.

- **HTTP 409** (`conflict` mit `error.details.reason` gleich `save_in_progress`) bedeutet, dass für dieselbe Ausführungsumgebung und denselben absoluten Pfad bereits ein Speichervorgang läuft. Service weist die Anfrage sofort ab, ohne sie in eine Warteschlange einzureihen. Versuche es erneut, sobald der andere Speichervorgang abgeschlossen ist.
- **HTTP 412** (`precondition_failed`) bedeutet, dass sich die Datei seit dem Lesen geändert hat. Lies die aktuelle Datei, gleiche deine Änderungen mit ihr ab und sende die neue Revision mit dem aktualisierten Inhalt.

Externe Tools können zwischen der Revisionsprüfung und dem atomaren Ersetzen durch Envd weiterhin unabhängig schreiben.

Der Endpunkt öffnet eine kurzlebige Envd-Session, die auf das Mount-Verzeichnis beschränkt ist und keine Befehle ausführen kann. Er setzt ein bereites Envd-Ziel per HTTP oder Reverse WebSocket sowie die Dateiberechtigungen des Mounts voraus. Rein native Provider und Mounts mit eigenen Session-Richtlinien, etwa VM-Isolation, werden abgelehnt. Der Endpunkt startet weder eine Instanz noch einen Modell-Run.

### Ohne Thread auf ein gekoppeltes Gerät zugreifen

Der Inhaber der Geräteregistrierung kann `POST /api/v1/environments/{environment_id}/files` mit der Berechtigung `run` im Workspace der Registrierung aufrufen. Für `list`, `locate`, `read` und `write` gelten dieselben Anfrage-Bodys und Antworten wie für Thread-Dateien. Die `environment_id` im Body muss mit der in der URL übereinstimmen. Pfade beginnen im registrierten Standardarbeitsverzeichnis. Verwende für Schreibzugriffe das Binding und die Revision aus diesem Endpunkt. Die Werte aus einem Thread-Mount gelten hier nicht. Beim Wechsel der Zugangsdaten wird das Binding ungültig. Liste das Verzeichnis erneut auf oder lies die Datei erneut, um ein neues Binding abzurufen.

Das Gerät muss bereit und mit seinen eigenen Zugangsdaten verbunden sein. Service prüft jede Operation gegen die registrierte Obergrenze für Berechtigungen und die gegebenenfalls deklarierten Fähigkeiten. Jede Anfrage öffnet eine Envd-Session ohne Befehlsausführung, beschränkt auf dieses Verzeichnis. Nur `write` erhält Schreibzugriff; alle anderen Aktionen sind schreibgeschützt. Dabei wird weder ein Thread noch ein Mount oder Run angelegt.
