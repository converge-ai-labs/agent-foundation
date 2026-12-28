---
title: MCP und ACP für KI-Agenten im Produktivbetrieb
description: Verbinde einen Python-MCP-Server über stdio oder Streamable HTTP, verfolge den Weg von Tool-Namen und OAuth-Zugangsdaten und stelle einen Coding-Agenten über das Agent Client Protocol bereit.
date: '2026-12-18'
authors: [a13n team]
---

Ein Entwickler fragt einen Coding-Agenten, warum ein Build fehlgeschlagen ist. Der Agent braucht das Build-Log, den Quellcode und die Möglichkeit, einen Test auszuführen. Nächsten Monat möchtest du den Coding-Agenten wechseln, ohne für jede CLI neue Zugangsdaten zum Build-System ausstellen zu müssen. Wo setzt du die Integration am besten an?

Stelle die Build-Abfrage über einen Server für das **Model Context Protocol (MCP)** bereit. Verbinde den Host über das **Agent Client Protocol (ACP)** mit dem Coding-Agenten. Der Unterschied liegt darin, wer den nächsten Schritt bestimmt. Ein MCP-Tool beantwortet eine konkrete Anfrage. Ein ACP-Agent erhält einen Prompt, wählt seine nächsten Schritte selbst und meldet dem Client seinen Fortschritt. Derselbe Prozess kann zugleich ACP-Agent und MCP-Client sein.

## Starte mit einem Tool-Aufruf, den du überprüfen kannst

Ein MCP-Server kann Operationen als Tools und Daten als Ressourcen anbieten, die ein Client per URI liest. Ein Testbericht mit bekannter URI passt zum Ressourcenmodell. Um den Bericht zu einem bestimmten Commit zu finden, musst du ein Argument übergeben. Dafür eignet sich ein Tool. Prüfe, welche Schnittstellen dein Client dem Modell bereitstellt: Ein Host, der Tools als Funktionen einbindet, braucht für die Suche eine aufrufbare Funktion.

Hier ist ein kleiner MCP-Server in Python. Die Testdaten enthalten zwei Builds. So kannst du prüfen, ob der Client den richtigen Commit übermittelt hat, selbst wenn der Nutzer beide Builds sehen kann.

```python title="builds.py"
from fastmcp import FastMCP

server = FastMCP("builds")
reports = {"c17": "build 81: passed", "c18": "build 82: test_export failed"}


@server.tool
def search(commit: str) -> str:
    """Find the build report for an exact commit identifier."""
    return reports.get(commit, "No matching build")


if __name__ == "__main__":
    server.run(transport="stdio", show_banner=False)
```

Sobald FastMCP installiert ist, konfiguriere den [MCP-Client von Harness UI](/docs/a13n-harness-ui/mcp/) so, dass er das Skript startet. Gib die absoluten Pfade zum Python-Interpreter der jeweiligen Umgebung und zur gespeicherten Datei an. Der Host startet den Unterprozess und tauscht mit ihm Protokollnachrichten über die Standardein- und -ausgabe aus.

```yaml title="mcp/builds.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-builds
name: Build reports
transport:
  command: /absolute/path/to/python
  arguments: [/absolute/path/to/builds.py]
expose_roots: false
tools: [search]
```

Wähle in den Gesprächseinstellungen `mcp-builds` aus. Frag nach dem Build zu `c18` und prüfe anschließend den Tool-Aufruf und sein Ergebnis. Entscheidend ist, dass der Client `c18` übergeben und `build 82: test_export failed` zurückbekommen hat. Frag auch nach einem unbekannten Commit. Weicht das Modell bei einem fehlenden Treffer auf den neuesten Build aus, kann es eine plausible Diagnose liefern, die sich auf den falschen Code bezieht.

## Verfolge den Tool-Namen von der Erkennung bis zur Weiterleitung des Aufrufs

Binde jetzt einen Issue-Tracker an. Beide Server bieten `search` an. Mit `tools/list` kann der Client abfragen, welche Tools jeder Server bereitstellt. Der Host muss die beiden gleichnamigen Tools für das Modell unterscheidbar machen und `tools/call` an den richtigen Server weiterleiten.

Für das Beispiel oben verwendet Harness UI je nach Kontext folgende Namen:

| Wo du das Tool konfigurierst           | Name                    | Worauf sich der Name bezieht                        |
| -------------------------------------- | ----------------------- | --------------------------------------------------- |
| `tools` des Servers                    | `search`                | Ursprünglicher Name auf dem Build-Server            |
| `tools` des Agenten mit Standardpräfix | `builds_search`         | Name, den das Modell sieht                          |
| Berechtigungsregel für das Tool        | `mcp/mcp-builds/search` | Server und Operation, für die die Berechtigung gilt |

Mit einem eigenen `tool_prefix` änderst du den Namen, den das Modell sieht. Eine Tool-Search-Gruppe namens `builds` ersetzt das automatisch vergebene Präfix. In der Liste der erlaubten Tools des Agenten steht dann `builds__search`. Verschwindet ein Tool nach einer Änderung der Gruppierung, prüfe der Reihe nach die Tool-Liste des Servers, die Liste der erlaubten Tools des Agenten und die Berechtigungsregel. Das Präfix macht den Namen eindeutig. Die Berechtigungen entscheiden, ob der Aufruf zulässig ist.

## Stelle die Verbindung auf Streamable HTTP um

