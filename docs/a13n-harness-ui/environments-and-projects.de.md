---
title: Ausführungsumgebungen und Projects
description: Organisiere Projects mit mehreren Repository-Wurzeln, wechsle zwischen Full Control und Envd-Sandbox und binde entfernte Envd-Geräte an Harness UI an.
---

Eine **Ausführungsumgebung** legt fest, wo der Agent Dateien liest und Befehle ausführt. Ein **Project** gruppiert Gespräche und gibt Arbeitsverzeichnisse und Einstellungen vor.

## Ausführungsumgebung wählen

Starte Harness UI aus deinem Project-Verzeichnis in einem der beiden Ausführungsmodi:

```console tab="Full Control"
a13n-harness-ui --environment-mode full-control
```

```console tab="Sandbox"
a13n-harness-ui --environment-mode sandbox
```

- Wechsle den Modus für kommende Gesprächsschritte über `/environment` in der TUI oder **Environments** im Eingabefeld der WebUI.
- Verwende `--environment-profile <id>` für ein eigenes Profil. Die verfügbaren Profile zeigt `a13n-harness-ui environment list --format json` an.

## Ausführungsberechtigungen

| Integriertes Profil   | Laufzeit und Berechtigungen                                                                              |
| --------------------- | -------------------------------------------------------------------------------------------------------- |
| `environment-native`  | Direkte Ausführung unter deinem Host-Konto; kein Envd-Daemon erforderlich                                |
| `environment-envd`    | Full Control über lokales Envd mit deaktiviertem Computer Use                                            |
| `environment-desktop` | Full Control über lokales Envd mit aktiviertem Computer Use                                              |
| `environment-sandbox` | Envd-Worker mit Betriebssystem-Sandbox für Dateien und Prozesse; übernimmt den Netzwerkzugriff des Hosts |

- **Full Control** übernimmt `PATH`, exportierte Variablen und Kontoberechtigungen deines Terminals. In normalen lokalen Threads akzeptieren die Dateiwerkzeuge und das anfängliche Shell-Arbeitsverzeichnis absolute Pfade und `..` innerhalb der Kontoberechtigungen, auch aus dem temporären Thread-Verzeichnis ohne Project. Explizite Lesezugriffe folgen symbolischen Links. Beginne im Arbeitsverzeichnis und bleibe im Aufgabenbereich. Das Deaktivieren der Shell oder die Pflicht zur Freigabe von Shell-Befehlen schränkt die Pfade der Dateiwerkzeuge nicht ein. Verwende Sandbox, um Dateisystemgrenzen durchzusetzen.
- **Sandbox** begrenzt Schreibzugriffe auf die Wurzelverzeichnisse des Projects und `tmp/` des Threads. Unter Linux und macOS sind auch Lesezugriffe eingeschränkt. Unter Windows begrenzt das experimentelle MXC die Schreibzugriffe und erlaubt weitreichenden Lesezugriff auf lokale Datenträger. Bei Sandbox-Fehlern erscheint eine Meldung; es gibt keinen automatischen Wechsel zu Full Control. Details zu den einzelnen Betriebssystemen findest du unter [Envd-Isolation](../a13n-envd/isolation.md).

### Lokales Envd verwalten

Unter **Settings → Environments → Local runtime** oder über die CLI kannst du die verwaltete Envd-Binärdatei für Sandbox und lokales Computer Use installieren, starten, prüfen und stoppen:

```console
a13n-harness-ui environment status
a13n-harness-ui environment check --profile environment-envd
a13n-harness-ui environment configure --profile environment-envd
```

Aktiviere für lokales Computer Use unter **Settings → Environments** die **Desktop capability**, starte Harness UI neu und führe auf dem Host **Check permissions** aus.

## Referenz der Project-Datei

Lege für Projects mit mehreren Verzeichnissen oder wiederverwendbaren Vorgaben `projects/work.yaml` neben deiner Hauptkonfiguration ab:

