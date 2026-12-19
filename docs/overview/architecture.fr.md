---
title: Architecture de la plateforme et responsabilités
sidebarTitle: Architecture détaillée
description: Découvrez comment Harness, Stream Protocol, les environnements, Envd, Harness UI et Service s’articulent, se répartissent l’état durable et coordonnent la reprise après incident.
---

Les guides pratiques montrent comment configurer et exécuter des agents. Cette page décrit **le fonctionnement interne** : le sens des dépendances entre composants, la source de référence unique de chaque donnée durable et les sept niveaux de reprise qui gèrent les pannes transitoires, les dépassements de contexte et les arrêts de workers tout en préservant la cohérence de l’état et la sûreté des opérations à effets de bord.

## Des dépendances à sens unique

Chaque atelier interactif et chaque runtime distribué d’Agent Foundation intègre le même moteur d’exécution, `a13n-harness`. Les dépendances vont de l’hôte vers le moteur : `a13n-harness` est indépendant de `a13n-harness-ui` et de `a13n-service`. Il ne détient aucune connexion à une base de données et ne suppose aucune topologie de déploiement particulière.

```mermaid
flowchart TB
    subgraph Hosts["Hôtes et interfaces produit"]
        Service["Service (control + worker)<br/>RBAC multilocataire, boîte de réception, baux, S3/PG"]
        HUI["Harness UI (HarnessUiApp)<br/>YAML local, SQLite WAL, TUI et WebUI"]
        CustomHost["Application Python personnalisée"]
    end

    subgraph Core["Moteur d’agents dans le processus"]
        Harness["Harness (ExecutableAgent)<br/>AgentDefinition, RunBindings, AgentContext, HarnessState"]
        Protocol["Stream Protocol<br/>Projection de HarnessEvent vers AG-UI et rejeu"]
        EnvExec["Exécution dans un environnement<br/>EnvironmentConnector et EnvironmentExecution"]
    end

    subgraph Sandbox["Backends d’exécution et protocole réseau"]
        Native["Adaptateurs natifs<br/>Direct Local, Docker exec, SDK cloud"]
        EIP["a13n-envd-client (EIP 1.0)<br/>ControlFrame JSON-RPC + DataFrame binaire"]
        Envd["a13n-envd (démon Rust)<br/>Namespaces système, Seatbelt, MXC, microVM, courtier de trafic sortant"]
    end

    Service & HUI & CustomHost --> Harness
    Service & HUI --> Protocol
    Harness --> EnvExec
    EnvExec --> Native & EIP
    EIP --> Envd

    class Service,HUI,Harness,Protocol,EnvExec,EIP,Envd a13n
    class CustomHost app
    class Native ext
```

| Couche                      | Composant                                                                          | Invariant principal                                                                                                                                                                                             |
| --------------------------- | ---------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Boucle d’exécution**      | [Harness](../a13n-harness/architecture.md)                                         | L’exécution se déroule entièrement en mémoire. Harness reçoit une `AgentDefinition` immuable, de nouveaux `RunBindings` et éventuellement un `HarnessState`, puis renvoie un seul résultat final.               |
| **Encodage des événements** | [Stream Protocol](../a13n-stream-protocol/index.md)                                | Projette sans état les éléments `HarnessEvent` dans des trames AG-UI standard (`TEXT_MESSAGE_*`, `TOOL_CALL_*`, `STATE_SNAPSHOT`).                                                                              |
| **Runtime de sandbox**      | [Environnements](../environments/index.md) et [Envd](../a13n-envd/architecture.md) | Sépare le **cycle de vie de la cible** (création et arrêt de VM ou de conteneurs) du **périmètre propre à chaque exécution** (`connector.open()` via Native ou EIP).                                            |
| **Hôte local**              | [Harness UI](../a13n-harness-ui/architecture.md)                                   | Atelier local à propriétaire unique qui combine des fichiers YAML et Markdown modifiables à la main, des pointeurs d’état courants dans SQLite en mode WAL et des points de contrôle adressés par leur contenu. |
| **Plateforme managée**      | [Service](../a13n-service/architecture.md)                                         | Runtime distribué multilocataire qui sépare les API sans état du rôle `control` des tentatives sous bail du rôle `worker`, en s’appuyant sur PostgreSQL, S3 et Redis.                                           |

