---
title: Grouped ToolSearch hält die Zahl der Steuerfunktionen im Prompt bei fünf
description: Auch bei 2.000 Tools umfasste die Funktionsliste von a13n nur 4.212 Byte. Bei GPT-6.2 Sol und GPT-6 Luna gingen weniger Schema-Tokens mit mehr Anfragen einher.
date: '2026-12-23'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Ein wachsendes Tool-Verzeichnis braucht kein längeres Prompt-Präfix. Grouped ToolSearch hält alle verfügbaren Operationen im `ToolManager` und schickt unter `tools` fünf feste Steuerfunktionen. Die angeforderten Schemata erreichen das Modell als Tool-Ergebnisse. Die Funktionsliste bleibt Byte für Byte gleich.

## Wo das Schema übertragen wird

Ein angehängtes Tool-Ergebnis lässt das bisherige Präfix intakt. Wie sich Änderungen an `tools` auf die Cache-Nutzung auswirken, hängt vom Anbieter ab. Mit Pydantic AI 2.82.0 haben wir vier Wege verglichen, Definitionen über die Responses API zu übertragen:

- **Exposed** deklariert von Anfang an alle Funktionen. Das Modell kann jede sofort aufrufen.
- **Native Deferred** nutzt `ToolSearch()` und `defer_loading=True`. Bei diesen Modellprofilen sendete der Adapter alle Definitionen mit der Markierung für verzögertes Laden sowie ein serverseitiges `tool_search`. Eine Antwort kann sowohl die Suche auf dem Server als auch den vom Client auszuführenden Funktionsaufruf enthalten.
- **Dynamic** verwendet dieselbe Funktionalität, aber mit deaktivierter nativer Suche und deaktiviertem `tool_addition_mode` im Profil. So lässt sich der lokale Fallback isolieren: Die von `search_tools` gefundenen Funktionen kommen im nächsten Request ins Array `tools`. Schaltet man nur die native Suche ab, kann der Verlauf weiterhin `additional_tools` enthalten.
- **Grouped Proxy** verwendet `ToolSearchCapability`. Der Anbieter sieht `call_tool(group, tool, arguments)` mit einem generischen Objekt für `arguments`. Das Modell entnimmt die Typen dem Suchergebnis. Der Validator des Ziel-Tools prüft den Aufruf.

![Drei Momentaufnahmen der Funktionsliste je Variante. Alle vier führen über den ToolManager.](request-shapes.svg "Abbildung 1. Bei der Bearbeitung einer Reklamation mit Sol veränderte nur Dynamic die oberste Tool-Liste. Native Deferred übertrug jedes Mal alle 100 Definitionen.")

## Erst die Operation finden, dann die Eingaben lesen

`list_tool_groups` liefert Fachbereiche, Beschreibungen und Anzahlen. `list_tools` listet die Mitglieder seitenweise nach kanonischem Namen auf. `discover_tools` filtert optional nach Gruppe. Exakte Namen stehen vor Treffern mit möglichst vielen verschiedenen Suchbegriffen. Danach entscheidet die Relevanz in Namen, Beschreibungen, Gruppen-IDs und Eingabefeldern. `post_credit` kann auch `post_variance` finden. `limit=1` blendet die zweite Zeile aus, der zweite Kandidat bleibt bestehen.

`auto` zeigt die vollständige Definition auf der ersten Seite, wenn der einzige Kandidat exakt passt und die gesamte Antwort sowohl in 8 KiB als auch ins konfigurierte Budget passt. Sonst erhält das Modell Kurzfassungen. `full` liefert nur vollständige Definitionen und schlägt fehl, wenn schon die erste zu groß ist. Standardgrenzen sind 32 KiB und 20.000 Zeichen.

Für übergroße Definitionen liefert `describe_tool` einen `index` mit Zeigern auf die Unterelemente. Die Routing-Regel im Test war über `#/$defs/RoutingRule` referenziert. Der Zeiger nach RFC 6901 beginnt beim Tool-Eintrag:

```json
{
  "group": "config",
  "tool": "apply_routing_policy",
  "pointer": "/parameters_json_schema/$defs/RoutingRule"
}
```

Das Ergebnis ist ein `fragment`, lange Zeichenketten kommen seitenweise als `text`. Für die nächste Seite bleibt der Zeiger gleich und `next_offset` kommt hinzu. Harness maskiert sensible Literale **vor** der Auswahl. Direkte Zugriffe auf `default` oder `example` des synthetischen Felds `api_token` ergaben `[REDACTED]`. Die Prüfung folgt den tatsächlichen Schemaknoten und bewertet das Ziel eines `$ref` unter dessen eigenem Namen.

