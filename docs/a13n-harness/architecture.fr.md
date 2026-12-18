---
title: 'Sous le capot : moteur d’exécution, état et reprise'
sidebarTitle: Architecture détaillée
description: Explorez la préparation différée des flux, la boucle ModelAttempt, la réorientation immédiate, la stabilité des préfixes en cache et la sérialisation de HarnessState.
---

Cette page décrit ce qui se passe dans `a13n-harness` lorsque vous construisez un `ExecutableAgent` et appelez `run()`, `stream()`, `live()` ou `compact()`. Pour utiliser l’API, commencez par [Agents et exécutions](agents-and-runs.md) et [État et reprise](state-and-resume.md).

## Compilation à la construction et préparation en neuf étapes

`HarnessBuilder.build()` compile une seule fois une `AgentDefinition` immuable : il résout les fabriques des plugins activés, valide les types déclaratifs `Capability` personnalisés et fixe un `PricingCatalog`, sauf si une capacité de coût définie par l’auteur en fournit un autre. Il appelle ensuite `Agent.from_spec()` de Pydantic AI une seule fois, pour que les exécutions concurrentes partagent les mêmes schémas statiques sans les reconstruire.

À l’entrée dans `executable.stream(...)` (ou `run(...)`), la préparation suit neuf étapes déterministes **avant** tout échange réseau avec le modèle ou les outils :

1. **Valider les entrées d’environnement :** normaliser `environment`, `environments` et `default_environment` (ou `RunBindings.environment`) sans ouvrir de connexion.
2. **Attribuer les identifiants :** générer un `run_id` public pour Harness et conserver `previous_state.thread_id` ou créer un nouvel identifiant `thread-...`.
3. **Enregistrer les montages inactifs :** attribuer des identifiants de montage opaques aux objets `EnvironmentSource` et conserver leur rattachement à l’exécution et au fil.
4. **Publier l’instantané initial des montages :** rendre leurs chemins accessibles de façon atomique. Les sandboxes sous-jacents ne s’ouvrent qu’au premier accès par un outil ou par `input_factory` (**activation à la demande**).
5. **Appeler `input_factory` :** exécuter au plus une fois `RunInputFactory(RunPreparationContext)` si cette fabrique a été fournie.
6. **Normaliser l’entrée sémantique :** reconstituer dans l’ordre les contenus textuels et multimédias et appliquer tout `compaction_result` ou `DeferredToolResume` en attente.
7. **Construire `AgentContext` :** figer `thread_id`, `AgentContextState`, la façade `Environment` associée, `RunConfiguration`, `RequestContext` et la `SubagentCollection` déjà construite.
8. **Associer les plugins à l’exécution :** figer `BoundPluginContext` et résoudre une seule fois par exécution logique les remplacements `ContextualMCP`, pour réutiliser ces instances MCP lors des nouvelles tentatives internes.
9. **Assembler la chaîne de middleware :** préparer les hooks externes `AbstractHarnessPlugin.wrap_run()`. L’exécution proprement dite démarre à la première itération du flux par l’appelant.

## Exécution logique et boucle interne `ModelAttempt`

Une exécution logique de Harness possède un seul `run_id` public, un seul `AgentContext`, un périmètre d’environnement, un appel des plugins et un registre `RunUsage`. Elle peut enchaîner **plusieurs itérations `ModelAttempt`** pour traiter une coupure temporaire du flux, compacter un contexte trop volumineux ou appliquer une réorientation immédiate :

```mermaid
sequenceDiagram
    participant Caller as Appelant
    participant Harness as Coordinateur Harness
    participant Plugins as Middleware des plugins
    participant PAI as Tentative Pydantic AI
    participant Model as Fournisseur de LLM

    Caller->>Harness: async with executable.stream(...)
    Harness->>Harness: Préparation en 9 étapes (aucun échange avec le modèle)
    Caller->>Harness: __anext__()
    Harness->>Plugins: wrap_run(exchange, call_next)
    loop Budget de tentatives ModelAttempt successives
        Harness->>PAI: run_stream_events(attempt_id, conversation_id=thread_id)
        PAI->>Model: Requête en flux et boucle d’appels d’outils
        alt Sortie validée ou lot différé natif
            PAI-->>Harness: État final provisoire
        else Coupure temporaire du flux ou réorientation immédiate
            PAI-->>Harness: Messages partiels et résultats des outils terminés
            Harness->>Harness: Consolider l’historique, attendre en cas d’erreur et conserver AgentContext et MCP
        end
    end
    Harness->>Plugins: Remonter la chaîne avec l’état final provisoire
    Harness->>Harness: Exporter le HarnessState final et fermer les montages d’environnement ouverts
    Harness-->>Caller: HarnessRunResultEvent (émis après le nettoyage)
```

Chaque `ModelAttempt` transmet à Pydantic AI un identifiant de tentative unique et conserve `conversation_id=thread_id` pour corréler la télémétrie et permettre à la passerelle de réutiliser le cache de prompts de la conversation. Les hôtes, dont Service, associent une exécution logique de Harness à **une seule** tentative durable côté worker. Les nouvelles tentatives internes `ModelAttempt` restent dans cette même tentative côté hôte et réutilisent les résultats des outils déjà exécutés.