## Une source de référence par donnée

Dans un système d’agents distribué, le stockage transactionnel fait foi pour déterminer si un tour s’est terminé. Les caches, les flux d’événements et la télémétrie répondent à d’autres besoins. Agent Foundation désigne **une seule source de référence par donnée** :

```mermaid
flowchart LR
    Accept["1. L’hôte accepte l’entrée<br/>(boîte de réception / reçu)"] --> Attempt["2. Harness lance l’exécution<br/>(tentatives dans le processus)"]
    Attempt --> Candidate["3. HarnessState candidat<br/>(sortie et état en mémoire)"]
    Candidate --> Commit["4. L’hôte valide le point de contrôle<br/>(pointeur PG / SQLite)"]
    Commit --> Deliver["5. Transmission externe<br/>(boîte d’envoi / webhook / client)"]
    Attempt -. "Trames provisoires" .-> Stream["Flux en direct (Redis / WS)"]
    Attempt -. "Spans et métriques" .-> OTel["OpenTelemetry"]

    class Accept,Commit store
    class Attempt,Candidate a13n
    class Deliver,Stream,OTel ext
```

1. **L’admission et la prise en compte ont leurs propres enregistrements :** la présence d’un message dans `inbox_entries` pour Service, ou l’émission d’un `RootRunReceipt` pour Harness UI, atteste son admission par l’hôte. Le point de contrôle validé atteste que le modèle a intégré cette entrée à l’historique.
2. **Une écriture protégée fait avancer l’historique :** `ExecutableAgent.run()` produit un `HarnessRunResult` et un `HarnessState` candidats en mémoire. La conversation avance quand l’hôte valide le pointeur du point de contrôle avec une écriture qui vérifie qu’il détient encore le droit de modifier l’état.
3. **Les flux en direct affichent un aperçu à faible latence :** les WebSockets du navigateur et les flux SSE de Service adossés à Redis (`GET /api/v1/sessions/{id}/stream`) accélèrent l’affichage. À la reconnexion ou après l’arrêt d’un worker, les clients se resynchronisent avec l’état validé dans PostgreSQL ou SQLite.
4. **Des registres dédiés comptabilisent l’usage :** les spans OpenTelemetry peuvent être échantillonnés ou supprimés si le collecteur sature. Les registres d’usage (`usage_records` dans Service, `UsageSnapshot` dans Harness) enregistrent séparément la consommation de tokens et les tarifs en vigueur au moment de l’envoi.

## Trois durées de vie et une configuration figée

Chaque hôte distingue trois durées de vie. Les identifiants et les connexions ouvertes restent en mémoire le temps d’une exécution, et les modifications simultanées de configuration n’affectent pas les exécutions actives :

| Durée de vie                           | Élément Harness                 | Mise en œuvre dans Harness UI                                                   | Mise en œuvre dans Service                                                                          |
| -------------------------------------- | ------------------------------- | ------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| **1. Définition à la construction**    | `AgentDefinition` / `AgentSpec` | Version de la configuration YAML acceptée et instantané résolu pour l’exécution | Révisions numérotées et immuables dans `agent_revisions` et `skill_revisions`                       |
| **2. Accès actifs pour une exécution** | `RunBindings` (`AgentContext`)  | Identifiants, connexions MCP et montages résolus pour cette exécution           | `Attempt` sous bail pour un worker et secrets déchiffrés pour les fournisseurs et le trafic sortant |
| **3. État de reprise portable**        | `HarnessState` (octets JSON)    | Fichier de point de contrôle immuable référencé dans SQLite                     | Objet S3 compressé avec zstd, référencé par `runs.checkpoint`                                       |

Quand Service accepte une exécution ou que Harness UI lance une opération, l’hôte **fige** les identifiants de révision résolus, la politique d’exécution et la `RunConfiguration` (`allowed_hosts`, extensions). La modification des instructions d’un agent ou le remplacement du modèle par défaut prend effet dès l’exécution suivante. Les exécutions en cours se terminent de manière déterministe avec leur instantané initial.