## Ein gemeinsamer Ausführungspfad

`call_tool(group, tool, arguments)` ermittelt das Ziel in der aktuellen Gruppe und leitet den Aufruf an `ToolManager.handle_call()` weiter. Für das vorbereitete Ziel gelten dessen Argumentprüfung, Berechtigungen, Freigaben und Wiederholungslimits. CodeAct prüft die Zulässigkeit separat und nutzt dann denselben Ausführungspfad.

Ein gruppiertes `ContextualMCP` wird lokal ausgeführt und ermittelt die Header einmal pro Lauf. Lässt der native MCP-Adapter erforderliche eigene Header weg, wechselt Harness zur lokalen Ausführung, sofern diese aktiviert ist. Sonst lehnt Harness die Konfiguration ab. Service sortiert Tool-Namen und Objektschlüssel im Schema pro Remote-Verbindung und behält die Reihenfolge der Quellen und Array-Elemente bei.

Bei Übergabe oder Kontextkomprimierung behält Harness Namen und Quellidentität von bis zu 32 zuletzt aufgerufenen Tools. Eine Suche allein zählt nicht. Harness prüft erneut die Verfügbarkeit und rekonstruiert aus dem aktuellen Verzeichnis vollständige Definitionen innerhalb eines Kontextbudgets von 64 KiB. Eine große Definition kann mehrere kleine verdrängen.

## ToolSearch mit Just-in-time-Skills kombinieren

Das Schema beschreibt, welche Argumente ein Tool akzeptiert. Das Runbook gibt vor, welche Werte einzusetzen sind. Ist eine Quelle vollständig gruppiert, liefert die Suche ihre Schemata und Toolset-Anweisungen erst bei Bedarf. Bei der [Just-in-time-Injektion von Skills](/blog/de/just-in-time-skill-injection/) hält `untriggered` Skills mit Auslösern aus dem anfänglichen Katalog heraus. Beide Verzeichnisse können auf Tausende Einträge anwachsen, ohne die erste Anfrage um jede einzelne Beschreibung zu verlängern.

Im Kopf der `SKILL.md` für das Routing-Runbook kann folgender Auslöser stehen:

```yaml
triggers:
  - tool_group: config
```

Das Durchsuchen einer Gruppe oder das Lesen von `RoutingRule` löst keine Runbook-Prüfung für das Ziel aus. Erst der Aufruf von `apply_routing_policy` tut das. Nach der nativen Argumentprüfung und vor Richtlinienprüfung, Freigabe und Ausführung prüft Harness die kanonische `tool_id` des Ziels und liest dessen Gruppe aus `proxy_membership`. Die `tool`-Regel `mcp/<connection_id>/*` in Service ist unabhängig von Anzeigepräfix und Proxy. `tool_group` erkennt bei direkten, weitergeleiteten und CodeAct-Aufrufen dieselbe Gruppe.

Fehlt dem Modell der vollständige verifizierte Text, meldet der Prüfpunkt `code: skill_review_required` und `executed: false`. Das Ziel wird nicht ausgeführt und verbraucht keinen Wiederholungsversuch. Passt genau ein Skill und liegt seine `SKILL.md` innerhalb der Ergebnis- und Bytegrenzen (standardmäßig 8 KiB), liefert `reject_and_inline` den gesamten Text mit. Das Modell kann die Verkehrsverteilung korrigieren und `call_tool` ohne weiteren Dateizugriff erneut aufrufen.

Getrennte Gruppen wie `config` und `site-release` grenzen die Suche ein und ordnen einem Aufruf meist nur ein oder zwei Runbooks zu. Dutzende Skills in einer Sammelgruppe verhindern die Inline-Ausgabe und können mehrere Prüfrunden erfordern. Pro Prüfpunkt sind standardmäßig bis zu 8 Leseziele vorgesehen.

Ändert eine aufgeschobene Freigabe die Argumente über `override_args`, prüft Harness das weitergeleitete Ziel auf neu passende Skills. Nach einer Komprimierung kann das Schema wiederhergestellt sein, während der verifizierte Text aus dem sichtbaren Kontext verschwunden ist. Dann kann der nächste Aufruf erneut zur Prüfung anhalten.

## Konstante Nutzlast, wachsender Suchaufwand

