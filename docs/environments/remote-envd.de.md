---
title: Mit Remote Envd verbinden
sidebarTitle: Remote Envd
description: Verbinde vorhandene Rechner, VMs oder Container mit Envd über direktes HTTP(S) oder Reverse-WebSocket-Tunnel mit deinem Host.
---

Verbinde dich mit einem extern betriebenen Rechner, auf dem `a13n-envd` läuft. Beide Verbindungsrichtungen stehen zur Verfügung:

- **`http_envd`:** Dein Host baut eine Verbindung zu einem vorhandenen HTTP(S)-Envd-Daemon auf.
- **`websocket_envd`:** Envd baut eine ausgehende Verbindung zum WebSocket-Listener deines Hosts auf. Das funktioniert auch hinter NAT oder einer Firewall.

Beide Provider stellen nur die Verbindung her. Beim Schließen einer Ausführung wird die Session getrennt; der Remote-Rechner und die Workspace-Dateien bleiben erhalten.

## Mit vorhandenem HTTP-Daemon verbinden

Übergib den HTTPS-Basis-Origin des Daemons (oder Loopback-HTTP), die erwartete `device_id` und das Bearer-Token an den integrierten Provider `http_envd`. Kapsle ihn dann in [`PreparedSource`](../a13n-harness/environments.md#supply-a-source):

```python
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers

(http_envd,) = select_builtin_environment_providers(("http_envd",))
connector = http_envd.execution_connector(
    {"working_directory": "/work/project"},
    configuration={"endpoint": "https://envd.example.com"},
    credential={"token": token_from_your_secret_store},
    environment_id="env-my-project",
    state=EnvironmentState(
        provider_key=http_envd.type,
        state_version="1",
        state={"device_id": "env-remote-machine"},
    ),
)
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

Lass für Remote-Endpunkte die TLS-Prüfung aktiviert. Eigene CAs konfigurierst du über `HttpEnvdProviderRuntime.verify`.

## Reverse-WebSocket-Host integrieren

Halte eine `WebSocketEnvdConnections`-Registry in deinem Serverprozess, authentifiziere eingehende `eip.v1`-Upgrades und erstelle einen Connector für `websocket_envd`:

```python
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.providers.environment.remote_envd.configuration import WebSocketEnvdConnectionConfiguration
from a13n_harness.providers.environment.remote_envd.websocket import WebSocketEnvdProviderRuntime

# 1. Inside your authenticated WebSocket route handler:
# await connections.attach(trusted_registration.device_id, connection)

# 2. Build a connector targeting the attached device_id:
(websocket_envd,) = select_builtin_environment_providers(("websocket_envd",))
connector = websocket_envd.execution_connector(
    {"working_directory": "/work/project"},
    environment_id="env-my-project",
    state=EnvironmentState(
        provider_key=websocket_envd.type,
        state_version="1",
        state={"device_id": "env-remote-machine"},
    ),
    runtime=WebSocketEnvdProviderRuntime(
        connections, WebSocketEnvdConnectionConfiguration(connection_timeout=30)
    ),
)
```

## Session-Egress und Referenzen auf Zugangsdaten

Übergib die `session`-Richtlinie im Connector-Rezept. Auf einem kompatiblen Linux-Envd kannst du damit kontrollierten Egress erzwingen und Host-Geheimnisse über Platzhalter einsetzen. Über `session.isolation` wählst du alternativ Gast-VM-Isolation:

```python
recipe = {
    "working_directory": "/work/project",
    "session": {
        "egress_mode": "controlled",
        "egress": {
            "destinations": {"mode": "allowlist", "hosts": ["api.github.com"]},
            "secrets": [{
                "env": "GH_TOKEN",
                "source": {"kind": "environment", "name": "HOST_GITHUB_TOKEN"},
                "inject_hosts": ["api.github.com"],
            }],
        },
    },
}
```

Die Voraussetzungen für den Daemon stehen unter [Kontrollierter Session-Egress](../a13n-envd/egress.md) und [Ausführungsisolation](../a13n-envd/isolation.md).

## Zustand, Gleichzeitigkeit und Wiederherstellung

- **`EnvironmentState`** speichert die portable `device_id` ohne URLs oder Geheimnisse.
- **`EnvdSessionRecovery`** (`a13n_harness.environment.session_recovery`) speichert für den Host einen privaten `EnvdSessionState`-Checkpoint. Aufeinanderfolgende Runs können sich damit innerhalb derselben Daemon-Generation erneut an dieselbe weiterbestehende Session anbinden, ohne Befehle mit unklarem Ausgang zu wiederholen.

## Mit Service verbinden

- **Harness UI:** Kopple mit `a13n-envd connect` ([Envd verbinden und freigeben](../a13n-harness-ui/environments-and-projects.md#connect-and-approve-envd)), binde über [Device-Bindings hinzufügen](../a13n-harness-ui/environments-and-projects.md#add-device-bindings) an, [aktiviere Befehle](../a13n-envd/configuration.md#enable-commands), bewahre [gespeicherte Instanzen und Hosts](../a13n-envd/configuration.md#saved-instances-and-hosts) auf oder [widerrufe die Freigabe eines Devices](../a13n-harness-ui/environments-and-projects.md#revoke-a-device).
- **Service:** Kopple ausgehend über [Einen Client-Rechner verbinden](../a13n-service/environments.md#connect-a-client-computer) oder registriere einen HTTP-Daemon über [Ein externes Ziel registrieren](../a13n-service/environments.md#register-an-external-target).