## Réorientation immédiate et exécutions d’outils conservées par l’hôte

`steer(..., immediate=False)` met les consignes de l’utilisateur en attente jusqu’au prochain tour du modèle. La réorientation strictement immédiate (`immediate=True`) requiert `RunBindings.tool_execution` (`ToolExecutionRuntime`). Dans un délai de 5 secondes, elle détermine de façon atomique la marche à suivre selon la phase d’exécution active :

| Phase active lors de `steer(immediate=True)`   | Transition interne                                                                                                                                                                                                                                                                                |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Génération par le modèle principal**         | Annule le `ModelAttempt` actif et traite les derniers éléments du flux. Intègre à l’historique la sortie partielle exploitable de l’assistant, puis lance le `ModelAttempt` suivant avec les nouvelles consignes.                                                                                 |
| **Examen, validation ou exécution d’un outil** | Maintient la tentative native en cours, cesse d’attendre au premier plan sur les appels pris en charge (shell `exec-*` et CodeAct de premier niveau), et enregistre les récépissés des exécutions conservées. Le modèle reçoit aussitôt les consignes et les processus d’arrière-plan continuent. |

La réorientation immédiate ne consomme pas le budget d’échecs de `ModelRecoveryPolicy`. Lors de `export_state()`, Harness enregistre aussi les consignes qui n’ont pas encore été prises en compte dans l’espace de noms de la capacité `steering`. Les consignes en attente restent ainsi disponibles après un redémarrage normal.

## Stabilité des préfixes en cache et projection du contexte

Les fournisseurs de LLM modernes mettent en cache les préfixes KV d’un tour à l’autre dans une conversation. Modifier d’anciens messages ou ajouter des horodatages variables au début des instructions système réduit fortement les chances de réutiliser ce cache. Harness stabilise les préfixes de trois façons :

1. **Projection `ModelContextBlock` par ajout uniquement :** les capacités qui implémentent `AbstractModelContextCapability` émettent des blocs identifiés par une clé (comme `REQUEST_EPILOGUE`). L’appel `request.history.matches_latest(block)` évite de réémettre le plan de l’espace de travail ou ses guides quand ils n’ont pas changé.
2. **Filtres appliqués uniquement à la requête sortante :** le **filtre de démarrage à froid** réduit les anciennes sorties d’outils volumineuses après une période d’inactivité, sauf le contenu des fichiers `SKILL.md` lus. Le **filtre de préparation des images** applique les limites de taille et de nombre de `image_input`. Ces filtres transforment uniquement la vue envoyée au modèle et préservent `message_history`.
3. **Déport sur disque et transport par référence d’objet :** `ToolOutputPolicy(overflow="spill")` écrit les sorties volumineuses dans `.a13n/tmp/tool-results/` sur les montages inscriptibles et n’ajoute qu’un aperçu de taille limitée à l’historique. De même, `object_ref_tools` conserve des références `ObjectStore` compactes dans l’historique des messages et les cartes d’approbation. Les données en base64 ne sont chargées qu’au moment de l’exécution de l’outil, après validation des autorisations.

## Enveloppe `HarnessState` sans redécodage et reprise après incident

`HarnessState` (`schema_version="1"`) est une enveloppe Pydantic immuable, sans identifiants d’accès, qui contient cinq champs :

| Champ                 | Contenu et optimisation interne                                                                                                                                                                       |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread_id`           | Identifiant immuable de la conversation (`thread-<32-hex>` ou `<prefix>_<id>` côté hôte). Seul `state.fork()` crée un nouvel identifiant de fil et efface `environment_states`.                       |
| `message_history`     | Tuple indépendant de `ModelMessage`. `state.to_json_bytes()` réutilise directement les octets UTF-8 validés de l’historique, sans les redécoder ni les réencoder.                                     |
| `agent_context_state` | Dictionnaire JSON versionné indexé par `capability_id` (`a13n.usage`, état de travail, `store` de CodeAct, sous-agents intégrés). Les mises à niveau laissent les clés de plugins inconnues intactes. |
| `environment_states`  | Dictionnaire de valeurs `EnvironmentState` sans identifiants d’accès, indexé par nom de montage. Harness les capture avant le démontage, sous la protection de la barrière d’opérations du montage.   |
| `refs`                | Tuple de références `StoredRef` vers un `StateStore` facultatif de l’hôte. Il permet de déporter les gros points de contrôle de sous-agents intégrés ou les objets binaires.                          |

À la reprise depuis un point de contrôle pris au milieu d’un lot interrompu (`tool_recovery="declared"`), Harness examine les entrées `ToolCallPart` de `message_history` restées sans réponse :

- Les appels explicitement marqués avec `recovery_retryable()` sont relancés automatiquement avec les autorisations et règles d’approbation des **nouveaux** `RunBindings`. Une approbation limitée à une exécution reste valable uniquement pour l’exécution qui l’a accordée.
- Pour les appels à effets de bord ou vers des outils inconnus, Harness crée des entrées `ToolReturnPart` qui signalent l’interruption. Elles indiquent au modèle que le processus précédent s’est arrêté pendant l’appel et qu’il doit vérifier l’état externe avant de réessayer.
