---
title: Image de sandbox
description: Exécutez les images conteneur officielles a13n-envd (standard, slim, desktop et VM) avec des volumes d’espace de travail persistants et des opérations sans privilèges root.
---

`ghcr.io/converge-ai-labs/a13n-sandbox` distribue `a13n-envd` en trois variantes de conteneur (`X.Y.Z` ou `latest`, `-slim` et `-desktop` ; `dev*` pour les builds de main) :

| Variante   | Contenu                                                                                             | Usage courant                                                                                 |
| ---------- | --------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `standard` | Envd, Python 3.13, uv, Node 24, pnpm, Git, outils C/C++, Chromium, `agent-browser`, compétences     | Sandbox par défaut pour le code et la navigation (`sandbox` 1000:1000)                        |
| `desktop`  | Outillage standard, plus Xvfb et Openbox sous supervision                                           | Computer Use (contrôle de bureau) en mode graphique (`execution="envd_http"`, `desktop=true`) |
| `slim`     | Envd, shell et utilitaires minimaux, certificats d’AC, tini (sans Python, Node, sudo ni navigateur) | Démon léger pour fichiers et commandes ou image de base personnalisée                         |

Depuis la racine du dépôt, construisez l’image avec `make image-sandbox` (`-slim`, `-desktop`) et effectuez un test de bon fonctionnement avec `make image-check-sandbox`.

## Exécuter l’image seule ou avec Harness UI

- **Stdio géré par l’hôte (gardez `-i` et omettez `-t`) :**

```bash
docker volume create agent-workspace
docker run --rm -i \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest
```

- **Connexion sortante vers Harness UI :**

```bash
docker volume create agent-envd-state
docker volume create agent-workspace
docker run --rm --name agent-sandbox \
  --mount type=volume,source=agent-envd-state,target=/var/lib/a13n-envd \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest \
  a13n-envd connect https://host.example.com --host work
```

Pour l’appairage, consultez [Connexion à Harness UI](configuration.md#connect-to-harness-ui). Pour Service, consultez [Enregistrer une cible HTTP externe](../environments/remote-envd.md#connect-to-the-service).

## Bureau Docker géré par Service

Construisez `a13n-sandbox:local-desktop` ou utilisez un tag publié `-desktop` avec `execution="envd_http"` et `desktop=true` (voir [Computer Use dans Service](../a13n-service/computer-use.md#create-a-docker-desktop)).

- L’image écrit un jeton Bearer privé dans `/var/lib/a13n-envd/http-token` (`0600`) et supervise Xvfb, Openbox et Envd sur le port `8888` du conteneur.
- Pour la prise en main en direct (`desktop_assistance: true`), acheminez une `desktop_viewer_url` accessible au navigateur vers le port `6081` du conteneur (voir [Contrôle du bureau](../a13n-service/computer-use.md#desktop-access-prerequisites)).

## Valeurs par défaut, compétences et réglages

- **Identité et sudo :** l’image démarre sous `tini` en tant que root et exécute les commandes et opérations sur les fichiers en tant que `sandbox` (`1000:1000`, `/workspace`). Standard et desktop autorisent `sudo` sans mot de passe dans le conteneur. Passez `-e A13N_ENVD_ALLOW_SUDO=false` pour bloquer l’élévation de privilèges (`no_new_privs`).
- **Compétences de l’espace de travail :** au démarrage, `a13n-sandbox-init` ajoute les compétences embarquées manquantes dans `/workspace/.agents/skills`. Pour les configurations du fournisseur Docker natif qui remplacent le point d’entrée, définissez `init_script: a13n-sandbox-init`.
- **Trafic sortant contrôlé :** préparez un environnement Linux avec les [mécanismes de namespaces requis](egress.md), définissez `A13N_ENVD_EGRESS_MODE=controlled` et fournissez une politique `egress` à `session.open`.
