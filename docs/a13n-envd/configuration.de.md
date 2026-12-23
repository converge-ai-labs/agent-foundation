---
title: Daemon-Konfiguration und Transporte
sidebarTitle: Konfiguration und Transporte
description: Konfiguriere Envd-Transporte über Stdio, HTTP und Reverse-WebSocket, Standardwerte für Sessions, Befehlsfreigaben und Systemtelemetrie.
---

Lege beim Start von `a13n-envd` fest, wie sich der Daemon mit einem Host verbindet, welche Befehle er zulässt und unter welchem Betriebssystemkonto er läuft. Ein vorgefertigtes Container-Image mit Sandbox-Einstellungen findest du unter [Sandbox-Image](sandbox.md).

## Mit Service verbinden

Registriere einen Rechner in einem Service-Workspace mit einem API-Token mit `write`-Berechtigung, das in einer Datei mit Modus `0600` liegt:

```sh
a13n-envd connect-service https://control.example.com --host work \
  --workspace-id ws_example --api-token-file /private/path/api-token \
  --default-working-directory /path/to/project
```

Beim ersten Lauf registriert Envd den Rechner und speichert die gerätespezifischen Zugangsdaten unter `--state-dir` (Standard `~/.a13n-envd`). Rufe bei späteren Neustarts `a13n-envd connect-service work` ohne API-Token-Datei auf.

Falls die gespeicherten Zugangsdaten verloren gehen, erneuere sie über `POST /api/v1/client-environments/{id}/rotate-credential?workspace_id=…` (mit `If-Match`). Speichere das neue Token in einer privaten Datei und starte mit `--credential-file /private/path/device-token` neu.

## Mit Harness UI verbinden

Starte eine ausgehende Verbindung zu einem Harness-UI-Server:

```console
a13n-envd connect https://host.example.com --host work
```

1. Öffne die ausgegebene Freigabe-URL, melde dich an und bestätige den passenden Prüfcode.
2. Lass Envd weiterlaufen. Führe bei späteren Neustarts `a13n-envd connect work` aus.

Außer über Loopback (`http://127.0.0.1:8765`) ist HTTPS erforderlich. Verwende `--ca-file` für eine private CA, `--name` für den Anzeigenamen und `--default-working-directory` für den Standardpfad.

### Gespeicherte Instanzen und Hosts

Envd speichert seine Device-Identität und die Zugangsdaten pro Host unter `--state-dir` (`A13N_ENVD_STATE_DIR`, standardmäßig `~/.a13n-envd` unter Unix oder `%LOCALAPPDATA%/.a13n-envd` unter Windows).

Um einen Rechner mit zwei verschiedenen Hosts zu verbinden, starte je einen Prozess mit eigenem `--instance` und `--host`:

```console
a13n-envd connect https://personal.example.com --instance personal --host personal
a13n-envd connect https://team.example.com --instance team --host team
```

Bewahre das Zustandsverzeichnis über Neustarts hinweg auf und schütze es wie Zugangsdaten.

## Befehle freigeben

Envd erlaubt standardmäßig nur Dateioperationen. Aktiviere Full Control, wenn `/bin/sh` (Unix) oder PowerShell (Windows) unter dem Ausführungskonto verfügbar sein sollen:

```bash
A13N_ENVD_FULL_CONTROL=1 a13n-envd connect https://host.example.com
```

Alternativ lass `full_control` weg und setze `trusted_executable_roots` und `shell_profiles` explizit im Daemon-JSON:

```json
{
  "default_working_directory": "/absolute/path/to/workspace",
  "trusted_executable_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
  "shell_profiles": [
    {
      "profile_id": "sh",
      "display_name": "POSIX shell",
      "native_executable": "/bin/sh",
      "fixed_arguments": ["-c"],
      "executable_search_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
      "max_script_bytes": 1048576
    }
  ]
}
```

## Konfigurationsebenen

<span id="minimal-standalone-configuration"></span>

