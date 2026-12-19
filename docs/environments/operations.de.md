---
title: Dateien, Befehle und Operationslimits
sidebarTitle: Dateien, Pfade und Limits
description: Nutze einheitliches Pfad-Routing, Text- und Binärdatei-Streams, Glob- und Grep-Suche und begrenzte Ausgaben mit jedem Environment Provider.
---

Verwende Environment-Operationen, um direkt aus Python Dateien zu lesen und zu ändern, Befehle auszuführen und Prozesse zu beobachten. Starte mit dem vollständigen Dateibeispiel im [Schnellstart](getting-started.md). Hier findest du die passenden Methoden und erfährst, wie du ihre Ergebnisse auswertest.

## Operationsgruppen

Öffne einen Connector und wähle unter `execution.operations` die Schnittstelle für deine Aufgabe. Jede Schnittstelle ist optional. Der Ausführungsdeskriptor listet die unterstützten Gruppen und konkreten Aktionen auf.

| Gruppe    | Zweck                                                                        | Zuerst prüfen                                                                                              |
| --------- | ---------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| Files     | Dateien lesen, schreiben, auflisten, suchen und verschieben                  | Pfadregeln und Zugriffsgrenzen des Providers                                                               |
| Shell     | Einen Vordergrundbefehl mit begrenzter Ausgabe ausführen                     | Erlaubte Programme, Shell-Syntax und unterstützte Limits                                                   |
| Processes | Einen Befehl starten und über mehrere Aufrufe hinweg beobachten oder steuern | Unterstützung der einzelnen Aktionen, einschließlich Erkennung und Signalen                                |
| Outputs   | Gespeicherte stdout- und stderr-Ausgabe anhand eines Offsets lesen           | Verfügbare Bereiche und Vollständigkeit der Beobachtung                                                    |
| Ports     | Beobachten, ob ein unterstütztes Ziel auf einem Port lauscht                 | Konfigurierte Adresse und Port-Allowlist                                                                   |
| Computer  | Einen freigegebenen Desktop beobachten und bedienen                          | Explizite Desktop-Berechtigungen und [Voraussetzungen für Envd Computer Use](../a13n-envd/computer-use.md) |

`open()` des Connectors gibt eine Ausführung zurück, deren gemeldete Operationsgruppen einsatzbereit sind. Eine spätere schreibgeschützte Prüfung führst du mit `check_ready()` aus. Ein Fehler kann nur eine Gruppe betreffen; andere bleiben unter Umständen nutzbar. Die Prüfung stellt das Ziel nicht wieder her.

