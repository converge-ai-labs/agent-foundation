---
title: Python-EIP-Client
description: Verbinde dich mit a13n-envd-client in Python mit Envd-Devices, handle EIP-Sessions aus, streame Dateien und Prozessausgaben und rufe generierte RPC-Methoden auf.
---

Verwende `a13n-envd-client`, wenn du einen Environment Provider oder eine andere vertrauenswürdige EIP-Integration implementierst. Der Client verwaltet die Device-Verbindung, Session-Bereiche und Protokolloperationen. Für Agent-Anwendungen beginne mit [Environment Providern](../environments/index.md), die diese Operationen an Harness anbinden.

Dein Host bereitet das Ziel vor: Er installiert und startet Envd, stellt Zugangsdaten bereit und speichert den Zielzustand. Bei Reverse-WebSocket nimmt der Host auch die Verbindung an und authentifiziert sie. Sobald ein Transport bereitsteht, übernimmt der Low-Level-Client.

## Installation

Verwende Python 3.13 oder neuer:

```console
uv add a13n-envd-client
```

Verwende bei eigenen Images und Remote-Endpunkten dieselbe Release-Version für Client und nativen Daemon. Nutze für Beispiele aus dem Quellcode das Lockfile des Repositorys und den passenden Daemon aus dem Quellcode.

Bei der Initialisierung tauschen Client und Daemon ihre Fähigkeiten aus. Die Interoperabilität hängt von den verwendeten Schemas und den vom Daemon gemeldeten Methoden ab. Der Client verwendet den generierten Python-Namensraum `eip.v1` und das Binärdatenrahmenprofil `1`. EIP `1.0` kennzeichnet das Quellschema; Client und Daemon handeln diese Kennung weder aus noch vergleichen sie sie. Unter Linux setzt `sandbox.mode: filesystem` auf dem Zielsystem Landlock-ABI 3 oder höher voraus.

## Mit einem vorhandenen HTTP-Daemon verbinden

Stelle einen laufenden HTTP-Daemon bereit. Setze `ENVD_ENDPOINT` auf seinen Basis-Origin (z. B. `https://sandbox.example:8080`; der Client hängt `/eip/control` automatisch an), `ENVD_CREDENTIAL` auf die vom Host ausgestellten Zugangsdaten und `ENVD_DEVICE_ID` auf die erwartete Identität. Führe anschließend Folgendes aus:

```python
import asyncio
import os

from a13n_envd_client import EIPDeviceConnection, HttpTransport
from a13n_envd_client.eip.v1 import SessionConfiguration


async def main() -> None:
    transport = HttpTransport(
        endpoint=os.environ["ENVD_ENDPOINT"],
        credential=os.environ["ENVD_CREDENTIAL"],
    )
    device = await EIPDeviceConnection.initialize(
        transport, expected_device_id=os.environ["ENVD_DEVICE_ID"],
    )
    async with device:
        info = await device.describe()  # Discovery does not open a Session.
        print(info.device_id, info.default_working_directory)
        async with await device.open_session(
            configuration=SessionConfiguration(
                working_directory=info.default_working_directory,
            ),
            required_methods=("file.read_text",),
        ) as session:
            print(session.session_id, session.descriptor.working_directory)



if __name__ == "__main__":
    asyncio.run(main())
```

Das Beispiel initialisiert das Device, fragt sein Standardverzeichnis ab und öffnet dort eine Session. Die Initialisierung prüft die Identität und liest den Device-Deskriptor, ohne eine Session zu öffnen. `open_session()` erstellt einen unabhängigen Bereich mit festem Arbeitsverzeichnis und prüft vor der Rückkehr die Bereitschaft.

Beim Verlassen des inneren Kontexts schließt der Client diese Session. Beim Verlassen des Device-Kontexts schließt er die zugehörigen Sessions und den Transport. Der externe Daemon und die Device-Dateien bleiben für ihren Host verfügbar.

## Transport wählen

Wähle den von deinem Host vorbereiteten Transport:

| Transport                                     | Übergabe                                                               | Zuständigkeit und Anforderungen                                                                                                       |
| --------------------------------------------- | ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `StdioTransport(reader, writer, process=...)` | Asyncio-Streams des übergeordneten Prozesses                           | Multiplexing für EIP-Steuerung und binäre Frames über vertrauenswürdige Pipes                                                         |
| `StdioTransport.from_process(process)`        | Bereits gestarteter Asyncio-Kindprozess mit Pipes für stdin und stdout | Der Host verantwortet die Startrichtlinie, das benötigte Laufzeitverzeichnis, das Auslesen von stderr und die Isolation.              |
| `HttpTransport(endpoint, credential, ...)`    | Daemon-Basis-URL und Zugangsdaten zum Anbinden                         | Authentifizierte Anfragen und rohe Übertragungsstreams; der Client verwaltet seinen internen HTTP-Verbindungspool.                    |
| `AcceptedWebSocketTransport(connection, ...)` | Bereits angenommene und authentifizierte `WebSocketConnection`         | Setzt ausgehandeltes `eip.v1` voraus. Lauschen, Verbindungsaufbau und Authentifizierung des Upgrades liegen außerhalb des Transports. |

HTTP und Stdio begrenzen standardmäßig jede Steuerungsanfrage und -antwort auf je 16 MiB (`max_request_bytes` und `max_response_bytes`). Bei `AcceptedWebSocketTransport` ist der Standardwert je 1 MiB. `max_transfer_frame_bytes` ist bei allen drei Transporten standardmäßig 1 MiB. Setze positive Werte. Die Aushandlung kann sie auf die Limits des Deskriptors beschränken. Die Methodenverfügbarkeit wird separat geprüft.

### HTTP-Optionen

| Option                                    | Standard            | Bedeutung                                                                                                                     |
| ----------------------------------------- | ------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `verify`                                  | `True`              | TLS-Prüfung mit SSL-Kontext oder CA-Pfad; explizites `False` deaktiviert Zertifikats- und Hostnamenprüfung                    |
| `request_timeout`                         | `30.0` Sekunden     | Zeitlimits für Verbindung und Anfrage; Wartezeiten beim Lesen von Steuerungsantworten berücksichtigen das Operations-Timeout. |
| `allow_plaintext_private_link`            | `False`             | Erlaubt unverschlüsseltes HTTP für unterstützte private Verbindungen eines Providers.                                         |
| `max_request_bytes`, `max_response_bytes` | je `16777216` Bytes | Limits für Steuerungsanfragen und -antworten                                                                                  |
| `max_transfer_frame_bytes`                | `1048576` Bytes     | Limit für Übertragungsframes                                                                                                  |

HTTPS-Verbindungen berücksichtigen über `httpx2` die Variablen `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` und deren kleingeschriebene Varianten. Behandle den Proxy des Deployment-Betreibers als vertrauenswürdige Routing-Infrastruktur. Unverschlüsselte Loopback-Verbindungen und unterstützte private Provider-Verbindungen werden direkt aufgebaut; so bleiben Zugangsdaten auf der vorgesehenen Verbindung. Weiterleitungen sind deaktiviert.

Konfiguriere TLS mit `verify`. `SSL_CERT_FILE` und `SSL_CERT_DIR` wählen die Vertrauensanker dieses Transports nicht aus. `normalize_http_endpoint()` prüft dieselbe URL-Richtlinie, ohne eine Verbindung aufzubauen. [Remote-Envd](../environments/remote-envd.md) erklärt zulässige Origins, TLS und die Zuständigkeit für Zugangsdaten.

Implementiere für einen eigenen Adapter für angenommene WebSocket-Verbindungen `subprotocol` sowie die asynchronen Methoden `send`, `recv`, `close` und `wait_closed`. Authentifiziere die Verbindung vor der Übergabe an den Transport. Übersetze Verbindungsabbrüche des Frameworks in `EOFError` oder `OSError`. Implementiere `wait_closed` so, dass es keine Nachrichten verbraucht, die die `recv`-Schleife des Transports benötigt.

## Zuständigkeit für Device und Session

Halte eine `EIPDeviceConnection` offen, solange Adapter ihre Sessions nutzen. Initialisiere sie mit dem Transport und `expected_device_id`. Verwende `expected_device_id=None` nur zur expliziten Registrierung beim ersten Kontakt. Bewahre die zurückgegebene Identität auf und prüfe sie bei späteren Verbindungen.

Die Initialisierung akzeptiert außerdem Clientnamen und -version, `initialization_timeout=10.0`, `request_timeout=None` und `max_in_flight=32` pro Session. Device-Methoden trennen Erkennung von Ausführung:

- `descriptor` liest zwischengespeicherte Device-Informationen; `describe()` holt eine aktuelle Ansicht. Beide liefern Systeminformationen, Pfadformat, Standardverzeichnis und die Verfügbarkeit der Verzeichniserkennung.
- `metrics()` liest den letzten zwischengespeicherten Messwert, wenn `device.metrics` gemeldet wird. Der Aufruf öffnet keine Session und startet keine Erfassung. `sample` bleibt `None`, bis die erste Erfassung abgeschlossen ist. Siehe [Monitoring und Bedeutung der Messwerte](monitoring.md#system-information-and-resource-monitoring).
- `list_directories(DirectoryListParams(...))` listet eine Verzeichnisebene anhand von absolutem Pfad, Offset, Limit, erwarteter Device-ID und Generation. Dafür ist keine Session nötig.
- `open_session(configuration=None, required_methods=(), readiness_timeout=10.0)` erstellt eine neue Session. Ohne Angabe sendet der Client eine leere Konfiguration und übernimmt die Standardwerte des Daemon-Starts. Wähle mit `SessionConfiguration` Arbeitsverzeichnis, Sandbox, Egress-Modus, Lebenszyklus und verfügbare Befehle innerhalb der Deployment-Berechtigungen. Übergib `configuration.egress`, wenn der effektive Session-Modus kontrolliert ist. Die Modi für geerbtes und gesperrtes Netzwerk lehnen das Feld ab. `required_methods` prüft, ob der Daemon diese Methoden meldet. Für die effektiven Rechte gilt die Ausführungsgrenze.
- `attach_session(descriptor, owner_epoch=None)` übernimmt genau die vorhandene Session vor Ablauf in derselben Device-Generation. Standardmäßig wird die Epoche im gespeicherten Deskriptor um eins erhöht. Hosts mit mehreren gleichzeitigen Wiederherstellungs-Ownern müssen unter ihrer Ausführungssperre eine neuere Epoche vergeben und speichern. Operationen und Übertragungen werden dabei weder erneut ausgeführt noch fortgesetzt.
- `close()` schließt zuerst die lokal verwalteten Sessions und danach die physische Verbindung.

Eine Session besitzt ihren generierten `client`, ihre Übertragungen, Befehle, Ausgaben und den Namensraum für Quittungen. Identität, Generation und Arbeitsverzeichnis bleiben fest. Sessions können bei jedem Transport parallel laufen. Dieselbe Operations-ID bezieht sich in unterschiedlichen Sessions auf getrennte Nachweise.

Verwende `EIPSession.describe()` und `readiness(timeout=10.0)` zur Prüfung der Session und `open_reader()`, `open_writer()`, `open_output()` oder `observe_computer()` als Ressourcen-Helfer. Der Client hält die Session per Keepalive offen. `close()` und `abort()` lassen andere Sessions und den gemeinsam genutzten Transport bestehen. `abort()` versucht, die Session innerhalb einer Frist zu schließen. Operationen mit unklarem Ausgang musst du weiterhin abgleichen.

Übergib `SessionLifecyclePolicy(idle_timeout_ms=3600000, max_lifetime_ms=None)` über `SessionConfiguration.lifecycle`, um die feste Aufbewahrungsrichtlinie der Session auszuwählen. Der Device-Standard ist eine Stunde ohne Aktivität und keine maximale Gesamtlaufzeit. `EIPSession.detach()` stoppt den Keepalive, löst die Anbindung und erneuert das Inaktivitätslimit; native Befehle, Ausgaben und Nachweise bleiben bestehen. Bewahre den Deskriptor vor dem Trennen für die spätere Anbindung auf. Explizites Schließen zerstört diese Ressourcen. Nach Daemon-Neustart oder Session-Ablauf sind die alten Ressourcen nicht verfügbar.

Ist die Antwort von `process.start` unklar, verwende die generierte Methode `process_resolve_start` mit `ProcessResolveStartParams(context=..., target_operation_id=...)`. Sie prüft den ursprünglichen Start, ohne den Befehl erneut auszuführen. Eine erfolgreiche Abfrage liefert das ursprüngliche Handle, die Quittung und den aktuellen Prozessstatus. Ohne Nachweis bleibt der Ausgang unbekannt.

Eine Aktualisierung des Deskriptors kann Methoden oder Limits einschränken. Eine Nicht-bereit-Antwort oder ein lokaler Protokollfehler sperrt die betroffene Session. Ist der Transport beschädigt oder fällt er aus, enden alle lokalen Bereiche auf dieser Verbindung.

## Binärdateien lesen und schreiben

Übergib absolute Pfade im **Dateisystem-Namensraum des Devices**, etwa `/work/report.txt` unter POSIX oder `/C:/work/report.txt` und `/UNC/server/share/report.txt` unter Windows. Mount-Aliase und virtuelle Sammelpfade gehören zur übergeordneten Harness-Environment-Ebene. Das Arbeitsverzeichnis liefert den Standardpfad; über den Zugriff entscheiden das Ausführungskonto und die konfigurierte Grenze.

Mit einer bereiten Session, den erforderlichen Methoden und Dateisystemzugriff kannst du eine Datei schreiben und lesen:

```python
from a13n_envd_client.eip.v1 import EIPPath

path = EIPPath(path="/work/report.txt")

async with session.open_writer(path, mode="upsert") as writer:
    await writer.write(b"Hello from EIP\n")
    committed = await writer.commit()

async with session.open_reader(path) as reader:
    async for chunk in reader:
        print(chunk.decode("utf-8"), end="")
    completion = reader.completion
```

Dieses Beispiel schreibt ASCII-Bytes. Verwende für beliebige UTF-8-Streams einen inkrementellen Decoder, weil ein Chunk mitten in einem Zeichen enden kann. Leite große Übertragungen in ein Ziel mit begrenzter Puffergröße, um den Speicherbedarf vorhersehbar zu halten.

### Reader

`open_reader(path, byte_range=None, transfer_timeout_ms=None)` liefert einen einmalig nutzbaren `EIPFileReader`-Kontext. Er bindet die Übertragung an, prüft Offsets und Prüfsummen und schließt den Reader mit einem typisierten Abschlussnachweis. Lies das Öffnungsergebnis in `opened` und den Operationskontext in `open_context`. `completion` steht nach dem bestätigten Abschluss zur Verfügung.

### Writer

`open_writer(path, mode=..., executable=None, transfer_timeout_ms=None)` liefert einen einmalig nutzbaren `EIPFileWriter`-Kontext, in dem Daten vor Veröffentlichung zwischengespeichert werden. Übergib einen generierten `FileWriteMode` oder seinen String-Wert. `write()` akzeptiert bytes, bytearray oder memoryview, erzwingt Übertragungslimits und zerlegt Chunks passend zur ausgehandelten Frame-Größe.

> [!IMPORTANT]
> Rufe `await writer.commit()` auf, um die Datei zu veröffentlichen. Ohne erfolgreichen Commit verwirft der Writer beim Verlassen des Kontexts die zwischengespeicherten Daten. Commit schließt den Stream ab, prüft SHA-256 und Byte-Anzahl und ruft dann die Commit-Operation des Daemons auf.

Prüfe `opened`, `transferred_bytes`, `open_context`, `commit_context` und nach dem Commit `result` als Nachweis. Bewahre die Commit-Operations-ID auf, falls du später den Ausgang klären musst. Ein ausgelöster Commit kann nach einem lokalen Timeout noch abgeschlossen werden. Abort kann ihn daher als laufend oder bereits abgeschlossen melden.

## Gespeicherte Prozessausgabe lesen

Lies mit `open_output(reference, start_offset=0, observed=None)` die gespeicherte Ausgabe unabhängig von einem aktiven Prozess-Handle. Die Referenz akzeptiert den generierten Typ oder einen String. Mit `observed` kannst du ein passendes früheres `OutputInfo` übergeben.

```python
reader = session.open_output(output_reference)
while not reader.eof:
    page = await reader.read_page(wait_ms=1000)
    consume_bytes(page.data)
    # Persist offsets only under the Host's own output-retention policy.
```

Übergib in diesem Beispiel `output_reference` und `consume_bytes` aus deiner Anwendung. Jede `EIPOutputPage` enthält `start_offset`, `next_offset`, `data`, `output` und `eof`. Der Reader stellt Referenz, Offset, letzte Ausgabeinformationen und EOF-Zustand bereit. Asynchrone Iteration liefert nicht leere Chunks und wartet in Ein-Sekunden-Intervallen auf weitere Seiten.

Der Reader prüft Referenzidentität, lückenlose Offsets, monoton fortschreitende Zähler und Abschlusszustände, unveränderliche Vorschaupräfixe und endgültige Byte-Anzahlen. Bei ungültigen Nachweisen sperrt er die Session mit einem Protokollfehler. EOF bestätigt das Ende der Ausgabeerzeugung und das Erreichen des gespeicherten Endes. Ob alle erzeugten Bytes gespeichert wurden, siehst du an `OutputInfo.content_complete` und den Zählern für erzeugte und gespeicherte Bytes.

## Einen Bildschirm streamen

Verwende `session.open_screen_stream()` in einer Session, die beide Bildschirmstream-Methoden meldet. Der Stream verwendet standardmäßig den Hauptbildschirm. Wähle mit `target_id` einen anderen aus. Iteriere über `ScreenFrame`-Werte und lies pro Frame `jpeg`-Bytes, `width`, `height`, `sequence` und `captured_at_ms`. Beim Verlassen des Kontexts stoppt die Aufnahme und der Reader wird freigegeben.

```python
async with session.open_screen_stream(max_dimension=1280, min_interval_ms=1000) as stream:
    async for frame in stream:
        print(frame.sequence, frame.width, frame.height)
```

Der Stream überspringt standardmäßig unveränderte Aufnahmen zwischen regelmäßigen Auffrischungen. Übergib `diff_skip=False`, um jede Aufnahme zu erhalten.

## Timeouts, Abbruch und Quittungen

Weise jeder logischen Operation einen `EIPCallContext` zu. Ihre Operations-ID ist 1–128 Zeichen lang und von der JSON-RPC-Anfrage-ID getrennt. Der optionale `timeout_ms` ist ein positiver uint64. Behalte dieselbe Operations-ID beim Abgleich einer Operation nach den Quittungs- und Replay-Regeln ihrer Methode bei.

Ein explizites `timeout_ms` setzt das Zeitbudget der Operation. Die lokale Zulassung hat eine eigene Frist. Für das Warten auf die Antwort gilt das Operationsbudget plus der Zuschlag des Koordinators; ohne konfigurierten Anfrage-Timeout beträgt er 30 Sekunden. Bei einer 60-Sekunden-Operation sind damit bis zu 90 Sekunden Wartezeit auf die Antwort möglich. Ohne Operationsbudget gilt der konfigurierte Anfrage-Timeout. Die umschließenden Fristen für Initialisierung und Bereitschaft bleiben bestehen.

Prüfe nach Abbruch, Verbindungsverlust oder lokalem Timeout den Ausgang einer bereits gesendeten Mutation, bevor du über den nächsten Schritt entscheidest. Nutze `receipt.get`, ein laut Methode und Nachweisfenster zulässiges Replay oder eine Prüfung des nativen Zustands. Der Client wiederholt mehrdeutige Operationen nicht automatisch. `operation.cancel` fordert das Beenden an; prüfe die Zielressource, um den Endzustand zu bestätigen.

Eigene Transportintegrationen verwenden `RequestCoordinator` für den einzigen Reader des Devices, die Zuordnung von Anfragen und Antworten sowie die begrenzte Zulassung. `SessionRequester` verwaltet Session-bezogene Operationen und Übertragungen. Gibt ein Aufrufer eine bereits gesendete Anfrage auf, bleiben Zuordnung und Kapazitätsbelegung bis zur Antwort oder zum Transportende erhalten. Bei einem Abbruch durch den Aufrufer läuft ein gemeinsam genutzter Stdio-Schreibvorgang weiter. Normale Integrationen verwenden oberhalb dieser Bausteine `EIPSession` und ihren generierten Client.

## Fehlerreferenz

Unterscheide anhand der Ausnahme und ihrer Nachweise lokalen Zustand, Transportfehler und zugeordneten Daemon-Fehler:

| Ausnahme                  | Bedeutung und Nachweis                                                                      |
| ------------------------- | ------------------------------------------------------------------------------------------- |
| `EIPClientError`          | Basisklasse für Clientfehler                                                                |
| `EIPProtocolError`        | Ungültiges Framing, ungültige Zuordnung oder ungültiger Protokollnachweis                   |
| `EIPTransportError`       | Der Transport ist vor einer gültigen zugeordneten Antwort ausgefallen.                      |
| `EIPTransportClosedError` | Transport geschlossen, möglicherweise mit laufenden Anfragen                                |
| `EIPConnectionError`      | Fehler bei Verbindung oder Austausch; prüfe Operationsquittungen vor einer Wiederholung.    |
| `EIPRequestTimeoutError`  | Lokales Zeitlimit erreicht; prüfe `dispatched`.                                             |
| `EIPMethodError`          | Gültiger zugeordneter EIP-Fehler; prüfe den typisierten `error`.                            |
| `EIPSessionStateError`    | Ungültiger lokaler Session- oder Helferzustand oder nicht verfügbare Methode                |
| `EIPTransferError`        | Übertragung zurückgesetzt oder fehlgeschlagen; optionale Nachweise in `status` und `offset` |

Eigene Transporte implementieren `EIPTransport` und tauschen über `EIPTransportFrame` Werte vom Typ `ControlFrame` oder generierte binäre `DataFrame`-Werte aus. Erhalte Framing, Größenlimits, Serialisierung und Lebenszyklussemantik. Für die Bereitstellung bleibt der Host zuständig.

## Generierte Methodenreferenz

Importiere Parameter- und Ergebnismodelle, Enums, Codecs, `EIP_PROTOCOL_VERSION` und den Low-Level-`EIPClient` aus `a13n_envd_client.eip.v1`. Die Tabelle folgt den `METHODS`-Metadaten des Moduls. IDL und Generator definieren das Wire-Format. Ändere bei Schemaänderungen die IDL-Quelle und generiere die Client-Module neu.

Prüfe vor einem Methodenaufruf den initialisierten Deskriptor. Prüfe sowohl, ob die Python-Methode generiert wurde, als auch, ob der konfigurierte Daemon sie meldet.

Die nativen Leseoperationen für Barrierefreiheit unten verwenden Replay mit `active_only`. Native Mutationen nutzen exakte `computer.ax_*`-, `computer.uia_*`- und `computer.atspi_*`-Methoden mit typisierten Parametern und `AccessibilityMutationResult`. Für alle gilt `terminal_evidence`. Die generierte `METHODS`-Map führt jede genaue Operation auf, darunter 19 AX-, 32 UIA- und 30 AT-SPI-Mutationen. Prüfe vor dem Aufruf die ausgehandelte Methodenliste.

| EIP-Methode                    | Python-Methode                 | Parameter                         | Ergebnis                          | Replay-Klasse       |
| ------------------------------ | ------------------------------ | --------------------------------- | --------------------------------- | ------------------- |
| `browser.describe`             | `browser_describe`             | `BrowserDescribeParams`           | `BrowserState`                    | `ledger_external`   |
| `browser.open_cdp`             | `browser_open_cdp`             | `BrowserOpenCdpParams`            | `BrowserState`                    | `ledger_external`   |
| `browser.prepare`              | `browser_prepare`              | `BrowserPrepareParams`            | `BrowserState`                    | `ledger_external`   |
| `browser.stop`                 | `browser_stop`                 | `BrowserStopParams`               | `BrowserState`                    | `ledger_external`   |
| `computer.a11y_describe`       | `computer_a11y_describe`       | `ComputerA11yDescribeParams`      | `AccessibilityDescription`        | `active_only`       |
| `computer.a11y_find`           | `computer_a11y_find`           | `ComputerA11yFindParams`          | `AccessibilityTree`               | `active_only`       |
| `computer.a11y_inspect`        | `computer_a11y_inspect`        | `ComputerA11yInspectParams`       | `AccessibilityTree`               | `active_only`       |
| `computer.a11y_range`          | `computer_a11y_range`          | `ComputerA11yRangeParams`         | `AccessibilityRangeResult`        | `active_only`       |
| `computer.a11y_range_read`     | `computer_a11y_range_read`     | `ComputerA11yRangeReadParams`     | `AccessibilityRangeResult`        | `active_only`       |
| `computer.a11y_read`           | `computer_a11y_read`           | `ComputerA11yReadParams`          | `AccessibilityContent`            | `active_only`       |
| `computer.a11y_roots`          | `computer_a11y_roots`          | `ComputerA11yRootsParams`         | `AccessibilityTree`               | `active_only`       |
| `computer.read_clipboard`      | `computer_read_clipboard`      | `ComputerReadClipboardParams`     | `ComputerReadClipboardResult`     | `active_only`       |
| `computer.write_clipboard`     | `computer_write_clipboard`     | `ComputerWriteClipboardParams`    | `ComputerWriteClipboardResult`    | `terminal_evidence` |
| `computer.describe`            | `computer_describe`            | `ComputerDescribeParams`          | `ComputerDescribeResult`          | `active_only`       |
| `computer.observe`             | `computer_observe`             | `ComputerObserveParams`           | `ComputerObserveResult`           | `active_only`       |
| `computer.zoom`                | `computer_zoom`                | `ComputerZoomParams`              | `ComputerZoomResult`              | `active_only`       |
| `computer.close_observation`   | `computer_close_observation`   | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`       |
| `computer.open_screen_stream`  | `computer_open_screen_stream`  | `ComputerOpenScreenStreamParams`  | `ComputerOpenScreenStreamResult`  | `active_only`       |
| `computer.close_screen_stream` | `computer_close_screen_stream` | `ComputerCloseScreenStreamParams` | `ComputerCloseScreenStreamResult` | `active_only`       |
| `computer.click`               | `computer_click`               | `ComputerClickParams`             | `ComputerActionResult`            | `terminal_evidence` |
| `computer.move`                | `computer_move`                | `ComputerMoveParams`              | `ComputerActionResult`            | `terminal_evidence` |
| `computer.drag`                | `computer_drag`                | `ComputerDragParams`              | `ComputerActionResult`            | `terminal_evidence` |
| `computer.scroll`              | `computer_scroll`              | `ComputerScrollParams`            | `ComputerActionResult`            | `terminal_evidence` |
| `computer.type_text`           | `computer_type_text`           | `ComputerTypeTextParams`          | `ComputerActionResult`            | `terminal_evidence` |
| `computer.press_keys`          | `computer_press_keys`          | `ComputerPressKeysParams`         | `ComputerActionResult`            | `terminal_evidence` |
| `device.describe`              | `device_describe`              | `DeviceDescribeParams`            | `DeviceDescribeResult`            | `ledger_external`   |
| `device.metrics`               | `device_metrics`               | `DeviceMetricsParams`             | `DeviceMetricsResult`             | `ledger_external`   |
| `directory.list`               | `directory_list`               | `DirectoryListParams`             | `DirectoryListResult`             | `ledger_external`   |
| `egress.update`                | `egress_update`                | `EgressUpdateParams`              | `EgressUpdateResult`              | `ledger_external`   |
| `environment.describe`         | `environment_describe`         | `EnvironmentDescribeParams`       | `EnvironmentDescribeResult`       | `active_only`       |
| `environment.readiness`        | `environment_readiness`        | `EnvironmentReadinessParams`      | `EnvironmentReadinessResult`      | `active_only`       |
| `file.abort_writer`            | `file_abort_writer`            | `FileWriterAbortParams`           | `FileWriterAbortResult`           | `active_only`       |
| `file.close_reader`            | `file_close_reader`            | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`       |
| `file.commit_writer`           | `file_commit_writer`           | `FileWriterCommitParams`          | `FileWriterCommitResult`          | `terminal_evidence` |
| `file.copy`                    | `file_copy`                    | `FileCopyParams`                  | `FileCopyResult`                  | `terminal_evidence` |
| `file.discover_documents`      | `file_discover_documents`      | `FileDiscoverDocumentsParams`     | `FileDiscoverDocumentsResult`     | `active_only`       |
| `file.find`                    | `file_find`                    | `FileFindParams`                  | `FileFindResult`                  | `active_only`       |
| `file.list`                    | `file_list`                    | `FileListParams`                  | `FileListResult`                  | `active_only`       |
| `file.mkdir`                   | `file_mkdir`                   | `FileMkdirParams`                 | `FileMkdirResult`                 | `terminal_evidence` |
| `file.move`                    | `file_move`                    | `FileMoveParams`                  | `FileMoveResult`                  | `terminal_evidence` |
| `file.open_reader`             | `file_open_reader`             | `FileReaderOpenParams`            | `FileReaderOpenResult`            | `active_only`       |
| `file.open_writer`             | `file_open_writer`             | `FileWriterOpenParams`            | `FileWriterOpenResult`            | `active_only`       |
| `file.patch_text`              | `file_patch_text`              | `FilePatchTextParams`             | `FilePatchTextResult`             | `terminal_evidence` |
| `file.read_text`               | `file_read_text`               | `FileReadTextParams`              | `FileReadTextResult`              | `active_only`       |
| `file.remove`                  | `file_remove`                  | `FileRemoveParams`                | `FileRemoveResult`                | `terminal_evidence` |
| `file.search`                  | `file_search`                  | `FileSearchParams`                | `FileSearchResult`                | `active_only`       |
| `file.stat`                    | `file_stat`                    | `FileStatParams`                  | `FileStatResult`                  | `active_only`       |
| `file.tree`                    | `file_tree`                    | `FileTreeParams`                  | `FileTreeResult`                  | `active_only`       |
| `file.write_text`              | `file_write_text`              | `FileWriteTextParams`             | `FileWriteTextResult`             | `terminal_evidence` |
| `initialize`                   | `initialize`                   | `InitializeParams`                | `InitializeResult`                | `ledger_external`   |
| `operation.cancel`             | `operation_cancel`             | `OperationCancelParams`           | `OperationCancelResult`           | `active_only`       |
| `output.read`                  | `output_read`                  | `OutputReadParams`                | `OutputReadResult`                | `active_only`       |
| `output.release`               | `output_release`               | `OutputReleaseParams`             | `OutputReleaseResult`             | `terminal_evidence` |
| `port.inspect`                 | `port_inspect`                 | `PortInspectParams`               | `PortInspectResult`               | `active_only`       |
| `port.wait`                    | `port_wait`                    | `PortWaitParams`                  | `PortWaitResult`                  | `active_only`       |
| `process.close_stdin`          | `process_close_stdin`          | `ProcessCloseStdinParams`         | `ProcessCloseStdinResult`         | `terminal_evidence` |
| `process.inspect`              | `process_inspect`              | `ProcessInspectParams`            | `ProcessInspectResult`            | `active_only`       |
| `process.kill`                 | `process_kill`                 | `ProcessKillParams`               | `ProcessKillResult`               | `terminal_evidence` |
| `process.release`              | `process_release`              | `ProcessReleaseParams`            | `ProcessReleaseResult`            | `terminal_evidence` |
| `process.resolve_start`        | `process_resolve_start`        | `ProcessResolveStartParams`       | `ProcessStartResult`              | `active_only`       |
| `process.signal`               | `process_signal`               | `ProcessSignalParams`             | `ProcessSignalResult`             | `terminal_evidence` |
| `process.start`                | `process_start`                | `ProcessStartParams`              | `ProcessStartResult`              | `terminal_evidence` |
| `process.wait`                 | `process_wait`                 | `ProcessWaitParams`               | `ProcessWaitResult`               | `active_only`       |
| `process.write_stdin`          | `process_write_stdin`          | `ProcessWriteStdinParams`         | `ProcessWriteStdinResult`         | `terminal_evidence` |
| `receipt.get`                  | `receipt_get`                  | `ReceiptGetParams`                | `ReceiptGetResult`                | `active_only`       |
| `session.attach`               | `session_attach`               | `SessionAttachParams`             | `SessionOpenResult`               | `ledger_external`   |
| `session.close`                | `session_close`                | `SessionCloseParams`              | `SessionCloseResult`              | `ledger_external`   |
| `session.detach`               | `session_detach`               | `SessionDetachParams`             | `SessionDetachResult`             | `ledger_external`   |
| `session.keepalive`            | `session_keepalive`            | `SessionKeepaliveParams`          | `SessionKeepaliveResult`          | `ledger_external`   |
| `session.open`                 | `session_open`                 | `SessionOpenParams`               | `SessionOpenResult`               | `ledger_external`   |
| `shell.exec`                   | `shell_exec`                   | `ShellExecParams`                 | `ShellExecResult`                 | `terminal_evidence` |

Die genauen Felder und Validierungsregeln findest du im Schema des Anfragemodells:

```python
from a13n_envd_client.eip.v1 import FileReadTextParams, METHODS

schema = FileReadTextParams.model_json_schema()
assert "context" in schema["properties"]
assert "file.read_text" in METHODS
```

Der [EIP-Vertrag](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-envd) erläutert Ergebnisse, Quittungsfenster, Übertragungsintegrität und Kompatibilität. Halte dich bei der Wiederherstellung einer Mutation mit unklarem Ausgang an seine Replay-Regeln. Eine neue Operations-ID steht für einen neuen Auftrag.

## Prüfen und eine höherstufige API wählen

Führe die Client-Suite mit Protokoll-Fixtures in einem Repository-Checkout aus:

```console
uv run --locked pytest packages/a13n-envd-client/tests
```

Die Tests decken Framing, Sessions, Fehler, Übertragungen und Ausgabe ab. Verwende Envd-Integrationsprüfungen für native Bereinigung und Daemon-Verfügbarkeit. Der Host stellt die äußere Sandbox bereit. Wähle [Local Envd](index.md#try-local-envd) für Prozessstart und Laufzeiteinrichtung unter Host-Kontrolle oder [Environment-Operationen](../environments/operations.md) für Anwendungs-Tools.