Envd führt fünf Ebenen zusammen; spätere Ebenen haben Vorrang. Objekte werden rekursiv zusammengeführt, Skalare und Arrays ersetzt:

1. Eingebaute Standardwerte
2. `--config /path/to/a13n-envd.json`
3. `A13N_ENVD_CONFIG_JSON`
4. Skalare `A13N_ENVD_*`-Umgebungsvariablen (z. B. `A13N_ENVD_FULL_CONTROL=true`, `A13N_ENVD_DEVICE_ID=...`, `A13N_ENVD_ALLOW_SUDO=false`)
5. Explizite CLI-Flags

## Transportprofile

Setze `A13N_ENVD_TRANSPORT` passend zu deinem Deployment:

| Profil              | Richtung                                 | Typische Verwendung                                 |
| ------------------- | ---------------------------------------- | --------------------------------------------------- |
| `stdio`             | Pipes des übergeordneten Prozesses       | Lokaler Daemon unter Kontrolle des Hosts (Standard) |
| `http`              | Host verbindet sich mit Envd             | Direkter HTTPS- oder Loopback-HTTP-Daemon           |
| `reverse_websocket` | Envd verbindet sich mit dem Host (`wss`) | Ausgehende Verbindung hinter NAT oder Firewall      |

Beispiel für einen Start mit Loopback-HTTP:

```bash
mkdir -p "$HOME/.a13n-envd-runtime" && chmod 700 "$HOME/.a13n-envd-runtime"
export A13N_ENVD_RUNTIME_DIR="$HOME/.a13n-envd-runtime"
export A13N_ENVD_DEVICE_ID=device-http-example
export A13N_ENVD_TRANSPORT=http
export A13N_ENVD_HTTP_BIND=127.0.0.1:8787
export A13N_ENVD_HTTP_CREDENTIAL_FILE=/private/envd-token
export A13N_ENVD_HTTP_PLAINTEXT_SCOPE=loopback
a13n-envd --default-working-directory /absolute/path/to/workspace
```

Entferne für HTTPS `A13N_ENVD_HTTP_PLAINTEXT_SCOPE` und setze `A13N_ENVD_HTTP_TLS_CERT_FILE` und `A13N_ENVD_HTTP_TLS_KEY_FILE`. Setze für `reverse_websocket` die Variablen `A13N_ENVD_REVERSE_WS_URL` und `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE`.

## Daemon-Lebensdauer und Neustarts

<span id="lifecycle-and-ownership"></span>

| Deployment                                                    | Befehl                          | Zuständig für den Neustart                     |
| ------------------------------------------------------------- | ------------------------------- | ---------------------------------------------- |
| Externer Dienstmanager oder `stdio` unter Kontrolle des Hosts | `a13n-envd daemon [options]`    | Dienstmanager oder Host                        |
| Eigenständiges HTTP- oder Reverse-WebSocket-Deployment        | `a13n-envd supervise [options]` | Eingebauter Supervisor (bis zu drei Neustarts) |

Ein Neustart erhält Device-ID, Workspace-Dateien und Zugangsdaten. Er beginnt eine neue Generation, in der Clients eine neue Session öffnen müssen.

### Automatischer Ruhezustand bei Remote-Arbeit

`connect` und `connect-service` verwenden standardmäßig `--keep-awake active`. Envd bittet das Betriebssystem, den automatischen Ruhezustand zu verhindern, bis alle Arbeiten beendet und seit der letzten Arbeitsanfrage fünf Minuten vergangen sind. Leerlaufverbindungen und Keepalives verlängern diese Zeit nicht. Lange Aufträge und verbundene Bildschirmstreams können auch bei unverändertem Bild den Akku belasten.

Mit `a13n-envd connect work --keep-awake off` bleibt das normale Energiesparverhalten erhalten. Eigenständige Daemons verwenden standardmäßig `off`. Aktiviere die Funktion mit `--keep-awake active`. Alternativ kannst du `A13N_ENVD_KEEP_AWAKE` oder das JSON-Feld `keep_awake` setzen.