Native Datei- und Shell-Operationen decken Dateien, Befehle, Prozesse und Ausgaben ab. Envd ergänzt Funktionen wie Port-Beobachtung. Direct Local erlaubt optionale Loopback-Port-Beobachtung über `allowed_ports`; siehe [Ports und Lebenszyklus](commands.md#ports-and-lifecycle).

## Pfade richten sich nach der angesprochenen Ebene

Wähle das Pfadformat passend zur verwendeten API:

| Provider                              | Beispiel-Dateipfad                                               | Bedeutung                                             |
| ------------------------------------- | ---------------------------------------------------------------- | ----------------------------------------------------- |
| Native Ausführung lokal oder über E2B | `/hello.txt`                                                     | Pfad innerhalb des konfigurierten Stammverzeichnisses |
| Natives Docker                        | `/workspace/hello.txt`                                           | Container-Pfad                                        |
| Envd                                  | `/home/user/hello.txt`                                           | Absoluter POSIX-Pfad im Device                        |
| Envd unter Windows                    | `/C:/Users/example/hello.txt` oder `/UNC/server/share/hello.txt` | Absoluter Laufwerks- oder UNC-Pfad im Device          |

Über den Provider-APIs ergänzt Harness Mount-Auswahl und Auflösung relativer Pfade. Übergib einem Low-Level-Dateioperator Provider-lokale Pfade. Ein zusammengefasster Harness-Pfad funktioniert dort nur, wenn er auch die Regeln des Providers erfüllt.

Ein zugeordnetes Stammverzeichnis legt Dateipfade fest. Für die Isolation von Befehlen auf Betriebssystemebene brauchst du eine entsprechende Sandbox. Auch bei festem Envd-Arbeitsverzeichnis folgt der Dateizugriff der Start-Sandbox und dem Egress-Modus des Devices, innerhalb der vom äußeren Host gewährten Berechtigungen.

## Environment-Operationen und Tools

Nutze typisierte Provider-Schnittstellen, wenn deine Anwendung selbst Operationen ausführt. Soll ein Agent sie ausführen, konfiguriere Harness-Run-Eingaben und `DynamicEnvironmentCapability` wie unter [Ausführungsumgebungen in Harness nutzen](../a13n-harness/environments.md).

Harness stellt Mount-Namen, Routing, Zugriffsobergrenzen, Operations-Timeouts und Zustandsaggregation bereit. Kombiniere für Datei- und Shell-Tools des Modells deine gemountete Ausführungsumgebung mit `DynamicEnvironmentCapability`. Für die Durchsetzung der gemeldeten Operationen bleibt der Provider zuständig.

## Referenz für Dateioperationen

Rufe nach Öffnen einer Ausführung `execution.operations.files` ab und prüfe die Verfügbarkeit. Wähle dann die passende Methode:

| Methode                                                                | Eingaben und Ergebnis                                                                               |
| ---------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `read_text(path, line_offset=0, line_limit=200, max_line_length=2000)` | Text, `lines_read`, `has_more` und Angaben zu gekürzten Zeilen                                      |
| `read_bytes(path, offset=0, length=None)`                              | Bytes innerhalb des Provider-Limits für einen Wert                                                  |
| `read_bytes_stream(path, chunk_size=65536)`                            | Async-Iterator für binäre Übertragung; iteriere, ohne für den Iterator selbst `await` zu verwenden. |
| `write_bytes_stream(path, stream, mode=...)`                           | Asynchrones Byte-Iterable, expliziter Schreibmodus und `FileWriteResult`                            |
| `write_text(path, text, mode=...)`                                     | Expliziter Schreibmodus, geschriebene Bytes und Änderungsquittung                                   |
| `write_archive(path, FileArchive(...))`                                | Ein ZIP-Manifest in ein noch nicht vorhandenes Verzeichnis entpacken                                |
| `batch(operations)`                                                    | Geordnete Dateioperationen mit Ergebnissen in derselben Reihenfolge                                 |
| `patch_text(path, patch)`                                              | Text-Patch und Quittung für angewendete Patch-Blöcke                                                |
| `stat(path)`                                                           | Typ, optionale Größe und Schreibbarkeit                                                             |
| `list(path, max_results=..., offset=0, include_hidden=False)`          | Einträge einer Ebene und `has_more`                                                                 |
| `query(FileQueryRequest(...))`                                         | Metadaten der nach Muster ausgewählten Einträge                                                     |
| `search_text(FileTextSearchRequest(...))`                              | Texttreffer mit Zeilen- und Kontextpositionen ab eins                                               |
| `mkdir(path, parents=False, exist_ok=False)`                           | Explizites Verhalten für Elternverzeichnisse und vorhandene Ziele                                   |
| `move(source, destination, replace=False)`                             | Innerhalb derselben Ausführungsumgebung verschieben                                                 |
| `copy(source, destination, replace=False)`                             | Innerhalb derselben Ausführungsumgebung kopieren, einschließlich Anzahl kopierter Bytes             |
| `remove(path, recursive=False)`                                        | Explizite Richtlinie für rekursives Löschen                                                         |

Wähle zum Schreiben `create` für eine neue Datei, `replace` für eine vorhandene, `upsert` für beide Fälle oder `append` zum Anhängen. Die Modusangabe ist Pflicht. `copy` und `move` funktionieren innerhalb einer Ausführungsumgebung. Mount-übergreifendes Kopieren gehört zum Host oder zur Aggregationsebene.

Übergib für eine kurze Änderungsfolge `FileStatOperation`, `FileMkdirOperation`, `FileWriteTextOperation` oder `FileRemoveOperation` an `batch`. Ein Batch akzeptiert im selben Dateibereich bis zu 128 Operationen und 64 KiB JSON. Batch-Schreibvorgänge unterstützen `create`, `replace` und `upsert`; nutze zum Anhängen einen einzelnen Aufruf. Stat und Remove akzeptieren `missing_ok=True`. Beim ersten Fehler hält die Ausführung an; abgeschlossene Operationen bleiben wirksam. Prüfe diese Auswirkungen, bevor du weitermachst. Fehler und Abbruch lösen weder Rollback noch Replay aus.

Erstelle für ein Verzeichnis mit Dateien ein `FileArchive(content=zip_bytes, entries=(("SKILL.md", size),), root="")` mit relativen Pfaden und entpackten Größen. Ein optionales `root` wählt ein Präfix im ZIP. Entpacke das Archiv mit `write_archive` in ein neues Staging-Verzeichnis und veröffentliche das vollständige Ergebnis mit einem separaten `move`. Beim Entpacken werden nur reguläre Dateiinhalte geschrieben; Links und Berechtigungen aus dem Archiv bleiben unberücksichtigt. Eigene `FileOperator`-Implementierungen müssen sowohl `batch` als auch `write_archive` bereitstellen.

So begrenzt du Lese- und Suchvorgänge:

1. Setze das erforderliche Ergebnislimit: `max_results` für `FileQueryRequest` oder `max_matches` für `FileTextSearchRequest`. Beide Anfragen benötigen auch `root` und `pattern`.
2. Wähle Suchfilter. Datei-Abfragen sind standardmäßig rekursiv. Beide Anfragen schließen versteckte Einträge aus und setzen `ignore_mode="none"`. Wähle `"git"`, um die Ignore-Regeln des Repositorys anzuwenden. Die Textsuche verwendet standardmäßig `include="**/*"`.
3. Lies `has_more`. Erhöhe das Anfrage-Offset um die Anzahl zurückgegebener Einträge oder Treffer beziehungsweise beim Textlesen um `lines_read`. Lass Filter und Dateisystem zwischen Seiten unverändert.
4. Prüfe Hinweise auf Kürzungen, bevor du den Text als vollständig behandelst. Für die Textsuche gelten standardmäßig 64 MiB pro Datei und 2.000 Zeichen pro Zeile. Der Kontext kann bis zu 20 Zeilen umfassen. Optionale `max_matches_per_file` und `max_files` müssen positiv sein.

Die Befehlsausführung steht unter [Befehle ausführen und Prozesse beobachten](commands.md).

## Suchmuster für Dateien

Verwende bei Native Local, Docker, E2B und Envd dieselbe Pfadsyntax für Datei-Abfragen und `include`-Filter der Textsuche:

| Muster                     | Auswahl                                                            |
| -------------------------- | ------------------------------------------------------------------ |
| `*.py`                     | Python-Dateinamen auf jeder durchsuchten Ebene                     |
| `/*.py`                    | Python-Dateinamen unmittelbar unter dem gewählten Stammverzeichnis |
| `src/*.py`                 | Python-Dateinamen direkt in `src`                                  |
| `{src,tests}/**/*.{py,rs}` | Python- oder Rust-Dateien unter einem der beiden Verzeichnisse     |

Verwende für Rekursion ein vollständiges Pfadsegment `**`. Gruppen in geschweiften Klammern akzeptieren mindestens zwei nicht leere Alternativen ohne Verschachtelung und expandieren zu höchstens 256 Mustern. Ein Muster kann bis zu 16 KiB groß sein. Backslash-Escapes und numerische Bereiche werden nicht wie in der Shell expandiert.

Die Textsuche der Environment-API sucht standardmäßig wörtlich und unterscheidet Groß- und Kleinschreibung. Für das modellseitige Harness-Tool `grep` gilt standardmäßig `regex=true`. Wähle `regex=false` für literale Codefragmente und bei Bedarf `case_sensitive=false`. Portable reguläre Ausdrücke nutzen Literale, Klassen, Gruppierung, Alternativen, Anker und Quantifizierer. Native Local, Docker und E2B verwenden Python `re`. Envd verwendet Rust `regex`, das Lookarounds und Rückreferenzen ablehnt. Engine-spezifische Erweiterungen und Unicode-Grenzfälle können abweichen.

Ein leeres Ergebnis ist erfolgreich. Ein ungültiges Muster liefert `environment_request_invalid` mit Feld, Grund und Korrekturhinweis. Grenze Stammverzeichnis und Include-Filter ein, bevor du Limits anhebst. Ein Trefferlimit pro Datei begrenzt deren Trefferzahl. Wird die Obergrenze der prüfbaren Dateien überschritten, meldet die API einen Limitfehler, damit die verkürzte Suche erkennbar bleibt.

## Wartezeiten und Befehlslimits

Lege einen Warte-Timeout fest, um zu begrenzen, wie lange deine Anwendung auf eine Beobachtung wartet. Ein unterstütztes Befehlslimit beendet dagegen die Ausführung nach einer Frist. E2B unterstützt etwa Sandbox-TTL und SDK-Anfragefristen, lehnt aber `limits.wall_time_seconds` pro Befehl schon vor dem Start ab.

Setze Ausgabelesevorgänge an den zurückgegebenen Offsets fort und prüfe die verfügbaren Bereiche und Angaben zur Vollständigkeit. Erneutes Warten behält das bestehende Beobachtungsbudget bei. Schreibe in eine Anwendungs-Logdatei mit ausdrücklicher Aufbewahrung, wenn du vollständige Ausgaben über dieses Budget hinaus brauchst.

## Wiederherstellung und Portabilität

Bewahre Prozess-Handles bei der Ausführung auf, zu der sie gehören. Beim erneuten Öffnen desselben Ziels beginnt ein neuer Beobachtungsbereich; alte Handles sind nicht mehr gültig. Ein neuer Adapter findet nur Daten und Prozesse, die sein Provider gespeichert hat und erkennen kann. Prüfe den Ausgang eines unterbrochenen Befehls, bevor du entscheidest, ob du ihn erneut startest.

Siehe [Provider-spezifische Limits](cloud-providers.md#cloud-providers) für Backend-Unterschiede und [Harness-Tools für Ausführungsumgebungen](../a13n-harness/environments.md) für modellseitige Signaturen und Richtlinien.
