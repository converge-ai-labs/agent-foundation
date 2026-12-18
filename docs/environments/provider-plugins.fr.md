---
title: Étendre le catalogue de fournisseurs
sidebarTitle: Plugins de fournisseurs
description: Distribuez des adaptateurs d’exécution et des pilotes de gestion d’environnements personnalisés sous forme de plugins à points d’entrée Python pour Harness, Harness UI et Service.
---

Ce guide s’adresse aux intégrateurs qui assemblent un catalogue de fournisseurs côté hôte ou implémentent leur propre fournisseur. Pour configurer les environnements intégrés, consultez [Fournisseurs et exécution](providers.md).

## Catalogue et plugins de fournisseurs

Utilisez `ProviderCatalog` pour autoriser précisément les définitions prises en charge par votre hôte. Le même catalogue immuable fonctionne pour les domaines des modèles, du Web, des connecteurs, de la mémoire et des environnements.

Une fois installé le plugin qui publie le point d’entrée `acme` et le type d’environnement `acme_sandbox`, chargez-le avec les fournisseurs intégrés de votre choix :

```python
from a13n_harness.providers.catalog import ProviderCatalog
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.providers.plugins import load_provider_plugins

plugins = load_provider_plugins(("acme",))
catalog = ProviderCatalog(
    (
        *select_builtin_environment_providers(("direct_local", "docker")),
        *(item for plugin in plugins for item in plugin.manifest.environment),
    )
)
definition = catalog.require("acme_sandbox")
```

Le chargeur importe uniquement les points d’entrée nommés. Une sélection vide ne parcourt aucune métadonnée des paquets installés. Il indique l’origine de la distribution, de la version et de l’import, et rejette les noms en double, mal formés, absents ou ambigus. Le catalogue refuse aussi les types de fournisseurs en double, ce qui empêche un plugin de masquer un fournisseur intégré. Redémarrez l’hôte après une modification du code du plugin.

Pour publier votre propre plugin, ajoutez ce point d’entrée au `pyproject.toml` de la distribution :

```toml
[project.entry-points."a13n_harness.providers.plugins"]
acme = "acme_agent_environment:manifest"
```

Dans `acme_agent_environment`, exportez un manifeste qui contient votre définition `ACME_SANDBOX` :

```python
from a13n_harness.providers.plugins import ProviderManifest

manifest = ProviderManifest(api_version=1, environment=(ACME_SANDBOX,))
```

Construisez la définition d’environnement dans cet ordre :

1. Choisissez un `type` stable, un nom d’affichage et éventuellement un lien HTTPS vers la configuration.
2. Définissez des modèles distincts pour la configuration du compte, les identifiants et les recettes de cibles.
3. Renseignez les métadonnées d’exécution. Pour la gestion, composez un `EnvironmentManagementDefinition` Service distinct.
4. Implémentez une `connector_factory` sans effet de bord qui renvoie un `EnvironmentConnector` lié à une cible fixe. Acceptez toujours le mot-clé `session_recovery`, y compris `None`. Les implémentations natives l’acceptent sans produire d’indication de Session.
5. Faites en sorte que chaque `open()` renvoie un nouvel `EnvironmentExecution` prêt, avec son propre `execution_id` et ses propres opérations.
6. Validez les références des cibles sans modifier l’état de référence. Réservez la création, le démarrage, le remplacement, le renouvellement et la destruction à la gestion. Ces opérations restent hors de l’ouverture, du contrôle et de la fermeture de l’exécution.

Consultez l’[exemple exécutable de plugin de fournisseur](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins) et le [contrat commun des plugins](../a13n-harness/plugins.md#provider-plugins). Pour des exemples complets de gestion, de réouverture depuis l’état et de destruction, consultez [Exemples de fournisseurs](examples.md).