Der Bildschirm kann sich weiterhin ausschalten oder sperren. Eine Sperre kann die Desktop-Steuerung unterbrechen. Manuelles Versetzen in den Ruhezustand, Zuklappen, niedriger Akkustand oder Systemrichtlinien können den Rechner in den Ruhezustand versetzen. Linux benötigt Unterstützung durch GNOME, KDE oder systemd-logind. Der verwaltete Linux-Broker überlässt die Energieverwaltung dem Betriebssystem.

## Native Identität und sudo

Unter Linux läuft Envd standardmäßig als der Benutzer, der ihn gestartet hat. Um von Root zu einem eingerichteten Konto ohne Root-Rechte zu wechseln, setze `execution.uid` und `execution.gid` (oder `A13N_ENVD_EXECUTION_UID` und `A13N_ENVD_EXECUTION_GID`).

> [!IMPORTANT]
> `execution.allow_sudo` ist standardmäßig `true`, soweit sudoers im Image es zulässt. Um unter Linux die Ausweitung von Rechten mit `no_new_privs` zu sperren, übergib `--allow-sudo false` oder setze `A13N_ENVD_ALLOW_SUDO=false`.

## Health-Probe und Monitoring

### Optionale Health-Probe

Aktiviere eine nicht authentifizierte HTTP-Liveness-Probe (`GET /healthz` oder `/ping`, liefert `200 ok`):

```bash
A13N_ENVD_HEALTH_ENABLED=true A13N_ENVD_HEALTH_BIND=127.0.0.1:8080 a13n-envd daemon
```

### Systeminformationen und Ressourcen-Monitoring

Envd kann CPU-, Arbeitsspeicher- und Datenträgermetriken von Host und Container erfassen und über Prometheus oder OpenTelemetry exportieren. Die Einrichtung steht unter [Monitoring und Metriken](monitoring.md).

## Feldreferenz für den eigenständigen Daemon

| JSON-Feld                                    | Standardwert/Zweck                                                                               |
| -------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| `device_id`                                  | Stabile Device-Identität (standardmäßig das Installationszustandsverzeichnis)                    |
| `default_working_directory`                  | Anfängliches Arbeitsverzeichnis der Session (standardmäßig das Startverzeichnis des Daemons)     |
| `directory_discovery`                        | `true` – erlaubt begrenztes Durchsuchen von Verzeichnissen vor dem Öffnen der Session            |
| `keep_awake`                                 | `off` / `active`                                                                                 |
| `idle_timeout_ms` / `max_lifetime_ms`        | Standard-Inaktivitätslimit (`3600000` ms) und maximale Lebensdauer der Session                   |
| `vm_startup_timeout_ms`                      | `120000` ms – Zeitbudget für den Start einer VM                                                  |
| `execution.uid`, `execution.gid`             | Optionale Linux-UID und -GID als Paar                                                            |
| `execution.allow_sudo`                       | `true` – setze unter Linux `false`, um `no_new_privs` durchzusetzen                              |
| `sandbox`                                    | `{"mode":"disabled"}`, Linux-`filesystem` oder `restricted` mit Verzeichnisfreigaben in `grants` |
| `egress`                                     | `{"mode":"inherit"}`, `deny` oder `controlled` (siehe [Session-Egress](egress.md))               |
| `full_control`                               | `false` – gibt die native Shell und geerbte Umgebungsvariablen frei                              |
| `computer_use`                               | `false` – Desktop-Steuerung auf Wunsch aktivieren (siehe [Computer Use](computer-use.md))        |
| `trusted_executable_roots`, `shell_profiles` | Explizite Befehls-Allowlist, wenn `full_control` auf `false` steht                               |
| `limits`                                     | Gleichzeitigkeit, Dateigröße und Spool-Limits pro Device und Session                             |
