---
title: Périmètres d’exécution et dépannage
sidebarTitle: Périmètres d’exécution
description: Découvrez comment Envd applique l’isolation Linux avec les namespaces et Landlock, macOS avec Seatbelt, Windows avec MXC et les VM, et diagnostiquez les échecs au démarrage.
---

Avant de lancer Envd, choisissez le compte d’exécution, les réglages de démarrage et les droits accordés au déploiement. Chaque Session sélectionne son sandbox, le mode réseau et les commandes disponibles dans cette enveloppe via `session.open.configuration`. Les commandes, opérations de fichiers et transferts suivent les droits effectifs de la Session. L’exploration des répertoires de l’appareil suit les droits accordés au lancement. L’hôte gère le compte, le conteneur ou la VM externe ; Envd prépare et nettoie les workers de Session.

## Fonctionnement de l’isolation

Commencez par choisir la vue du système de fichiers :

- **Sandbox désactivé :** utilise les droits natifs du compte d’exécution. Il s’agit par défaut du compte qui lance Envd, y compris root. Le réseau est hérité.
- **Sandbox de système de fichiers** (`filesystem`, uniquement sous Linux) : contrôle l’accès au contenu des fichiers avec Landlock, sans bubblewrap. Les opérations sur les métadonnées restent régies par le compte.
- **Sandbox restreint :** expose des droits de répertoire fixes, une vue système minimale en lecture seule et des emplacements privés HOME, TMP et d’état accessibles en écriture. Windows propose aussi la lecture étendue du disque avec `sandbox.full_disk_read: true`.

Choisissez séparément le mode réseau : hérité, bloqué ou [trafic sortant contrôlé](egress.md), selon les combinaisons prises en charge ci-dessous. Le répertoire de travail fournit les chemins par défaut, dans cette vue et avec les mêmes droits et règles réseau. Les Sessions partagent les fichiers autorisés. Isolez donc les charges qui ne se font pas confiance dans des déploiements externes distincts.

Le descripteur de l’appareil indique la configuration de démarrage. Le descripteur de la Session indique son `boundary` préparé et effectif, son backend, l’empreinte non secrète de la politique et ses capacités d’exécution. L’hôte doit valider son propre déploiement externe. Ouvrez une nouvelle Session pour sélectionner un autre périmètre autorisé. Relancez le démon pour modifier le plafond de droits du déploiement. Les commandes ne peuvent pas modifier le périmètre. Une combinaison non prise en charge fait échouer la préparation sans repli vers une politique plus permissive.

### Exemple de sandbox restreint

Cet exemple autorise les commandes à lire et écrire dans `/workspace` et à lire uniquement dans `/reference`, sans route vers le réseau externe.

