---
title: Befehle ausführen und Prozesse beobachten
sidebarTitle: Befehle und Prozesse
description: Führe einzelne Shell-Befehle aus oder starte Hintergrundprozesse mit wiederholt lesbaren Ausgabeseiten, stdin-Streaming und Signalsteuerung.
---

Wähle `environment.operations.shell`, wenn du ein Vordergrundergebnis mit begrenzter Ausgabe brauchst. Wähle `environment.operations.processes`, wenn du einen Befehl über mehrere Aufrufe hinweg beobachten oder steuern willst. Diese Seite nutzt typisierte Provider-APIs. Harness-Tools wie `shell_exec` und `shell_wait` haben eigene Signaturen.

Erlaube bei Direct Local vor dem Befehlsstart das ausführbare Programm oder konfiguriere ein Shell-Profil. Im Schnellstart für reine Dateioperationen bleiben Befehle deaktiviert. Befehle laufen unter deinem Host-Konto mit dem zugeordneten Verzeichnis als Arbeitswurzel. Für Betriebssystem-Sandboxing nutze Local Envd oder Docker.

## Ein freigegebenes Programm ausführen

Wenn `a13n-harness` in deiner Python-Umgebung installiert ist:

1. Speichere das folgende Programm als `command_example.py`.
2. Führe `python command_example.py` aus.
3. Die Ausgabe sollte `hello from command` enthalten, und der Prozess sollte erfolgreich enden. Das Programm prüft Exit-Code und erfasstes stdout.

Das Programm erlaubt die aufgelöste Python-Binärdatei, ordnet ein temporäres Verzeichnis `/` zu und öffnet einen einzelnen Ausführungsbereich. Es läuft lokal ohne Agent, Netzwerk, Container oder Modellkonto:

```python
import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.retention import EnvironmentOutputPolicy


async def main() -> None:
    (direct_local,) = select_builtin_environment_providers(("direct_local",))
    with TemporaryDirectory(prefix="a13n-command-") as temporary:
        executable = str(Path(sys.executable).resolve())
        connector = direct_local.execution_connector(
            {
                "root": {"path": str(Path(temporary).resolve())},
                "allowed_executables": [executable],
            },
            environment_id="command-example",
        )
        async with await connector.open() as environment:
            shell = environment.operations.shell
            if shell is None:
                raise RuntimeError("Shell operations are unavailable")
            result = await shell.exec(
                CommandRequest(
                    command=ArgvCommand(
                        executable=executable,
                        arguments=("-c", "print('hello from command')"),
                    ),
                    cwd="/",
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=4096,
                        max_output_bytes=4096,
                        overflow="fail",
                    ),
                )
            )
            assert result.status.exit_code == 0
            assert result.output.stdout.inline == b"hello from command\n"
            print(result.output.stdout.inline.decode(), end="")


asyncio.run(main())
```

Triff in deinem Programm dieselben drei Entscheidungen: Erlaube das Programm, wähle sein Arbeitsverzeichnis und setze eine begrenzte Ausgaberichtlinie. `ArgvCommand` übergibt das Argumenttupel direkt, ohne dass eine Shell es auswertet. Für Pipes und andere Shell-Syntax konfiguriere ein Shell-Profil und übergib seine ID an `ShellCommand(profile_id=..., script=..., login=...)`.

## Felder einer Befehlsanfrage

| Feld              | Standardwert oder Bedeutung                                                                                           |
| ----------------- | --------------------------------------------------------------------------------------------------------------------- |
| `command`         | Erforderliches `ArgvCommand` oder `ShellCommand`                                                                      |
| `cwd`             | Optionaler logischer Arbeitspfad in dieser Ausführungsumgebung                                                        |
| `environment`     | `CommandEnvironment(set={}, unset=())`; Änderungen werden gegen die Provider-Richtlinie geprüft.                      |
| `network`         | `configured`; `deny` fordert eine Netzwerksperre an. Kann der Provider sie nicht durchsetzen, lehnt er den Befehl ab. |
| `limits`          | `CommandLimits()` mit optionaler maximaler Laufzeit, stdin-Bytes, Prozessanzahl, Arbeitsspeicher und CPU-Zeit         |
| `initial_stdin`   | Beim Start optional bereitgestellte Bytes                                                                             |
| `keep_stdin_open` | Standardmäßig falsch. Aktiviere den Schalter, wenn du später in stdin schreiben willst.                               |
| `output_policy`   | Erforderliche endliche Inline- und Gesamtgrenzen sowie Verhalten bei Überschreitung                                   |

