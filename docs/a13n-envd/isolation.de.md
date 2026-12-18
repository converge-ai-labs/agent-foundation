---
title: Ausführungsgrenzen und Fehlerdiagnose
sidebarTitle: Ausführungsgrenzen
description: Erfahre, wie Envd Linux-Namespaces und Landlock, macOS Seatbelt, Windows MXC und VM-Isolation durchsetzt, und prüfe die Startbedingungen.
---

Wähle vor dem Envd-Start das Ausführungskonto, die Standardwerte und die Berechtigungen des Deployments. Jede Session wählt innerhalb dieses Rahmens über `session.open.configuration` ihre Sandbox, ihren Netzwerkmodus und die verfügbaren Befehle. Befehle, Dateioperationen und Übertragungen verwenden die effektiven Session-Freigaben. Die Verzeichniserkennung des Devices verwendet die Freigaben beim Start. Der Host verwaltet das äußere Konto, den Container oder die VM. Envd bereitet die Session-Worker vor und räumt sie anschließend auf.

## Isolationsverhalten

Wähle zunächst die Sicht auf das Dateisystem:

- **Deaktivierte Sandbox:** Es gelten die nativen Rechte des Ausführungskontos. Standardmäßig ist das das Konto des Launchers, auch wenn es Root ist. Das Netzwerk wird geerbt.
- **Dateisystem-Sandbox** (`filesystem`, nur Linux): Landlock begrenzt ohne bubblewrap den Zugriff auf Dateiinhalte. Metadatenoperationen richten sich weiterhin nach den Rechten des Kontos.
- **Eingeschränkte Sandbox:** Sie stellt feste Verzeichnisfreigaben, eine minimale schreibgeschützte Systemsicht und private beschreibbare HOME-, TMP- und Zustandsverzeichnisse bereit. Unter Windows ermöglicht `sandbox.full_disk_read: true` zusätzlich breiten Lesezugriff auf Datenträger.

Wähle unabhängig davon geerbten, gesperrten oder [kontrollierten Egress](egress.md) in einer der unten unterstützten Plattformkombinationen. Das Arbeitsverzeichnis legt Standardpfade in dieser Sicht fest. Freigaben und Netzwerkregeln bleiben dadurch unverändert. Sessions teilen freigegebene Dateien. Setze daher Workloads, die einander nicht vertrauen, in getrennten äußeren Deployments ein.

Der Device-Deskriptor meldet die Startkonfiguration. Der Session-Deskriptor enthält die vorbereitete effektive `boundary`, das Backend, den Hash der Richtlinie ohne Geheimnisse und die Ausführungsfunktionen. Prüfe als Host deine äußere Deployment-Grenze. Öffne eine neue Session, um eine andere zulässige Grenze auszuwählen. Willst du die Berechtigungen des Deployments ändern, starte den Daemon neu. Befehle können die Grenze nicht überschreiben. Nicht unterstützte Kombinationen scheitern bei der Vorbereitung, ohne auf einen schwächeren Modus auszuweichen.

### Beispiel für eine eingeschränkte Sandbox

Dieses Beispiel erteilt Befehlen Lese- und Schreibzugriff auf `/workspace`, nur Lesezugriff auf `/reference` und keine externe Netzwerkroute.

