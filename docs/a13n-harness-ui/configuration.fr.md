---
title: Référence de configuration
description: Consultez le fichier racine a13n-harness-ui.yaml, les répertoires de ressources, l’ordre de priorité, les outils intégrés, la mémoire et les réglages du serveur WebUI.
---

Harness UI lit un fichier racine (`a13n-harness-ui.yaml`) et les répertoires de ressources qui l’accompagnent (`models/`, `agents/`, `projects/`, `devices/`, `mcp_servers/`, `subagents/`, `web_providers/`).

## Localiser et valider vos fichiers

```console
a13n-harness-ui config path
a13n-harness-ui config validate
```

Chemin racine par défaut : `~/.a13n-harness-ui/a13n-harness-ui.yaml`. Pour utiliser une autre arborescence, passez `--config /path/to/a13n-harness-ui.yaml` avant la sous-commande.

`config path` résout les chemins sans lire le YAML. `config validate` vérifie les fichiers sélectionnés et les extensions installées. Aucune de ces commandes ne démarre l’App, n’importe d’identifiants ni ne modifie le répertoire de données. `config show` et `config subagents` démarrent l’App et lisent la configuration acceptée.

| Répertoire ou fichier de ressources | Contenu                                                                                                                   |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `models/*.yaml`                     | [Connexions aux fournisseurs, identifiants et paramètres des requêtes](models-and-authentication.md#model-file-reference) |
| `agents/*.yaml`                     | [Instructions, choix du Model, capacités et sous-agents](agents-and-subagents.md#agent-file-reference)                    |
| `web_providers/*.yaml`              | [Comptes réutilisables pour la recherche et l’extraction Web sur l’hôte](native-and-web-tools.md#web-provider-accounts)   |
| `subscription_groups/*.yaml`        | [Groupes ordonnés de comptes d’abonnement](models-and-authentication.md#account-store-locations)                          |
| `projects/*.yaml`                   | [Racines de travail, appareils rattachés et valeurs par défaut](environments-and-projects.md#project-file-reference)      |
| `devices/*.yaml`                    | [Connexions aux appareils Envd distants](environments-and-projects.md#add-device-bindings)                                |
| `mcp/*.yaml`                        | [Définitions des serveurs MCP](mcp.md#mcp-field-reference)                                                                |
| `subagents/*.md`                    | [Sous-agents légers en Markdown](agents-and-subagents.md#write-a-markdown-subagent)                                       |
| `AGENTS.md`                         | [Instructions globales des Agents](agents-and-subagents.md#instructions-and-guidance)                                     |

## Ordre de priorité et prise en compte des modifications

Pour une nouvelle conversation, l’ordre de priorité est le suivant : **choix explicite dans la CLI ou l’interface → valeurs par défaut du Project → valeurs par défaut de l’Agent → `defaults` à la racine**. Un Run actif conserve la configuration capturée à son démarrage. Les modifications s’appliquent aux Runs suivants.

Harness UI utilise `run_configuration.private_network_access: allow_local` par défaut pour donner aux chats natifs accès aux modèles et outils locaux. Définissez la valeur racine sur `deny` pour limiter les connexions directes aux adresses publiques. Une ressource YAML d’Agent peut définir `private_network_access` à la racine. Le même champ dans la configuration du Thread est prioritaire ; utilisez `null` pour hériter du réglage supérieur. Les modifications s’appliquent aux Runs suivants.

## Fichier racine minimal

```yaml title="a13n-harness-ui.yaml"
schema_version: "1"
defaults:
  agent: agent-coder
  environment_profile: environment-native
```

## Outils et sous-agents intégrés

```yaml title="a13n-harness-ui.yaml — tools, input, and subagents"
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  enable_codeact: true
  execution:
    mode: auto
    foreground_wait_seconds: 5
  interaction_timeout_seconds: 120
input:
  steering_mode: immediate # or queued
agent_creation:
  allowed_agents: null # omit/null for all agents, [] to disable, or list IDs
  default_agent: null
  allowed_models: [model-primary]
  default_model: model-primary
subagents:
  include: [explorer, code-reviewer, executor]
  max_concurrent: 8
  dynamic:
    enabled: true
```

- `tools.enable_ask_user_question` / `enable_codeact` : interrupteurs globaux qui s’appliquent aux sélections automatiques et explicites des Agents.
- `tools.ask_user_question_mode` : `async` (par défaut) laisse les Agents interactifs travailler pendant que vous répondez dans la [WebUI](webui.md#pending-questions-approvals-and-external-results) ou dans [le terminal](everyday-use.md#approvals-and-questions). Choisissez `sync` pour suspendre le Run le temps de la réponse. Dans la WebUI, réglez le mode sous **Settings → Chats**.
- `tools.execution` : Avec `mode: auto` (par défaut), les outils de l’hôte compatibles, comme CodeAct et les appels MCP en aval, passent en arrière-plan après cinq secondes. Ce réglage s’applique aux agents natifs et ACP. Avec `mode: inline`, l’agent continue d’attendre ; les commandes Shell exécutées dans un processus passent toujours en arrière-plan après `foreground_wait_seconds`.
- `input.steering_mode` : `immediate` (par défaut) interrompt la génération du modèle ou libère les attentes d’outils compatibles ; `queued` remet la consigne au prochain point sûr.
- `agent_creation` : définit les Agents et Models autorisés et les valeurs par défaut pour les créations lancées par un agent. Au chargement, les anciennes clés `subagents.dynamic.{allowed_models, default_model}` sont toujours intégrées à `agent_creation` après vérification des conflits. La WebUI les migre automatiquement lors de l’enregistrement.

Les fichiers YAML des Models et des Agents natifs ou ACP acceptent un champ facultatif `description` de 2 048 caractères maximum. Décrivez les tâches adaptées à la ressource. Placez les consignes d’exécution de l’Agent dans son champ `instructions`.

## Raccourci de revue des commandes shell

Activez la revue automatique par un LLM des appels `environment.shell_exec` dans le Run racine et ses enfants :

```yaml title="a13n-harness-ui.yaml — security.shell_review"
security:
  shell_review:
    enable: true
    model: model-reviewer
    risk_threshold: extra_high
    on_flagged: approval_required
    on_error: allow
```

Consultez la [configuration de la revue shell](configuration-recipes.md#configure-shell-review) pour les seuils d’approbation et l’association avec Codex Guardian.

## Récupération du contexte

La récupération automatique du contexte est activée par défaut. Elle permet de reprendre après un dépassement de la fenêtre de contexte du fournisseur, indépendamment de la compaction proactive.

## Paramètres d’affichage

Réglez l’affichage et les sons de notification de l’instance dans `a13n-harness-ui.yaml` ou dans **Settings → General**.

Réglez les options de la boîte de réception pour toute l’instance (`inbox.enabled` et `inbox.auto_mark_read`, toutes deux à `true` par défaut) dans `a13n-harness-ui.yaml` ou **Settings → Chats → Inbox**. Consultez [la boîte de réception](webui.md#read-your-inbox) pour connaître l’effet de chaque option.

## Suggestions de relance

Ouvrez **Settings → Chats → Context & follow-ups** et activez **Suggest follow-ups**. Après une réponse, une suggestion peut apparaître dans la zone de saisie vide. Appuyez sur Tab pour l’insérer ou sur Échap pour la fermer. Vous décidez de l’envoyer ou non.

Les conversations natives utilisent le modèle et le contexte de la dernière réponse. Pour les conversations ACP, choisissez **ACP follow-up model**. Harness UI envoie au modèle un court extrait de la conversation, un résumé du fil et de ses tâches, ainsi que des extraits choisis de la mémoire activée. Si la conversation ne contient aucun texte rédigé par la personne, le modèle reçoit aussi un court extrait des consignes globales pour l’aider à choisir la langue. Activez **Suggest follow-ups in Coordinator workers** pour les obtenir aussi dans les conversations des workers du coordinateur. Ces options correspondent à `input_prediction.enabled`, `input_prediction.model` et `input_prediction.include_workers` dans `a13n-harness-ui.yaml`.

## Titres des conversations

Ouvrez **Settings → Chats → Chat titles** pour choisir le modèle chargé des titres ou lui donner des consignes, par exemple « Rédigez le titre en français, en cinq mots maximum. » Les mêmes consignes (`chat_title_instructions` dans `a13n-harness-ui.yaml`) s’appliquent aux nouvelles conversations et à **Rename chat → Generate title**. Cette commande reste disponible si vous désactivez la génération automatique.

Les requêtes de génération de titre transmettent jusqu’à 4 000 caractères de votre `AGENTS.md` global au modèle. Sans consigne personnalisée, le titre suit la langue de vos messages. Harness UI utilise la langue indiquée dans les préférences globales uniquement lorsque le message ne permet pas d’en déterminer une, par exemple s’il contient seulement une image.

Les indices issus des URL pour les titres de chat utilisent uniquement des destinations publiques et respectent les règles d’hôtes du Run, même si celui-ci autorise l’accès au réseau privé.

## Conservation des chats

Harness UI archive les chats éligibles après 30 jours d’inactivité et supprime définitivement les chats archivés éligibles après 7 jours. Modifiez ces délais dans **Settings → Chats → Chat retention** ou dans le YAML racine avec `thread_retention.archive_after_days` et `thread_retention.delete_after_archive_days`. Chaque option accepte un nombre entier positif de jours ou `never`. La politique enregistrée s’applique au prochain cycle de maintenance.

Les chats épinglés ou favoris, les éléments ouverts dans **Needs you**, les partages directs actifs, les brouillons non envoyés, les chats liés à une tâche planifiée et les tâches en cours sont protégés. Consultez le délai restant dans **Archived chats**. Restaurer un chat remet à zéro son délai d’inactivité.

## Mémoire sur fichiers

Activez la mémoire Markdown persistante globale et par Project sous `memory/` :

```yaml title="a13n-harness-ui.yaml — memory"
memory:
  enabled: true
  auto_organize:
    enabled: true
    model: model-primary
```

Consultez les fichiers de mémoire et l’historique de leur organisation dans le panneau **Memory** de la WebUI.

## Compréhension des médias et saisie vocale

- `media_understanding` (`image`, `audio`, `video`) : identifiants de Models enregistrés à utiliser lorsque le Model actif ne sait pas lire le média nativement. Voir les [réglages de compréhension des médias](models-and-authentication.md#media-understanding-defaults).
- `dictation` : configurez la dictée via un abonnement Codex ou un Model à entrée audio dans **Settings → Chats → Dictation** (voir la [saisie vocale](webui.md#voice-input)).

## Runtime Envd local

Configurez l’exécutable `a13n-envd` géré ou personnalisé, Computer Use local (`computer_use: true`) et l’intervalle de surveillance des ressources (`monitoring_interval_seconds: 60`, plage de 10 à 60) sous `envd:` dans `a13n-harness-ui.yaml`. Voir [Gérer Envd en local](environments-and-projects.md#manage-local-envd).

## Navigateur de l’hôte

Pour remplacer le chemin de l’exécutable Chromium ou les options du sandbox, utilisez `browser:` dans `a13n-harness-ui.yaml`. Voir le [navigateur de l’hôte](host-browser.md).

## Origines autorisées de la WebUI

Limitez les adresses `Host` et `Origin` acceptées lorsque la WebUI est derrière un proxy inverse :

```yaml title="a13n-harness-ui.yaml — webui.allowed_origins"
webui:
  allowed_origins:
    - https://workbench.example.com
```

La valeur par défaut `[]` autorise uniquement l’adresse d’écoute. `["*"]` autorise toutes les origines. Voir les [proxys inverses](running-webui.md#reverse-proxies-and-public-addresses).

## Bot de la WebUI

Configurez le Bot facultatif qui tourne en continu sous `webui.bot:` dans `a13n-harness-ui.yaml`. Voir le [Bot](bot.md).

## Serveurs MCP gérés par l’hôte

- `mcp.host_owned_servers` : liste des identifiants des serveurs MCP dont les clients restent actifs d’un Run à l’autre.
- `mcp.protocol_overrides` : associe des identifiants de serveurs à `auto`, `legacy` ou `2026-07-28`.

## Stockage d’objets

Harness UI conserve automatiquement un stockage d’objets local par Thread (`ObjectStoreSettings` dans `HarnessUiSettings` pour une intégration). `object_ref_tools` réutilise les médias et les sorties volumineuses entre appels d’outils sans répéter les données base64 dans l’historique du modèle.

## Conservation des détails des sous-agents

Par défaut, Harness UI conserve sept jours l’historique détaillé et le point de reprise d’un sous-agent dont l’exécution est terminée. Son état, les erreurs éventuelles et la réponse finale enregistrée restent consultables après ce délai. Pour poursuivre le travail, déléguez-le à un nouveau sous-agent en lui fournissant la réponse enregistrée comme contexte.

Dans le fichier YAML racine, indiquez un nombre entier positif de jours ou la valeur `"never"` pour désactiver l’expiration. Redémarrez Harness UI pour appliquer le changement.

```yaml
process:
  subagent_detail_retention_days: "never"
```