```yaml title="projects/work.yaml"
schema_version: "1"
kind: project
id: project-work
name: Work
position: 0
roots:
  - path: /absolute/path/to/code
  - path: /absolute/path/to/notes
```

Prüfe die Datei mit `a13n-harness-ui config validate`. Das erste Wurzelverzeichnis dient der TUI als Startverzeichnis und ist zugleich das Standard-Arbeitsverzeichnis.

### Vorgaben für neue Gespräche

Ergänze die Project-Datei um einen `defaults`-Block oder bearbeite **Project settings** in der WebUI:

```yaml
defaults:
  agent: agent-reviewer
  environment_profile: environment-native
  harness_plugins: []
  environment_run_extensions: []
  mcp_servers: []
```

Für neue Gespräche gilt diese Reihenfolge: explizite Auswahl beim Start oder in der Oberfläche → Project-Vorgaben → Agent-Vorgaben → Vorgaben der Haupt-YAML. Bestehende Gespräche behalten ihre gespeicherten Einstellungen, bis du ausdrücklich **Apply Project defaults** wählst.

## Geräte anbinden

Verbinde über Envd einen anderen Rechner, damit Agents dort mit Dateien arbeiten und Befehle ausführen können.

### Envd verbinden und freigeben

1. Führe auf dem entfernten Rechner Folgendes aus:

```console
a13n-envd connect https://your-webui-host.example.com --host work
```

2. Öffne die ausgegebene Freigabe-URL in der WebUI und bestätige den Prüfcode.
3. Binde das freigegebene Gerät unter **Project settings → Environments** oder **Conversation details → Configuration** an. Wähle ein Arbeitsverzeichnis und lege die zulässigen Operationen fest.

Ergänze den Befehl um `--keep-awake off`, um das normale Energiesparverhalten beizubehalten. Siehe [automatischer Ruhezustand bei Remote-Arbeit](../a13n-envd/configuration.md#idle-sleep-during-remote-work).

Für manuell definierte HTTP- oder Reverse-WebSocket-Geräte legst du eine Datei unter `devices/*.yaml` an. Verwende darin Referenzen auf Zugangsdaten und keine Tokens im Klartext.

Geht ein Gerät offline, kann der Chat ohne die optionalen Skills und Kontextdaten des Geräts weiterlaufen. Anfragen, die Dateien oder Befehle auf dem Gerät benötigen, richten sich weiterhin an dieses Gerät. Verbinde es erneut und sende eine weitere Nachricht, um es wieder zu nutzen.

Wenn dasselbe Gerät mit unveränderten Einstellungen neu gestartet wurde, öffnet der nächste Turn, der das Gerät benötigt, eine neue Session. Im Chat erscheint ein Hinweis. Frühere Befehle werden nicht automatisch erneut ausgeführt. Prüfe vor einem erneuten Versuch, was der ursprüngliche Befehl bewirkt hat.

### Einem Gerät den Zugriff entziehen

Öffne **Settings → Environments → Devices** und klicke auf **Revoke**, um die Zugangsdaten des Geräts sofort ungültig zu machen. Dadurch werden neue Verbindungen unterbunden. Beim Entfernen der lokalen Konfiguration verschwindet der gespeicherte Eintrag, die entfernten Dateien bleiben unverändert.

## Eigene Profile für Ausführungsumgebungen

Lege unter `environment_profiles/*.yaml` eigene Profile mit `schema_version: "1"`, `kind: environment_profile`, `id` und `name` an. Damit bindest du Cloud-Sandbox-Anbieter (Docker, E2B, Modal, Daytona, Vercel, Sprites) an oder nutzt eigene Envd-Richtlinien für ausgehenden Netzwerkverkehr und Isolation. Beispiele für die Anbieter findest du in der [Übersicht zu Ausführungsumgebungen](../environments/index.md).