## Les sept niveaux de reprise après incident

Chaque incident est traité au niveau le plus bas qui en a la responsabilité. Si l’état externe est incertain, il reste disponible pour une vérification explicite avant toute nouvelle opération à effets de bord :

| Niveau (du plus interne au plus externe)               | Responsable                            | Incident traité                                                                     | Mécanisme et garantie                                                                                                                                                              |
| ------------------------------------------------------ | -------------------------------------- | ----------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. Nouvelle tentative du transport HTTP**            | SDK du fournisseur / `RetryConfig`     | Réinitialisation TCP ou réponse HTTP `429`, `502` ou `503` avant validation du flux | Applique une temporisation exponentielle à la requête HTTP, avant tout appel d’outil.                                                                                              |
| **2. Réparation de l’historique pour le fournisseur**  | `SelfHealingModel` de Harness          | Séquence d’appels d’outils mal formée ou orpheline que le fournisseur rejette       | Normalise l’historique de façon déterministe une fois par requête, pour passer les validations strictes du fournisseur.                                                            |
| **3. Nouvelle tentative sémantique de `ModelAttempt`** | Coordinateur d’exécution de Harness    | Interruption du flux du fournisseur en pleine génération                            | Réessaie au sein de la *même* exécution Harness dans les limites de `ModelRecoveryPolicy`, sans relancer les outils dont l’appel est terminé.                                      |
| **4. Reprise après dépassement du contexte**           | `ContextRecovery` de Harness           | Rejet `context_length_exceeded` du fournisseur                                      | Compacte l’historique et réessaie. Si `context_recovery_pending` est défini, l’hôte doit d’abord valider le point de contrôle.                                                     |
| **5. Réconciliation des appels d’outils sans réponse** | `tool_recovery` de Harness             | Arrêt inopiné alors que des appels étaient en cours                                 | Réexécute uniquement les outils `idempotency="read_only"` avec les autorisations actuelles. Signale les autres appels comme interrompus pour que le modèle vérifie d’abord l’état. |
| **6. Reprise des opérations et sessions EIP**          | `a13n-envd` et son client              | Coupure réseau entre l’hôte et le démon de la sandbox                               | Les reçus `terminal_evidence` rejouent le résultat des opérations terminées par `operation_id`. `session.attach` incrémente `owner_epoch` pour écarter les anciens clients.        |
| **7. Reprise par un autre worker**                     | Rôles `control` et `worker` de Service | Pod worker à court de mémoire, préemption d’un nœud ou expiration d’un bail         | Attribue une nouvelle `Attempt` sous bail à un autre worker, à partir du dernier `runs.checkpoint` validé et des entrées de la boîte de réception qui restent à traiter.           |

## Pour aller plus loin

Explorez le fonctionnement interne de chaque sous-système :

- **[Moteur d’exécution de Harness](../a13n-harness/architecture.md) :** préparation différée des flux, coordination de `ModelAttempt`, réorientation immédiate et exécutions d’outils conservées par l’hôte, stabilité du préfixe mis en cache et sérialisation de `HarnessState` sans nouveau décodage.
- **[Application Harness UI et stockage](../a13n-harness-ui/architecture.md) :** cinq niveaux de persistance locale, protection du WAL SQLite par verrous consultatifs POSIX, pointeurs persistants des fils, compositions immuables par exécution et brouillons collaboratifs CRDT.
- **[Runtime distribué de Service](../a13n-service/architecture.md) :** machine à états `accept` → `claim` → `execute` → `seal`, publication de points de contrôle S3 protégée par bail, nettoyage de la boîte d’envoi par son propriétaire et comptabilisation monotone des écarts d’usage.
- **[Envd et protocole EIP](../a13n-envd/architecture.md) :** deux plans pour JSON-RPC et les trames binaires, classes de rejeu des opérations, backends de sandbox système (`bubblewrap`, `Seatbelt`, `MXC`, microVM) et injection de secrets HTTPS avec routage par le noyau.
