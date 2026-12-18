---
title: Configurer un agent
description: Gérez les révisions immuables d’un agent, configurez les autorisations d’outils et l’évaluation des risques par un LLM, associez des sous-agents et des plugins et activez la compaction du contexte dans Service.
---

Configurez les fonctionnalités dans un brouillon d’agent depuis Console ou [Agent Composer](agent-composer.md). Validez et publiez ensuite une révision numérotée (`POST /api/v1/agents/{agent_id}/revisions`), puis testez-la avant de la définir par défaut.

## Configuration de l’agent

<span id="configuration-fields"></span>

| Fonctionnalité                                 | Champs `config` de l’agent                                                            | Guide                                                      |
| ---------------------------------------------- | ------------------------------------------------------------------------------------- | ---------------------------------------------------------- |
| Modèle et instructions                         | `model`, `instructions`, `model_settings`, `model_characteristics`                    | [Modèles](models.md)                                       |
| Outils et connexions                           | `toolsets`, `connection_tools`, `tool_search`                                         | [Outils et connexions](tools.md)                           |
| Compétences                                    | `skills: [{skill_id, revision_id}]`                                                   | [Compétences](skills.md)                                   |
| Outils clients et questions                    | `client_tools`, `user_questions`                                                      | [Outils clients et questions](#client-tools-and-questions) |
| Délégation                                     | `subagents`                                                                           | [Sous-agents](#subagents)                                  |
| Évaluation et traitement de secours des médias | `reviewer`, `media_understanding`                                                     | [Compréhension des médias](models.md#media-understanding)  |
| Contrat de sortie et nouvelles tentatives      | `output_spec` (JSON Schema, `variants` ou `alternatives`), `retries: {tools, output}` | [Options d’exécution](execution-options.md)                |
| Environnement par défaut                       | `default_environment_template_id` ou `default_environment_id`, `lazy_environment`     | [Environnements](environments.md)                          |
| Mémoire et compaction                          | `memory`, `memory_mounts`, `background_compaction`                                    | [Mémoire](memory.md), [Compaction](#context-compaction)    |
| Plugins d’exécution                            | `plugins`                                                                             | [Configurer les plugins](#configure-plugins-in-console)    |

Utilisez un [modèle temps réel](realtime.md) comme modèle principal d’un agent vocal. Pour les sous-agents, `reviewer` et `media_understanding`, choisissez des modèles qui ne fonctionnent pas en temps réel. Pour les tâches qui peuvent se poursuivre en arrière-plan pendant un appel, utilisez des sous-agents `async` avec des modèles texte. Si la création dynamique est activée, utilisez dans `subagents.dynamic.default_model` une clé de `allowed_models` qui désigne un modèle non temps réel.

## Autorisations des outils

<span id="set-approvals-and-automatic-review"></span>

Attribuez l’une des valeurs `allow`, `ask`, `review`, `deny` ou `inherit` à `toolsets.<toolset>.tools.<tool>.permission` et à `connection_tools[].permission`. Le champ `permissions` permet de définir des exceptions par outil :

- **`ask` :** suspend l’exécution et la place dans l’état `waiting` (`pending.approvals`).
- **`review` :** évalue le risque (`low` à `extra_high`) avec le modèle configuré dans `reviewer`, puis applique les seuils de votre politique pour refuser l’appel ou demander une approbation humaine. Par défaut, le risque `extra_high` entraîne un refus et une erreur d’évaluation déclenche une demande d’approbation.

Dans le JSON de configuration de l’agent, définissez `respect_mcp_annotations: true` pour tenir compte des indications du serveur MCP pour les outils dont l’autorisation est `inherit`. Les outils annotés `readOnlyHint: true` s’exécutent sans approbation ; parmi les autres, ceux qui portent `destructiveHint: true` demandent une approbation. Les outils qui ne portent aucune de ces annotations conservent les valeurs par défaut de leur source. L’option vaut `false` par défaut ; les autorisations explicites sont toujours prioritaires.

## Outils clients et questions

Déclarez les outils exécutés par votre application dans `client_tools` et définissez `user_questions: true` pour activer `ask_user_question` :

```json
{
  "user_questions": true,
  "client_tools": [{
    "name": "open_ticket",
    "description": "Open a support ticket in the customer's CRM.",
    "parameters_json_schema": {
      "type": "object",
      "properties": {"title": {"type": "string"}},
      "required": ["title"]
    }
  }]
}
```

Dans les deux cas, l’exécution est suspendue et les appels figurent dans `pending.calls`. Exécutez les outils ou répondez aux questions dans votre application, puis [reprenez l’exécution en attente](agents-and-runs.md#resume-a-waiting-run).

Définissez `async_user_questions: true` pour proposer `ask_user_question_async` : Console affiche les questions ouvertes au-dessus du champ de saisie pendant que l’exécution se poursuit. Pour les outils applicatifs, définissez `"mode": "async"` dans l’entrée `client_tools` correspondante. Transmettez leurs résultats via [l’endpoint de réponse aux exécutions d’outils](execution-options.md#retained-tool-executions). Les deux fonctionnalités nécessitent une activation explicite ; le mode par défaut des outils clients et le résultat terminal `output.kind: "client_tool"` sont bloquants.

## Sous-agents

Associez des agents de l’espace de travail comme sous-agents `async` ou `inline` et, si vous souhaitez en créer à la demande, activez `spawn_subagent`. Par défaut, le mode `async` crée des fils enfants dans la même session à l’aide des [outils de délégation asynchrone](../a13n-harness/delegation-and-codeact.md#asynchronous-children) :

```json
{
  "subagents": {
    "mode": "async",
    "named": {
      "researcher": {
        "agent_id": "ap_...",
        "description": "Finds and summarizes sources.",
        "usage_limits": {"request_limit": 20},
        "environment": {"mode": "shared"}
      }
    },
    "dynamic": {"enabled": true}
  }
}
```

Pour les délégations asynchrones, utilisez `"shared"`, `"dedicated"` (avec `template_id`) ou `"none"` dans `environment.mode`.

## Compaction du contexte

La compaction synchrone et la récupération automatique après un dépassement de la fenêtre de contexte sont activées par défaut. Pour générer des résumés en arrière-plan sans bloquer l’exécution, ouvrez **Avancé → Compaction du contexte** :

```json
{"background_compaction": {"enabled": true, "blocking_threshold": 0.95}}
```

## Configurer les plugins dans Console

Dans **Fonctionnalités → Plugins → Ajouter un plugin**, choisissez une fabrique de plugins activée par l’opérateur dans `plugins.keys` (`GET /api/v1/plugins`), donnez un nom unique à l’instance, configurez ses paramètres et enregistrez la révision.

## Réutiliser des médias entre outils

Activez la bibliothèque d’objets privée propre au fil (`{"toolsets": {"object_store": {"enabled": true}}}`). Les captures d’écran et les sorties binaires des outils reçoivent ainsi des références `a13n-object://obj_...` (`asset_ref`, `asset_store`, `asset_list`, `asset_info`, `asset_delete`). Le [transport par référence d’objet](../a13n-harness/capabilities.md#object-reference-transport) permet de les transmettre directement aux outils MCP qui acceptent du base64 et que vous avez activés dans `config.object_ref_tools`, sans faire transiter le base64 par les tokens du modèle.
