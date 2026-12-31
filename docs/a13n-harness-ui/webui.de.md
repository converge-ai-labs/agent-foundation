---
title: Die WebUI nutzen
description: Arbeite im Browser mit Agents zusammen und nutze Gesprächs-Workspace, Dateiansicht, Git-Diffs, integrierte Terminals und Worker eines Koordinators.
---

Die WebUI ist die Arbeitsoberfläche von Harness UI im Browser. Sie teilt sich die App und gespeicherten Gespräche mit der TUI und ergänzt Projects, Datei- und Diff-Ansichten, integrierte Terminals, Host-Browser-Steuerung und Zusammenarbeit.

| Ziel                                                   | Einstieg                                                                                                                           |
| ------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------- |
| Eine erste Antwort erhalten                            | [Server starten](#start-the-server)                                                                                                |
| Agent, Model oder Arbeitsverzeichnisse ändern          | [Agent- und Model-Einstellungen](#agent-and-model-settings)                                                                        |
| Laufende Arbeit steuern oder eine Entscheidung treffen | [Steering](#tool-executions-and-immediate-steering) und [offene Entscheidungen](#pending-questions-approvals-and-external-results) |
| Eine Datei oder einen Diff mit dem Agenten prüfen      | [Dateien und Änderungen](#read-and-capture-host-files-and-git-changes)                                                             |
| Den Agent browsen lassen oder eine Seite kommentieren  | [Host-Browser](host-browser.md#browse-on-the-host)                                                                                 |
| Andere einladen oder Worker koordinieren               | [Freigabe](#share-a-thread-or-project) und [Koordinator](#work-with-a-coordinator)                                                 |
| Die WebUI entfernt oder hinter einem Proxy betreiben   | [WebUI betreiben und neu starten](running-webui.md)                                                                                |

## Server starten

Installiere Harness UI nach der [Installationsanleitung](installation.md) und führe dann Folgendes aus:

```bash
a13n-harness-ui webui
```

1. Warte auf **WebUI ready** (Standardadresse `http://127.0.0.1:8765`) und öffne den ausgegebenen Anmeldelink.
2. Verbinde beim ersten Start im Setup-Assistenten ein Model. Wähle **Full Control** oder **Sandbox** und klicke auf **Save and start chatting**.
3. Sende einen kurzen Test-Prompt, um die Modellverbindung durchgängig zu prüfen.

So änderst du den Port oder deaktivierst die nativen Host-Ansichten (**Files**, **Changes**, **Terminal**, **Browser**):

```bash
a13n-harness-ui webui --host 127.0.0.1 --port 9000
a13n-harness-ui webui --no-share-computer
```

```mermaid
flowchart TB
    Browser -->|Dateien, Änderungen, Terminal| Host[WebUI-Serverkonto]
    Browser -->|Prompt senden| App[HarnessUiApp]
    App --> Agent[Agent-Run]
    Agent --> Environment[Gewählte Ausführungsumgebung oder Gerät]

    class Browser app
    class App,Agent a13n
```

Der Anmeldeschlüssel der Instanz gewährt vollen Zugriff auf Arbeitsoberfläche und Host. Verwende für Gäste einen [Freigabelink](#share-a-thread-or-project) oder für verwaltete Identitäten und RBAC [Service](../a13n-service/index.md).

## Projects organisieren und im Gespräch arbeiten

Wechsle im Seitenleistenmenü zwischen **Projects** (nach Verzeichnis gruppiert) und **Conversations** (unter **Recent** als flache Liste über alle Projects hinweg).

1. Klicke auf **Add project**, benenne das Project und binde eines oder mehrere Serververzeichnisse an.
2. Klicke auf **Home** oder die Schaltfläche **+** des Projects, um einen neuen Chat zu starten. Chats ohne Project sind ebenfalls möglich.
3. Prüfe **Agent & Model settings**, schreibe deinen Prompt und klicke auf **Send**.

### Häufige Aktionen im Gespräch

Klicke mit der rechten Maustaste auf ein Gespräch in der Seitenleiste oder öffne sein Drei-Punkte-Menü. Beide Wege zeigen dieselben Aktionen. In der Archivliste stehen bei geeigneten Chats die Optionen zum Wiederherstellen und Löschen bereit.

| Aktion                                      | Vorgehen                                                                                                                                                                                                                                                    |
| ------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Senden oder Zeilenumbruch                   | `Enter` sendet standardmäßig; `Shift+Enter` fügt eine neue Zeile ein.                                                                                                                                                                                       |
| Dateien anhängen                            | Hänge Dateien an, füge sie ein oder ziehe sie ins Eingabefeld.                                                                                                                                                                                              |
| Chats durchsuchen                           | Klicke auf **Search** oder drücke `Cmd/Ctrl+F`.                                                                                                                                                                                                             |
| Umbenennen, markieren, archivieren, löschen | Öffne **…** am Gespräch. **Delete chat** löscht dauerhaft; stoppe vorher laufende Arbeit.                                                                                                                                                                   |
| Fork oder Abzweigung erstellen              | Wähle **… → Fork conversation** oder zeige auf eine Antwort und wähle **Branch in new chat**.                                                                                                                                                               |
| Gesendete Nachricht bearbeiten              | Zeige auf die Eingabe und wähle **Edit message**. Sende sie mit dem Häkchen erneut in diesem Chat.                                                                                                                                                          |
| Verlauf durchgehen                          | Springe über die linke Leiste zu einer der letzten zwölf Eingaben. Der **Eingabeverlauf** zeigt die neueste zuerst. Wähle **Ältere Eingaben laden**, um weiter zurückzugehen. Auf schmalen Bildschirmen erscheint der Eingabeverlauf beim Scrollen im Chat. |
| Nutzung und Kosten prüfen                   | Öffne die Nutzungsansicht des Gesprächs für Token-Summen und geschätzte USD-Kosten pro Modell.                                                                                                                                                              |

Beim Bearbeiten wird die gewählte Nachricht mitsamt allen nachfolgenden Einträgen ersetzt. Du kannst ihre Anhänge behalten oder entfernen. Bei einem aktiven Run beendet **Stop & send** ihn vor dem Senden der neuen Nachricht. `Escape` verwirft die Bearbeitung und lässt den Run weiterlaufen.

Wenn du zum Senden `Ctrl+Enter` (`⌘+Enter` auf Apple-Geräten) verwenden möchtest, ändere unter **Settings → Chats → Chat input** die Option **Send messages with** und speichere. Die Instanz hinterlegt die Einstellung als `webui.send_shortcut`; sie gilt browserübergreifend. In diesem Modus fügen sowohl `Enter` als auch `Shift+Enter` einen Zeilenumbruch ein. Auf Geräten mit primärer Touch-Eingabe fügt die Enter-Taste der Bildschirmtastatur in beiden Modi eine neue Zeile ein.

Damit Agents vor einer neuen Aufgabe eine Zusammenfassung langer Verläufe erwägen, aktiviere unter **Settings → Chats → Context & follow-ups** **Suggest summarizing before a new task**. Der **New-task summary threshold (%)** liegt standardmäßig bei 50 % des Kontextfensters des Models. Passe ihn bei Bedarf an und speichere. Der Hinweis kann erscheinen, wenn ein nativer Chat oder ein inaktiver Worker eines Koordinators einen neuen Run startet oder eine verknüpfte Fortsetzung einem bestehenden Sub-Agent eine neue Aufgabe zuweist. Beim Steering in einem aktiven Run entfällt der Hinweis.

Die Instanzeinstellung ist zunächst aus. Setze in YAML `webui.new_run_summary_reminder` auf `{ enabled: true, threshold: 0.75 }`, um sie bei 75 % zu aktivieren. Du kannst [den Schwellenwert pro Agent überschreiben](extensions-and-mcp.md#context-management).

Passe die Tastenkürzel der Arbeitsoberfläche unter **Settings → Chats → Keyboard shortcuts** an. Wähle für jede Aktion eine Belegung und speichere. Standardmäßig öffnet `Ctrl+F` (`⌘F` auf Apple-Geräten) die Chat-Suche. Das Terminal öffnet oder schließt sich mit `` Ctrl+` `` und legt mit `` Ctrl+Shift+` `` eine Sitzung an. Die übrigen Aktionen sind zunächst unbelegt. Wähle **Off**, um ein Kürzel abzuschalten, ohne das Bedienelement auszublenden. Die Arbeitsoberfläche des Eigentümers liest diese Vorgaben aus `webui.shortcuts` in der Instanzkonfiguration. Setze den Wert `"off"` bei direkter YAML-Bearbeitung in Anführungszeichen.

Für neue Chats in Browser-Tabs gibt es `Ctrl+Shift+O` (`⌘⇧O`). Ist ein Chat in einem Project geöffnet, wählt der neue Chat dasselbe Project vor. Browser reservieren `Ctrl+N` (`⌘N`) gewöhnlich für ein neues Fenster. Verwende das Kürzel daher für ein installiertes App-Fenster oder eine Desktop-Shell. Das gilt auch für `⌘,` unter macOS, weil Browser damit ihre eigenen Einstellungen öffnen. Editoren behalten ihre lokale Suche, Host-Browser und Terminal ihre eigene Tastatureingabe.

Nachrichten und Markdown-Vorschauen rendern LaTeX-Mathematik (`$inline$` und `$$display$$`). Geteilte Entwürfe überstehen ein Neuladen. In der Seitenleiste zeigt ein Stiftsymbol an, dass ein Entwurf noch nicht gesendet oder gelöscht wurde.

## Agent- und Model-Einstellungen

Klicke unten am Eingabefeld auf das aktuelle Model, um **Agent**, **Model** und unterstützte Einstellungen wie **Thinking** und **Fast** zu wählen. Die Auswahl wird für diesen Chat gespeichert und wirkt ab seinem nächsten Run. **Agent default** folgt dem Model des Agenten. Mit **Default** an einer Einstellung übernimmst du den Model-Wert. Ein Wechsel von Agent oder Model setzt die gespeicherten Einstellungen zurück.

Wähle unter **Chat options → Environments** den lokalen Ausführungsmodus und die Arbeitsverzeichnisse. **Follow Project** folgt den Verzeichnissen des Projects; verwaltete Worker können **Follow Coordinator** wählen. Wähle **Custom**, um eine Kopie für diesen Chat anzupassen, und dann **Save**. **Chat Details → Configuration** zeigt dieselben Einstellungen. Änderungen sind während eines Runs möglich; der aktive Run behält seine ursprünglichen Einstellungen. Optionen der ACP-Gegenstelle, etwa ihr Model, lassen sich in einem inaktiven Chat ändern.

## Tool-Ausführungen und sofortiges Steering

- **Steer:** Gib dem Agenten Hinweise, während er arbeitet. Standardmäßig (`input.steering_mode: immediate`) unterbricht Steering die Modellgenerierung oder löst unterstützte Tool-Wartevorgänge. Setze in der [Konfiguration](configuration.md#built-in-tools-and-subagents) `queued`, um bis zum nächsten sicheren Übergang zu warten.
- **Background work:** Öffne **Background work → View all**, um aktive, weitergeführte Tool-Ausführungen einzusehen oder abzubrechen.
- **Stop:** Bricht den aktiven Run ab und pausiert die automatische Reaktivierung bei Abschluss bis zu deiner nächsten Nachricht.

## Offene Fragen, Freigaben und externe Ergebnisse

Stellt der Agent eine asynchrone Frage, erscheint oberhalb des Eingabefelds eine Karte. Wähle Optionen oder gib eine eigene Antwort ein und klicke auf **Send answer**. Du kannst weiterchatten, zwischen Fragen wechseln, die Karte ohne Verlust des Entwurfs einklappen oder sie mit **Dismiss** schließen, ohne den Agenten zu wecken. Asynchrone Fragen überstehen einen Neustart und sind nur für den Eigentümer sichtbar.

Wähle in **Settings → Chats** **Sync (blocking)**, um den Run bei jeder Frage anzuhalten.

Beantworte offene Entscheidungen und ACP- oder MCP-Eingabeanfragen über die Karten am aktuellen Ende des Gesprächs. Liest du gerade frühere Nachrichten, klicke auf **Response needed**, um nach unten zu springen und die Anfrage zu prüfen. Sende deine Antwort direkt aus der Karte.

| Anfrage           | Aktion                                                                    |
| ----------------- | ------------------------------------------------------------------------- |
| Frage             | Wähle eine Option oder gib eigenen Text ein.                              |
| Tool-Freigabe     | Prüfe Befehl und Argumente und klicke auf **Approve once** oder **Deny**. |
| Externes Ergebnis | Gib das JSON-Ergebnis unter **Provide a result** ein.                     |
| Mehrere Anfragen  | Bearbeite jeden Eintrag des Stapels und klicke auf **Submit responses**.  |

### Zeitlimits für Fragen und Freigaben

Jeder Stapel blockierender Entscheidungen hat einen gemeinsamen serverseitigen Countdown (`tools.interaction_timeout_seconds`, standardmäßig 120 Sekunden). Läuft er ab, werden Freigaben abgelehnt. Bei unbeantworteten Fragen wird der Agent angewiesen, mit plausiblen Annahmen fortzufahren.

## Host-Dateien und Git-Änderungen ansehen und erfassen

Wenn ein Project angebunden und die Computerfreigabe aktiviert ist:

- **Files:** Durchsuche Verzeichnisse, öffne Markdown-Vorschauen, suche mit `Cmd/Ctrl+F`, benenne Dateien um, lade sie hoch oder lösche sie. Markiere Zeilen und klicke auf **Add to chat**, um einen Snapshot anzuhängen.
- **Changes:** Prüfe Git-Diffs und füge ausgewählte Diff-Abschnitte direkt ins Eingabefeld ein.
- **Terminal:** Öffne ein gemeinsam genutztes natives Terminal unter dem Serverkonto.
- **Host-Browser:** Lass den Agenten browsen oder kommentiert gemeinsam Screenshots. Siehe [Host-Browser](host-browser.md#browse-on-the-host).
- **Interaktive MCP Apps:** Aktivierte [MCP Apps](mcp-apps.md) erscheinen direkt neben Tool-Ergebnissen. Nutze sie mit **Open App** und **Activate interactions**.

### In einem separaten Git-Worktree arbeiten

Öffne bei einem Git-Project mit **Full Control** und aktiver Computerfreigabe die **Chat options** am Eingabefeld, aktiviere **Worktree** und sende deine Aufgabe. Der Agent erstellt und registriert nach den Project-Konventionen einen isolierten Git-Worktree. In einem bestehenden Chat kannst du ihn auch bitten, einen Worktree, Pull Request, Issue oder eine beliebige HTTP(S)-URL zu verknüpfen.

Öffne **Activity** in der Chat-Kopfzeile, die bei vorhandenen Referenzen kompakte Symbole für Worktrees und Links zeigt. Dort findest du **Worktrees** und **Links** neben **Tasks** und **Notes**. Mit **View all** öffnest du einen eigenen Tab für diese Angaben. Über **Changes**, **Files** oder **Terminal** öffnest du einen Worktree an seinem Pfad. **Unlink** entfernt nur die Referenz und lässt die Dateien auf dem Datenträger. Links werden in Forks und Abzweigungen übernommen. Gäste mit eingeschränkter Freigabe sehen keine Worktrees oder Links.

## Spracheingabe

1. Öffne **Settings → Chats → Dictation**, wähle **Codex subscription** oder ein Model mit Audioeingabe und aktiviere **Voice input**.
2. Klicke auf das Mikrofon im Eingabefeld oder in einem **Add to chat**-Kommentar, sprich und klicke auf **Stop**.
3. Das endgültige Transkript wird an der Cursorposition eingefügt, ohne es automatisch zu senden. Die Mikrofonaufnahme setzt `localhost` oder HTTPS voraus.

Mit einem **Codex-Abonnement** erscheint bei längeren Aufnahmen bereits während des Sprechens Text. Wählen Sie **Erneut versuchen**, wenn ein Audioabschnitt fehlschlägt. Nach dem Stoppen fügt **Original verwenden** das Transkript sofort ein, ohne die Überarbeitung abzuwarten. Solange die Diktiersteuerung den Fokus hat, beendet **Enter** die Aufnahme und **Esc** bricht das Diktat ab.

## Inbox lesen

Die **Inbox** bündelt angeforderte Ergebnisse, wichtige Meilensteine und Entscheidungshinweise aus verschiedenen Chats. Öffne bei **Needs you** den ursprünglichen Chat, um dort auf die strukturierte Frage oder Nachricht zu antworten.

1. Öffne **Inbox** unter der Gesprächssuche. Zuerst erscheinen Einträge unter **Needs you**, danach **Updates**.
2. Klicke auf eine Zeile, um den Eintrag dort zu lesen, auf **Open in chat** für den ursprünglichen Gesprächsschritt oder auf **Mark as done**, um ihn zu erledigen.
3. Nutze die beiden Symbole neben **Needs you** oder **Updates**: **Mark all as read** entfernt Ungelesen-Markierungen und lässt die Einträge unter **Open**. **Mark all as done** verschiebt den ganzen Abschnitt nach **Done**. Beide Aktionen gelten auch für noch nicht geladene Einträge.
4. Im Chat änderst du den Gelesen- oder Erledigt-Status über Briefumschlag und Häkchen auf der Karte **Sent to Inbox**, ohne das Gespräch zu verlassen. Bei einer erledigten Karte öffnet **Move back to Open** den Eintrag erneut.

Wenn du in einem fokussierten Chat die neueste gespeicherte Ausgabe ansiehst, eine Nachricht sendest oder auf eine Entscheidung antwortest, werden ältere Inbox-Einträge standardmäßig als gelesen markiert. Deaktiviere **Settings → Chats → Inbox → Automatically mark Inbox items as read in chats** (`inbox.auto_mark_read: false`), um die Automatik abzuschalten. Beim direkten Öffnen eines Eintrags gilt dieser weiterhin als gelesen. **Let agents post to Inbox** steuert separat, ob neue Runs Einträge erstellen können (`inbox.enabled`).

## Einen Thread oder ein Projekt freigeben

1. Klicke in einem Thread oder im Projektmenü auf **Teilen**. Wähle unter **Freigeben** den aktuellen Thread oder alle Threads im Projekt aus.
2. Wähle **Nur ansehen** oder **Nachrichten senden** und lege die Gültigkeit fest: **1 Stunde**, **1 Tag** (Standard), **7 Tage** oder **Läuft nie ab**. Ein unbefristeter Link funktioniert, solange der freigegebene Thread oder das freigegebene Projekt verfügbar ist und du den Link nicht widerrufst.
3. Klicke auf **Link erstellen** und **Link kopieren**. Der geheime Link wird einmal angezeigt. Unter **Links verwalten** kannst du Berechtigungen ändern oder Links widerrufen.

Wenn mehrere WebUI-Prozesse ein Datenverzeichnis gemeinsam nutzen, aktualisiere alle für Freigaben zuständigen Prozesse und starte sie neu, bevor du den ersten Link mit **Läuft nie ab** erstellst. Ältere Versionen können solche Links weder auflisten noch öffnen. Bestehende Links und neue befristete Links funktionieren während des Upgrades weiter.

> [!IMPORTANT]
> Gib Links mit **Nachrichten senden** nur vertrauenswürdigen Personen. Ihre Prompts laufen mit den konfigurierten Tools des Agenten und den Berechtigungen seiner Ausführungsumgebung. Gäste können weder Einstellungen ändern noch Tools freigeben oder die nativen Datei- und Terminalfunktionen nutzen.

## Mit einem Koordinator arbeiten

Ein Koordinator plant die Arbeit, delegiert an eigenständige Worker-Chats und prüft deren Ergebnisse. Worker melden Blockaden an ihren Koordinator. Fällt der nächste Schritt aus dem vereinbarten Rahmen, fragt der Koordinator dich, ob du ihn freigibst, enger fasst oder stoppst.

1. Wähle ein Project, aktiviere unter **Chat options** **Coordinate agents** und sende dein Ziel. Du kannst auch einen inaktiven Project-Chat über **Make Coordinator** umwandeln.
2. Klappe den Koordinator in der Seitenleiste auf, um seine Worker zu prüfen, oder klicke auf **New worker**, um direkt eine Aufgabe zuzuweisen.
3. Wähle im Menü des Koordinators **Pause/Enable automatic follow-up**, um festzulegen, ob Worker-Abschlüsse den Koordinator automatisch wecken.

Wenn **Coordinate agents** in neuen Project-Chats vorausgewählt sein soll, aktiviere **Settings → Chats → New chats → Coordinate agents by default** und speichere. Die Instanzeinstellung heißt `webui.coordinator_by_default` und ist standardmäßig aus. Vor der ersten Nachricht kannst du **Coordinate agents** weiterhin abschalten.

## Zusammenarbeit zwischen Agents

Eigenständige Haupt-Chats, darunter Koordinatoren, Bot und Live, können sichtbare Haupt-Chats projectübergreifend finden und prüfen. Verwaltete Worker sehen nur sich selbst und ihren Koordinator. Sie können nur ihrem Koordinator Nachrichten senden.

| Tool                         | Erstellt oder adressiert                                                                                                                          | Wer darf es aufrufen?                                             |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| `list_threads`, `get_thread` | Sichtbare Chats finden oder Verlauf und aktiven Run eines Chats prüfen                                                                            | Eigenständige Haupt-Chats und Worker im oben beschriebenen Umfang |
| `create_thread`              | Einen eigenständigen Chat in einem beliebigen Project oder ohne Project erstellen; `coordinator=true` erstellt einen Koordinator in einem Project | Eigenständige Haupt-Chats                                         |
| `create_worker`              | Einen verwalteten Worker-Chat im Project des Koordinators                                                                                         | Nur Koordinatoren                                                 |
| `spawn_subagent`             | Eine untergeordnete Ausführung im aktuellen Gespräch                                                                                              | Haupt-Chats mit aktivierten dynamischen Sub-Agents                |
| `send_thread_message`        | Eine Folgenachricht senden oder einen laufenden Chat steuern                                                                                      | Eigenständige Haupt-Chats; Worker nur an ihren Koordinator        |
| `stop_thread`                | Den aktiven Run eines anderen Chats anhand seiner Receipt-ID aus `get_thread` stoppen lassen; für Live die Sprachsteuerung verwenden              | Eigenständige Haupt-Chats                                         |

Bitte einen Koordinator zum Beispiel: „Öffne im QA-Project einen separaten Chat für die Releaseplanung.“ Er schickt dir den Chatlink. Bitte um einen Worker, wenn du Arbeit delegieren und Berichte über den Koordinator erhalten willst. Ist die Erstellung durch Agents deaktiviert, öffne den Chat über **+** neben dem Project.

Lege die Regeln für die Erstellung unter **Settings → Agents** fest:

- **New chats & workers:** Erlaube alle konfigurierten Agents, wähle einzelne aus oder deaktiviere die Erstellung durch Agents. Manuell erstellte Chats bleiben möglich.
- **Subagents:** Aktiviere dynamische Sub-Agents, wähle integrierte Rollen und setze die Parallelitätsgrenze.
- **Allowed models:** Ergänze Models für Delegation an Sub-Agents und für abweichende Chat- oder Worker-Einstellungen. Sub-Agents können immer **Current chat model** nutzen. Entferne über dessen Stern eine festgelegte Vorgabe.

Beschreibe passende Aufgaben unter **When to use** im Model- oder Agent-Editor. Du kannst die Beschreibung auch direkt in einer ausgewählten Richtlinienzeile bearbeiten.

## Speicher einsehen und die Arbeitsoberfläche einrichten

- **Memory:** Öffne **Memory** unten links, um globale oder Project-bezogene Speicherdateien und automatische Organisations-Runs einzusehen. Die Einstellungen findest du unter **Settings → Memory**.
- **Settings:** Unter **Settings** konfigurierst du **Agents**, **Models**, **Accounts & API keys**, **Connections** (MCP und Plugins), **Environments**, **General** (Live, Benachrichtigungen, Diagnose) und die **Configuration files** direkt. Siehe [Konfigurationsrezepte](configuration-recipes.md) für dateibasierte Einrichtung.
- **Benachrichtigungen und PWA:** Aktiviere Browser- und Aufgabenbenachrichtigungen unter **Settings → Preferences → Notifications**. Wähle **Entire workspace** oder **My runs only** für In-App- und Hintergrundhinweise. My runs umfasst Arbeit aus allen Tabs dieses Browserprofils. Andere Geräte haben ihre eigene Einstellung. Über das Installationsmenü des Browsers kannst du die WebUI auch als Desktop- oder Mobil-App installieren.
- **Betrieb auf einem entfernten Host:** Siehe [WebUI betreiben und neu starten](running-webui.md) für Anmeldeschlüssel, Reverse-Proxys, Neustarts und Server-Logs.
