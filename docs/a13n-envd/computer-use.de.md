---
title: Computer Use (Desktop-Steuerung)
description: Grafische Oberflächen unter Linux, macOS und Windows über Envd steuern – mit Screenshots, Zeiger- und Tastatureingaben sowie nativen Barrierefreiheitsbäumen.
---

Aktiviere `computer_use` in `a13n-envd`, damit ein Agent mit Bilderkennung Bildschirme beobachten, Zeiger- und Tastatureingaben senden, native Barrierefreiheitsbäume untersuchen und Text in der Zwischenablage lesen und schreiben kann.

## Plattformanforderungen

| Plattform | Desktop-Anforderungen                                                                                    | Eingaben und Hinweise                                                                                        |
| --------- | -------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| macOS     | Aktive grafische Sitzung mit Anmeldung und Freigaben für **Bildschirmaufnahme** und **Bedienungshilfen** | Zeiger, Tastenkombinationen, `computer_type_text`, Scrollen                                                  |
| Linux     | Authentifizierter X11-Zugriff (`DISPLAY` und `XAUTHORITY`, RandR 1.5, XKB, XTEST; kein Wayland)          | Zeiger, Tastenkombinationen, Scrollschritte; Texteingabe über die Zwischenablage und anschließendes Einfügen |
| Windows   | Interaktiver Benutzerdesktop mit angemeldeter Person und entsperrter Sitzung                             | Zeiger, Tastenkombinationen per Scancode, `computer_type_text`, Scrollschritte                               |

Computer Use setzt voraus, dass die Envd-Betriebssystem-Sandbox deaktiviert ist (`sandbox.mode = "disabled"`) und die Session den ausgehenden Netzwerkzugriff erbt (`inherit`).

## Desktop verbinden und zuordnen

1. Kopple Envd aus einem Terminal in der grafischen Zielsitzung mit `--computer-use true`:

```console
a13n-envd connect https://your-harness-ui.example.com --computer-use true
```

2. Bestätige den Verifizierungscode in der WebUI (**Einstellungen → Ausführungsumgebungen**) und erteile bei Bedarf die Desktop-Berechtigungen des Betriebssystems. Envd wartet höchstens so lange, wie `A13N_ENVD_COMPUTER_USE_PERMISSION_TIMEOUT_MS` vorgibt (Standard: 120 Sekunden).
3. Ordne das Device deinem Projekt oder Thread mit **Vollzugriff** zu. Für reine Beobachtung kannst du die Berechtigungen stattdessen über `permission_ceiling` explizit begrenzen, etwa auf `environment.computer.describe`, `.observe` und `.zoom`.

### macOS-Berechtigungen nach einem Upgrade wiederherstellen

Wenn du die Binärdatei `a13n-envd` ersetzt, können die macOS-TCC-Freigaben ungültig werden, auch wenn die Schalter weiterhin aktiviert aussehen:

1. Stoppe Envd. Öffne in den **Systemeinstellungen → Datenschutz & Sicherheit** die Bereiche **Bedienungshilfen** und **Bildschirmaufnahme**.
2. Entferne die `a13n-envd`-Binärdatei oder die Launcher-App aus der Liste und füge sie erneut hinzu. Aktiviere beide Schalter und starte Envd neu.

## Tools für Bildschirm, Eingabe und Zwischenablage

| Tool                                                                  | Zweck                                                                                                                                                                    |
| --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `computer_describe` / `computer_observe`                              | Bildschirme auflisten und einen Screenshot aufnehmen (`observation_id`, maximale Kantenlänge 256–2048 px)                                                                |
| `computer_zoom`                                                       | Einen hochauflösenden Ausschnitt aus der Aufnahme mit der angegebenen `observation_id` erzeugen; für Klicks weiterhin die Koordinaten des gesamten Bildschirms verwenden |
| `computer_click`, `computer_move`, `computer_drag`, `computer_scroll` | Zeigeraktionen mit den Koordinaten der neuesten Aufnahme (`observation_id`) ausführen                                                                                    |
| `computer_type_text`, `computer_press_keys`                           | Unicode-Text eingeben (macOS/Windows) oder Tastenkombinationen wie `["meta", "v"]` drücken                                                                               |
| `computer_read_clipboard`, `computer_write_clipboard`                 | Bis zu 16 KiB UTF-8-Text in der Zwischenablage lesen oder schreiben (`environment.computer.*_clipboard`)                                                                 |

## Native Barrierefreiheit

Envd stellt semantische UI-Bäume und Aktionen mit begrenztem Umfang bereit: unter macOS über AX, unter Windows über UIA und unter Linux mit X11 über AT-SPI (`org.a11y.Bus`).

- **Lese-Tools:** `computer_accessibility_describe`, `_roots`, `_inspect`, `_find`, `_read`, `_range`, `_range_read` (erteile die Berechtigungen `environment.computer.a11y_*`).
- **Tools für Änderungen:** `computer_ax`, `computer_uia`, `computer_atspi`. Erlaube jede zugrunde liegende native Aktion ausdrücklich in `permission_ceiling`, etwa `environment.computer.ax_perform_action` oder `uia_invoke`.

## Beispiel mit dem Python-EIP-Client

```python
from a13n_envd_client.eip.v1 import ComputerRegion

async with session.observe_computer(max_dimension=1280) as reader:
    screenshot = b"".join([chunk async for chunk in reader])
    obs = reader.opened.observation

async with session.zoom_computer(
    observation_id=obs.observation_id,
    region=ComputerRegion(left=0, top=0, right=obs.width // 2, bottom=obs.height // 2),
) as reader:
    detail = b"".join([chunk async for chunk in reader])
```