Wir erzeugten 16 Fachbereiche mit verschachteltem Mandantenkontext, Beleg-IDs, Aufzählungstypen und Feldbeschreibungen. Jeder lokale Katalog enthielt ein großes Routing-Schema. Wir kodierten das Array `tools` des Responses-Adapters als kompaktes UTF-8-JSON und schätzten die Tokenzahl mit `o200k_base`. Das ist eine separate Messung vom gemeldeten Verbrauch des Anbieters. Der Proxy blieb bei 4.212 Byte und 886 Tokens.

| Tools | Exposed (B) | Exposed (Tokens) | Proxy (B) | Proxy (Tokens) |
| ----: | ----------: | ---------------: | --------: | -------------: |
|    50 |     114.346 |           23.076 |     4.212 |            886 |
|   100 |     179.040 |           35.699 |     4.212 |            886 |
|   250 |     373.026 |           73.614 |     4.212 |            886 |
|   500 |     695.641 |          136.692 |     4.212 |            886 |
| 1.000 |   1.343.609 |          263.785 |     4.212 |            886 |
| 2.000 |   2.636.795 |          516.742 |     4.212 |            886 |

Auf einem Intel Core i5-12450H mit Python 3.13.7 maßen wir die lokalen Handler am vorbereiteten Verzeichnis. Nach zwei Aufwärmrunden rotierten wir die Abfragereihenfolge über 21 Messungen. Die Mediane in Millisekunden schließen Initialisierung und Inferenz aus. `summary`, die breite `auto`-Suche und `full` suchten nach `search`, die exakte `auto`-Suche nach `Recertify`. Auf der ersten Seite standen zehn Kurzfassungen oder fünf vollständige Definitionen.

| Tools | `summary` | `auto` · Exakt | `auto` · Breit | `full` |
| ----: | --------: | -------------: | -------------: | -----: |
|   100 |      3,61 |           2,35 |           3,65 |   4,18 |
|   500 |     11,02 |           8,82 |          10,99 |  11,70 |
| 1.000 |     19,33 |          17,15 |          19,57 |  19,78 |
| 2.000 |     35,42 |          33,01 |          35,59 |  36,14 |

Die Suche liest Eingabefelder ohne persistenten Index. Bei Kurzfassungen zählten wir weder Schemakopien noch Lesezugriffe auf Quellanweisungen. Bei 500 Tools kopierte eine Seite mit vollständigen Definitionen zehn Schemata und las fünfmal Anweisungen. Das Routing-Schema allein belegte 51.290 Byte. Index und eine Regel erforderten 5.742 + 786 Byte und zwei Aufrufe. Jeder Aufruf erzeugt erneut den maskierten Eintrag.

![Die Bytezahl bei Exposed wächst mit dem Katalog. Die Routing-Regel passt in ein Fragment von 786 Byte.](catalog-scale.svg "Abbildung 2. Der Wurzelindex benötigte 4,85 ms, die Zeigerabfrage 3,71 ms. Die kleinere Antwort spart Modellkontext, die CPU-Zeit sinkt aber nicht proportional.")

## Vier Arbeitsabläufe mit zwei realen Modellen

GPT-6.2 Sol und GPT-6 Luna bearbeiteten eine Gutschrift für eine beanstandete Abbuchung, ein Canary-Release, einen Zahlungsabgleich und eine Routing-Änderung. Jeder Ablauf umfasste vier bis fünf Gruppen und sechs aufeinanderfolgende Operationen: drei Lese- und drei Schreibzugriffe. Ein In-Memory-Backend prüfte JSON Schema, Reihenfolge, IDs, Mandantenkontext und vorherigen Beleg. Die gespeicherten Werte prüften wir separat. Ein Lauf bestand nur mit drei korrekten Schreibvorgängen, keiner ungültigen Buchung und dem letzten Beleg in der Antwort.

Jedes Modell führte jeden Ablauf je Bedingung einmal aus. Bei 100 Tools war die Routing-Konfiguration kompakt; bei 500 kamen 80 optionale Einstellungen und weitere Tools hinzu. Beide Endpunkte akzeptierten 500 direkt sichtbare Funktionen und auch 4.097 kleine Testfunktionen. Bei 8.192 Funktionen mit einem Feld lieferte Sol HTTP 400 und Luna 500. Luna akzeptierte 10.001 kürzere Funktionen ohne Parameter. Eine einheitliche Obergrenze für die Anzahl ließ sich nicht feststellen.