Setze vor dem Start `keep_stdin_open=True`, wenn du später Eingaben schreiben willst. Fordere nur Limits an, die der Provider unterstützt. Nicht unterstützte Limits führen vor der Auslösung zu einem Fehler. E2B bietet etwa Anfrage-Timeouts und Sandbox-TTL, lehnt aber Echtzeitlimits pro Befehl ab. Numerische Limits müssen, soweit anwendbar, positiv und endlich sein.

Halte Anfragewerte innerhalb der gemeinsamen Grenzen. Schlüssel von Umgebungsvariablen müssen nicht leer, über Setzen und Entfernen hinweg eindeutig und frei von NUL und `=` sein. Werte dürfen kein NUL enthalten. Pro Anfrage sind bis zu 1.024 Umgebungseinträge zulässig. Befehlswerte müssen nicht leer und frei von NUL sein; höchstens 1.025 Werte und 1 MiB kodierte Bytes sind zulässig. Die Provider-Richtlinie kann diese Grenzen weiter einschränken.

## Starten, prüfen, warten und freigeben

Öffne für einen lange laufenden Befehl eine Ausführung und hole ihre optionale `processes`-Schnittstelle:

1. Rufe `start(request)` einmal auf und bewahre das zurückgegebene Handle auf.
2. Lies die Ausgabe und prüfe den Status über dieses Handle. Verwende einen begrenzten `wait`-Aufruf, wenn du auf den Abschluss warten musst.
3. Wenn deine Anwendung den Befehl beenden muss, verwende ausdrücklich ein unterstütztes Signal oder `kill`.
4. Gib die Beobachtung danach frei. `release` trennt die Ausgabebeobachtung und lässt den Hintergrundprozess weiterlaufen.

Wähle nur von der Ausführung gemeldete Aktionen:

| Methode                                              | Verhalten                                                                                                               |
| ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `start(request)`                                     | Gibt `ProcessStartResult` mit gebundenem Prozess-Handle und Quittung zurück.                                            |
| `list(limit=...)`                                    | Begrenzte Prozesssuche, sofern unterstützt; bindet keine Ausgabe an.                                                    |
| `rebind(identity, output_policy=...)`                | Bindet einen dafür geeigneten vorhandenen nativen Prozess ausdrücklich an, sofern unterstützt.                          |
| `inspect(handle)`                                    | Liest aktuellen Status und verfügbare Metadaten.                                                                        |
| `wait(handle, condition=..., timeout_seconds=...)`   | Wartet bis zu `timeout_seconds` auf `initial_terminal` oder `tree_cleaned`. Bei Warte-Timeout läuft der Prozess weiter. |
| `read_output(handle, ..., policy=...)`               | Begrenzte Beobachtung von stdout und stderr über explizite Cursor oder Offsets.                                         |
| `write_stdin(handle, data, close_after_write=False)` | Schreibt Bytes und meldet die angenommene Anzahl und den Eingabezustand.                                                |
| `close_stdin(handle)`                                | Schließt die Eingabe, ohne Ausgabe zu lesen.                                                                            |
| `signal(handle, "interrupt" or "terminate")`         | Unterstützte kooperative Steuerung                                                                                      |
| `kill(handle)`                                       | Separater, erzwungener Stopp                                                                                            |
| `release(handle)`                                    | Löst die Ausgabebeobachtung, während der Prozess weiterläuft.                                                           |

Unterscheide Befehlsende, Ausgabeende und Bereinigung des Prozessbaums. `initial_terminal` meldet den Endstatus des Befehls; der Prozessbaum muss möglicherweise noch bereinigt werden. Prüfe Phase, Beendigungsgrund, Exit-Code oder Signal, Zeitstempel und Ergebnis der Bereinigung, soweit verfügbar. Prüfe bei `missing` oder `unknown` zuerst die Zielumgebung, bevor du den Befehl erneut startest.

