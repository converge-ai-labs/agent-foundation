---
title: Exemples de fournisseurs intégrés
sidebarTitle: Exemples intégrés
description: Exécutez des scripts Python pour découvrir Direct Local, les sandboxes système Local Envd, ainsi que la gestion des cibles Docker et les opérations de fichiers et de shell.
---

Exécutez [`examples/environment-provider`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider) pour voir qui crée la cible, qui ouvre une exécution et ce qui reste après la fermeture. Commencez par Direct Local pour écrire puis relire un fichier hors ligne. Les autres exemples ajoutent un démon local, un conteneur Docker géré ou une connexion distante. Ils utilisent Harness pour l’exécution et Service pour la gestion Docker, sans Agent ni identifiants de modèle. Pour les backends cloud, consultez [Fournisseurs cloud](cloud-providers.md#cloud-providers).

## Installation

Depuis un checkout du dépôt avec Python 3.13 ou ultérieur et `uv`, installez le projet d’exemple indépendant :

```bash
cd examples/environment-provider
uv sync --locked
```

Sauf indication contraire, exécutez les commandes suivantes dans ce répertoire. Le projet installe `a13n-harness` pour l’exécution et `a13n-service` pour créer et détruire les cibles Docker. Gardez les deux si vous copiez l’application complète. Harness suffit pour l’exécution seule.

## Direct Local

Choisissez un répertoire de travail pour cet exemple. Il le crée au besoin et y écrit `provider-example.txt`, en remplaçant ce fichier s’il existe déjà :

```bash
uv run environment-provider-example direct_local --workspace /absolute/path/to/workspace
```

La sortie doit contenir `read: hello from direct_local`, `state: none` et `workspace preserved: True`. Examinez `provider-example.txt` dans votre espace de travail après la fin de la commande.

Le programme crée un connecteur, ouvre une exécution, écrit et relit `/provider-example.txt`, puis ferme l’exécution. Le fichier et le répertoire restent sous la responsabilité de l’hôte. Direct Local utilise le compte de l’hôte sans isolation au niveau du système d’exploitation.

## Local Envd

Installez ou compilez l’exécutable natif comme indiqué dans [Exploiter Envd](../a13n-envd/index.md), puis passez son chemin absolu :

```bash
uv run environment-provider-example local_envd --executable /absolute/path/to/a13n-envd
```

Vous devez obtenir `read: hello from local_envd`, avec un espace de travail intact. Ajoutez `--workspace /absolute/path/to/workspace` pour choisir le répertoire. Par défaut, le programme utilise `.environment-provider-example/local-envd-workspace` sous le répertoire courant. Sans `--executable`, il consulte `A13N_ENVD_EXECUTABLE`, puis le `PATH`.

Observez les deux cycles de vie imbriqués : `LocalEnvdProviderRuntime` gère l’appareil local, tandis que chaque ouverture du connecteur possède une Session indépendante à répertoire de travail fixe. Fermer l’exécution libère la Session. L’exemple ferme ensuite l’environnement d’exécution de l’hôte et laisse l’espace de travail en place.

## Docker

Démarrez un démon Docker accessible à votre compte. Depuis la racine du dépôt, construisez l’image par défaut de l’exemple, puis exécutez la variante Docker :

```bash
make image-sandbox
cd examples/environment-provider
uv run environment-provider-example docker
```

L’image est `a13n-sandbox:local`. Utilisez `--image IMAGE` pour en sélectionner une autre qui soit compatible. Les valeurs `first read` et `re-entry read` doivent correspondre, suivies de `target destroyed: True`.

Suivez le cycle de vie dans l’exemple :

1. Créez un conteneur via le fournisseur de gestion et conservez l’état qu’il renvoie.
2. Construisez un connecteur à partir de cet état. Ouvrez une exécution pour écrire un fichier, puis une autre pour le lire.
3. Fermez chaque exécution tout en conservant le conteneur.
4. Appelez explicitement `destroy()` sur le fournisseur de gestion pour supprimer la cible.

En production, publiez l’état de gestion avant d’ouvrir une exécution. Si l’allocation échoue ou est annulée, récupérez la référence observée avec `observed_environment_state(error, fallback)` et publiez-la. L’exécution ne modifie pas l’état de gestion, ne redémarre pas une cible arrêtée et ne remplace pas une cible absente. Consultez [Cycle de vie](lifecycle.md) pour la procédure de publication côté hôte.

## Utilisation avec Harness

Une fois le connecteur préparé par l’hôte et l’exécutable Harness construit, encapsulez le connecteur dans l’implémentation `PreparedSource` du [guide des environnements Harness](../a13n-harness/environments.md#supply-a-source). L’extrait suivant suppose que ces objets existent déjà :

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

Harness ouvre et ferme une nouvelle exécution pour chaque montage utilisé. Ajoutez `DynamicEnvironmentCapability` pour donner au modèle accès aux outils d’environnement. Pour un workflow d’agent complet hors ligne, consultez [Exemple d’application d’agent](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app).

## Envd sur HTTP et WebSocket

Une fois l’exécutable natif disponible, lancez l’une des deux démonstrations depuis le répertoire d’exemple. Adaptez le chemin vers le binaire si nécessaire :

```bash
uv run environment-provider-example remote_envd_demo \
  --transport http --executable ../../target/debug/a13n-envd
uv run environment-provider-example remote_envd_demo \
  --transport websocket --executable ../../target/debug/a13n-envd
```

Chaque démonstration lance son propre démon temporaire, écrit et lit via des Sessions distinctes sur un même connecteur, et affiche `independent Sessions: True`. La fermeture de l’exécution laisse le démon en place. Le code opérateur de la démonstration l’arrête ensuite et retire l’espace de travail temporaire.

Pour vous connecter à un démon existant ou implémenter votre propre gestionnaire WebSocket côté hôte, consultez [Envd distant](remote-envd.md).

## Validation

Utilisez la commande Direct Local ci-dessus pour vérifier le fonctionnement hors ligne. Les exemples Envd et Docker exigent leurs environnements d’exécution respectifs. Si vous modifiez les projets d’exemple indépendants, lancez `make examples-check-all` depuis la racine du dépôt pour exécuter le lint, les vérifications de types, les tests et les builds.
