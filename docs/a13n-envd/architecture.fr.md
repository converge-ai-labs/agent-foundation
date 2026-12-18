---
title: 'Architecture Envd : protocole EIP, workers de sandbox et proxy de sortie'
sidebarTitle: Architecture détaillée
description: Explorez a13n-envd et EIP 0.5, des trames de contrôle et de données aux sandboxes système, en passant par le rejeu, la pagination des sorties sur disque et l’injection de secrets HTTPS par routage noyau.
---

Cette page décrit comment `a13n-envd` (démon Rust) et `a13n-envd-client` (client Python) donnent accès aux fichiers, aux processus et au bureau via stdio, HTTPS ou des tunnels WebSocket inverses. Ils assurent un rejeu déterministe, une isolation au niveau du noyau et un trafic HTTPS sortant qui garde les secrets hors de portée du worker. Pour configurer et utiliser Envd, consultez les [périmètres d’exécution](isolation.md), le [trafic sortant des sessions](egress.md) et la [référence du client Python](python-client.md).

## Appareil, sessions et les deux plans de trames EIP 0.5

EIP distingue l’**appareil** (un processus `a13n-envd` actif, identifié par `device_id` et une `generation` qui augmente à chaque redémarrage) des **sessions** indépendantes (`session_id` et `owner_epoch`) qu’il multiplexe :

```mermaid
flowchart LR
    subgraph Client["a13n-envd-client (Python)"]
        Coord["RequestCoordinator<br/>Lecteur unique et admission bornée"]
        Sess["EIPSession (eip_session + eip_owner_epoch)"]
    end

    subgraph Wire["Transport (stdio, HTTPS ou WS inverse)"]
        Control["ControlFrame : JSON-RPC 2.0"]
        Data["DataFrame : blocs binaires bruts"]
    end

    subgraph Daemon["a13n-envd (Rust)"]
        Router["Routeur de l’appareil et registre des sessions"]
        Worker["Worker de session isolé<br/>(fichiers, shell, bureau)"]
        Spool["Tampon de sortie sur disque"]
    end

    Sess --> Coord --> Control & Data --> Router
    Router --> Worker --> Spool

    class Coord,Sess,Router,Worker a13n
    class Control,Data ext
    class Spool store
```

1. **Multiplexage sur deux plans :** les messages `ControlFrame` transportent des requêtes et réponses JSON-RPC 2.0 de taille bornée, sans lots. Les lectures volumineuses, les transferts de fichiers vers le démon et les captures d’écran passent par des flux `DataFrame` binaires bruts, ce qui évite le surcoût de 33 % de Base64 et les grosses allocations mémoire liées à JSON.
2. **Protection par génération et époque :** `session.open` vérifie `expected_device_id` et `expected_generation` pour que le démon redémarré rejette le rattachement d’un état périmé. À la reconnexion, `session.attach` incrémente `owner_epoch` et écarte immédiatement les paquets tardifs de l’ancienne connexion cliente.

## Registre des opérations et trois classes de rejeu

Chaque opération de session transporte `EIPCallContext(operation_id, timeout_ms)`. Envd calcule l’empreinte de `(protocol, method, canonical_params)` pour qu’un client reconnecté puisse réconcilier de façon déterministe les mutations en cours ou terminées, selon trois contrats de rejeu :

| Classe de rejeu     | Exemples de méthodes                                                                                                               | Comportement du démon si `operation_id` existe déjà                                                                                                                                              |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `ledger_external`   | `initialize`, `device.*`, `session.open`, `session.attach`, `session.close`, `egress.update`                                       | Gérée hors du registre de session via `generation`, `owner_epoch` ou une mise à jour conditionnelle (CAS) avec `expected_revision`.                                                              |
| `active_only`       | `file.read_text`, `file.list`, `file.search`, `process.wait`, `output.read`, `computer.observe`, `computer.a11y_*`                 | Déduplique les appels en cours (`operation_in_progress`) et respecte `operation.cancel`. Les pages de réponse terminées ne sont pas conservées.                                                  |
| `terminal_evidence` | `file.write_text`, `file.patch_text`, `shell.exec`, `process.start`, `process.kill`, `computer.click`, `computer.{ax,uia,atspi}_*` | Enregistre l’appel avant de le lancer et conserve le reçu final de résultat ou d’erreur. À empreinte identique, renvoie le reçu enregistré. Sinon, renvoie `conflict` sans relancer l’opération. |

Le démon place les sorties standard et d’erreur des commandes dans des tampons de taille bornée sur disque, indépendants de la connexion réseau. `EIPOutputReader` lit les octets par pages via `output.read` et vérifie la continuité des offsets, la progression monotone des compteurs d’octets et l’immuabilité des préfixes d’aperçu. En cas d’incohérence, il bloque l’accès à la session avec `EIPProtocolError`.

## Sandboxes système multiplateformes et isolation par microVM

Chaque appel à `session.open` prépare un `ExecutionBoundary` immuable, dans les limites fixées au lancement du démon. La réponse inclut une empreinte SHA-256 déterministe dans `policy_digest` :

