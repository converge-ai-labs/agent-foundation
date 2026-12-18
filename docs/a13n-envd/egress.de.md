---
title: Ausgehender Netzwerkzugriff pro Session
description: In Envd pro Session erlaubte Domains festlegen und rotierte HTTPS-Zugangsdaten über den lokalen Egress-Proxy einfügen, ohne sie den Prozessen offenzulegen.
---

Mit kontrolliertem ausgehendem Netzwerkzugriff kann eine Linux-Session freigegebene Zielhosts aufrufen. Die Befehlsumgebung erhält dabei nur undurchsichtige Platzhalter, sogenannte Sentinels. Der Envd-Broker läuft außerhalb des Workers. Er prüft die Ziele, setzt die echten Zugangsdaten in die Header erlaubter HTTPS-Anfragen auf Port `443` ein und schwärzt exakte Treffer für diese Werte in den Antworten.

Aktiviere die Funktion am Daemon (`A13N_ENVD_EGRESS_MODE=controlled`, `--egress-mode controlled` oder per JSON-Konfiguration). Die Ausführungsumgebung benötigt Linux 6.1.2 oder neuer, Root-Berechtigungen für Namespaces, `seccomp`, `pidfds` sowie `/usr/bin/unshare`, `/usr/sbin/ip`, `/usr/sbin/nft` und `/usr/bin/ldd`. Im [Sandbox-Image](sandbox.md) sind diese Werkzeuge bereits installiert:

```json
{
  "full_control": true,
  "default_working_directory": "/workspace",
  "egress": {"mode": "controlled"}
}
```

## Session mit kontrolliertem Netzwerkzugriff öffnen und Zugangsdaten einfügen

Übergib beim Aufruf von `session.open` den Wert `egress_mode: "controlled"` und eine explizite `egress`-Richtlinie:

```json
{
  "expected_device_id": "device-example",
  "expected_generation": 123,
  "required_methods": [],
  "configuration": {
    "working_directory": "/workspace",
    "egress_mode": "controlled",
    "egress": {
      "destinations": {"mode": "allowlist", "hosts": ["api.github.com"]},
      "secrets": [
        {
          "env": "GH_TOKEN",
          "value": "<real token supplied by the trusted caller>",
          "inject_hosts": ["api.github.com"]
        }
      ]
    }
  }
}
```

Befehle erhalten in `$GH_TOKEN` einen Sentinel (`{"env": "GH_TOKEN", "sentinel": "a13n_...", "inject_hosts": ["api.github.com"]}`). Der Kernel leitet den gesamten Netzwerkverkehr über den Broker, sodass keine `HTTP_PROXY`-Variablen nötig sind:

```bash
curl https://api.github.com/user -H "Authorization: Bearer $GH_TOKEN"
# Bei sudo die Variablen für das CA-Bundle der Session bei Bedarf beibehalten:
sudo --preserve-env=SSL_CERT_FILE,CURL_CA_BUNDLE curl https://api.github.com/
```

```mermaid
flowchart TB
    Caller["Vertrauenswürdiger Aufrufer"] -->|"session.open mit geheimen Werten"| Envd["Envd"]
    subgraph Session["Session mit kontrolliertem Netzwerkzugriff"]
        Command["Befehl: GH_TOKEN enthält den Sentinel"]
    end
    Envd --> Command
    Command -->|"Kernel leitet den gesamten Verkehr weiter"| Broker["Envd-Broker"]
    Broker -->|"Erlaubter Host: echter Geheimwert im HTTPS-Header"| Upstream["api.github.com"]
    Broker -->|"Nicht gelistete oder nicht öffentliche Adresse"| Refused["Abgelehnt"]
```

Envd setzt `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE` und `NODE_EXTRA_CA_CERTS` auf ein CA-Bundle, das die System-CAs und die CA der Session enthält. Für abgefangenen HTTPS-Verkehr auf Port `443` unterstützt Envd HTTP/1.1. Auf Port `80` lehnt Envd Header mit Sentinels ab und fügt keine geheimen Werte ein.

## Zielrichtlinien und Rotation im laufenden Betrieb

| `destinations`-Richtlinie                            | Ausgehender Netzwerkzugriff                                                                                                                                        |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `{"mode": "public"}`                                 | Öffentliche DNS-Hostnamen zulassen (`inject_hosts` bestimmt weiterhin, wo geheime Werte eingefügt werden)                                                          |
| `{"mode": "allowlist", "hosts": []}`                 | Jeglichen externen Netzwerkzugriff sperren                                                                                                                         |
| `{"mode": "allowlist", "hosts": ["api.github.com"]}` | Nur exakt aufgeführte DNS-Hostnamen oder öffentliche IP-Adressen zulassen (keine Wildcards; private IP-Adressen, Loopback- und Metadatenadressen bleiben gesperrt) |

Mit `egress.update` rotierst du Zugangsdaten oder änderst erlaubte Hosts atomar, ohne die Session neu zu starten. Bei der Rotation bleibt der Sentinel unverändert, sodass laufende Prozesse bei ihrer nächsten HTTPS-Anfrage bereits die neuen Zugangsdaten verwenden:

```json
{
  "jsonrpc": "2.0",
  "id": 7,
  "eip_session": "session-example",
  "method": "egress.update",
  "params": {
    "expected_revision": 1,
    "destinations": {"mode": "allowlist", "hosts": ["api.github.com", "example.com"]},
    "set_secrets": [
      {"env": "GH_TOKEN", "value": "<replacement token>", "inject_hosts": ["api.github.com"]}
    ],
    "remove_secrets": []
  }
}
```

## Dateien, Sockets und Lebensdauer

Befehle und Dateioperationen teilen sich einen dedizierten Worker. Envd blendet die Daemon-Konfiguration, Transport-Zugangsdaten und den Broker-Zustand aus, bevor es den Worker klont. Sowohl `sandbox.mode: disabled` (mit nativem `sudo`) als auch `sandbox.mode: restricted` verhindern Ausbrüche über Namespaces oder Mounts, Raw-Packet-Sockets, Berechtigungen zur Netzwerkadministration und Umgehungen über `io_uring`. Nutze kontrollierten ausgehenden Netzwerkzugriff in kurzlebigen Sandboxes ohne fremde privilegierte Daemons oder eingebundene Docker- oder Proxy-Sockets. Sobald die Session geschlossen wird oder abläuft, trennt Envd den Worker vom Netzwerk und löscht die geheimen Werte aus dem Arbeitsspeicher.

## Sandbox-Image prüfen

Prüfe eigene Linux-Sandbox-Images in einem kurzlebigen Container mit den EIP-Integrationstests aus dem Repository. Frühere Testergebnisse für Cloud-Provider findest du unter [Frühere Cloud-Tests](egress-validation.md):

```bash
python3 crates/a13n-envd/tests/egress_linux.py /path/to/a13n-envd
python3 crates/a13n-envd/tests/execution_linux.py /path/to/a13n-envd --controlled
```