1. Créez `/workspace` et `/reference` sur l’appareil.
2. Enregistrez l’extrait suivant comme configuration JSON du démon.
3. Lancez Envd avec ce fichier en suivant [la procédure de configuration](configuration.md#minimal-standalone-configuration), puis ouvrez une Session dans `/workspace`.

```json
{
  "full_control": true,
  "default_working_directory": "/workspace",
  "sandbox": {
    "mode": "restricted",
    "grants": [
      {"path": "/workspace", "access": "read_write"},
      {"path": "/reference", "access": "read_only"}
    ]
  },
  "egress": {"mode": "deny"}
}
```

Accordez des droits sur des répertoires absolus existants et sans chevauchement. Une nouvelle Session peut restreindre les droits du déploiement. Pour modifier les droits du déploiement lui-même, relancez le démon. Une liste de droits vide est valide si le répertoire de travail choisi reste accessible dans la vue obtenue.

| Plateforme | Sandbox restreint                                                                                               | Réseau                                                                                                                                                                                                           |
| ---------- | --------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Linux      | bubblewrap, vue privée des processus et fichiers, retrait des capacités et blocage de l’élévation de privilèges | En mode restreint, le réseau hérité ou bloqué fonctionne sans root si les namespaces utilisateur sont disponibles. Le mode bloqué sans sandbox et le mode contrôlé exigent le backend privilégié (lanceur root). |
| macOS      | Seatbelt via `sandbox-exec`, règles sur les chemins canoniques et restrictions héritées par les processus       | Réseau hérité ou bloqué ; mode contrôlé non pris en charge                                                                                                                                                       |

Sous macOS, gardez les chemins autorisés stables tant que les workers tournent. Seatbelt autorise l’accès aux métadonnées des parents nécessaires à la résolution des chemins et la lecture de la racine nécessaire au démarrage natif. Le contenu des fichiers non autorisés reste inaccessible. Sans namespaces Linux de montage ou de PID ni `no_new_privs`, `privilege_gain_blocked` vaut false. Sous Linux, les répertoires sont montés à partir de descripteurs vérifiés.

### Mode système de fichiers sous Linux sans bubblewrap

Utilisez `sandbox.mode: filesystem` si le conteneur ou la VM externe fournit déjà l’isolation et que vous devez limiter les répertoires par Session. Dans l’exemple précédent, réglez le mode du sandbox sur `filesystem` et le réseau sur `inherit`. Les mêmes `grants[].path` et `grants[].access` s’appliquent aux API de fichiers, aux commandes et à leurs processus enfants. Le mode `disabled` utilise toujours les permissions natives du compte.

La cible doit prendre en charge **l’ABI 3 de Landlock ou une version ultérieure** et autoriser la création et l’installation d’ensembles de règles. Envd teste ces opérations dans chaque worker avant d’accepter des requêtes. Le nom du fournisseur, la version du noyau ou une requête d’ABI réussie ne suffisent pas. Une cible incompatible refuse la création de la Session sans exécution non restreinte. Une Session réussie indique `boundary.backend: linux_landlock` et `boundary.landlock_abi`.

`read_only` protège le contenu des fichiers contre les modifications et la troncature, ainsi que les entrées de répertoire contre l’ajout et la suppression. **Les modifications chmod, chown, d’horodatage ou d’attributs étendus, ainsi que la visibilité des métadonnées, continuent à suivre les permissions du compte**, y compris hors des chemins autorisés. Choisissez le sandbox restreint pour un périmètre de fichiers plus strict. Entre tenants qui ne se font pas confiance, isolez les déploiements sous-jacents dans les deux modes.

Les binaires et bibliothèques système, certains fichiers de configuration système, les périphériques de base et les emplacements privés HOME, TMPDIR et d’état accessibles en écriture sont fournis séparément. Accordez des droits explicites aux autres emplacements de la chaîne d’outils. Le mode système de fichiers conserve la racine existante et bloque l’élévation de privilèges même avec `allow_sudo: true`. Le réseau hérité fonctionne sans root, bubblewrap ou namespaces utilisateur. Le réseau bloqué ou contrôlé exige toujours les [mécanismes Linux gérés](egress.md). Les VM gérées par Envd ne prennent en charge ni Computer Use ni le sandbox natif imbriqué.

Gardez la configuration d’Envd, les identifiants du transport et l’état du courtier hors des arborescences système fournies. Évitez les liens physiques vers les fichiers d’amorçage protégés. Envd refuse ces configurations : Landlock ne peut pas soustraire un fichier protégé d’un droit d’accès plus large.

Validez une compilation depuis les sources sur l’hôte Linux cible :

```bash
cargo build -p a13n-envd --no-default-features --locked
python3 crates/a13n-envd/tests/landlock_linux.py target/debug/a13n-envd
```

Le test exige un véritable support de Landlock. Il vérifie les API de fichiers, les commandes, l’héritage par les enfants, la troncature en lecture seule, les droits de répertoire, le refus au démarrage, les métadonnées et le nettoyage. Lancé en root, il teste aussi un lanceur sans privilèges root.

### MXC natif sous Windows

Le sandbox restreint de Windows utilise le backend expérimental Process Security Environment de Microsoft eXecution Container (MXC), signalé comme `windows_mxc`. Il prend en charge le réseau hérité ou bloqué. Envd teste la création native, la préparation des informations de démarrage et la fermeture avec les droits réseau et les règles de pairs sélectionnés. Lancez ce contrôle sur l’hôte cible pour confirmer la disponibilité du PSEC Windows. WSL utilise le backend Linux.

La vue par défaut inclut les répertoires Windows et Program Files en lecture seule, l’exécutable Envd et les emplacements privés HOME, USERPROFILE, TEMP et d’état accessibles en écriture. Pour étendre la lecture, définissez `sandbox.full_disk_read: true`. Les écritures restent limitées aux chemins accordés en lecture-écriture et à l’état privé du worker. Les commandes peuvent toutefois lire sur disque la configuration et les identifiants de l’hôte accessibles au compte. Activez cette option uniquement pour autoriser cet accès. Envd continue de protéger sa propre configuration d’amorçage, ses identifiants de transport et son répertoire d’exécution du courtier.

La lecture étendue est désactivée par défaut dans Envd et activée dans Harness UI sous Windows. Linux et macOS refusent cette option. Les lecteurs réseau mappés sont exclus. La vue en lecture à la racine des volumes est fixée au démarrage du worker. Ouvrez une nouvelle Session pour inclure de nouveaux volumes locaux ou de nouvelles entrées au premier niveau. Les répertoires déjà autorisés conservent leurs règles d’accès.

Gardez stables les chemins parents des répertoires autorisés. Envd conserve leurs descripteurs vérifiés sans partage pour la suppression durant la vie du worker. PowerShell démarre sur un bureau privé avec accès au registre en lecture seule, sans changement d’ACL ni élévation. Le descripteur indique `privilege_gain_blocked: false` : MXC ne fournit pas la garantie Linux `no_new_privs`.

Validez sur l’hôte cible les outils de compilation que vous utiliserez. La suite de validation native teste PowerShell, Git et Python avec la lecture étendue. Sous MXC, `fs.realpathSync.native` de Node.js 24.21 peut échouer avec `EPERM`.

Pour valider un checkout des sources, installez Rust, Python, uv, Git et PowerShell sur un hôte Windows natif. Lancez les commandes suivantes depuis la racine du dépôt :

```powershell
cargo build -p a13n-envd --locked
cargo test -p a13n-envd native_mxc_probe --locked -- --ignored --nocapture
uv sync --locked --all-packages
$env:A13N_ENVD_TEST_BINARY = (Resolve-Path target/debug/a13n-envd.exe).Path
uv run --no-sync pytest packages/a13n-harness-ui/tests/test_windows_sandbox.py -v
```

Les contrôles natifs vérifient le réseau hérité ou bloqué, les boucles locales IPv4 et, si disponible, IPv6, ainsi que le refus de lecture des fichiers non autorisés. La suite UI vérifie l’état opérationnel, la lecture étendue avec écritures restreintes, les fichiers protégés du courtier, les permissions des fichiers de projet et de fil, les opérations de fichiers et le nettoyage des Sessions et processus. Elle couvre aussi le confinement des jonctions, la suppression sans suivre les liens, l’environnement privé, la perte du courtier durant une commande et le remplacement des répertoires autorisés. En sélectionnant le binaire, vous faites de l’absence de support MXC un échec du test.

Testez également l’annulation d’une ouverture de Session sur le build Windows cible. La compilation croisée ne valide pas le nettoyage effectué par le noyau. Tant que le nettoyage n’est pas confirmé, l’état du worker et les quotas des processus actifs restent comptabilisés jusqu’au redémarrage de l’appareil.

### Gestion native des processus

| Plateforme | Cycle de vie des processus                                                                                                                             |
| ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| POSIX      | Groupes de processus gérés, arrêt borné et rétention indépendante de stdout et stderr                                                                  |
| Windows    | Admission du processus suspendu dans un Job géré, nettoyage des descendants à la sortie, à l’arrêt forcé, à l’expiration ou à la perte du propriétaire |

Choisissez les commandes de contrôle des processus selon les fonctionnalités annoncées : l’arrêt forcé et les signaux d’arrêt propre sont distincts. Sous Windows, un Job gère le nettoyage des processus ; le confinement des fichiers et du réseau dépend du sandbox et de la politique de trafic sortant sélectionnés. Passez le nom exact de l’exécutable, y compris `.exe` sous Windows, et configurez les profils du shell choisi. Le canal de commande ne prend pas en charge PTY ni ConPTY.

Adressez les fichiers dans l’espace de noms de l’appareil : `/work/file` sous POSIX, ou `/C:/work/file` et `/UNC/server/share/file` sous Windows. Sous Windows, `/` énumère les volumes pour l’exploration ; choisissez un répertoire réel comme répertoire de travail des commandes.

Sandbox désactivé, les permissions de fichiers, les liens et sudo natif suivent le compte d’exécution et le fichier sudoers existant. Les workers restreints appliquent les droits de la plateforme à chaque chemin. Les workers Linux contrôlés utilisent aussi des namespaces privés.

## Valider depuis ce dépôt

Depuis un checkout des sources avec les dépendances de développement du dépôt installées, exécutez :

```bash
make local-envd-test
make eip-test

# Native macOS worker/grants/network/lifecycle integration:
cargo test -p a13n-envd --test sandbox_macos -- --nocapture
```

Ces vérifications couvrent le fonctionnement du démon, l’encadrement des échanges appareil/Session, le cycle de vie des ressources, le nettoyage, les transferts et l’adaptation des fournisseurs. Lancez les tests propres à une plateforme sur son système natif et validez à part la politique du sandbox externe du déploiement.

## Dépannage

Commencez par l’erreur typée de la Session en échec, puis vérifiez le paramètre en cause :

- **Exécutable introuvable :** choisissez un chemin absolu avec `resolve_a13n_envd_executable()`, définissez `A13N_ENVD_EXECUTABLE` côté hôte ou installez `a13n-envd` dans le `PATH`.
- **Versions incompatibles :** utilisez exactement la même version pour le démon natif et le client Python. La version du protocole EIP possède son propre identifiant.
- **Variable d’amorçage inconnue :** retirez de l’environnement du processus enfant les variables `A13N_ENVD_*` réservées à l’hôte. Passez les variables indiquées dans la [configuration](configuration.md).
- **Aucune méthode de commande :** activez le contrôle intégral ou configurez les racines d’exécutables de confiance ou les profils shell, puis consultez `available_methods`.
- **Les commandes du mode système de fichiers échouent avec un binaire Envd monté depuis l’hôte :** installez ou copiez Envd dans le système de fichiers du conteneur. Les montages liés à l’hôte dans Docker Desktop peuvent refuser l’accès à un exécutable sous Landlock, même avec une règle explicite.
- **Sudo échoue :** vérifiez d’abord le sandbox sélectionné. Les modes Linux système de fichiers et restreint bloquent l’élévation de privilèges. Sandbox désactivé, `allow_sudo` vaut true par défaut mais exige que sudo soit installé, que le compte existe et que sudoers l’autorise. Les restrictions externes `no_new_privs` et `nosuid` restent applicables. Choisissez le compte avec les [réglages d’identité native](configuration.md#native-identity-and-sudo). Sans UID ni GID, l’identité de lancement est conservée, y compris root. Bloquer une élévation ultérieure ne retire pas les privilèges root déjà acquis.
- **HTTPS échoue en root dans une Session contrôlée :** vérifiez si sudo a supprimé les variables d’AC de la Session. Préservez-les dans les limites de sudoers ou configurez le magasin de confiance du client. Consultez [Trafic sortant de la Session](egress.md).
- **Répertoire de travail invalide :** utilisez l’exploration pour sélectionner un chemin existant sur l’appareil. Elle est disponible avant l’ouverture d’une Session.
- **Une Session échoue alors que les autres fonctionnent :** examinez l’erreur et les éléments natifs de cette Session en laissant l’appareil partagé en service.
- **Perte du transport :** rapprochez les effets en attente à partir des éléments de l’opération d’origine. Le réattachement à la même Session exige la génération initiale et une Session encore valide au regard des délais d’inactivité et de durée de vie maximale. Il n’autorise pas la répétition d’une écriture.
- **Fichiers disparus :** examinez la politique de cycle de vie de l’hôte. La fermeture normale de l’adaptateur conserve le répertoire de travail et les fichiers de l’espace de travail.
- **Conflit de verrou d’exécution :** affectez un répertoire d’exécution privé distinct à chaque lancement du démon.

## Références

- [Guide des fournisseurs d’environnements](../environments/index.md)
- [Configuration du démon](configuration.md)
- [Cycle de vie des Sessions et de leurs sorties](operations.md)
- [Client EIP Python](python-client.md)