| Backend (`boundary.backend`) | Système / mode                 | Mécanisme d’isolation et garantie sur les privilèges                                                                                                                                                                                             |
| ---------------------------- | ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `linux_bubblewrap`           | Linux, `sandbox: restricted`   | Namespaces de montage, PID et IPC qui exposent uniquement les `grants` canoniques et un `/usr` minimal en lecture seule. Retire les capacités et active `no_new_privs` (`privilege_gain_blocked: true`).                                         |
| `linux_managed`              | Linux, `egress: controlled`    | Clone le worker à partir d’une arborescence système dont les chemins sensibles sont déjà masqués, dans des namespaces privés de montage, PID, IPC et réseau. Les restrictions `seccomp` et de capacités restent en place lors d’un `sudo` natif. |
| `macos_seatbelt`             | macOS, `sandbox: restricted`   | Applique les règles de chemins canoniques via `sandbox-exec` (`privilege_gain_blocked: false` ; exige que les chemins parents des `grants` restent stables).                                                                                     |
| `windows_mxc`                | Windows, `sandbox: restricted` | Utilise les Process Security Environments natifs de Microsoft eXecution Container (MXC) et un objet Job configuré pour terminer les processus à sa fermeture, afin de stabiliser les handles des `grants`.                                       |
| `boxlite` / `microsandbox`   | Linux, `isolation: {mode: vm}` | Démarre une microVM Linux dédiée par session (root `0:0` dans l’invité). Elle communique avec le démon hôte via un jeton RPC à usage unique sur la boucle locale.                                                                                |

Sous Linux, lorsqu’une commande passe de root à un UID non privilégié, le superviseur Envd conserve les droits nécessaires pour envoyer des signaux à l’ensemble du groupe de processus POSIX, le terminer et récupérer ses processus, même si des descendants ont appelé `sudo`. Sous Windows, la fermeture d’une session attend que l’objet Job soit vide après l’arrêt des processus avant de supprimer l’état du worker.

## Proxy de sortie contrôlé hors du worker

Lorsque `egress_mode: "controlled"` est actif sous Linux (6.1.2 ou ultérieur, avec `unshare`, `ip`, `nft`, `seccomp` et les pidfds), les véritables identifiants d’API restent exclusivement dans le proxy privilégié, hors du worker :

```mermaid
sequenceDiagram
    participant Host as Appelant de confiance
    participant Broker as Proxy root Envd (secrets et CA en mémoire)
    participant Worker as Worker de session (netns privé et FS masqué)
    participant Upstream as Hôte HTTPS autorisé (443)

    Host->>Broker: session.open (GH_TOKEN="<real-secret>", inject_hosts=["api.github.com"])
    Broker->>Broker: Masque les chemins .a13n/config/broker et crée le marqueur a13n_7d4e9c2a_GH_TOKEN
    Broker->>Worker: Lance le worker avec GH_TOKEN=a13n_7d4e9c2a_GH_TOKEN et la CA de session
    Worker->>Broker: curl https://api.github.com (routage transparent par le noyau et nftables)
    Broker->>Broker: Rejette les IP privées, de boucle locale et de métadonnées cloud ; vérifie les hôtes autorisés et inject_hosts
    Broker->>Upstream: Requête TLS sur le port 443 avec la véritable valeur de l’en-tête Authorization
    Upstream-->>Broker: En-têtes et blocs du corps de la réponse HTTP/1.1
    Broker->>Broker: Masque les octets exacts du secret, même à cheval sur plusieurs blocs
    Broker-->>Worker: Flux de réponse expurgé
```

1. **Masquage avant clonage et runtime immuable :** avant d’accepter une session, Envd place une copie des binaires du proxy et des éléments de l’autorité de certification dans un montage privé. Il masque dans l’arborescence modèle les configurations du démon, les jetons de transport et les répertoires `.a13n`. Ainsi, même un processus root dans `sandbox: disabled` ne peut pas les exposer en renommant un répertoire parent. `seccomp` bloque les contournements par sockets `raw`, `packet`, `VSOCK` et `io_uring`.
2. **Substitution dans les en-têtes HTTPS et masquage au fil du flux :** le noyau redirige les flux IPv4 du worker vers le proxy, indépendamment de `HTTP_PROXY`. La résolution DNS rejette les adresses privées, de boucle locale, de liaison locale et de métadonnées cloud, puis fige l’adresse IP publique validée. Le proxy remplace les marqueurs uniquement dans les **valeurs d’en-tête** des requêtes HTTPS (`443`) vers les hôtes de `inject_hosts`. Sur le port `80`, il rejette les en-têtes contenant un marqueur. Il inspecte les en-têtes, le corps et les champs de fin de réponse, y compris à cheval sur deux blocs, pour masquer toute occurrence littérale des secrets.
3. **Rotation conditionnelle à chaud (`egress.update`) :** la rotation d’un secret avec `expected_revision` met à jour la table en mémoire du proxy et préserve **le même marqueur**. Les processus de la session déjà lancés s’authentifient avec le nouveau jeton dès leur prochain appel HTTPS. Supprimer un secret désactive son marqueur et entraîne le rejet des prochains en-têtes qui le contiennent.
