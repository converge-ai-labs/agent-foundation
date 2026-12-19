---
title: Installer Envd
sidebarTitle: Installation
description: Téléchargez les binaires a13n-envd vérifiés, choisissez les variantes standard, slim, desktop ou VM, ou compilez Envd depuis les sources avec Cargo.
---

Installez `a13n-envd` sur les machines chargées des opérations de fichiers, de commandes ou de bureau. Harness UI télécharge automatiquement le binaire correspondant pour le mode Sandbox local. Suivez ce guide pour enregistrer un ordinateur comme appareil distant ou gérer `a13n-envd` directement.

## Choisir une variante du binaire

Les six cibles de publication Linux, macOS et Windows proposent les variantes `slim` et `default`. Sous Linux, `vm` est également disponible. Toutes utilisent le même schéma EIP. Vérifiez la variante installée avec `a13n-envd --build-variant` :

| Variante     | Fonctionnalités incluses                                                                                                                          | Suffixe de l’archive |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------- |
| `slim`       | Fichiers, shell et processus, transferts, isolation native et trafic sortant, transports et TLS, supervision et export, enrôlement et mise à jour | `-slim`              |
| `default`    | `slim`, avec capture d’écran du bureau natif, entrées utilisateur, presse-papiers et accessibilité                                                | Aucun                |
| `vm` (Linux) | `default`, avec backends microVM embarqués                                                                                                        | `-vm`                |

Les installateurs sélectionnent `default` par défaut. Passez `--variant slim` (`A13N_ENVD_VARIANT=slim`) pour un serveur sans interface graphique ou, sous Linux, `--variant vm` (`A13N_ENVD_VARIANT=vm`) pour l’isolation par microVM.

## Compiler le binaire correspondant

Si vous développez depuis les sources, compilez `a13n-envd` à partir du même checkout que `a13n-envd-client` pour que les versions correspondent :

```bash
cargo build --locked --package a13n-envd
export A13N_ENVD_EXECUTABLE="$PWD/target/debug/a13n-envd"
```

Utilisez `--no-default-features` pour compiler `slim`. Sous Linux, compilez `vm` avec `BOXLITE_DEPS_STUB=2 BOXLITE_EMBED_RUNTIME=1 cargo build --locked --package a13n-envd --features vm` (un compilateur C et `protoc >= 3.12` sont requis).

## Connecter cet ordinateur depuis la Console

Enregistrez votre poste dans un espace de travail Service via **Console → Environments → Instances → Connect my computer** :

- **Application de lancement macOS (depuis les sources) :** compilez le binaire ci-dessus, puis lancez `make envd-app-install` (avec `ENVD_APP_ARGS=--replace` pour une mise à jour) afin d’installer `~/Applications/A13N Envd.app`. Cliquez sur **Connect my computer**, choisissez un répertoire de travail et, si nécessaire, l’accès au bureau dans l’application. Saisissez ensuite le code d’appairage à six chiffres dans la Console. Pour utiliser le bureau, accordez les permissions macOS d’enregistrement de l’écran et d’accessibilité.
- **Appairage depuis le terminal (Linux, Windows ou macOS sans lanceur) :** choisissez **Connect from a terminal** dans la Console et lancez la commande `a13n-envd connect-service --pairing-id ...` copiée dans les 10 minutes. `A13N_ENVD_FULL_CONTROL=1` autorise le shell sans restriction et `--computer-use true` permet le contrôle du bureau. Reconnectez un profil sauvegardé à tout moment avec `a13n-envd connect-service <saved-host-name>`.

## Installer un binaire publié

Faites correspondre la version native de `a13n-envd` à celle de votre paquet Python [`a13n-envd-client`](python-client.md#install) (`1.2.3rc1` correspond à `1.2.3-rc.1`). Les deux installateurs vérifient `SHA256SUMS` avant l’extraction atomique.

### Linux et macOS

```bash
curl -fsSLo install-a13n-envd.sh \
  https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.sh
ENVD_VERSION="$(python -c 'from importlib.metadata import version; import re; print(re.sub(r"rc([0-9]+)$", r"-rc.\1", version("a13n-envd-client")))')"
sh install-a13n-envd.sh --version "$ENVD_VERSION" --install-dir "$HOME/.local/bin"
"$HOME/.local/bin/a13n-envd" --version
```

### Windows (PowerShell)

```powershell
Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.ps1' -OutFile install-a13n-envd.ps1
$envdVersion = python -c "from importlib.metadata import version; import re; print(re.sub(r'rc([0-9]+)$', r'-rc.\1', version('a13n-envd-client')))"
& .\install-a13n-envd.ps1 --version $envdVersion --install-dir "$env:LOCALAPPDATA\A13N\bin"
& "$env:LOCALAPPDATA\A13N\bin\a13n-envd.exe" --version
```

| Option de l’installateur             | Variable d’environnement        | Effet                                                                                                             |
| ------------------------------------ | ------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `--version X.Y.Z`                    | `A13N_ENVD_VERSION`             | Version native exacte (omettez cette option pour installer la dernière version stable publiée)                    |
| `--install-dir PATH`                 | `A13N_ENVD_INSTALL_DIR`         | Répertoire cible (`~/.local/bin`, `/usr/local/bin` pour root ou `%LOCALAPPDATA%\A13N\bin`)                        |
| `--variant default\|slim\|vm`        | `A13N_ENVD_VARIANT`             | Variante de l’archive (`default` en l’absence de réglage explicite)                                               |
| `--add-to-path` / `--no-add-to-path` | `A13N_ENVD_ADD_TO_PATH=1` / `0` | Active ou désactive l’ajout du répertoire d’installation au `PATH` du shell ou du profil de l’utilisateur courant |

## Mettre à jour une installation

Arrêtez d’abord les démons `a13n-envd` qui utilisent ce binaire pour éviter de mélanger les versions au démarrage des workers, puis lancez l’outil de mise à jour intégré :

```console
a13n-envd update --check
a13n-envd update
# Pin a specific client-matched version, reinstall, or switch flavors:
a13n-envd update --version 0.12.0
a13n-envd update --version 0.12.0 --variant slim
```

Après une mise à jour sur macOS, suivez [Rétablir les permissions macOS](computer-use.md#restore-macos-permissions-after-an-upgrade) si les demandes d’autorisation d’enregistrement de l’écran ou d’accessibilité réapparaissent. Pour les charges conteneurisées, consultez [Image de sandbox](sandbox.md) (`<version>`, `<version>-vm`, `<version>-slim-vm`, `<version>-desktop-vm`), [Configuration du démon](configuration.md) et [Périmètres d’exécution](isolation.md).