Wenn mehrere Hosts denselben Build-Index brauchen, stelle die Abfrage über einen entfernten MCP-Endpunkt mit Streamable HTTP bereit. Der Serverbetreiber ist jetzt für den Prozess und dessen Zugriff auf die Build-Daten verantwortlich. Der Host verwaltet die Clientverbindung. In einer Anwendung, die [Harness](/docs/a13n-harness/) einbettet, wählst du mit der folgenden Python-Deklaration `search` an einem vorhandenen Endpunkt aus:

```python
from a13n_harness import AgentSpec

spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "id": "builds",
            "url": "https://builds.example.com/mcp",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

Hier gibt `local` an, **wer den Aufruf ausführt**. Harness führt den Client lokal aus und sendet die Anfrage an einen entfernten Server. Wenn die Identität je nach Run variiert, kann [ContextualMCP](/docs/a13n-harness/mcp/) die Header aus dem aktiven Kontext ableiten. Verwende einen geöffneten Client nur dann über mehrere Runs hinweg, wenn Identität und Header übereinstimmen. Teste die Abfrage mit zwei Konten und einem Build, den nur eines der beiden Konten lesen darf. Probiere beide Reihenfolgen aus. So erkennst du, ob der Client-Cache allein die URL als Schlüssel verwendet.

### Trenne die beiden Richtungen der MCP-Kommunikation in Service

Für einen Agenten, der in [Service](/docs/a13n-service/) läuft, registrierst du den Build-Server als [ausgehende Verbindung](/docs/a13n-service/tools/). Je nachdem, was der Server unterstützt, wählst du für die Zustimmung im Browser den OAuth Authorization Code Flow oder für den maschinellen Zugriff Client Credentials. Service verschlüsselt die Zugangsdaten und Tokens der Verbindung. Verwende `mcp_headers` für nicht vertrauliche Metadaten, die zum Thread gehören. Binde die Verbindung über `connection_tools` ein, lege die Berechtigungen fest und aktiviere `tool_search`, wenn der Agent die Schemas bei Bedarf laden soll.

In der Gegenrichtung kann ein Betreiber mit seinem MCP-Client unter `/api/v1/mcp/` [Service selbst](/docs/a13n-service/mcp/) abfragen. Dafür verwendet er einen API-Schlüssel des Workspace. Dieser Schlüssel autorisiert Operationen in Service. Die OAuth-Freigabe der Build-Verbindung berechtigt zum Zugriff auf das Build-System. Ist diese Freigabe abgelaufen, hilft es nicht, den Workspace-Schlüssel zu wechseln.

## Überlass dem Coding-Agenten die Fehlersuche

Füge in [Harness UI](/docs/a13n-harness-ui/) einen [externen ACP-Agenten](/docs/a13n-harness-ui/agents-and-subagents/) hinzu. Harness UI übernimmt die Rolle des Clients: Es öffnet eine Sitzung, sendet den Prompt und zeigt Fortschrittsmeldungen an. Die externe Laufzeitumgebung kann selbst entscheiden, ob sie `c17` mit `c18` vergleicht, den Diff prüft und den Testbefehl auf die relevanten Tests eingrenzt. Startet ein Editor `a13n-harness-ui acp`, [tauschen die beiden die Rollen](/docs/a13n-harness-ui/agent-client-protocol/): Der Editor ist der Client und Harness UI stellt den Agenten bereit.

An der MCP-Bridge `harness-host` treffen die beiden Protokolle aufeinander. Beim Sitzungsaufbau kann der externe Agent ermitteln, welche Tools der Host vorbereitet hat. Ein Aufruf über die Bridge setzt einen aktiven Prompt voraus. Der Host prüft, ob das Tool im aktuellen Run zulässig ist, und holt vor der Ausführung gegebenenfalls eine Freigabe ein. Ein beim Sitzungsaufbau zwischengespeicherter Katalog kann daher ein Tool enthalten, das sich im nächsten Run nicht aufrufen lässt.

Beachte auch den zweiten Zugriffsweg. Ein lokal gestartetes ACP-Programm läuft auf dem Full-Control-Host und erbt dessen Umgebungsvariablen mit Ausnahme der privaten Variablen der Bridge. Eine CLI mit eigener Shell oder eigenen Zugangsdaten kann auch außerhalb der Bridge agieren. Führe auf diesem Host nur vertrauenswürdige Programme aus und halte die Zugangsdaten des Build-Systems aus der vererbten Umgebung heraus. Prüfe vor der Freigabe, [wo die Befehle tatsächlich ausgeführt werden](/blog/de/where-agents-run-their-commands/).

## Teste die Schnittstelle, indem du jeweils nur eine Seite änderst

Lass den Build-Server unverändert und wechsle den Coding-Agenten. Bitte beide Agenten, den Fehler bei `c18` zu diagnostizieren. Vergleiche das Commit-Argument, die Identität des Aufrufers und die zurückgegebene Build-ID. Die Agenten können dabei unterschiedliche Testabfolgen wählen. Behalte anschließend denselben Agenten bei und entziehe ihm den Zugriff auf den Build. Prüfe, ob die nächste Abfrage unter dieser Identität fehlschlägt und der Agent darauf hinweist, dass ihm die nötigen Informationen fehlen. Diese beiden Tests zeigen dir, welche Teile der Fehlersuche du unabhängig voneinander ändern kannst.

[Zwischen MCP, Agent Skills und ACP wählen (Englisch)](/blog/mcp-vs-skills-vs-acp/) stellt die Grenzen der beiden Protokolle dem Ablauf in einer `SKILL.md` gegenüber.
