---
title: Envd
sidebarTitle: Vue d’ensemble
description: Daemon d’exécution natif écrit en Rust qui implémente l’Environment Interaction Protocol (EIP). Il fournit l’isolation par le système d’exploitation, le filtrage du trafic sortant, Computer Use et la télémétrie.
---

Envd exécute des commandes et des opérations sur les fichiers d’un ordinateur local ou distant, ou dans une sandbox. Il peut aussi appliquer des règles d’isolation et de trafic sortant, piloter un bureau partagé et collecter les métriques d’un appareil. Les clients utilisent le protocole **EIP (Environment Interaction Protocol)** via stdio, HTTP(S) ou une connexion WebSocket inverse ouverte par Envd.

Pour un agent, passez par les [fournisseurs d’environnements de Harness](../environments/index.md). Pour une application qui appelle directement EIP, utilisez le [client Python](python-client.md). L’hôte définit les autorisations et le périmètre du déploiement. Envd applique la politique d’exécution choisie. Les fournisseurs d’environnements gèrent les ressources de leurs plateformes et préparent la connexion.

## Choisir un parcours

| Situation                                                              | Guide                                                                                        |
| ---------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| Utiliser Harness UI                                                    | [Autorisations d’exécution dans Harness UI](../a13n-harness-ui/environments-and-projects.md) |
| Essayer un environnement EIP local sans modèle                         | [Exemple avec Envd en local](#try-local-envd)                                                |
| Installer un exécutable natif compatible                               | [Installation](installation.md)                                                              |
| Lancer un conteneur de développement pour agents                       | [Image de sandbox](sandbox.md)                                                               |
| Exploiter votre propre daemon ou transport EIP                         | [Configuration et transports](configuration.md)                                              |
| Observer et piloter un bureau partagé                                  | [Computer Use : contrôle du bureau](computer-use.md)                                         |
| Limiter les destinations des commandes et injecter des identifiants    | [Trafic sortant des sessions](egress.md)                                                     |
| Diagnostiquer un problème d’accès ou l’absence d’une méthode           | [Périmètres d’exécution et dépannage](isolation.md)                                          |
| Se connecter via un fournisseur d’environnements                       | [Envd distant](../environments/remote-envd.md)                                               |
| Implémenter un client EIP ou un fournisseur                            | [Client EIP Python](python-client.md)                                                        |
| Gérer les sessions, les sorties conservées et les résultats incertains | [Sessions et sorties](operations.md)                                                         |

Pour les mesures d’utilisation des ressources d’un appareil, leur fraîcheur et leur export via Prometheus ou OTLP, consultez la page [Supervision et métriques](monitoring.md).

## Fonctionnalités

Consultez les méthodes annoncées par la session pour connaître les opérations disponibles sur sa plateforme et avec sa configuration effective :

- Lire, écrire, rechercher et transférer des fichiers.
- Exécuter des commandes, transmettre des entrées, récupérer les sorties et arrêter les processus.
- Inspecter les ports et attendre leur ouverture.
- Observer et piloter un [bureau partagé](computer-use.md) si la fonctionnalité est activée.
- Consulter les résultats et les erreurs des opérations, ou annuler des opérations.

```mermaid
flowchart TB
    Host["Hôte ou fournisseur d’environnements"] --> Client["Client EIP"]
    Client --> Carrier["stdio / HTTP / WebSocket inverse"]
    Carrier --> Daemon["Une génération d’appareil"]
    Daemon --> SessionA["Session A : répertoire de travail fixe"]
    Daemon --> SessionB["Session B : répertoire de travail fixe"]
    SessionA --> Files["Système de fichiers de l’appareil"]
    SessionB --> Files

    class Host app
    class Client,Daemon a13n
    class Files store
```

Un daemon dessert un appareil et héberge plusieurs sessions. Chaque session a un répertoire de travail fixe et gère ses propres opérations, processus, sorties, transferts et preuves d’exécution. Les sessions partagent le système de fichiers de l’appareil : leur répertoire de travail ne limite pas l’accès aux fichiers. Si des tâches ne se font pas mutuellement confiance, placez-les dans des périmètres d’isolation distincts imposés par l’hôte.

## Essayer Envd en local

Exécutez l’[exemple de fournisseur d’environnements](../environments/examples.md#local-envd) du dépôt pour écrire et lire un fichier sur un appareil Envd privé. Il vous faut Rust et `uv` avec Python 3.13. L’exemple ne nécessite ni modèle ni compte cloud.

1. Depuis la racine du dépôt, compilez Envd à partir de la même copie du dépôt que le client Python.
2. Accédez au projet d’exemple et installez les dépendances définies dans son fichier de verrouillage.
3. Lancez l’exemple Envd local avec le binaire que vous venez de compiler.

```bash
cargo build --locked --package a13n-envd
cd examples/environment-provider
uv sync --locked
uv run environment-provider-example local_envd \
  --executable ../../target/debug/a13n-envd
```

L’exemple lance un daemon privé via stdio et ouvre une session. Il écrit puis relit `provider-example.txt` et indique si l’espace de travail reste disponible après la fermeture de l’exécution. `LocalEnvdProviderRuntime` arrête le daemon en fin de programme.

Pour suivre le même parcours avec un agent, renvoyez un connecteur Envd local depuis un `EnvironmentSource` et activez `DynamicEnvironmentCapability`. Le guide d’[intégration à Harness](../a13n-harness/environments.md) explique la procédure. Configurez l’identité, les accès de la sandbox, le trafic sortant, les répertoires racines des exécutables, les profils de shell et les limites via `LocalEnvdLaunchConfiguration`. Consultez les [périmètres d’exécution](isolation.md) et les [références aux identifiants de session](../environments/remote-envd.md#session-egress-and-credential-references).

## Cycle de vie et responsabilités

L’hôte peut réutiliser un même `LocalEnvdProviderRuntime` pour plusieurs exécutions. Chaque exécution ouvre sa propre session et vérifie son répertoire de travail, les méthodes requises et l’état de disponibilité. La phase de découverte n’ouvre aucune session. La fermeture ou l’annulation d’une exécution laisse l’appareil partagé à disposition des autres tant qu’il fonctionne normalement. Seul le propriétaire du runtime ferme l’appareil. Consultez le [cycle de vie du daemon](configuration.md#lifecycle-and-ownership).

## Référence

| Sujet                                                                              | Guide                                                                                |
| ---------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| <span id="build-the-matching-binary"></span>Compiler le binaire correspondant      | [Compiler le binaire correspondant](installation.md#build-the-matching-binary)       |
| <span id="install-a-published-binary"></span>Installer un binaire publié           | [Installer un binaire publié](installation.md#install-a-published-binary)            |
| <span id="isolation-behavior"></span>Fonctionnement de l’isolation                 | [Fonctionnement de l’isolation](isolation.md#isolation-behavior)                     |
| <span id="minimal-standalone-configuration"></span>Configuration autonome minimale | [Configuration autonome minimale](configuration.md#minimal-standalone-configuration) |
| <span id="enable-commands"></span>Activer les commandes                            | [Activer les commandes](configuration.md#enable-commands)                            |
| <span id="carrier-profiles"></span>Profils de transport                            | [Profils de transport](configuration.md#carrier-profiles)                            |
| <span id="validate-from-this-repository"></span>Valider à partir de ce dépôt       | [Valider à partir de ce dépôt](isolation.md#validate-from-this-repository)           |
| <span id="troubleshooting"></span>Dépannage                                        | [Dépannage](isolation.md#troubleshooting)                                            |
| <span id="references"></span>Références                                            | [Références](isolation.md#references)                                                |