1. Lege auf dem Device `/workspace` und `/reference` an.
2. Speichere die folgende JSON-Konfiguration für den Daemon.
3. Starte Envd mit der Datei wie in der [Konfigurationsanleitung](configuration.md#minimal-standalone-configuration) beschrieben. Öffne dann eine Session in `/workspace`.

```json
{
  "full_control": true,
  "default_working_directory": "/workspace",
  "sandbox": {
    "mode": "restricted",
    "grants": [
      {"path": "/workspace", "access": "read_write"},
      {"path": "/reference", "access": "read_only"}
    ]
  },
  "egress": {"mode": "deny"}
}
```

Verwende für Freigaben vorhandene absolute Verzeichnispfade, die sich nicht überschneiden. Eine neue Session kann die Deployment-Freigaben weiter einschränken. Zum Ändern der Deployment-Freigaben musst du den Daemon neu starten. Eine leere Freigabeliste ist gültig, wenn das gewählte Arbeitsverzeichnis in der resultierenden Sicht zugänglich ist.

| Plattform | Eingeschränkte Sandbox                                                                                                 | Netzwerk                                                                                                                                                                                                                          |
| --------- | ---------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Linux     | bubblewrap, private Prozess- und Dateisystemsicht, Abwerfen von Capabilities und Sperre für die Ausweitung von Rechten | In der eingeschränkten Sandbox funktionieren Vererbung und Sperre ohne Root, wenn User-Namespaces nutzbar sind. Eine Netzwerksperre ohne Sandbox sowie kontrollierter Egress benötigen das privilegierte Backend (Root-Launcher). |
| macOS     | Seatbelt über `sandbox-exec`, Regeln für kanonische Pfade und vererbte Prozessbeschränkungen                           | Vererbung oder Sperre; kontrollierter Egress wird nicht unterstützt.                                                                                                                                                              |

Halte die Freigabepfade unter macOS stabil, solange Worker laufen. Seatbelt erlaubt übergeordnete Metadaten für die Pfadauflösung und Lesezugriffe auf das Root-Verzeichnis für den nativen Start. Dateiinhalte ohne Freigabe bleiben gesperrt. Linux-Mount-/PID-Namespaces und `no_new_privs` stehen hier nicht zur Verfügung; deshalb ist `privilege_gain_blocked` falsch. Linux bindet geprüfte Verzeichnis-Handles.

### Linux-Dateisystemmodus ohne bubblewrap

Verwende `sandbox.mode: filesystem`, wenn der äußere Container oder die VM bereits für Isolation sorgt und du Verzeichnisse pro Session beschränken willst. Ändere im Beispiel den Sandbox-Modus zu `filesystem` und den Netzwerkmodus zu `inherit`. Dann gelten dieselben `grants[].path`- und `grants[].access`-Werte für Datei-APIs und Befehle einschließlich ihrer Kindprozesse. `disabled` nutzt weiterhin native Kontoberechtigungen.

Das Ziel muss **Landlock ABI 3 oder neuer** unterstützen und die Erstellung und Installation von Regelsätzen erlauben. Envd prüft diese Operationen in jedem Worker vor der Annahme von Anfragen. Dafür testet Envd die tatsächlichen Funktionen, unabhängig von Provider-Name, Kernel-Version oder erfolgreicher ABI-Abfrage. Nicht unterstützte Ziele lehnen das Öffnen der Session ab. Eine erfolgreiche Session meldet `boundary.backend: linux_landlock` und `boundary.landlock_abi`.

`read_only` schützt Dateiinhalte vor Änderungen und Kürzungen und verhindert das Hinzufügen oder Entfernen von Verzeichniseinträgen. **`chmod`, `chown`, Änderungen an Zeitstempeln oder xattrs und das Lesen von Dateimetadaten bleiben nach den Kontoberechtigungen möglich**, auch außerhalb der Freigaben. Wähle den eingeschränkten Modus für die strengere Dateisystemgrenze. Gegenseitig nicht vertrauenswürdige Mandanten benötigen in beiden Modi die Isolation des äußeren Deployments.

Systemprogramme und -bibliotheken, ausgewählte Systemkonfigurationsdateien, grundlegende Geräte und private beschreibbare HOME-, TMPDIR- und Zustandsverzeichnisse werden separat bereitgestellt. Andere Toolchain-Pfade benötigen explizite Freigaben. Der Dateisystemmodus verwendet das vorhandene Root-Dateisystem. Er blockiert die Ausweitung von Rechten auch mit `allow_sudo: true`. Geerbtes Netzwerk funktioniert ohne Root, bubblewrap oder User-Namespaces; gesperrtes und kontrolliertes Netzwerk brauchen weiterhin die [verwalteten Linux-Funktionen](egress.md). Computer Use und verschachtelte native Sandboxes in einer Envd-verwalteten VM werden nicht unterstützt.

Halte Envd-Konfiguration, Transport-Zugangsdaten und Broker-Zustand außerhalb der bereitgestellten Systemverzeichnisse. Lege keine Hardlinks auf geschützte Bootstrap-Dateien an. Envd lehnt solche Verzeichnisstrukturen ab, weil Landlock einzelne geschützte Dateien nicht aus einer breiteren Laufzeitfreigabe ausnehmen kann.

Prüfe einen Quellcode-Build auf dem Ziel-Linux-Host:

```bash
cargo build -p a13n-envd --no-default-features --locked
python3 crates/a13n-envd/tests/landlock_linux.py target/debug/a13n-envd
```

Der Test setzt funktionierendes Landlock voraus. Er prüft Datei-APIs, Befehle, Vererbung an Kindprozesse, Kürzen schreibgeschützter Dateien, Verzeichnisfreigaben, Startablehnung, Metadatenverhalten und Bereinigung. Bei Ausführung als Root prüft er auch einen Launcher ohne Root-Rechte.

### Natives Windows-MXC

Die eingeschränkte Windows-Sandbox nutzt als experimentelles Backend die Process Security Environment von Microsoft eXecution Container (MXC), ausgewiesen als `windows_mxc`. Sie unterstützt geerbtes und gesperrtes Netzwerk. Envd prüft native Erstellung, Vorbereitung der Startinformationen und Schließen mit den gewählten Netzwerk-Capabilities und der Peer-Richtlinie. Führe diese Prüfung auf dem Zielhost aus, um aktives Windows-PSEC zu bestätigen. WSL nutzt das Linux-Backend.

Die Standardsicht enthält die schreibgeschützten Windows- und Program-Files-Verzeichnisse, die Envd-Binärdatei und private beschreibbare HOME-, USERPROFILE-, TEMP- und Zustandsverzeichnisse. Aktiviere mit `sandbox.full_disk_read: true` einen breiteren Lesezugriff. Schreibzugriffe bleiben auf Lese-/Schreibfreigaben und den privaten Worker-Zustand beschränkt. Befehle können jedoch Host-Konfiguration und Zugangsdaten auf Datenträgern lesen, wenn das Konto darauf Zugriff hat. Wähle diese Option nur für beabsichtigten Lesezugriff. Envd sperrt weiterhin seine eigene Bootstrap-Konfiguration, Transport-Zugangsdaten und das Broker-Laufzeitverzeichnis.

Breiter Lesezugriff ist unter Windows in Envd standardmäßig deaktiviert und in Harness UI aktiviert. Linux und macOS lehnen die Option ab. Eingebundene Netzlaufwerke sind ausgenommen. Die Lesesicht auf die Volume-Wurzeln wird beim Worker-Start festgelegt. Öffne eine neue Session, um neu eingehängte lokale Volumes oder Einträge auf oberster Ebene aufzunehmen. Für vorhandene freigegebene Verzeichnisse gelten weiter ihre normalen Zugriffsregeln.

Halte die übergeordneten Pfade der Freigaben stabil. Envd behält geprüfte Freigabe-Handles für die Laufzeit des Workers ohne Freigabe zum Löschen. PowerShell startet auf einem privaten Desktop mit schreibgeschütztem Registry-Zugriff, ohne ACL-Änderungen oder Rechteausweitung. Der Deskriptor meldet `privilege_gain_blocked: false`. MXC bietet keine mit `no_new_privs` unter Linux vergleichbare Garantie.

Validiere die Build-Werkzeuge, die du auf dem Zielhost einsetzt. Die native Abnahmesuite prüft PowerShell, Git und Python mit breitem Lesezugriff. `fs.realpathSync.native` aus Node.js 24.21 kann unter MXC mit `EPERM` scheitern.

Installiere für die Abnahme eines Quellcode-Checkouts Rust, Python, uv, Git und PowerShell auf einem nativen Windows-Host. Führe diese Befehle im Repository-Stammverzeichnis aus:

```powershell
cargo build -p a13n-envd --locked
cargo test -p a13n-envd native_mxc_probe --locked -- --ignored --nocapture
uv sync --locked --all-packages
$env:A13N_ENVD_TEST_BINARY = (Resolve-Path target/debug/a13n-envd.exe).Path
uv run --no-sync pytest packages/a13n-harness-ui/tests/test_windows_sandbox.py -v
```

Die nativen Prüfungen testen Netzwerkvererbung und -sperre, IPv4-Loopback, IPv6-Loopback sofern verfügbar und die Verweigerung von nicht freigegebenen Dateilesezugriffen. Die UI-Suite prüft Bereitschaft, breite Lesezugriffe mit begrenzten Schreibzugriffen, geschützte Broker-Dateien, Rechte für Projects und Thread-Dateien, Dateioperationen sowie die Bereinigung von Sessions und Prozessen. Sie deckt auch die Begrenzung von Junctions, Löschen ohne Linkverfolgung, private Umgebungen, Broker-Ausfall während eines Befehls und ausgetauschte Freigaben ab. Wählst du die Binärdatei explizit aus, führt fehlende MXC-Unterstützung zu einem Testfehler.

Teste auf dem Windows-Zielbuild auch den Abbruch beim Öffnen einer Session. Die Kernel-Bereinigung lässt sich nur auf dem Zielsystem prüfen, nicht durch Cross-Compilation. Bis zur Bestätigung der Bereinigung bleiben Worker-Zustand und Kapazitätsbelegung aktiver Prozesse bis zum Device-Neustart erhalten.

### Native Prozessverwaltung

| Plattform | Prozesslebenszyklus                                                                                                                |
| --------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| POSIX     | Verwaltete Prozessgruppen, zeitlich begrenztes Beenden und getrennte Aufbewahrung von stdout und stderr                            |
| Windows   | Suspendierter Prozessstart in einem verwalteten Job; Bereinigung von Kindprozessen bei Ende, Kill, Timeout oder Ausfall des Owners |

Wähle Prozesssteuerungen anhand der gemeldeten Ausführungsfunktionen. Erzwungenes Beenden und reguläre Signale sind getrennte Funktionen. Ein Windows-Job verwaltet die Prozessbereinigung. Datei- und Netzwerkbeschränkungen stammen aus der gewählten Sandbox und Egress-Richtlinie. Übergib exakte Namen für ausführbare Dateien, unter Windows einschließlich `.exe`, und konfiguriere Profile für die gewählte Shell. Die Befehlsebene unterstützt weder PTY noch ConPTY.

Adressiere Dateien im Namensraum des Devices: unter POSIX etwa `/work/file`, unter Windows `/C:/work/file` oder `/UNC/server/share/file`. Unter Windows listet `/` zur Verzeichniserkennung die Volumes auf. Wähle ein tatsächliches Verzeichnis als Arbeitsverzeichnis für Befehle.

Bei deaktivierter Sandbox folgen Dateisystemrechte, Links und natives sudo dem Ausführungskonto und der vorhandenen sudoers-Konfiguration. Eingeschränkte Worker erzwingen die plattformspezifischen Freigaben für jeden Pfad. Kontrollierte Linux-Worker nutzen außerdem private Namespaces.

## In diesem Repository prüfen

Führe in einem Quellcode-Checkout mit installierten Entwicklungsabhängigkeiten des Repositorys Folgendes aus:

```bash
make local-envd-test
make eip-test

# Native macOS worker/grants/network/lifecycle integration:
cargo test -p a13n-envd --test sandbox_macos -- --nocapture
```

Die Prüfungen decken den Daemonbetrieb, Device-/Session-Framing, Ressourcenlebenszyklus, Bereinigung, Übertragungen und Provider-Integration ab. Führe plattformspezifische Tests auf dem jeweiligen nativen Betriebssystem aus. Prüfe die äußere Sandbox-Richtlinie des Deployments separat.

## Fehlerbehebung

Beginne beim typisierten Fehler der betroffenen Session und prüfe dann die passende Einstellung:

- **Ausführbare Datei nicht gefunden:** Wähle einen absoluten Pfad mit `resolve_a13n_envd_executable()`, setze `A13N_ENVD_EXECUTABLE` im Host oder installiere `a13n-envd` im `PATH`.
- **Release-Version stimmt nicht überein:** Verwende exakt dieselbe Release-Version für den nativen Daemon und den Python-Client. Die EIP-Wire-Version hat eine eigene Kennung.
- **Unbekannte Bootstrap-Variable:** Entferne nur für den Host bestimmte `A13N_ENVD_*`-Einstellungen aus der Umgebung des Kindprozesses. Übergib die unter [Konfiguration](configuration.md) aufgeführten Variablen.
- **Keine Befehlsmethoden:** Aktiviere Full Control oder konfiguriere vertrauenswürdige Programmverzeichnisse oder Shell-Profile. Prüfe anschließend `available_methods`.
- **Dateisystembefehle mit vom Host gemounteter Envd-Binärdatei scheitern:** Installiere oder kopiere Envd in das Container-Dateisystem. Docker-Desktop-Bind-Mounts vom Host können unter Landlock die Ausführung selbst mit einer expliziten Regel für diese Datei verweigern.
- **Sudo scheitert:** Prüfe zuerst die gewählte Sandbox. Linux-Dateisystem-Sandbox und eingeschränkte Sandbox sperren die Ausweitung von Rechten. Ohne Sandbox ist `allow_sudo` standardmäßig wahr. Du benötigst trotzdem installiertes sudo, ein eingerichtetes Konto und passende sudoers-Regeln. Äußere Einschränkungen durch `no_new_privs` oder `nosuid` gelten weiter. Wähle ein Konto über die [Einstellungen für native Identität](configuration.md#native-identity-and-sudo). Ohne UID/GID-Einstellungen bleibt die Launcher-Identität erhalten, auch wenn sie Root ist. Eine Sperre für weitere Rechteausweitung entzieht Root keine bestehenden Rechte.
- **HTTPS als Root scheitert in einer kontrollierten Session:** Prüfe, ob sudo die CA-Variablen der Session entfernt hat. Behalte sie über sudoers bei oder konfiguriere den Truststore des Clients; siehe [Session-Egress](egress.md).
- **Ungültiges Arbeitsverzeichnis:** Wähle über die Verzeichniserkennung einen vorhandenen Device-Pfad aus. Das geht bereits vor dem Öffnen der Session.
- **Nur eine Session scheitert:** Untersuche den Fehler und die nativen Befunde dieser Session und lass das gemeinsam genutzte Device weiterlaufen.
- **Transportverbindung verloren:** Gleiche noch offene Auswirkungen anhand der Nachweise zur ursprünglichen Operation ab. Für die Wiederanbindung muss die Generation übereinstimmen und die Session innerhalb der Inaktivitäts- und Gesamtlaufzeitgrenzen liegen. Sie berechtigt nicht dazu, verändernde Operationen erneut auszuführen.
- **Dateien fehlen:** Prüfe die Lebenszyklusrichtlinie des Hosts. Beim normalen Schließen des Adapters bleiben Arbeitsverzeichnis und Workspace-Dateien erhalten.
- **Konflikt um Laufzeitsperre:** Weise jedem Daemon-Start ein eigenes privates Laufzeitverzeichnis zu.

## Referenzen

- [Environment-Provider-Anleitung](../environments/index.md)
- [Daemon-Konfiguration](configuration.md)
- [Lebenszyklus von Sessions und Ausgaben](operations.md)
- [Python-EIP-Client](python-client.md)
