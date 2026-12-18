---
title: Provider konfigurieren
description: Erstelle validierte Provider-Konfigurationen, Rezepte und Zugangsdaten, um lokale Ausführungsumgebungen, Container und Cloud-Sandboxes bereitzustellen und anzubinden.
---

Wähle zunächst ein [Backend](index.md#choose-a-backend). Bereite dann Zielkonfiguration, Kontoeinstellungen und Zugangsdaten getrennt vor:

| Eingabe                                    | Inhalt                                                    | Beispiel                                                   |
| ------------------------------------------ | --------------------------------------------------------- | ---------------------------------------------------------- |
| Zielkonfiguration (`environment_model`)    | Workspace und Ausführungseinstellungen                    | Stammverzeichnis, Container-Mounts, erforderliche Methoden |
| Kontokonfiguration (`configuration_model`) | Backend-Adresse und Kontoauswahl                          | Docker Engine, E2B-Domain, HTTP-Endpunkt                   |
| Zugangsdaten (`credential_model`)          | Aktuelles Zugriffsgeheimnis                               | API-Schlüssel oder HTTP-EIP-Token                          |
| Laufzeitkomponente                         | Aktive Verbindung oder Laufzeit unter Kontrolle des Hosts | Gemeinsam genutztes Local-Envd-Device                      |
| `EnvironmentState`                         | Gespeicherte Referenz auf das ausgewählte Ziel            | Identität des Containers oder der Sandbox                  |

Rufe `definition.execution_connector(recipe, configuration=..., credential=..., state=...)` auf, um die Eingaben zu validieren und einen Connector zu erstellen. Rufe `open()` erst auf, wenn du Ausführungsressourcen anfordern willst. Nutze eine Host-Verbindung mit `runtime=...` und den Kontoeinstellungen; lass dabei `credential` weg.

Das Erstellen oder Starten verwalteter Ziele ist ein eigener Schritt. `management.open_provider(configuration=..., credential=...)` öffnet den Verwaltungsclient. Folge dafür [Lebenszyklus und Zustand](lifecycle.md). Speichere den Zielzustand für spätere Verbindungen und halte aktive Clients im Speicher. Um eine vorhandene Envd-Session fortzusetzen, nutze einen separaten [Wiederherstellungshinweis für Sessions](remote-envd.md#state-concurrency-and-recovery).

Die folgenden Abschnitte erklären die Auswahl pro Backend. Vollständige Schemata, Standardwerte und numerische Limits findest du in der [generierten Feldreferenz](configuration-reference.md).

## Ausgehende Host-Verbindungen

Setze für einen HTTP-Proxy `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` oder `NO_PROXY` in der Prozessumgebung des Hosts. Kleingeschriebene Varianten werden ebenfalls unterstützt. Diese Einstellungen steuern HTTP-Verbindungen des Hosts. Konfiguriere [Session-Egress](../a13n-envd/egress.md) separat für Befehle auf dem Device.

Lass die TLS-Prüfung aktiviert und verwende für private HTTPS-Endpunkte eine vertrauenswürdige CA. Setzt du `A13N_OUTBOUND_TLS_VERIFY=false`, bevor der Host einen eigenen HTTP-Client erstellt, entfallen Zertifikats- und Hostnamenprüfung. Vorhandene oder übergebene Clients, Anbieter-SDKs und WebSocket-Transporte behalten ihre eigenen TLS-Einstellungen. Siehe [Remote Envd](remote-envd.md#connect-to-an-existing-http-daemon) für Endpunkt und CA-Konfiguration.

## Direct Local

1. Setze `root.path` auf ein vorhandenes absolutes Verzeichnis des Hosts, wie im [Schnellstart](getting-started.md).
2. Behalte die Standardkonfiguration für reine Dateioperationen bei oder erlaube ausführbare Dateien anhand des [Befehlsbeispiels](commands.md).
3. Erstelle für Shell-Syntax ein Shell-Profil mit eindeutiger ID, absolutem Programmpfad, gegebenenfalls festen Argumenten und dem Dialekt `posix` oder `powershell`. Aktiviere den Login-Modus für eine unterstützte POSIX-Shell ausdrücklich. PowerShell-Profile unterstützen ihn nicht.
4. Lege den Zugriff auf Umgebungsvariablen fest. `inherit_environment` ist standardmäßig falsch. Ein leeres `allowed_environment_keys` verbietet das explizite Setzen und Entfernen aller Schlüssel. Liste zulässige Schlüssel auf oder verwende `None`, um alle zu erlauben.

Die Root-Konfiguration erlaubt Schreibzugriffe. Wenn der Harness-Mount nur als Referenz dienen soll, gib in seiner Berechtigungsobergrenze keine Schreibaktionen frei. Direct Local läuft unter dem Host-Konto ohne Betriebssystem-Sandbox. Da Direct Local zustandslos ist, verwendet sein Connector `state=None`.

Die Ressourcenlimits des Providers regeln Dateiinhalte, gleichzeitige Prozesse, Befehlslaufzeit und gespeicherte Ausgabe. Sie gelten unabhängig von den Anzeigelimits der Tools. Die Standardwerte stehen in der [Feldreferenz](configuration-reference.md).

## Local Envd

Konfiguriere Local Envd auf zwei Ebenen:

1. **Device starten.** Übergib der Host-Laufzeit eine `LocalEnvdLaunchConfiguration` mit Ausführungsidentität, Dateisystem-Sandbox, Netzwerkmodus, Standardverzeichnis, Programmverzeichnissen, Shell-Profilen und Ressourcenlimits. Programmverzeichnisse und Shell-Profile sind anfangs leer. Die [Host-Grenze](../a13n-envd/isolation.md) bestimmt die verfügbaren Isolationsfunktionen.
2. **Session und Verzeichnissicht auswählen.** Setze die Startrichtlinie unter `LocalEnvdEnvironmentConfiguration.session`: Arbeitsverzeichnis, Sandbox, `egress_mode`, `egress`, Lebenszyklus und verfügbare Befehle. Das äußere `working_directory` wählt die Verzeichnissicht. `required_methods` und `expected_boundary` validieren die resultierende Ausführung. Über einen gemeinsamen Host-Session-Owner können mehrere Sichten dieselbe Session nutzen. Die Dateisystemrichtlinie bestimmt den Zugriff des Workers; das Arbeitsverzeichnis der Sicht legt den Startpfad fest.

Ohne Arbeitsverzeichnis gilt der Device-Standard. Speichert ein Host die Run-Auswahl, muss er vor der Annahme von Arbeit ein explizites Verzeichnis auflösen. Stimme die Ausgabelimits aufeinander ab: Vorschauen müssen in den jeweiligen Stream passen, jede Session reserviert beide Streams, und die Session-Spools müssen innerhalb der Device-Quote bleiben.

Halte den gemeinsam genutzten `LocalEnvdProviderRuntime` offen, bis alle nutzenden Ausführungen geschlossen sind. Schließe ihn anschließend separat oder verlasse seinen asynchronen Kontext. Beim Schließen gibt die Ausführung ihre Nutzung frei. Nach der letzten Freigabe trennt ein gemeinsamer Session-Owner die Session und bewahrt den Wiederherstellungszustand. Local Envd steht für Bibliotheksaufrufer und Harness UI bereit. Service bietet diesen Provider nicht an.

## Docker

Unter [Docker-Laufzeit](providers.md#docker-runtime) findest du Zieleinstellungen, Image-Anforderungen und gemeinsam genutzte Engine-Clients. In der Feldreferenz verwaltet `DockerRecipe` ein Ziel, während `DockerEnvironmentConfiguration` die Verbindung zum ausgewählten Ziel herstellt.

## Cloud-Provider

Unter [Cloud-Provider](cloud-providers.md) findest du Kontoeinstellungen, Zugangsdaten, Laufzeitunterschiede und Desktop-Vorbereitung. Die [Feldreferenz](configuration-reference.md#cloud-providers) trennt Harness-Eingaben für feste Ziele von Service-Verwaltungsrezepten, die automatisch Images oder Snapshots vorbereiten können. Das Erstellen des Connectors legt noch kein kostenpflichtiges Ziel an.

### E2B

Einrichtung und Limits findest du unter [E2B](cloud-providers.md#e2b-runtime).

### Daytona

Einrichtung und Limits findest du unter [Daytona](cloud-providers.md#daytona).

### Modal

Einrichtung und Limits findest du unter [Modal](cloud-providers.md#modal).

### Vercel Sandbox

Einrichtung und Limits findest du unter [Vercel Sandbox](cloud-providers.md#vercel-sandbox).

### Fly.io Sprites

Einrichtung und Limits findest du unter [Fly.io Sprites](cloud-providers.md#flyio-sprites).

### boxd

Einrichtung und Limits findest du unter [boxd](cloud-providers.md#boxd).

### kosa8

Einrichtung und Limits findest du unter [kosa8](cloud-providers.md#kosa8).

## Remote Envd über HTTP oder WebSocket

1. Registriere oder wähle das extern verwaltete Device. `RemoteEnvdStateData.device_id` identifiziert es.
2. Lege die Startrichtlinie unter `RemoteEnvdEnvironmentConfiguration.session` fest, einschließlich optionalem `egress_mode` und `egress` mit ausschließlich Referenzen. Setze das äußere `working_directory` für die Verzeichnissicht, dazu `required_methods` und optional `expected_boundary`. Die Session-Freigaben müssen innerhalb der Deployment-Obergrenze des Daemons liegen.
3. Übergib die Transporteinstellungen. HTTP verwendet einen `endpoint` und separate `HttpEnvdCredential`. WebSocket nutzt den authentifizierten Connector bzw. die authentifizierte Laufzeit des Hosts.
4. Öffne eine Ausführung, um die Session anzufordern, und schließe sie nach Gebrauch. Bereitstellung, Stopp, Löschen und Keepalive des Ziels bleiben beim externen Verantwortlichen.

HTTP verwendet standardmäßig zehn Sekunden für die Initialisierung, 30 Sekunden pro Anfrage und bis zu 32 laufende Anfragen. Unverschlüsselte private Verbindungen erfordern eine ausdrückliche Freigabe. WebSocket verwendet standardmäßig zehn Sekunden für den Verbindungsaufbau. Die Host-Laufzeit verwaltet die Verbindung und Protokolleinstellungen. Diese Provider-Standardwerte unterscheiden sich von denen des Low-Level-Clients.

Weiter geht es unter [Remote Envd](remote-envd.md) zur Transporteinrichtung oder beim [Python-EIP-Client](../a13n-envd/python-client.md) zu direkten Session-Operationen.