Wir haben die Tool-Suche ohne Skill-Prüfung gemessen. Die Tabellen enthalten 56 Läufe auf `388064a09` und die 8 Sol-Läufe mit Grouped Proxy auf `5d9a83f83`.

Alle 64 Läufe bestanden, mit 192/192 korrekten Schreibvorgängen, ohne ungültige Änderungen, `ModelRetry`-Ereignisse oder Schemafehler.

Beide lasen den Index, fragten `RoutingRule` ab und setzten die genehmigte Verteilung von 15 % des Traffics mit Latenzprüfung um. Bei Native Deferred kam hier das große Schema hinzu. Sols Eingabe stieg von 31.203 auf 38.780 Tokens.

![Mittlere Gesamttokenzahl, Eingabe ohne Cache, Trefferquote und korrekte Schreibvorgänge nach Modell und Größe.](workflow-cost.svg "Abbildung 3. Dynamic verbrauchte bei beiden Größen die wenigsten Tokens. Mit 500 Tools brauchte Grouped Proxy im Mittel 18 Anfragen bei Sol und 18,25 bei Luna. Native Deferred kam bei beiden auf sieben.")

<details>
<summary>Mittelwerte pro Lauf über vier Arbeitsabläufe</summary>

| Tools | Modell | Variante        | Erste Eingabe |    Eingabe |      Cache | Ohne Cache | Ausgabe |     Gesamt | Trefferquote |
| ----- | ------ | --------------- | ------------: | ---------: | ---------: | ---------: | ------: | ---------: | -----------: |
| 100   | Sol    | Exposed         |     17.977,25 |  127.997,5 |  122.637,5 |      5.360 |  375,75 | 128.373,25 |      95,81 % |
| 100   | Sol    | Native Deferred |         6.767 |     55.944 |  50.175,75 |   5.768,25 |     488 |     56.432 |      89,69 % |
| 100   | Sol    | Dynamic         |           386 |     37.578 |     36.236 |      1.342 |     465 |     38.043 |      96,43 % |
| 100   | Sol    | Grouped Proxy   |      1.636,75 |  70.692,75 |     64.669 |   6.023,75 |  684,75 |   71.377,5 |      91,48 % |
| 100   | Luna   | Exposed         |     17.975,25 |  128.140,5 | 122.656,75 |   5.483,75 |  383,25 | 128.523,75 |      95,72 % |
| 100   | Luna   | Native Deferred |      6.781,75 |     56.285 |  49.534,25 |   6.750,75 |     566 |     56.851 |      88,01 % |
| 100   | Luna   | Dynamic         |           376 |  37.742,25 |     36.322 |   1.420,25 |     563 |  38.305,25 |      96,24 % |
| 100   | Luna   | Grouped Proxy   |      1.635,75 |   67.738,5 |     61.726 |    6.012,5 |   834,5 |     68.573 |      91,12 % |
| 500   | Sol    | Exposed         |     96.269,25 |  676.041,5 |  650.949,5 |     25.092 |     366 |  676.407,5 |      96,29 % |
| 500   | Sol    | Native Deferred |     30.369,25 |  228.230,5 | 214.041,75 |  14.188,75 |  491,25 | 228.721,75 |      93,78 % |
| 500   | Sol    | Dynamic         |        389,25 |  75.606,25 |  74.179,25 |      1.427 |     475 |  76.081,25 |      98,11 % |
| 500   | Sol    | Grouped Proxy   |      1.635,25 |  76.717,75 |   70.323,5 |   6.394,25 |  688,75 |   77.406,5 |      91,67 % |
| 500   | Luna   | Exposed         |     96.265,75 |  676.126,5 |    651.112 |   25.014,5 |  378,75 | 676.505,25 |      96,30 % |
| 500   | Luna   | Native Deferred |     30.386,75 | 228.667,25 | 215.273,25 |     13.394 |  581,25 |  229.248,5 |      94,14 % |
| 500   | Luna   | Dynamic         |         379,5 |   79.291,5 |  77.669,75 |   1.621,75 |  588,25 |  79.879,75 |      97,95 % |
| 500   | Luna   | Grouped Proxy   |         1.637 |  83.983,75 |  76.760,25 |    7.223,5 |  844,25 |     84.828 |      91,40 % |

