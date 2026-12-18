---
title: Navigateurs
description: Associez des navigateurs Chromium managés dans le cloud ou dans des conteneurs à des agents de Service, affichez le navigateur en direct dans Console et reprenez la main pour vous connecter.
---

Donnez accès à un navigateur (`browser`) à un agent qui doit parcourir des sites web, afficher des pages qui utilisent JavaScript, remplir des formulaires ou prendre des captures d’écran. Vous pouvez aussi reprendre la main pour vous connecter. Les navigateurs sont gérés indépendamment des [environnements](environments.md).

## Choisir un backend de navigateur

| Option                                                                   | Profil conservé après arrêt et redémarrage | Vue en direct et prise de contrôle dans Console | Envoi et téléchargement de fichiers |
| ------------------------------------------------------------------------ | ------------------------------------------ | ----------------------------------------------- | ----------------------------------- |
| **Kubernetes** (`ghcr.io/converge-ai-labs/a13n-browser`)                 | Oui (PVC conservé à l’arrêt)               | Oui                                             | Non                                 |
| **Docker** / **Native** (hôte Linux de Service)                          | Oui                                        | Oui                                             | Oui (`browser_files`)               |
| **Cloud** (`browserbase`, `kernel`, `browser_use`, `cloudflare`)         | Non (session éphémère)                     | Non                                             | Non                                 |
| **CDP externe** (endpoint de débogage du navigateur `ws://` ou `wss://`) | Géré par le système externe                | Non                                             | Non                                 |

## Démarrage rapide dans Console

1. Dans la révision de l’agent, activez le groupe d’outils `browser` et configurez ses [autorisations](agent-configuration.md#tool-permissions).
2. Pour Cloud, Docker, Kubernetes ou Native, ajoutez un fournisseur dans **Fournisseurs → Fournisseurs de navigateurs**, puis créez un navigateur dans **Navigateurs**. Pour un navigateur CDP externe, ajoutez directement son URL dans **Navigateurs**.
3. Ouvrez le panneau **Navigateur** du fil et sélectionnez le navigateur. Choisissez le périmètre d’accès aux onglets (`thread` pour les onglets du fil, `global` pour les onglets existants ou partagés), puis enregistrez.
4. Pour un navigateur Kubernetes, Docker ou Native, cliquez à tout moment sur **Prendre le contrôle** pour vous connecter ou effectuer des étapes manuellement dans la vue en direct. Cliquez ensuite sur **Rendre le contrôle** (**Rendre la main à l’agent**).

Si la vue en direct prend en charge le redimensionnement, prenez le contrôle et ouvrez **Affichage**. Vous pouvez adapter l’affichage à la taille du panneau, définir la résolution du bureau ou ajuster la zone d’affichage CSS de la page sélectionnée. Le zoom n’affecte que la vue en direct. Si le préréglage dépasse les limites de Chromium, la vue indique les dimensions réellement atteintes. Les navigateurs Docker conservés qui ont été créés à partir d’anciennes images gardent un bureau de taille fixe.

## Configurer les fournisseurs auto-hébergés et cloud

### Kubernetes

[Activez les navigateurs Kubernetes dans Helm](configuration.md#kubernetes-browsers), puis créez un fournisseur de navigateurs Kubernetes dans Console (`cluster: "in-cluster"`, avec l’espace de noms affiché par Helm). Gardez CDP et VNC accessibles uniquement à l’intérieur du cluster et limitez le trafic sortant via `NetworkPolicy`. Définissez `width` et `height` dans la configuration du navigateur pour choisir les dimensions initiales du bureau.

### Docker et Native

Configurez `service.toml` sur un hôte Linux où `control` et `worker` partagent le répertoire racine des navigateurs et le moteur Docker. Si Service s’exécute dans un conteneur, utilisez le réseau de l’hôte :

```toml
[browsers]
root = "/var/lib/a13n/browsers"
docker_host = "unix:///var/run/docker.sock"
```

Créez un fournisseur via `POST /api/v1/browser-providers` (`type: "docker"`, `browserbase`, `kernel`, `browser_use` ou `cloudflare`, avec les champs `config` et `credential.api_key` correspondants).

## Réserver, rattacher et associer via l’API

1. **Créer un navigateur managé :** envoyez `POST /api/v1/browsers` avec `{"provider_id": "...", "name": "Ops browser", "recipe": {}}`. Pour rattacher un endpoint de débogage `ws(s)://` au niveau d’un navigateur existant, envoyez `POST /api/v1/browsers/attach` avec `{"name": "...", "cdp_url": "...", "headers": {}}`.
2. **Associer un navigateur à un fil :** pour un nouveau fil, transmettez un tableau ordonné `browser_bindings` dans `POST /api/v1/threads`. Pour un fil existant, appelez `GET /api/v1/threads/{thread_id}/browsers`, puis envoyez un `PUT` au même chemin en passant l’`ETag` reçu dans `If-Match`. Le premier navigateur de la liste est celui par défaut. Remplacez `items` par `[]` pour supprimer les associations.

```json
{
  "items": [
    {
      "browser_id": "browser_0123456789abcdef01234567",
      "tab_access": "thread",
      "preparation": "first_use"
    }
  ]
}
```

Un rattachement CDP externe désigne une instance de navigateur précise, en cours d’exécution. L’URL de l’endpoint et les en-têtes sont des secrets. Fournissez l’URL WebSocket complète du navigateur, chemin et paramètres de requête compris, via l’API de rattachement. La même URL peut donner accès à une autre instance : par exemple, la [documentation de connexion de Cloudbrowser](https://cloudbrowser.tv/docs/connections) décrit comment se reconnecter à la même URL après une mise en pause suivie d’une reprise, mais le navigateur relancé peut exposer de nouveaux ID de cibles CDP. Si le gestionnaire externe remplace l’instance, enregistrez le navigateur sous une nouvelle identité et associez-le à nouveau explicitement. Ne rétablissez pas la sélection des onglets en vous fondant sur leurs URL ou leurs titres. Libérer un rattachement externe retire à Service l’accès au navigateur sans arrêter celui-ci.

- **Cycle de vie (`If-Match` requis) :** `POST /api/v1/browsers/{id}/prepare`, `/stop` (suspend l’exécution auto-hébergée en conservant le profil) et `/release` (détruit le navigateur managé et son profil ou supprime le rattachement CDP externe). Configurez `stop_after_seconds` / `delete_after_seconds` pour l’auto-hébergement ou `idle_seconds` pour le cloud (par défaut `1800`).
- **Prise de contrôle via l’API :** `POST /api/v1/browsers/{id}/takeover` → `/viewer` → `/renew` → `/handback`. Les limites du bail se configurent à l’aide des paramètres `browser_control_*` dans la section `[control]` de `service.toml`.
