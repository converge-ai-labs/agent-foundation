---
title: Sandbox-Image
description: Starte offizielle a13n-envd-Container-Images (Standard-, Slim-, Desktop- und VM-Varianten) mit persistenten Workspace-Volumes und Ausführung ohne Root.
---

`ghcr.io/converge-ai-labs/a13n-sandbox` liefert `a13n-envd` in drei Container-Varianten (`X.Y.Z` / `latest`, `-slim` und `-desktop`; `dev*` für Builds von main):

| Variante   | Inhalt                                                                                                  | Typische Verwendung                                                              |
| ---------- | ------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| `standard` | Envd, Python 3.13, uv, Node 24, pnpm, Git, C/C++-Tools, Chromium, `agent-browser` und Skills            | Standard-Sandbox für Programmierung und Browser-Aufgaben (`sandbox` 1000:1000)   |
| `desktop`  | Standard-Toolchain mit überwachten Xvfb- und Openbox-Prozessen                                          | Computer Use mit grafischer Oberfläche (`execution="envd_http"`, `desktop=true`) |
| `slim`     | Envd, minimale Shell und Hilfsprogramme, CA-Zertifikate und tini (ohne Python, Node, sudo oder Browser) | Schlanker Daemon für Dateien und Befehle oder eigenes Basis-Image                |

Baue das Image lokal im Repository-Stammverzeichnis mit `make image-sandbox` (`-slim`, `-desktop`) und prüfe es mit `make image-check-sandbox`.

## Eigenständig oder mit Harness UI starten

- **Stdio unter Kontrolle des Hosts (`-i` beibehalten, `-t` weglassen):**

```bash
docker volume create agent-workspace
docker run --rm -i \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest
```

- **Ausgehende Verbindung zu Harness UI:**

```bash
docker volume create agent-envd-state
docker volume create agent-workspace
docker run --rm --name agent-sandbox \
  --mount type=volume,source=agent-envd-state,target=/var/lib/a13n-envd \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest \
  a13n-envd connect https://host.example.com --host work
```

Siehe [Mit Harness UI verbinden](configuration.md#connect-to-harness-ui) für die Kopplung. Für Service kannst du [ein externes HTTP-Ziel registrieren](../environments/remote-envd.md#connect-to-the-service).

## Verwalteter Docker-Desktop in Service

Baue `a13n-sandbox:local-desktop` oder verwende ein veröffentlichtes `-desktop`-Tag mit `execution="envd_http"` und `desktop=true` (siehe [Computer Use in Service](../a13n-service/computer-use.md#create-a-docker-desktop)).

- Das Image schreibt ein privates Bearer-Token nach `/var/lib/a13n-envd/http-token` (`0600`) und überwacht Xvfb, Openbox sowie Envd auf Container-Port `8888`.
- Für die Live-Übernahme durch einen Menschen (`desktop_assistance: true`) leite eine vom Browser erreichbare `desktop_viewer_url` an Container-Port `6081` weiter (siehe [Voraussetzungen für die Desktop-Steuerung](../a13n-service/computer-use.md#desktop-access-prerequisites)).

## Standardwerte, Skills und Overrides

- **Identität und sudo:** Der Container startet unter `tini` als Root und führt Befehle und Dateioperationen als `sandbox` aus (`1000:1000`, `/workspace`). Die Standard- und Desktop-Varianten erlauben passwortloses `sudo` im Container. Übergib `-e A13N_ENVD_ALLOW_SUDO=false`, um eine Ausweitung der Rechte zu sperren (`no_new_privs`).
- **Workspace-Skills:** Beim Start ergänzt `a13n-sandbox-init` fehlende mitgelieferte Skills in `/workspace/.agents/skills`. Wenn ein natives Docker-Provider-Rezept den Entrypoint ersetzt, setze `init_script: a13n-sandbox-init`.
- **Kontrollierter Egress:** Bereite eine Linux-Laufzeit mit den [erforderlichen Namespace-Funktionen](egress.md) vor, setze `A13N_ENVD_EGRESS_MODE=controlled` und übergib in `session.open` eine `egress`-Richtlinie.