| Tools | Modell | Variante        | Anfragen | Aufrufe | Sekunden |
| ----- | ------ | --------------- | -------: | ------: | -------: |
| 100   | Sol    | Exposed         |        7 |       6 |   23,824 |
| 100   | Sol    | Native Deferred |        7 |      12 | 27,69625 |
| 100   | Sol    | Dynamic         |    11,25 |   10,25 | 27,54025 |
| 100   | Sol    | Grouped Proxy   |    17,75 |   16,75 |    34,81 |
| 100   | Luna   | Exposed         |        7 |       6 |   31,625 |
| 100   | Luna   | Native Deferred |        7 |      12 | 46,63375 |
| 100   | Luna   | Dynamic         |       10 |       9 |   35,806 |
| 100   | Luna   | Grouped Proxy   |       17 |      16 | 56,62225 |
| 500   | Sol    | Exposed         |        7 |       6 |  34,2525 |
| 500   | Sol    | Native Deferred |        7 |      12 | 36,61925 |
| 500   | Sol    | Dynamic         |    11,25 |   10,25 | 27,86325 |
| 500   | Sol    | Grouped Proxy   |       18 |      17 |    37,06 |
| 500   | Luna   | Exposed         |        7 |       6 | 41,15825 |
| 500   | Luna   | Native Deferred |        7 |      12 |  62,8035 |
| 500   | Luna   | Dynamic         |     11,5 |    10,5 | 44,73825 |
| 500   | Luna   | Grouped Proxy   |    18,25 |   17,25 | 61,33025 |

</details>

<details>
<summary>Summen über vier Arbeitsabläufe</summary>

| Tools | Modell | Variante        | Erste Eingabe |   Eingabe |     Cache | Ohne Cache | Ausgabe |    Gesamt | Trefferquote |
| ----- | ------ | --------------- | ------------: | --------: | --------: | ---------: | ------: | --------: | -----------: |
| 100   | Sol    | Exposed         |        71.909 |   511.990 |   490.550 |     21.440 |   1.503 |   513.493 |      95,81 % |
| 100   | Sol    | Native Deferred |        27.068 |   223.776 |   200.703 |     23.073 |   1.952 |   225.728 |      89,69 % |
| 100   | Sol    | Dynamic         |         1.544 |   150.312 |   144.944 |      5.368 |   1.860 |   152.172 |      96,43 % |
| 100   | Sol    | Grouped Proxy   |         6.547 |   282.771 |   258.676 |     24.095 |   2.739 |   285.510 |      91,48 % |
| 100   | Luna   | Exposed         |        71.901 |   512.562 |   490.627 |     21.935 |   1.533 |   514.095 |      95,72 % |
| 100   | Luna   | Native Deferred |        27.127 |   225.140 |   198.137 |     27.003 |   2.264 |   227.404 |      88,01 % |
| 100   | Luna   | Dynamic         |         1.504 |   150.969 |   145.288 |      5.681 |   2.252 |   153.221 |      96,24 % |
| 100   | Luna   | Grouped Proxy   |         6.543 |   270.954 |   246.904 |     24.050 |   3.338 |   274.292 |      91,12 % |
| 500   | Sol    | Exposed         |       385.077 | 2.704.166 | 2.603.798 |    100.368 |   1.464 | 2.705.630 |      96,29 % |
| 500   | Sol    | Native Deferred |       121.477 |   912.922 |   856.167 |     56.755 |   1.965 |   914.887 |      93,78 % |
| 500   | Sol    | Dynamic         |         1.557 |   302.425 |   296.717 |      5.708 |   1.900 |   304.325 |      98,11 % |
| 500   | Sol    | Grouped Proxy   |         6.541 |   306.871 |   281.294 |     25.577 |   2.755 |   309.626 |      91,67 % |
| 500   | Luna   | Exposed         |       385.063 | 2.704.506 | 2.604.448 |    100.058 |   1.515 | 2.706.021 |      96,30 % |
| 500   | Luna   | Native Deferred |       121.547 |   914.669 |   861.093 |     53.576 |   2.325 |   916.994 |      94,14 % |
| 500   | Luna   | Dynamic         |         1.518 |   317.166 |   310.679 |      6.487 |   2.353 |   319.519 |      97,95 % |
| 500   | Luna   | Grouped Proxy   |         6.548 |   335.935 |   307.041 |     28.894 |   3.377 |   339.312 |      91,40 % |

