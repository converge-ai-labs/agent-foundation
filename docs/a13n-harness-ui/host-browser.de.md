---
title: Den Host-Browser nutzen
description: Aktiviere visuelle Chromium-Automatisierung auf Linux oder macOS, übernimm zur Anmeldung die Steuerung und kommentiere Screenshots für den Agenten.
---

Nutze den Host-Browser, wenn der Agent eine Website bedienen soll oder wenn ihr eine Seite gemeinsam ansehen wollt. [Starte zuerst die WebUI](webui.md#start-the-server). Der Browser läuft auf dem Server-Host, getrennt von dem Browser, in dem du die WebUI siehst.

## Auf dem Host browsen

Mit **Browser** bedient der Agent Chromium auf dem Server, während du dessen natives Fenster siehst. Linux zeigt einen gemeinsam genutzten privaten Desktop, macOS nur das Fenster des jeweiligen Gesprächs. Die Browser-Nutzung setzt Linux oder macOS auf dem Host, Computerfreigabe und einen Run mit Full Control voraus. Ein Browser unter Windows kann einen unterstützten Host anzeigen; Windows selbst kann diesen Desktop nicht bereitstellen.

### Ersteinrichtung

1. [Installiere die Host-Komponenten](#install-host-components) auf dem Server, auf dem die WebUI läuft. Auf Client-Geräten reicht ein normaler Browser. Lass beim WebUI-Start die Computerfreigabe aktiv.
2. Starte die WebUI mit der Vorgabe `browser.mode: auto`. Harness UI erkennt installierte Komponenten und bereitet den gemeinsamen Browser vor. Prüfe den Zustand und die Komponenten unter **Settings → Environments → Host browser**. Behebe bei einem Startfehler die Ursache und wähle **Retry browser startup**.
3. Starte ein Gespräch mit **Full Control** und bitte den Agenten, den Browser zu nutzen. Ein Run erhält Browser-Tools, wenn der Browser bei der Zulassung bereit ist. Die erste Navigation oder Tab-Erstellung öffnet das Gesprächsfenster. Du kannst auch **Browser → Open browser** wählen, selbst während eines Runs.
4. Bei der ersten Live-Nutzung erscheint der Viewer, ohne den Tastaturfokus zu übernehmen. Ist Files/Changes geöffnet oder der Bildschirm schmal, wähle **View browser**. Beim Schließen des Viewers läuft der Browser weiter und öffnet den Viewer in diesem Run nicht erneut automatisch.
5. Wähle zur Anmeldung oder manuellen Korrektur unter Linux **Take control**, führe die Aktion aus und wähle danach **Hand back to Agent**. Unter macOS wählst du **Pause automation**, bedienst den Browser direkt auf dem Mac und wählst anschließend **Resume automation**.

Aktiviere **Host-Browser** unter **Umgebungen** im Gespräch. Globalen Modus (Auto/Disabled) und eigene Pfade für ausführbare Dateien findest du unter **Settings → Environments → Host browser**. Speichere Änderungen und starte neu. Gewöhnliche Chats, Dateien und Shell-Nutzung belegen keine Browser-Seiten für das Gespräch. Runs starten unabhängig vom Browser-Start. Ist der Browser nicht verfügbar, erfährt der Agent den Grund und arbeitet ohne Browser-Tools weiter. Starte nach der Wiederherstellung einen neuen Run, damit er die Tools erhält.

### Host-Komponenten installieren

**Linux:** Installiere Chrome, Chromium oder Edge nach Anleitung deiner Distribution oder des Anbieters. Unter Debian/Ubuntu bereitest du TigerVNC so vor:

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends tigervnc-standalone-server
```

Optionale Fenstersteuerung und Größenänderung für TigerVNC:

```bash
sudo apt-get install --no-install-recommends openbox x11-xserver-utils
```

Installiere Chrome, Chromium oder Edge separat. Die obigen Befehle ergänzen die Anzeigeschicht für VNC und Fenstermanager. Harness enthält cdp-use und erzeugt VNC-Passwörter sowie X11-Authentifizierung. Eine separate Einrichtung von Node.js, `vncpasswd`, `xauth` oder websockify ist nicht erforderlich. Installiere die Komponenten bei Docker im Server-Image oder Container. Führe eventuell angezeigte **Manual installation commands** selbst in einer Shell auf dem Host aus.

Verwende ein Konto ohne Root-Rechte und lass die Chromium-Sandbox aktiv. Als Root brauchst du explizit `--browser-no-sandbox` oder `A13N_HARNESS_UI_BROWSER_NO_SANDBOX=1`. Damit entfällt der Sandbox-Schutz von Chromium. `--browser-sandbox` überschreibt diese Deaktivierung per Umgebungsvariable. WayVNC/Sway erfordert unabhängig davon ein Konto ohne Root-Rechte.

**macOS:**

1. Installiere Chrome, Chromium oder Edge und starte Harness UI als angemeldeter Desktop-Benutzer.
2. Öffne mit **Browser → Open browser** ein Fenster. Chromium ist die einzige benötigte Browser-Komponente.
3. Erteile für die optionale Vorschau unter macOS 14 oder neuer der Anwendung, die Harness UI ausführt, die Berechtigung zur Bildschirmaufnahme. **Open Mac Screen Recording settings** öffnet die Systemeinstellungen des Hosts, in denen du die Berechtigung erteilst.
4. Lass den Mac entsperrt und das Browserfenster sichtbar. Wähle nach dem Erteilen der Berechtigung oder dem Entsperren **Reconnect**. Starte die Host-Anwendung neu, wenn macOS dich dazu auffordert.

Die Vorschau erfasst nur das konkrete von Harness UI angelegte Gesprächsfenster einschließlich der echten Adressleiste. Fehlt die Berechtigung oder schlägt die Aufnahme fehl, bleibt die Automatisierung verfügbar. Der Viewer zeigt nur an und leitet keine Tastatur-, Maus- oder Zwischenablageeingaben weiter. Bildschirmfreigabe und VNC-Passwörter sind nicht erforderlich. Alte gespeicherte VNC-Zugangsdaten und die frühere Passwort-Umgebungsvariable werden nicht mehr verwendet.

Die Aufnahme weicht weder auf den Desktop noch auf einen privaten Browser oder das Fenster eines anderen Gesprächs aus. Separate Pop-ups und native Dialoge liegen außerhalb der Vorschau. Ist das gebundene Fenster geschlossen oder nicht mehr identifizierbar, erstelle mit **Reset browser** eine neue Vorschau. Nutze bei Bedarf den lokalen Zoom. Die Größe des Seiten-Viewports kannst du während der Übernahme ändern; die physische Bildschirmauflösung bleibt unverändert.

### Ausführbare Dateien erkennen und auswählen

Die automatische Auswahl nutzt installierte Browser und bevorzugt Chrome vor Chromium und Edge. Unter Linux wird `PATH` des Servers durchsucht; unter macOS werden `/Applications` und `~/Applications` geprüft. Installiere fehlende Programme vor **Scan** oder **Retry browser startup**. Starte den Server neu, nachdem du seinen `PATH` geändert hast.

| Linux-Display       | Erforderliche Komponenten                                                 | Größenänderung             |
| ------------------- | ------------------------------------------------------------------------- | -------------------------- |
| TigerVNC, bevorzugt | `Xtigervnc` oder `Xvnc`                                                   | Optional über RandR/xrandr |
| x11vnc              | x11vnc und Xvfb                                                           | Feste Desktop-Größe        |
| WayVNC              | Kompatibles WayVNC, Sway im Headless-Modus und ein Konto ohne Root-Rechte | Dynamische Desktop-Größe   |

Die automatische Erkennung wählt den ersten vollständigen Adapter in dieser Reihenfolge. WayVNC braucht private Unix-Sockets und einen Ansichtsmodus ohne Eingabe. Linux-Desktops erhalten eigene private Display- und Laufzeitverzeichnisse, getrennt vom Desktop angemeldeter Benutzer. Ein X11-Fenstermanager wie Openbox, Fluxbox, IceWM oder twm ermöglicht das Verschieben und Schließen von Fenstern. Einfaches Browsen funktioniert auch ohne ihn.

Um einen Pfad zu überschreiben, öffne **Settings → Environments → Host browser**. Wähle eine erkannte ausführbare Datei oder **Other** und gib einen absoluten Pfad an. Speichere und starte neu. **Automatic** setzt die Überschreibung zurück. Ungültige explizite Pfade führen sofort zu einem Fehler. **Scan** prüft den aktuellen Entwurf und aktualisiert die Ergebnisse für Pflichtkomponenten und optionale Komponenten, ohne zu speichern oder zu starten. Auch nach erfolgreicher Erkennung können beim Start etwa fehlende Shared Libraries oder Display-Berechtigungen auffallen.

**Active configuration** zeigt die Einstellungen, mit denen diese App läuft. Gespeicherte Browser-Änderungen gelten nach einem Neustart von Harness UI. **Retry** nutzt die aktive Konfiguration, ohne Gesprächsseiten zu öffnen.

Unter macOS gibt es den optionalen Schalter **Window preview**. Ausführbare VNC-Dateien und Passwörter betreffen nur Linux.

Das gemeinsame Profil liegt unter `<data_root>/browsers/profile`, üblicherweise `~/.a13n-harness-ui/data/browsers/profile`. Dafür gibt es keine separate Pfadeinstellung. Gespräche und Projects teilen eine Chromium-Instanz und ein Profil, haben aber getrennte Fenster und Agent-Tabs. Private Profile werden nicht importiert; vorhandene Profilverzeichnisse werden weder verschoben noch zusammengeführt.

Unter Linux nutzt der verwaltete Browser eine einfache Passwortspeicherung, damit er nicht auf einen gesperrten Desktop-Schlüsselbund wartet. Gespeicherte Passwörter und Cookies sind **nicht durch den Schlüsselbund des Betriebssystems geschützt**. Schütze das Profil und seine Backups wie Zugangsdaten. Der Systemschlüsselbund und der macOS-Zugangsdaten-Speicher bleiben unverändert. Starte Harness UI nach einem Update neu, damit diese Einstellung greift. Das Profil bleibt erhalten; bei Websites mit zuvor über den Schlüsselbund verschlüsselten Anmeldedaten musst du dich möglicherweise erneut anmelden.

### Browser starten und steuern

Die Ansicht startet schreibgeschützt. Unter Linux pausiert **Take control** die Browser-Tools und Seitenerfassung in allen Gesprächen und fokussiert das Fenster des aktuellen Gesprächs. Nur ein Viewer kann Eingaben steuern. **Hand back to Agent** entzieht die menschliche Eingabe und erfordert eine neue Seitenbeobachtung. Die Rückgabe ist auch aus einem anderen Gespräch möglich, selbst wenn dort keine Tabs offen sind. Eine Übernahme aus einem anderen Gespräch überträgt die Eingabe und fokussiert dessen Fenster; alle Browser-Tools der Agents bleiben pausiert.

Jede Modellanfrage enthält eine kurze Angabe zur Verfügbarkeit des Browsers. Während der Übernahme kann der Agent mit `browser_notify_on_handback` um eine Erinnerung bitten, ohne die Seite zu öffnen oder zu warten. Ein blockierter Seiten-Tool-Aufruf registriert dieselbe Erinnerung. Mehrere Anfragen werden zusammengefasst. Wurde die Steuerung schon zurückgegeben, meldet das Tool die Verfügbarkeit, ohne eine künftige Erinnerung anzulegen. Der Agent kann unabhängig weiterarbeiten oder seinen Gesprächsschritt beenden, ohne wiederholt nachzufragen. Beim Zurückgeben werden nur die betroffenen Gespräche benachrichtigt, auch wenn ihr Gesprächsschritt bereits beendet ist. Der Agent kann die Seite dann neu beobachten und bei Bedarf weiterarbeiten. Offene Freigaben brauchen weiterhin deine Entscheidung. Stoppen, Archivieren und Löschen des Kontexts verwerfen offene Hinweise. Die Hinweise gelten im laufenden Server und in der Browser-Laufzeit; abgeschlossene Goals bleiben abgeschlossen.

Um das Gerät zu wechseln, öffne denselben Thread in einem anderen Browser und wähle **Take control here**. Der bisherige Viewer verliert die Eingabesteuerung, während der Agent pausiert bleibt. Beim bloßen Öffnen des Threads bleibt die Ansicht schreibgeschützt. Wähle nach einer Trennung **Reconnect control**, um dich bei weiterhin pausiertem Agent neu zu verbinden, oder **Hand back to Agent**, um die Automatisierung fortzusetzen.

Die Werkzeugleiste zeigt zunächst **Taking control…**, solange aktuelle Vorgänge auslaufen. Danach folgen **Connecting control…** und **Waiting for the first frame…**. Warte vor dem Tippen oder Klicken auf **You have control**. Während des Verbindungsaufbaus kann das vorherige Bild mit einem Wartehinweis stehen bleiben. Nach einem Timeout kannst du es erneut versuchen. Die Rückgabe ist auch bei laufendem oder fehlgeschlagenem Verbindungsaufbau möglich.

Wähle unter macOS **Pause automation**, bevor du den echten Browser lokal auf dem Mac bedienst. Das pausiert Browser-Tools und Seitenerfassung in allen Gesprächen. Wähle anschließend **Resume automation**. Der Agent muss die aktualisierte Seite beobachten, bevor er fortfährt. Schließt du den Viewer, bleibt die Automatisierung pausiert. Die Vorschau in der WebUI bleibt durchgehend schreibgeschützt.

Klicke unter Linux vor dem Tippen in den entfernten Desktop. Lokale Eingabemethoden setzen Text auf deinem Gerät zusammen und fügen den bestätigten Text in das entfernte Feld ein. Das Feld muss Einfügen akzeptieren und auf dem Host müssen geeignete Schriftarten verfügbar sein. Unicode-Übertragung unter Linux benötigt einen Server mit erweiterter Zwischenablage, etwa TigerVNC oder WayVNC. Der getestete x11vnc-Server unterstützt sie nicht.

Während der manuellen Steuerung unter Linux werden die Text-Zwischenablagen des fokussierten Desktops mit bis zu 65.536 Zeichen synchronisiert. Dafür brauchst du HTTPS oder localhost und die Berechtigung für die Browser-Zwischenablage. Command-Tastenkürzel des Clients werden in Linux-Ctrl-Kürzel übersetzt. Rückgabe, Trennung und Schließen des Viewers beenden die Synchronisierung. Über die Zwischenablage-Brücke wird nur Klartext übertragen. Dateidialoge zeigen Dateien des Hosts an.

Öffne nach der Übernahme **Display**. Wähle **Page viewport** und wähle, drehe oder setze eine Größe in CSS-Pixeln, um ein responsives Layout zu prüfen. Die kleinste mögliche Chromium-Breite kann über einem Smartphone-Preset liegen. Der Viewer zeigt die tatsächliche Größe an. Beim Ändern der Größe bleiben Seite und Anmeldung erhalten. Dabei werden weder Smartphone noch User Agent oder Touch-Gerät emuliert.

Wähle bei einem größenveränderlichen Linux-Display **Desktop**, um den virtuellen Framebuffer anzupassen. Bei x11vnc/Xvfb ist er fest; Änderungen am Seiten-Viewport bleiben innerhalb seiner Grenzen. **Match panel** übernimmt die Viewer-Fläche einmalig. **Auto-fit** folgt der Fläche, nachdem du es in der aktuellen Steuerungssitzung ausdrücklich aktiviert hast. Die Übernahmedauer verlängert sich dadurch nicht. **Viewer zoom** skaliert nur deine Ansicht, auch beim bloßen Zuschauen. Die anfängliche Desktop-Größe unter Linux stellst du über die Browser-Einstellungen ein. Setze in `config.yaml` `browser.default_display_size: {width: 1280, height: 800}` und starte nach dem Speichern neu.

| Aktion                                                         | Was bleibt?                                                                                                     |
| -------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| Seitenleiste schließen, Gespräch wechseln oder Run beenden     | Der Browser läuft weiter.                                                                                       |
| **Browser options → Close conversation tabs**                  | Schließt die aktuellen Fenster. Die Run-Bindung bleibt bestehen, sodass derselbe Run Seiten erneut öffnen kann. |
| **Reset browser**                                              | Erstellt das Fenster dieses Gesprächs an einer sichtbaren Position neu.                                         |
| **Reconnect**                                                  | Verbindet den Viewer erneut, ohne Chromium neu zu starten.                                                      |
| Letzten Tab des Gesprächs schließen                            | Die Bindung bleibt aktiv. Der Agent kann durch Navigation oder du über **Open browser** einen neuen Tab öffnen. |
| Chromium beenden oder ein benötigter Display-Prozess fällt aus | Die gemeinsame Laufzeit und alle Fenster werden beendet.                                                        |

Fällt nur die Steuerverbindung aus, verbindet sich Harness UI erneut mit demselben laufenden Chromium und hängt die übrigen Gesprächs-Tabs wieder an. Prüfe die Seite, bevor du eine unterbrochene Aktion wiederholst. Harness UI führt sie nicht erneut aus.

Ein Reset oder eine Wiederherstellung nach einem Laufzeitfehler erstellt eine neue schreibgeschützte Sitzung. Wähle **Try again**, wenn die gemeinsame Laufzeit beendet wurde. Sende einen neuen Prompt im betroffenen Gespräch, um das Ersatzfenster zu nutzen. Frühere Aktionen werden nicht wiederholt und wartende Tools schlagen sofort fehl. Bei einem Reset für nur ein Gespräch behalten andere Gespräche ihre Fenster. Bei einem Absturz können ungespeicherte Seitendaten verloren gehen. Nach einem Serverneustart bereitet der Modus Auto den gemeinsamen Browser erneut vor. Wenn du während manueller Steuerung einzelne Tabs schließt, bleibt die Automatisierung bis zur Rückgabe pausiert. **Close conversation tabs** gibt die menschliche Steuerung frei, wenn das aktuelle Gespräch sie hält.

Bei manueller Steuerung unter Linux kannst du auch andere Fenster auf dem gemeinsamen privaten Desktop sehen und bedienen. Unter macOS ist die Vorschau auf ein Fenster beschränkt. Website-Anmeldungen, gespeicherte Passwörter und Einstellungen teilen sich jedoch gesprächsübergreifend dasselbe Chromium-Profil. Browser-Berechtigungen und Netzwerkzugriff liegen beim Host außerhalb der Sandbox-Isolation. Linux nutzt noVNC. Quellcode- und Lizenzhinweise stehen unter `/assets/LICENSE.noVNC`, weitere mitgelieferte Hinweise unter `/third-party-licenses.txt`.

### Screenshot aufnehmen und kommentieren

1. Klicke in der verbundenen Browser-Seitenleiste auf die Kamera **Capture and annotate screenshot**. Das friert den aktuell dargestellten Linux-Desktop oder die macOS-Fenstervorschau lokal ein, einschließlich der Browser-Bedienelemente. Der Live-Browser läuft weiter.
2. Schneide das Bild zu oder ergänze Pfeile, Formen, Freihandmarkierungen, Text oder Mosaik mit Maus, Stift oder Touch. Verwende **Opaque redaction** für vertrauliche Details. Mosaik ist nur ein visueller Effekt.
3. Wähle eine Markierung mit **Select** oder über **Annotations**. Verschiebe sie, ändere ihre Größe, lösche sie mit Delete oder bewege sie mit den Pfeiltasten, mit Shift in größeren Schritten. Ctrl/Cmd+Z macht rückgängig, Ctrl/Cmd+Shift+Z wiederholt. Shift begrenzt Formen und Pfeilwinkel.
4. Beende die Texteingabe mit Ctrl/Cmd+Enter oder brich sie mit Escape ab. Außerhalb der Texteingabe kopiert **Copy PNG** oder Ctrl/Cmd+Enter das Ergebnis und setzt den Fokus zurück in den Chat.
5. Füge das Bild ausdrücklich ins Eingabefeld ein, prüfe den Anhang, ergänze deine Anweisung und sende sie.

Für die Aufnahme brauchst du keine Steuerungsübernahme; der Agent arbeitet weiter. Der Editor pausiert nur die Ferneingaben und die Textsynchronisierung dieses Viewers. Beim Kopieren wartet der Editor auf zuvor angestoßene Schreibvorgänge der Text-Zwischenablage. Füge das kopierte Bild ausdrücklich in das Eingabefeld ein, wenn du es senden möchtest.

Die PNG-Abmessungen folgen dem Zuschnitt in Quellpixeln, unabhängig von Vorschau-Zoom und Pixeldichte. Per Tastatur bearbeitest du vorhandene Markierungen. Neue Markierungen und Zuschnitte brauchen ein Zeigegerät. Schlägt Kopieren oder Exportieren fehl, bleiben Änderungen erhalten. Versuche es erneut oder verwende **Download PNG**; der Editor bleibt dabei offen. Beim Schließen fragt er nach, wenn Texteingaben oder der Rückgängig- und Wiederholverlauf verworfen würden. Beim Einfügen in den Chat gelten die üblichen Anhangsgrenzen.

## Gerätebrowser

Aktiviere beim [Verbinden des Geräts](environments-and-projects.md#connect-and-approve-envd) die Option **Browsersteuerung**. Bei einem bereits gekoppelten Gerät ergänze den bisherigen Startbefehl um `--browser auto` oder setze `A13N_ENVD_BROWSER_MODE=auto` und starte Envd neu.

Um offene Tabs zu verwenden, aktiviere auf dem Gerät unter `chrome://inspect/#remote-debugging` das Remote-Debugging und bestätige die Verbindungsanfrage. Findet `auto` keinen Endpunkt, startet Envd den Browser mit einem separaten Profil.

Aktiviere unter **Umgebungen** im Gespräch die Option **Browser** neben dem Gerät, wähle den **Standardbrowser** und übernimm die Änderungen.
