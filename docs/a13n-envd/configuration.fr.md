---
title: Configuration et transports du démon
sidebarTitle: Configuration et transports
description: Configurez les transports stdio, HTTP et WebSocket inversé d’Envd, ainsi que les paramètres de session, l’autorisation des commandes et la collecte de télémétrie système.
---

Configurez `a13n-envd` au démarrage pour choisir son mode de connexion à l’hôte, les commandes autorisées et le compte système d’exécution. Pour une image de conteneur préconstruite avec des réglages de sandbox, consultez [Image de sandbox](sandbox.md).

## Connexion à Service

Enregistrez un ordinateur dans un espace de travail Service avec un jeton API doté de la permission `write` et stocké dans un fichier en mode `0600` :

```sh
a13n-envd connect-service https://control.example.com --host work \
  --workspace-id ws_example --api-token-file /private/path/api-token \
  --default-working-directory /path/to/project
```

Le premier lancement enregistre l’ordinateur et sauvegarde son identifiant d’authentification dédié dans le répertoire `--state-dir` (`~/.a13n-envd` par défaut). Aux redémarrages suivants, lancez `a13n-envd connect-service work` sans le fichier du jeton API.

Si vous perdez l’identifiant sauvegardé, renouvelez-le via `POST /api/v1/client-environments/{id}/rotate-credential?workspace_id=…` (avec `If-Match`). Sauvegardez le nouveau jeton dans un fichier privé, puis redémarrez avec `--credential-file /private/path/device-token`.

## Connexion à Harness UI

Lancez une connexion sortante vers un serveur Harness UI :

```console
a13n-envd connect https://host.example.com --host work
```

1. Ouvrez l’URL d’approbation affichée, connectez-vous et approuvez le code de vérification correspondant.
2. Laissez Envd tourner. Aux redémarrages suivants, lancez `a13n-envd connect work`.

HTTPS est obligatoire, sauf sur la boucle locale (`http://127.0.0.1:8765`). Utilisez `--ca-file` pour une AC privée, `--name` pour le libellé affiché et `--default-working-directory` pour le chemin par défaut.

### Instances enregistrées et hôtes

Envd stocke son identité d’appareil et les identifiants d’authentification par hôte dans `--state-dir` (`A13N_ENVD_STATE_DIR`, par défaut `~/.a13n-envd` sous Unix ou `%LOCALAPPDATA%/.a13n-envd` sous Windows).

Pour connecter un ordinateur à deux hôtes différents, lancez un processus distinct avec son propre `--instance` et son propre `--host` :

```console
a13n-envd connect https://personal.example.com --instance personal --host personal
a13n-envd connect https://team.example.com --instance team --host team
```

Conservez le répertoire d’état d’un redémarrage à l’autre et protégez-le comme des identifiants de compte.

## Autoriser les commandes

Envd autorise par défaut uniquement les opérations sur les fichiers. Activez le contrôle intégral (Full Control) pour exposer `/bin/sh` sous Unix ou PowerShell sous Windows avec le compte d’exécution :

```bash
A13N_ENVD_FULL_CONTROL=1 a13n-envd connect https://host.example.com
```

Vous pouvez aussi omettre `full_control` et déclarer explicitement `trusted_executable_roots` et `shell_profiles` dans le JSON du démon :

```json
{
  "default_working_directory": "/absolute/path/to/workspace",
  "trusted_executable_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
  "shell_profiles": [
    {
      "profile_id": "sh",
      "display_name": "POSIX shell",
      "native_executable": "/bin/sh",
      "fixed_arguments": ["-c"],
      "executable_search_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
      "max_script_bytes": 1048576
    }
  ]
}
```

## Priorité des couches de configuration

<span id="minimal-standalone-configuration"></span>

Envd fusionne cinq couches, de la moins prioritaire à la plus prioritaire. Les objets sont fusionnés récursivement ; les scalaires et les tableaux sont remplacés :

1. Valeurs intégrées par défaut
2. `--config /path/to/a13n-envd.json`
3. `A13N_ENVD_CONFIG_JSON`
4. Variables d’environnement scalaires `A13N_ENVD_*` (par exemple `A13N_ENVD_FULL_CONTROL=true`, `A13N_ENVD_DEVICE_ID=...`, `A13N_ENVD_ALLOW_SUDO=false`)
5. Options CLI explicites

## Profils de transport

Réglez `A13N_ENVD_TRANSPORT` selon votre déploiement :

| Profil              | Sens de connexion                 | Usage courant                                     |
| ------------------- | --------------------------------- | ------------------------------------------------- |
| `stdio`             | Tubes du processus parent         | Démon local géré par l’hôte (par défaut)          |
| `http`              | L’hôte se connecte à Envd         | Démon HTTPS direct ou HTTP sur la boucle locale   |
| `reverse_websocket` | Envd se connecte à l’hôte (`wss`) | Connexion sortante derrière un NAT ou un pare-feu |

Exemple de lancement HTTP sur la boucle locale :

```bash
mkdir -p "$HOME/.a13n-envd-runtime" && chmod 700 "$HOME/.a13n-envd-runtime"
export A13N_ENVD_RUNTIME_DIR="$HOME/.a13n-envd-runtime"
export A13N_ENVD_DEVICE_ID=device-http-example
export A13N_ENVD_TRANSPORT=http
export A13N_ENVD_HTTP_BIND=127.0.0.1:8787
export A13N_ENVD_HTTP_CREDENTIAL_FILE=/private/envd-token
export A13N_ENVD_HTTP_PLAINTEXT_SCOPE=loopback
a13n-envd --default-working-directory /absolute/path/to/workspace
```