Verwende das vom Provider gelieferte Handle unverändert. `ProcessIdentity` identifiziert Provider, Ausführungsumgebung, Generation und nativen Prozess. Der Zugriff hängt weiterhin von der aktuellen Ausführung ab. Nutze `list` und `rebind` nur, wenn sie gemeldet werden. Run-lokale Harness-Prozessreferenzen gehören nicht in Provider-Aufrufe.

## Gespeicherte Ausgabe lesen

Setze vor dem Start `EnvironmentOutputPolicy`. Sie braucht positive Werte für `max_inline_bytes` und `max_output_bytes`, wobei das Inline-Limit das Gesamtlimit nicht überschreiten darf. Setze außerdem `overflow="fail"`, `"truncate"` oder `"retain"`. Diese Richtlinie gilt für Environment-Operationen. `ToolOutputPolicy` kennt andere Werte für das Verhalten bei Überschreitung, darunter `spill`.

Lies Prozessausgaben in begrenzten Seiten:

1. Rufe `read_output()` mit getrennten stdout- und stderr-Cursorn oder Start-Offsets und einer Richtlinie auf. Verwende `wait_seconds`, wenn der Lesevorgang auf Ausgabe warten soll. Der Standard ist null.
2. Ordne jeden zurückgegebenen Chunk bei seinem `start_offset` ein und bewahre den nächsten Cursor für den Stream auf. Lesen verbraucht keine Bytes; denselben Bereich kannst du gefahrlos erneut lesen.
3. Prüfe in `read_output()` `available_start` und `available_end`, Erfassungsart, Abdeckung, Herkunft, Anzahl verworfener und erzeugter Bytes und Abschluss-Flags, um die vollständige Aufbewahrung des Streams zu bestätigen.

Verwende die separate `outputs`-Schnittstelle, um eine gespeicherte Ausgabereferenz zu lesen oder freizugeben. Übergib jeden gebundenen Wert seiner zuständigen API: Prozess-Handle, Ausgabereferenz und Ausgabe-Cursor sind verschieden. Reguläres `shell.exec` liefert begrenzte Inline-Ausgabe und gibt seine Aufbewahrungsressourcen vor der Rückkehr frei.

Bei SDK-Textbeobachtungen können Gesamtzahlen des Produzenten unbekannt sein oder Teile der Historie fehlen. Weiteres Warten kann weder verworfene Bytes wiederherstellen noch das Beobachtungsbudget zurücksetzen. Schreibe eine Anwendungs-Logdatei mit definierter Aufbewahrung, wenn du über dieses Budget hinaus vollständige Ausgabe brauchst. Prüfe nach einer Trennung oder fehlenden Beobachtung den Ausgang des Befehls, bevor du ihn erneut ausführst.

## Ports und Lebenszyklus

Wenn die Ausführung die optionale `ports`-Schnittstelle meldet, kannst du damit darauf warten, dass ein Dienst lauscht. Rufe `inspect(PortTarget(...))` für eine einzelne Beobachtung auf oder `wait(target, desired="listening" or "not_listening", timeout_seconds=...)` für begrenztes Warten. `PortTarget` akzeptiert Ports von 1 bis 65.535 und eine Adressauswahl: standardmäßig `loopback` oder, wo unterstützt, `any`.

Envd stellt Port-Beobachtung bereit. Direct Local aktiviert sie ebenfalls, wenn `allowed_ports` nicht leer ist, auch bei einer reinen Dateiausführung. Direct Local prüft nur erlaubte Ports auf `127.0.0.1` und lehnt `address="any"` ab. Die Beobachtung veröffentlicht weder den Dienst noch einen öffentlichen Tunnel.

Schließe jeden Ausführungsbereich nach Gebrauch. Das Schließen gibt seine Ressourcen frei, ohne das zugrundeliegende Ziel zu stoppen oder zu löschen. Ob Prozesse weiterlaufen, hängt vom Backend ab. Trenne [Wiederherstellung im Lebenszyklus](lifecycle.md) von der erneuten Ausführung eines Befehls.
