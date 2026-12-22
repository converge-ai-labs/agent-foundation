---
title: Fournisseurs et configuration de l’exécution
sidebarTitle: Fournisseurs et exécution
description: Configurez les runtimes locaux pour Local Envd et Docker, gérez les démons partagés et séparez le nettoyage de l’exécution de la destruction des cibles.
---

Configurez un fournisseur en trois parties : une recette décrit la cible, les réglages de compte et les identifiants donnent accès au backend, et un runtime conserve les clients partagés. Commencez par [Choisir un backend](index.md#choose-a-backend), puis suivez la configuration correspondante ci-dessous. Consultez [Plugins de fournisseurs](provider-plugins.md) pour ajouter votre propre adaptateur.

## Fournisseurs intégrés

Choisissez un backend et le mode d’exécution natif ou Envd dans le [tableau de sélection](index.md#choose-a-backend). La création, l’arrêt, la reprise et la suppression relèvent de la gestion de la cible. Cette page décrit les clients d’exécution détenus par l’hôte. Pour les comptes cloud, la préparation des bureaux et les limites des backends, consultez [Fournisseurs cloud](cloud-providers.md). Pour étendre le catalogue, consultez [Plugins de fournisseurs](provider-plugins.md).

Gardez les runtimes partagés des appareils ouverts tant qu’ils sont utilisés. Chaque exécution Envd ouvre une Session indépendante à répertoire de travail fixe. Les Sessions possèdent les ressources d’exécution ; l’hôte gère toujours l’autorisation du tenant et l’allocation du conteneur. Avant de déployer un sandbox ou un contrôle du trafic sortant, appliquez les [prérequis actuels et vérifiez l’image](../a13n-envd/egress.md#verify-a-sandbox-image).

## Exécution Local Envd

Installez un binaire `a13n-envd` compatible, puis construisez un runtime géré par l’hôte :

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

Le résolveur consulte d’abord le chemin explicite, puis `A13N_ENVD_EXECUTABLE`, puis l’exécutable `a13n-envd` de la plateforme dans le `PATH`. Définissez la variable dans le processus hôte. La bibliothèque ne charge pas `.env`, n’installe pas le binaire et ne se replie pas sur Direct Local.

Passez `runtime` au connecteur Local Envd. La première acquisition démarre un appareil partagé et vérifie la compatibilité exacte entre le démon et le client. Chaque exécution ouverte obtient une Session indépendante. Fermez les exécutions après utilisation et appelez `await runtime.close()` à l’arrêt de l’hôte.

Choisissez les réglages de sandbox et de trafic sortant au lancement, avant l’acquisition. Envd applique ces paramètres à l’intérieur du périmètre fourni par le compte de l’hôte, le conteneur ou la VM. La construction du runtime ne teste pas l’isolation native. Suivez [l’exemple Local Envd](examples.md#local-envd), ou testez le véritable parcours du fournisseur avec `make local-envd-test`.

## Exécution Docker

Pour une cible Docker gérée :

1. Définissez `DockerConnectionConfiguration.docker_host` sur un Engine accessible à l’hôte. Il faudra accéder à ce même Engine pour vous reconnecter. Le [déploiement Compose de Service](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose) montre comment le processus non root accède à la socket.
2. Choisissez le mode d’exécution. `DockerRecipe` utilise par défaut `execution="native"` (Docker exec). Pour utiliser le démon Envd de l’image, choisissez `execution="envd_http"`.
3. Vérifiez l’[image par défaut](../a13n-service/environments.md#docker-image-versions). Dans les versions stables et RC de Service, `DockerRecipe` utilise `ghcr.io/converge-ai-labs/a13n-sandbox:1.0.0` par défaut. Les versions de Service compilées depuis les sources, les versions de développement et `DockerEnvironmentConfiguration` de Harness utilisent le tag `:dev` par défaut.
4. Ajoutez les limites de ressources et, si besoin, les montages liés de l’hôte. Les chemins `source` doivent déjà exister sur la machine qui exécute l’Engine. `read_only` vaut true par défaut ; les volumes Docker nommés ne sont pas pris en charge. Gardez `/workspace` et les métadonnées privées des commandes dans le système de fichiers du conteneur.
5. Créez la cible, sauvegardez son état et ouvrez un connecteur. Récupérer ou reconstruire le tag d’une image ne remplace pas un conteneur existant.

Par défaut, `pull_policy="if_missing"` ne télécharge que les images absentes. `"never"` renvoie `environment_image_missing` si l’image manque. Utilisez une empreinte immuable pour identifier précisément l’image. Le mode natif choisit d’abord le `user` explicite de la recette, puis `ai.a13n.environment.user`, puis l’instruction USER de l’image. L’image de sandbox standard sélectionne l’UID et le GID 1000.

Une image native personnalisée nécessite Linux, Python 3.10 ou ultérieur, le shell configuré et des répertoires `/workspace` et `/tmp/a13n` accessibles en écriture. Les recherches qui respectent les exclusions Git ont besoin de Git. `init_script` s’exécute sur les nouveaux conteneurs. Une initialisation en échec n’est pas rejouée implicitement. Le délai de requête de cet utilitaire est distinct de la durée normale des commandes shell. Placez les variables ordinaires dans `environment` et gardez les secrets hors des champs de recette. `memory_gb` s’exprime en Go décimaux et `cpus` en cœurs. `disable_network=true` sélectionne le réseau Docker `none`. La destruction préserve les données externes des montages liés.

Pour EIP sur HTTP, configurez `envd_http` sur la connexion, avec un hôte et une adresse de liaison accessibles au worker. Service conserve le point d’entrée de l’image et publie le port 8888 du conteneur sur un port d’hôte attribué par Docker. Utilisez une image Envd compatible et gardez le réseau actif. L’image gère les identités d’exécution, ce qui exclut les substitutions de `user` dans la recette. Ajoutez `desktop: true` pour vérifier aussi que le bureau peut être observé et recevoir des entrées. HTTP en clair exige la boucle locale ou un lien privé explicitement approuvé. Suivez [Créer un bureau Docker](../a13n-service/computer-use.md#create-a-docker-desktop) pour les étapes dans la Console.

Pour Envd sans interface graphique, choisissez un tag de sandbox officiel `-slim` correspondant à votre déploiement, puis définissez `execution="envd_http"` avec `desktop=false`. L’amorçage de gestion et la lecture des identifiants reposent uniquement sur un shell POSIX et les utilitaires de base. Pour les opérations de fichiers Docker natives, le conteneur doit aussi inclure Python.

Pour utiliser une base personnalisée, construisez une image qui respecte explicitement le contrat. Installez un binaire Envd compatible et le point d’entrée commun `a13n-sandbox-entrypoint`. Préparez le compte de Session et son espace de travail accessible en écriture, puis sélectionnez l’image et la commande du démon dans votre Dockerfile. Service démarre l’image en root avec le point d’entrée et la commande déclarés, et exige qu’Envd soit déjà installé. Respectez l’architecture et les prérequis d’espace utilisateur du binaire : utilisez par exemple un espace utilisateur glibc pour un binaire glibc. Les images de bureau incluent aussi le lanceur de bureau et ses dépendances.

Un hôte qui embarque Harness peut prêter son propre client Engine :

```python
import docker
from a13n_harness.providers.environment.docker.runtime import DockerProviderRuntime, DockerSDKEngine

engine = DockerSDKEngine(docker.from_env())
runtime = DockerProviderRuntime(engine=engine)
# Construct and use Environment instances with this runtime, then:
# await engine.close()
```

Gardez l’Engine emprunté ouvert jusqu’à la fin de ses utilisateurs, puis fermez-le à l’arrêt de l’hôte. L’authentification au registre, les utilitaires d’identifiants, les miroirs et les proxys suivent la configuration du client Docker.

En mode natif, le point d’entrée de l’image est remplacé, l’init Docker est activé et le conteneur continue de tourner entre les exécutions. Les chemins relatifs des outils commencent dans `/workspace`. Les chemins absolus désignent le conteneur, avec le préfixe de montage ajouté par Harness dans sa vue agrégée. La fermeture libère les observations locales et préserve le conteneur et les processus d’arrière-plan. La réouverture réutilise le conteneur sauvegardé. Si son absence est confirmée, une décision de gestion explicite est nécessaire. Si une vérification échoue à cause d’une erreur réseau passagère, relancez la requête avant de supposer que la cible a été détruite.

Docker natif fournit les fichiers, le shell, le contrôle des processus et l’observation des sorties. L’observation des ports et Computer Use exigent `envd_http`. Modifier une recette native existante n’installe pas de démon. Avec EIP sur HTTP, la fermeture de la Session préserve le bureau. Un arrêt-redémarrage conserve les fichiers et recrée l’état de l’interface graphique. Consultez le [contrat de l’image de bureau gérée](../a13n-envd/sandbox.md#managed-docker-desktop-in-service) pour le démarrage et les permissions.

## Fournisseurs cloud

Consultez [Configuration et limites des fournisseurs cloud](cloud-providers.md#cloud-providers).

### Reconnexion et cycle de vie

Consultez [Reconnexion et cycle de vie des fournisseurs cloud](cloud-providers.md#reconnection-and-lifecycle).

### Exécution E2B

Consultez [Exécution E2B](cloud-providers.md#e2b-runtime).

### Préparation d’un bureau E2B

Consultez [Préparation d’un bureau E2B](cloud-providers.md#e2b-desktop-preparation).

### Daytona

Consultez [Configuration de Daytona](cloud-providers.md#daytona).

### Modal

Consultez [Configuration de Modal](cloud-providers.md#modal).

### Vercel Sandbox

Consultez [Configuration de Vercel Sandbox](cloud-providers.md#vercel-sandbox).

### Fly.io Sprites

Consultez [Configuration de Fly.io Sprites](cloud-providers.md#flyio-sprites).

### boxd

Consultez [Configuration de boxd](cloud-providers.md#boxd).

### kosa8

Consultez [Configuration de kosa8](cloud-providers.md#kosa8).

### Configuration en mode embarqué

Consultez [Configuration en mode embarqué](cloud-providers.md#embedded-configuration).

### Validation dans le cloud

Consultez [Validation dans le cloud](cloud-providers.md#cloud-validation).

## Catalogue et plugins de fournisseurs

Consultez [Catalogue et plugins de fournisseurs](provider-plugins.md#provider-catalog-and-plugins) pour sélectionner ou publier un plugin de confiance.