Pour HTTPS, retirez `A13N_ENVD_HTTP_PLAINTEXT_SCOPE` et définissez `A13N_ENVD_HTTP_TLS_CERT_FILE` et `A13N_ENVD_HTTP_TLS_KEY_FILE`. Pour `reverse_websocket`, définissez `A13N_ENVD_REVERSE_WS_URL` et `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE`.

## Cycle de vie du démon et redémarrage

<span id="lifecycle-and-ownership"></span>

| Déploiement                                                 | Commande                        | Responsable du redémarrage                       |
| ----------------------------------------------------------- | ------------------------------- | ------------------------------------------------ |
| Gestionnaire de services externe ou `stdio` géré par l’hôte | `a13n-envd daemon [options]`    | Gestionnaire de services ou hôte                 |
| HTTP autonome ou WebSocket inversé                          | `a13n-envd supervise [options]` | Superviseur intégré (jusqu’à trois redémarrages) |

Un redémarrage conserve l’identité de l’appareil, les fichiers de l’espace de travail et les identifiants, mais crée une nouvelle génération. Les clients doivent ouvrir une nouvelle Session.

### Mise en veille automatique pendant le travail à distance

`connect` et `connect-service` utilisent `--keep-awake active` par défaut. Envd demande au système de différer la mise en veille automatique jusqu’à la fin des tâches et au moins cinq minutes après la dernière demande de travail. Une connexion inactive ou un signal de maintien de connexion ne prolonge pas ce délai. Les tâches longues et les flux d’écran connectés peuvent décharger la batterie même si l’image reste fixe.

Pour conserver la mise en veille habituelle, exécutez `a13n-envd connect work --keep-awake off`. Les démons autonomes utilisent `off` par défaut. Activez cette fonction avec `--keep-awake active`. Vous pouvez aussi définir `A13N_ENVD_KEEP_AWAKE` ou le champ JSON `keep_awake`.

L’écran peut s’éteindre ou se verrouiller. Le verrouillage peut interrompre le contrôle du bureau. Une mise en veille manuelle, la fermeture du capot, une batterie faible ou les règles du système peuvent suspendre l’ordinateur. Linux nécessite la prise en charge de GNOME, KDE ou systemd-logind. Le courtier géré sous Linux laisse le système gérer l’alimentation.

## Identité native et sudo

Sous Linux, Envd tourne par défaut sous le compte qui le lance. Pour abandonner les privilèges root au profit d’un compte non privilégié déjà créé, définissez à la fois `execution.uid` et `execution.gid` (ou `A13N_ENVD_EXECUTION_UID` et `A13N_ENVD_EXECUTION_GID`).

> [!IMPORTANT]
> `execution.allow_sudo` vaut `true` par défaut, sous réserve de la configuration sudoers de l’image. Pour bloquer l’élévation de privilèges avec `no_new_privs` sous Linux, passez `--allow-sudo false` ou définissez `A13N_ENVD_ALLOW_SUDO=false`.

## Sonde de vitalité et supervision

### Sonde de vitalité facultative

Activez une sonde de vitalité HTTP sans authentification (`GET /healthz` ou `/ping`, qui renvoie `200 ok`) :

```bash
A13N_ENVD_HEALTH_ENABLED=true A13N_ENVD_HEALTH_BIND=127.0.0.1:8080 a13n-envd daemon
```

### Informations système et suivi des ressources

Envd peut échantillonner les métriques CPU, mémoire et disque des hôtes et des conteneurs, puis les exporter via Prometheus ou OpenTelemetry. Consultez [Supervision et métriques](monitoring.md) pour la configuration.

## Référence des champs du démon autonome

| Champ JSON                                   | Valeur par défaut ou usage                                                                                      |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| `device_id`                                  | Identité stable de l’appareil (par défaut, le répertoire d’état de l’installation)                              |
| `default_working_directory`                  | Répertoire de travail initial de la Session (par défaut, celui du démon au démarrage)                           |
| `directory_discovery`                        | `true` : permet un parcours borné des répertoires avant l’ouverture de la Session                               |
| `keep_awake`                                 | `off` / `active`                                                                                                |
| `idle_timeout_ms` / `max_lifetime_ms`        | Délai d’inactivité par défaut de la Session (`3600000` ms) et durée de vie maximale                             |
| `vm_startup_timeout_ms`                      | `120000` ms : délai d’admission au démarrage de la VM                                                           |
| `execution.uid`, `execution.gid`             | Couple UID/GID Linux facultatif                                                                                 |
| `execution.allow_sudo`                       | `true` : définissez `false` sous Linux pour appliquer `no_new_privs`                                            |
| `sandbox`                                    | `{"mode":"disabled"}`, mode `filesystem` sous Linux ou mode `restricted` avec des droits de répertoire `grants` |
| `egress`                                     | `{"mode":"inherit"}`, `deny` ou `controlled` (voir [Trafic sortant de la Session](egress.md))                   |
| `full_control`                               | `false` : active le shell natif et l’héritage des variables d’environnement                                     |
| `computer_use`                               | `false` : contrôle du bureau sur activation explicite (voir [Computer Use](computer-use.md))                    |
| `trusted_executable_roots`, `shell_profiles` | Liste d’autorisation explicite de commandes quand `full_control` vaut `false`                                   |
| `limits`                                     | Plafonds de concurrence, de taille de fichier et de tampon de sortie, par appareil et par Session               |
