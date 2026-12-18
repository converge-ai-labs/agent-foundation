---
title: Harness UI
sidebarTitle: Übersicht
description: Interaktive Werkbank im Terminal und Browser für die Arbeit mit Codebases, für Multi-Agent-Workflows und für die individuelle Konfiguration von Agenten.
---

**Harness UI** ist eine interaktive Werkbank für Entwickler, die allein arbeiten oder eigene Lösungen bauen. Im Terminal (TUI) kannst du Git-Repositories durchsuchen und parallel zu einem Agenten Befehle ausführen. Die Browseroberfläche (WebUI) bietet Dateibäume, Git-Diffs und Sprachinteraktion in Echtzeit. Beide Oberflächen sind sofort einsatzbereit und nutzen Harness als Ausführungsengine.

## Installieren und starten

In zwei Schritten kannst du in deinem Repository loslegen:

1. [Harness UI installieren](installation.md): Installiere das Paket, das sowohl die Terminalanwendung als auch den Webdienst enthält.
2. [Deinen ersten Agenten einrichten](setup.md): Verbinde ein Modell per API-Schlüssel oder Abo, vergib Ausführungsberechtigungen und starte dein erstes Gespräch.

Du brauchst vorab weder Konfigurationsdateien noch eine eingerichtete Datenbank. Sobald die erste Nachricht erfolgreich beantwortet wurde, kannst du im Terminal oder Browser weiterarbeiten.

## Die passende Oberfläche wählen

Nutze Harness UI in der Umgebung, in der du am liebsten arbeitest:

- **Terminal (TUI):** Führe `a13n-harness-ui` direkt in einem beliebigen Project-Verzeichnis aus. So bleibst du in der Shell und kannst Tastenkürzel und interaktive Entscheidungskarten nutzen oder den Agenten während eines Runs mit weiteren Prompts steuern. [Terminaloberfläche kennenlernen](everyday-use.md).
- **Browser (WebUI):** Führe `a13n-harness-ui webui` aus und öffne den ausgegebenen Link. Die WebUI stellt Markdown formatiert dar und bietet einen einklappbaren Dateiexplorer, Diffs mit Syntaxhervorhebung und integrierte Terminal-Panels. [Anleitung zur WebUI](webui.md).
- **Sprachinteraktion (Live-Sprachmodus):** Sprich in der WebUI direkt mit einem Agenten. WebRTC überträgt Audio mit geringer Latenz, sodass du den Agenten per Sprache steuern kannst, während du dir die Codeänderungen ansiehst. [Live-Sprachmodus kennenlernen](live-mode.md).
- **Editor und ACP-Clients:** Verbinde Zed, JetBrains AI Assistant oder eigene Skripte per stdio über `a13n-harness-ui acp`. [ACP-Client verbinden](agent-client-protocol.md).

## Die Werkbank konfigurieren

Die Konfiguration von Harness UI basiert auf drei deklarativen Ressourcen:

| Ressource   | Rolle in deiner Werkbank                                                                      | Konfigurationsort                             |
| :---------- | :-------------------------------------------------------------------------------------------- | :-------------------------------------------- |
| **Model**   | Zugangsdaten für den Anbieter, Modell-IDs des Anbieters und Einstellungen für die Generierung | Verzeichnis `models/` oder interaktives Setup |
| **Agent**   | Systemprompt, Standardmodell, Tool-Berechtigungen und eigene Sub-Agenten                      | Verzeichnis `agents/`                         |
| **Project** | Basisverzeichnisse, lokale Einstellungen und standardmäßig gebundene Ausführungsumgebungen    | `.a13n-project.yaml` oder Workspace-Wurzeln   |

In den [Konfigurationsbeispielen](configuration-recipes.md) findest du direkt nutzbare Vorlagen, in der [Konfigurationsreferenz](configuration.md) die vollständige YAML-Syntax.

## Den Workflow anpassen

Passe deine Werkbank an und erweitere sie, wenn sich die Anforderungen deines Projects ändern:

- **Andere Modelle verbinden:** Wechsle unkompliziert zwischen OpenAI, Anthropic, Gemini oder lokalen Ollama-Servern. Siehe [Modelle und Authentifizierung](models-and-authentication.md).
- **Sub-Agenten organisieren:** Definiere spezialisierte Rollen, etwa für Code-Reviews oder Recherche. Siehe [Agenten und Sub-Agenten](agents-and-subagents.md).
- **Wiederholbare Abläufe vermitteln:** Verfasse strukturierte Arbeitsanleitungen in Markdown mit [Skills und Content Plugins](skills-and-content-plugins.md).
- **Arbeitsnotizen bewahren:** Halte persönliche Vorgaben und Project-Wissen gesprächsübergreifend im [dateibasierten Speicher](configuration.md#file-memory) fest.
- **Externe Tools verbinden:** Binde externe Tools über [MCP](mcp.md) ein und zeige dynamische Browser-Widgets über [MCP Apps](mcp-apps.md) an.
- **Native Tools und Web-Tools hinzufügen:** Aktiviere Desktop-Steuerung per Computer Use, Browser-Scraping und Suchfunktionen. Siehe [Native Tools und Web-Tools](native-and-web-tools.md).

Die [Befehlsreferenz](command-reference.md) listet alle CLI-Argumente und Slash-Befehle auf.

## Arbeit teilen und fortsetzen

Gesprächskontext, Ausführungsverlauf und Entwürfe werden automatisch in der lokalen Datenbank gespeichert.

- **Gespräche fortsetzen:** Du kannst den Browser-Tab schließen oder die TUI beenden und später weiterarbeiten. Führe dazu `/resume` in der TUI aus oder wähle den Thread in der Seitenleiste der WebUI aus.
- **Nach einem Abbruch weiterarbeiten:** Wird der Prozess unerwartet beendet, bewahrt Harness UI Zwischenentwürfe und speichert Ausführungs-Checkpoints, an denen du mit einem Klick weiterarbeiten kannst.
- **Zugriff teilen:** Eine Harness-UI-Instanz ist eine Werkbank mit weitreichenden Berechtigungen für einen vertrauenswürdigen Nutzerkreis. Teilst du sie mit einem lokalen Team, teilt ihr auch ihre Zugangsdaten, Project-Dateien und Terminals.

Für zentral betriebene mandantenfähige Installationen mit fein abgestuften Benutzerrollen und entfernten Worker-Clustern setze [Service](../a13n-service/index.md) ein.

## Auf Harness UI aufbauen

Harness UI bietet Schnittstellen für eigene Integrationen:

- **Als Python-App einbetten:** Importiere die komplette Werkbank und binde sie über die [Python-App-Schnittstelle](embedding.md) in eigene Desktop-Wrapper oder lokale Dienste ein.
- **Per HTTP automatisieren:** Binde Drittanbieter-Skripte, Editor-Erweiterungen oder Webhooks über die [HTTP API](http-api.md) ein.
- **Die Ausführungsengine einbetten:** Für die reine Agent-Ausführung ohne Benutzeroberfläche integriere das zugrunde liegende [Harness SDK](../a13n-harness/getting-started.md).
