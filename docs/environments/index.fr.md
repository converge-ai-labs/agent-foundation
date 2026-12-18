---
title: Environnements
sidebarTitle: Vue d’ensemble
description: Une interface unifiée pour les environnements d’exécution et les sandboxes des agents IA. Lisez des fichiers, lancez des commandes shell et automatisez des tâches sur le bureau, en local, dans des conteneurs ou dans des sandboxes cloud.
---

**Environnements** fournit une interface d’exécution portable pour accéder aux systèmes de fichiers, lancer des processus et interagir avec un bureau graphique. Votre application ou votre agent utilise la même API dans un répertoire local, un conteneur Docker ou une microVM dans le cloud.

L’interface est incluse dans `a13n-harness`. Vous pouvez aussi l’utiliser comme bibliothèque Python autonome, sans LLM.

## Premiers pas

Suivez le [démarrage rapide](getting-started.md) pour ouvrir un espace de travail, écrire et lire un fichier, puis libérer les ressources. Passez ensuite au guide qui correspond à votre tâche :

| Tâche                                                                        | Guide                                                                            |
| :--------------------------------------------------------------------------- | :------------------------------------------------------------------------------- |
| **Sélectionner une cible d’exécution**                                       | [Choisir un backend](#choose-a-backend) (en local, Docker, E2B, sandboxes cloud) |
| **Configurer les identifiants et les options d’exécution**                   | [Configuration des fournisseurs](configuration.md)                               |
| **Exécuter des commandes et inspecter les flux**                             | [Commandes et processus](commands.md)                                            |
| **Inspecter des fichiers, effectuer des recherches et limiter les lectures** | [Opérations](operations.md)                                                      |
| **Gérer le cycle de vie des cibles et se reconnecter**                       | [Cycle de vie et état](lifecycle.md)                                             |
| **Se connecter à un daemon existant via EIP**                                | [Envd distant](remote-envd.md)                                                   |
| **Fournir des outils d’exécution aux agents**                                | [Intégration à Harness](../a13n-harness/environments.md)                         |

## Choisir un backend

Deux modes d’exécution sont disponibles :

- **Exécution native :** elle utilise les API de fichiers et de shell du backend (`direct_local`, `docker`, `e2b`, `vercel`, `sprites`, `boxd`, `kosa8`).
- **Exécution avec Envd :** elle se connecte à `a13n-envd` via le protocole EIP (Environment Interaction Protocol). Vous bénéficiez ainsi de l’isolation par le système d’exploitation, du contrôle du trafic sortant, de Computer Use pour le contrôle du bureau et de la télémétrie en direct.

| Fournisseur      | Type d’exécution | Fonctionnement du backend                                            |
| ---------------- | ---------------- | -------------------------------------------------------------------- |
| `direct_local`   | Natif            | Accède à un chemin local existant avec l’identité du processus hôte  |
| `local_envd`     | Envd             | Se connecte via stdio à un daemon natif `a13n-envd` lancé par l’hôte |
| `docker`         | Natif / Envd     | S’exécute dans un conteneur Docker managé                            |
| `e2b`            | Natif / Envd     | S’exécute dans une sandbox E2B isolée dans le cloud                  |
| `daytona`        | Envd             | S’exécute dans une sandbox Daytona dans le cloud                     |
| `modal`          | Envd             | S’exécute dans une sandbox serverless Modal                          |
| `vercel`         | Natif / Envd     | S’exécute dans une Vercel Sandbox                                    |
| `sprites`        | Natif / Envd     | S’exécute dans un Sprite Fly.io                                      |
| `boxd`           | Natif            | S’exécute dans une VM boxd isolée                                    |
| `kosa8`          | Natif            | S’exécute dans une microVM kosa8 isolée                              |
| `http_envd`      | Envd             | Se connecte à un daemon Envd distant existant via HTTP(S)            |
| `websocket_envd` | Envd             | Se connecte à un daemon Envd via un tunnel WebSocket inverse         |

## Gestion, connexion et exécution

```mermaid
flowchart TB
    Host["Hôte : préparer la cible (chemin local, conteneur ou VM cloud)"] --> Connector["Créer un EnvironmentConnector"]
    Connector --> Exec["Ouvrir une exécution via connector.open()"]
    Exec --> Ops["Opérations sur les fichiers, le shell et le bureau"]
    Ops --> Close["Fermer l’exécution"]
    Close --> Target["Cible disponible pour une prochaine exécution"]

    class Host app
    class Connector,Exec,Ops,Close a13n
    class Target store
```

1. **Préparer la cible :** l’hôte crée un répertoire, un conteneur ou une sandbox cloud, ou sélectionne un appareil enregistré.
2. **Créer un connecteur :** `EnvironmentConnector` décrit une cible fixe sans effectuer d’E/S réseau.
3. **Ouvrir une exécution :** `await connector.open()` renvoie un objet `EnvironmentExecution` actif. Fermez-le pour libérer les ressources d’exécution tout en conservant la cible.

## Utiliser avec Harness

Fournissez un `EnvironmentSource` dont la méthode `ensure_ready()` renvoie un `EnvironmentConnector` (voir [Fournir une source](../a13n-harness/environments.md#supply-a-source)). Si nécessaire, limitez les chemins avec `EnvironmentMount`. Ajoutez ensuite `DynamicEnvironmentCapability` à `HarnessBuilder` :

```python
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=model,
    capabilities=(
        DynamicEnvironmentCapability(
            DynamicEnvironmentConfiguration(files_enabled=True, shell_enabled=True)
        ),
    ),
)
# Passez environment=source lors de l’appel à await executable.run("...", environment=source)
```

## Utiliser Envd en local

Créez un `LocalEnvdProviderRuntime` géré par l’hôte pour exécuter des tâches locales avec l’isolation du système d’exploitation, le contrôle du trafic sortant ou Computer Use (voir [Fournisseurs et runtime](providers.md#local-envd-runtime)) :

```python
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)

runtime = LocalEnvdProviderRuntime(
    executable=resolve_a13n_envd_executable(),
    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(),
)
```

## Conserver les cibles et gérer l’état

Après la création ou le démarrage d’une cible, enregistrez l’`EnvironmentState` renvoyé par le fournisseur en appliquant le contrôle de concurrence de votre hôte. Lors des exécutions suivantes, recréez les connecteurs à partir de cet état. À la fin de la session, arrêtez ou détruisez explicitement la cible. Pour les modèles managés et l’orchestration du cycle de vie, consultez les [environnements dans Service](../a13n-service/environments.md).