| Tools | Modell | Variante        | Anfragen | Aufrufe | Sekunden | Erfolge | Schreibvorgänge |
| ----- | ------ | --------------- | -------: | ------: | -------: | ------: | --------------: |
| 100   | Sol    | Exposed         |       28 |      24 |   95,296 |     4/4 |           12/12 |
| 100   | Sol    | Native Deferred |       28 |      48 |  110,785 |     4/4 |           12/12 |
| 100   | Sol    | Dynamic         |       45 |      41 |  110,161 |     4/4 |           12/12 |
| 100   | Sol    | Grouped Proxy   |       71 |      67 |  139,221 |     4/4 |           12/12 |
| 100   | Luna   | Exposed         |       28 |      24 |    126,5 |     4/4 |           12/12 |
| 100   | Luna   | Native Deferred |       28 |      48 |  186,535 |     4/4 |           12/12 |
| 100   | Luna   | Dynamic         |       40 |      36 |  143,224 |     4/4 |           12/12 |
| 100   | Luna   | Grouped Proxy   |       68 |      64 |  226,489 |     4/4 |           12/12 |
| 500   | Sol    | Exposed         |       28 |      24 |   137,01 |     4/4 |           12/12 |
| 500   | Sol    | Native Deferred |       28 |      48 |  146,477 |     4/4 |           12/12 |
| 500   | Sol    | Dynamic         |       45 |      41 |  111,453 |     4/4 |           12/12 |
| 500   | Sol    | Grouped Proxy   |       72 |      68 |  148,249 |     4/4 |           12/12 |
| 500   | Luna   | Exposed         |       28 |      24 |  164,633 |     4/4 |           12/12 |
| 500   | Luna   | Native Deferred |       28 |      48 |  251,214 |     4/4 |           12/12 |
| 500   | Luna   | Dynamic         |       46 |      42 |  178,953 |     4/4 |           12/12 |
| 500   | Luna   | Grouped Proxy   |       73 |      69 |  245,321 |     4/4 |           12/12 |

</details>

Die erste Eingabe gehört zur ersten Anfrage. Gesamt ist die Summe aus Eingabe und Ausgabe; für die Eingabe ohne Cache ziehen wir Cache-Lesezugriffe ab. Die Trefferquote ergibt sich aus allen gelesenen Cache-Tokens geteilt durch die gesamte Eingabe. Aufrufe umfassen Serversuchen und vom Modell aufgerufene Steuerfunktionen. Jedes `call_tool` zählt einmal. Wir maßen den Harness-Lauf bei bis zu vier gleichzeitigen Läufen. Der Cache war gemeinsam nutzbar: Drei von vier Luna-Läufen mit 500 offenen Tools starteten mit jeweils 95.872 Tokens aus dem Cache.

## Proxy oder verzögerte Tool-Suche wählen

Bei 500 Tools brauchte Grouped Proxy mehr Anfragen, aber weniger Tokens als Exposed und Native Deferred. Die Einsparungen beziehen sich auf die Mittelwerte pro Workflow.

| Grouped Proxy mit 500 Tools    |    Sol |   Luna |
| ------------------------------ | -----: | -----: |
| Gesamt ggü. Exposed            | 88,6 % | 87,5 % |
| Gesamt ggü. Native Deferred    | 66,2 % | 63,0 % |
| Ungecacht ggü. Exposed         | 74,5 % | 71,1 % |
| Ungecacht ggü. Native Deferred | 54,9 % | 46,1 % |
| Proxy-Trefferquote             | 91,7 % | 91,4 % |

Dynamic verbrauchte insgesamt die wenigsten Tokens (76,1 Tsd. auf Sol und 79,9 Tsd. auf Luna) und die wenigsten ungecachten Eingabetokens (1,4 bzw. 1,6 Tsd.). Die Trefferquoten lagen bei 98,1 % und 98,0 %. Im Routing-Lauf auf Sol wuchs `tools` von 20 auf 30 Einträge. Die nächste Anfrage konnte trotzdem 13.032 von 13.153 Eingabetokens wiederverwenden. Dynamic benötigte im Mittel 11,25 und 11,5 Anfragen, Grouped Proxy 18 und 18,25.

[Grouped ToolSearch](/docs/de/a13n-harness/tool-search/) eignet sich für eine feste Funktionsliste beim Anbieter, gezielte Zugriffe auf große `$defs` und eng gefasste `tool_group`-Regeln mit eigenen Runbooks. Kann die native Suche in derselben Antwort einen typisierten Aufruf liefern oder erreicht das dynamische Laden kleiner Schemata hohe Trefferquoten, zählen beim jeweiligen Anbieter die Zahl der Anfragen, die ungecachte Eingabe und der gesamte Tokenverbrauch zusammen.
