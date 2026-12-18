---
title: Se connecter à Envd distant
sidebarTitle: Envd distant
description: Reliez à votre hôte des machines physiques, des VM ou des conteneurs Envd existants via HTTP(S) direct ou WebSocket inversé.
---

Connectez-vous à une machine sous la responsabilité d’un opérateur qui exécute `a13n-envd`. Deux sens de connexion sont possibles :

- **`http_envd` :** votre hôte se connecte au démon Envd HTTP(S) existant.
- **`websocket_envd` :** Envd ouvre une connexion sortante vers le point d’écoute WebSocket de l’hôte, y compris derrière un NAT ou un pare-feu.

Les deux fournisseurs gèrent uniquement la connexion : fermer l’exécution détache la Session et conserve la machine distante ainsi que les fichiers de l’espace de travail.

## Connexion à un démon HTTP existant

Transmettez l’origine HTTPS de base du démon (ou HTTP sur la boucle locale), le `device_id` attendu et le jeton Bearer au fournisseur intégré `http_envd`, puis encapsulez-le dans [`PreparedSource`](../a13n-harness/environments.md#supply-a-source) :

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

Gardez la vérification TLS active pour les points d’accès distants. Configurez les AC personnalisées via `HttpEnvdProviderRuntime.verify`.

## Intégrer un hôte WebSocket inversé

Gérez un registre `WebSocketEnvdConnections` dans votre processus serveur. Authentifiez les demandes entrantes de mise à niveau `eip.v1`, puis construisez un connecteur `websocket_envd` :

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

## Trafic sortant de la Session et références aux identifiants

Fournissez la politique `session` dans la recette du connecteur pour contrôler le trafic sortant et injecter les secrets détenus par l’hôte sous forme de valeurs de substitution sur un Envd Linux compatible. Vous pouvez aussi sélectionner l’isolation par VM invitée via `session.isolation` :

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

Consultez [Trafic sortant contrôlé](../a13n-envd/egress.md) et [Isolation de l’exécution](../a13n-envd/isolation.md) pour les prérequis côté démon.

## État, concurrence et reprise

- **`EnvironmentState`** conserve le `device_id` portable, sans URL ni secret.
- **`EnvdSessionRecovery`** (`a13n_harness.environment.session_recovery`) conserve un checkpoint `EnvdSessionState` privé de l’hôte. Des exécutions successives peuvent ainsi se rattacher à la même Session conservée dans la génération courante du démon, sans rejouer de commandes à l’issue incertaine.

## Connexion à Service

- **Harness UI :** associez Envd avec `a13n-envd connect` ([Connecter et approuver Envd](../a13n-harness-ui/environments-and-projects.md#connect-and-approve-envd)), [ajoutez des liaisons d’appareil](../a13n-harness-ui/environments-and-projects.md#add-device-bindings), [autorisez les commandes](../a13n-envd/configuration.md#enable-commands), conservez les [instances et hôtes enregistrés](../a13n-envd/configuration.md#saved-instances-and-hosts) ou [révoquez un appareil](../a13n-harness-ui/environments-and-projects.md#revoke-a-device).
- **Service :** pour une connexion sortante, suivez [Connecter un ordinateur client](../a13n-service/environments.md#connect-a-client-computer). Pour un démon HTTP, suivez [Enregistrer une cible externe](../a13n-service/environments.md#register-an-external-target).
