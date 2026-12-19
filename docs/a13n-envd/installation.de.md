---
title: Envd installieren
sidebarTitle: Installation
description: Lade verifizierte Binärpakete von a13n-envd, wähle eine Standard-, Slim-, Desktop- oder VM-Variante oder baue Envd mit Cargo aus dem Quellcode.
---

Installiere `a13n-envd` auf jedem Rechner, der Datei-, Befehls- oder Desktopoperationen ausführen soll. Harness UI lädt im lokalen Sandbox-Modus automatisch die passende Binärdatei. Diese Anleitung brauchst du, wenn du einen Rechner als Remote-Device registrierst oder `a13n-envd` direkt betreibst.

## Binärvariante auswählen

Für alle sechs Release-Ziele unter Linux, macOS und Windows stehen Builds vom Typ `slim` und `default` bereit, für Linux zusätzlich `vm`. Alle Varianten sprechen dasselbe EIP-Schema. Die installierte Variante zeigt `a13n-envd --build-variant`:

| Variante     | Enthaltene Funktionen                                                                                                                        | Archivsuffix |
| ------------ | -------------------------------------------------------------------------------------------------------------------------------------------- | ------------ |
| `slim`       | Dateien, Shell und Prozesse, Übertragungen, native Isolation und Egress, Transport und TLS, Monitoring und Export, Registrierung und Updater | `-slim`      |
| `default`    | `slim` plus native Screenshots, Desktop-Eingabe, Zwischenablage und Bedienungshilfen                                                         | Keiner       |
| `vm` (Linux) | `default` plus eingebettete microVM-Backends                                                                                                 | `-vm`        |

Die Installer verwenden standardmäßig `default`. Übergib auf Servern ohne Desktop `--variant slim` (`A13N_ENVD_VARIANT=slim`), oder unter Linux mit microVM-Isolation `--variant vm` (`A13N_ENVD_VARIANT=vm`).

## Passende Binärdatei bauen

Baue bei der Entwicklung aus dem Quellcode `a13n-envd` aus demselben Checkout wie `a13n-envd-client`, damit die Versionen übereinstimmen:

```bash
cargo build --locked --package a13n-envd
export A13N_ENVD_EXECUTABLE="$PWD/target/debug/a13n-envd"
```

Verwende für einen `slim`-Build `--no-default-features`. Für einen `vm`-Build unter Linux nutze `BOXLITE_DEPS_STUB=2 BOXLITE_EMBED_RUNTIME=1 cargo build --locked --package a13n-envd --features vm`. Dafür benötigst du einen C-Compiler und `protoc >= 3.12`.

## Diesen Rechner über Console verbinden

Registriere deinen Rechner in einem Service-Workspace unter **Console → Environments → Instances → Connect my computer**:

- **macOS-Launcher-App (Quellcode-Checkout):** Baue die Binärdatei wie oben beschrieben. Führe `make envd-app-install` aus (beim Upgrade mit `ENVD_APP_ARGS=--replace`), um `~/Applications/A13N Envd.app` zu installieren. Klicke auf **Connect my computer**, wähle in der App ein Arbeitsverzeichnis und optional Desktop-Zugriff, und gib den sechsstelligen Kopplungscode in Console ein. Erteile unter macOS die Berechtigungen für Bildschirmaufnahme und Bedienungshilfen, wenn du den Desktop-Zugriff aktivierst.
- **Kopplung im Terminal (Linux, Windows oder macOS ohne Launcher):** Wähle **Connect from a terminal** in Console und führe den kopierten Befehl `a13n-envd connect-service --pairing-id ...` innerhalb von zehn Minuten aus. `A13N_ENVD_FULL_CONTROL=1` gibt die Shell uneingeschränkt frei, `--computer-use true` aktiviert die Desktop-Steuerung. Gespeicherte Profile kannst du jederzeit mit `a13n-envd connect-service <saved-host-name>` erneut verbinden.

## Veröffentlichte Binärdatei installieren

Wähle die native Version von `a13n-envd` passend zum installierten Python-Paket [`a13n-envd-client`](python-client.md#install). Beispielsweise entspricht `1.2.3rc1` der Version `1.2.3-rc.1`. Beide Installer überprüfen `SHA256SUMS` vor dem atomaren Entpacken.

### Linux und macOS

```bash
curl -fsSLo install-a13n-envd.sh \
  https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.sh
ENVD_VERSION="$(python -c 'from importlib.metadata import version; import re; print(re.sub(r"rc([0-9]+)$", r"-rc.\1", version("a13n-envd-client")))')"
sh install-a13n-envd.sh --version "$ENVD_VERSION" --install-dir "$HOME/.local/bin"
"$HOME/.local/bin/a13n-envd" --version
```

### Windows (PowerShell)

```powershell
Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.ps1' -OutFile install-a13n-envd.ps1
$envdVersion = python -c "from importlib.metadata import version; import re; print(re.sub(r'rc([0-9]+)$', r'-rc.\1', version('a13n-envd-client')))"
& .\install-a13n-envd.ps1 --version $envdVersion --install-dir "$env:LOCALAPPDATA\A13N\bin"
& "$env:LOCALAPPDATA\A13N\bin\a13n-envd.exe" --version
```

| Installer-Flag                       | Umgebungsvariable               | Verhalten                                                                                                      |
| ------------------------------------ | ------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `--version X.Y.Z`                    | `A13N_ENVD_VERSION`             | Exakte native Version (ohne Angabe verwendet der Installer die zuletzt veröffentlichte stabile Version)        |
| `--install-dir PATH`                 | `A13N_ENVD_INSTALL_DIR`         | Zielverzeichnis (`~/.local/bin`, `/usr/local/bin` für Root oder `%LOCALAPPDATA%\A13N\bin`)                     |
| `--variant default\|slim\|vm`        | `A13N_ENVD_VARIANT`             | Archivvariante (`default`, sofern du nichts anderes angibst)                                                   |
| `--add-to-path` / `--no-add-to-path` | `A13N_ENVD_ADD_TO_PATH=1` / `0` | Installationsverzeichnis auf Wunsch in den `PATH` der Shell bzw. des Profils des aktuellen Benutzers aufnehmen |

## Vorhandene Installation aktualisieren

Stoppe zuerst laufende `a13n-envd`-Daemons, die diese Binärdatei verwenden, damit neu gestartete Worker dieselbe Version nutzen. Führe dann den eingebauten Updater aus:

```console
a13n-envd update --check
a13n-envd update
# Pin a specific client-matched version, reinstall, or switch flavors:
a13n-envd update --version 0.12.0
a13n-envd update --version 0.12.0 --variant slim
```

Falls macOS nach dem Update erneut nach Bildschirmaufnahme oder Bedienungshilfen fragt, folge [macOS-Berechtigungen wiederherstellen](computer-use.md#restore-macos-permissions-after-an-upgrade). Für Workloads in Containern siehe das [Sandbox-Image](sandbox.md) (`<version>`, `<version>-vm`, `<version>-slim-vm`, `<version>-desktop-vm`), die [Daemon-Konfiguration](configuration.md) und die [Ausführungsgrenzen](isolation.md).
