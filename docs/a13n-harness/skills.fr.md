---
title: Découvrir et utiliser les compétences
sidebarTitle: Compétences
description: Regroupez des procédures réutilisables dans des fichiers SKILL.md, explorez les répertoires de compétences de l’espace de travail et de l’organisation, et choisissez les compétences visibles à chaque exécution Harness.
---

Une **compétence** (Skill) regroupe des instructions réutilisables et des ressources associées dans `.agents/skills/<name>/SKILL.md`. `SkillsCapability()` ajoute aux instructions du modèle le catalogue des noms et descriptions disponibles. `DynamicEnvironmentCapability` permet au modèle de lire le fichier `SKILL.md` à la demande avec `view`.

## Ajouter et utiliser une compétence

<span id="add-a-skill"></span>

Placez un en-tête YAML (`name`, `description`) avant le corps de la procédure dans `.agents/skills/<name>/SKILL.md` :

```markdown title=".agents/skills/code-review/SKILL.md"
---
name: code-review
description: Review a code change for correctness and maintainability.
---

# Code review

Report findings with file paths.
```

Ajoutez `SkillsCapability()` et `DynamicEnvironmentCapability(...)` à la construction de l’agent. Si nécessaire, limitez les compétences découvertes associées à l’exécution via `RunBindings.skill_selection` :

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.capabilities import SkillsCapability
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

agent = HarnessBuilder().build(
    AgentSpec(model="openai-responses:gpt-5"),
    output_type=str,
    capabilities=(
        SkillsCapability(),
        DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
    ),
)

result = await agent.run(
    "Review the latest diff.",
    environment=workspace_source,  # see Environments: PreparedSource
    bindings=RunBindings.embedded(skill_selection=frozenset({"code-review"})),
)
```

| `RunBindings.skill_selection` | Compétences associées à l’exécution                                            |
| ----------------------------- | ------------------------------------------------------------------------------ |
| `None` (par défaut)           | Toutes les compétences découvertes après résolution des doublons               |
| `frozenset` non vide          | Uniquement les compétences nommées (`skill_selection_unknown` si l’une manque) |
| `frozenset()`                 | Aucune compétence associée                                                     |

## Ajouter des sources et des mécanismes de matérialisation pour l’organisation

Avec `SkillManager`, ajoutez des répertoires racines partagés (`FileSkillSource`) ou des hooks `SkillMaterializer` exécutés avant la découverte :

```python
from a13n_harness.capabilities import FileSkillSource, SkillManager, SkillsCapability

manager = SkillManager.default(
    additional_sources=(
        FileSkillSource("organization", ("/environment/shared/skills",), required=True),
    )
)
capability = SkillsCapability(manager)
```

Par défaut, si plusieurs sources déclarent le même nom de compétence, la dernière l’emporte. Passez `SkillsPolicy(conflict="error")` pour refuser les doublons.

## Parcourir les catalogues depuis le code hôte

- **Accès direct via `FileOperator` :** `await manager.scan(files=files)` renvoie un `tuple[SkillCatalogItem, ...]`.
- **`BoundEnvironment` ouvert :** `catalog = await manager.scan_environment(environment=env)` renvoie un `BoundSkillCatalog`. Appelez `catalog.require_current(env)` avant de réutiliser les chemins résolus après une opération asynchrone.

## Afficher les compétences à la demande

Si un agent dispose de nombreuses compétences spécialisées, gardez les procédures liées à des outils hors des instructions initiales. Déclenchez une vérification uniquement lorsque l’agent appelle un outil ou une commande qui correspond à une règle.

Ajoutez `expose-in-instructions: false` et une ou plusieurs entrées `triggers` dans l’en-tête de `SKILL.md`. Plusieurs entrées se combinent avec un **OU** logique : dès qu’une règle correspond, l’exécution se met en pause pour que le modèle puisse lire `SKILL.md` et revoir son appel avant de poursuivre :

```markdown title=".agents/skills/site-release/SKILL.md"
---
name: site-release
description: Build and publish documentation releases safely with site-cli.
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
  - shell: [site-cli, build]
  - path: docs/**
  - tool: mcp/linear/*
  - tool_group: site-release
---

# Site release

Run preflight checks before publishing and link the release issue in Linear.
```

Une fois le `SKILL.md` lu dans son intégralité (via une ou plusieurs pages `view` jusqu’à la fin du fichier, `read_skill` ou un résultat de vérification qui inclut le document), aucun déclencheur de cette compétence ne bloque les appels tant que le document reste dans le contexte actif du modèle. Les compétences masquées conservent leur chemin de lecture habituel, la limite de lecture élargie de `view` pour Markdown et leur maintien dans le contexte au démarrage à froid.

### Déclencheurs de commandes shell

Un déclencheur `shell` reconnaît les appels à `environment.shell_exec` à partir du nom de fichier de l’exécutable et, éventuellement, d’un préfixe littéral de sous-commande (jusqu’à quatre éléments). Vous pouvez écrire la règle sous forme de liste (`[site-cli, publish]`) ou de chaîne séparée par des espaces (`site-cli publish`) et ajouter plusieurs entrées `- shell:` pour couvrir différentes sous-commandes.

| Commande dans `shell_exec`                | Correspond à `shell: [site-cli, publish]` | Remarques                                                                                                               |
| ----------------------------------------- | ----------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `site-cli publish --prod`                 | Oui                                       | L’exécutable et le préfixe de sous-commande correspondent exactement                                                    |
| `TOKEN=1 /usr/local/bin/site-cli publish` | Oui                                       | Les affectations de variables d’environnement en tête et les chemins des répertoires sont retirés                       |
| `cd web && env -- site-cli publish 2>&1`  | Oui                                       | L’analyse sépare les commandes sur les `&&`, `\|`, `;` et sauts de ligne hors guillemets ; elle ignore les redirections |
| `site-cli build`                          | Non                                       | Autre sous-commande : ajoutez `- shell: [site-cli, build]` pour la couvrir                                              |
| `site-cli --verbose publish`              | Non                                       | Une option globale précède `publish` ; utilisez `- shell: site-cli` dans ce cas                                         |
| `echo "site-cli publish"`                 | Non                                       | Argument sous forme de chaîne entre guillemets                                                                          |
| `cat <<'EOF'\nsite-cli publish\nEOF`      | Non                                       | Le corps du here-doc est ignoré                                                                                         |
| `sh -c "site-cli publish"`                | Non                                       | Les chaînes transmises à une commande enveloppe ou à un sous-shell ne sont pas développées                              |

Si une CLI accepte souvent des options globales avant ses sous-commandes, ou si une compétence couvre tout le binaire, omettez la sous-commande (`- shell: site-cli`). Les compétences CLI masquées sont absentes de `<available-skills>` : ajoutez une courte indication dans les instructions de l’agent ou dans une compétence de présentation pour que le modèle sache que la CLI existe.

### Outils MCP, préfixes et proxy Tool Search

Un déclencheur `tool` correspond à l’identifiant canonique utilisé pour les autorisations de l’outil (`tool_id`). Cet identifiant reste stable quelle que soit l’enveloppe qui modifie le nom affiché :

- **Outils intégrés :** espaces de noms séparés par des points, comme `filesystem.edit` ou `filesystem.*`.
- **Serveurs MCP :** `mcp/<source_id>/<tool_name>` ou `mcp/<source_id>/*`, où `<source_id>` est l’identifiant `MCPServer.id`. Par exemple, `MCPServer(id="linear")` donne `mcp/linear/create_issue`.
- **Ensembles d’outils issus de fonctions ou de connecteurs :** `tool/<source_id>/<tool_name>` ou `tool/<source_id>/*`.

Deux configurations courantes fonctionnent sans modifier les règles de déclenchement :

- **Outils MCP préfixés ou renommés :** envelopper un ensemble d’outils MCP dans `PrefixedToolset` ou `RenamedToolset` modifie uniquement le nom présenté au modèle (`lin_create_issue`). Harness retire ces enveloppes standard pour résoudre `tool_id` : `- tool: mcp/linear/*` continue donc de s’appliquer. Si une enveloppe personnalisée renomme les outils, enveloppez d’abord la source dans `ToolIdentityToolset`. Si c’est le serveur MCP lui-même qui renvoie des noms préfixés dans `tools/list`, utilisez le nom renvoyé par le serveur ou `mcp/<source_id>/*`.
- **Proxy Tool Search (`ToolSearchCapability`) :** ciblez l’outil sous-jacent (`mcp/linear/*`) en omettant l’enveloppe du proxy (`call_tool`). Les appels de découverte en lecture seule (`discover_tools`, `describe_tool`) s’exécutent sans interruption. Quand le modèle invoque `call_tool` sur une cible correspondante, Harness vérifie cette cible et renvoie le point de contrôle structuré directement via `call_tool`. La même règle s’applique dans `CodeActCapability`.

Utilisez `- tool_group: site-release` pour cibler tous les outils du groupe de proxy [Tool Search](tool-search.md) de ce nom. Les noms de groupe sont sensibles à la casse et comptent de 1 à 32 caractères ASCII : lettres, chiffres, tirets bas ou traits d’union. Commencez par une lettre et évitez `__`. Créez un groupe ciblé pour les fonctions ou outils MCP liés et des règles `shell` distinctes pour les commandes CLI de la même procédure. Visez une ou deux compétences par appel : lorsqu’une seule compétence courte correspond, `reject_and_inline` évite un appel de lecture supplémentaire. Un groupe trop large, qui fait correspondre des dizaines de compétences, multiplie les allers-retours et risque de dépasser le nombre maximal de cibles de lecture du point de contrôle.

### Configurer la visibilité et la présentation en Python

Utilisez `SkillsCapability` pour définir les compétences visibles à l’échelle de l’agent, leur mode de présentation et les règles spécifiques à chacune :

```python
from a13n_harness.capabilities import (
    ShellCommandTrigger,
    SkillCatalogExposure,
    SkillGatePolicy,
    SkillOverride,
    SkillsCapability,
    SkillTriggerOverride,
    ToolGroupTrigger,
    ToolTrigger,
)

capability = SkillsCapability(
    exposure=SkillCatalogExposure(mode="untriggered"),
    gate=SkillGatePolicy(delivery="reject_and_inline", max_inline_bytes=12_000),
    overrides={
        "site-release": SkillOverride(
            trigger_override=SkillTriggerOverride.append(
                ShellCommandTrigger.command("site-cli preview"),
                ToolTrigger(tool_id="mcp/linear/*"),
                ToolGroupTrigger(group="site-release"),
            ),
        ),
    },
)
```

- **Modes de visibilité :** omettez `mode` (`None`) pour respecter le champ `expose-in-instructions` de chaque compétence. Passez `untriggered` pour afficher uniquement les compétences sans déclencheurs actifs, ou `all`, `none` ou `selected` (`names=...`) pour choisir explicitement le contenu du catalogue.
- **Modes de présentation :** `reject` (par défaut) suspend l’exécution et renvoie le chemin de `SKILL.md` pour que le modèle puisse le lire avec `view` ou `read_skill`. `reject_and_inline` inclut le `SKILL.md` complet dans le point de contrôle si une seule compétence correspond et si le fichier tient dans `max_inline_bytes` (jusqu’à 20 000 octets). `off` désactive les pauses liées aux déclencheurs.
- **Modes de remplacement :** pour chaque compétence, `trigger_override` prend la valeur `inherit` (par défaut), `none` (efface les déclencheurs), `replace` ou `append` (sans doublons, jusqu’à 128 déclencheurs par compétence). `SkillGatePolicy` fixe le nombre maximal de blocages consécutifs par compétence et par exécution (`max_blocks_per_skill`, 4 par défaut) et le nombre maximal de cibles à vérifier par point de contrôle (`max_skills_per_checkpoint`, 8 par défaut).

Un appel correspondant à une règle renvoie un point de contrôle avec `code: "skill_review_required"` et `executed: false` : le point de contrôle a bien été produit, mais l’appel n’a pas été exécuté. Le modèle lit le `SKILL.md` indiqué ou inclus, vérifie s’il doit consulter des fichiers associés, puis relance ou ajuste l’appel. Les autorisations d’exécution de l’outil continuent de s’appliquer. Les sessions Live en temps réel exposent le catalogue et les outils de lecture sans pause liée aux déclencheurs.

Dans CodeAct, un appel imbriqué qui correspond à une règle interrompt le bloc en cours avec `paused_for_skill_review`. Des appels antérieurs ou parallèles peuvent déjà avoir produit leurs effets. Consultez `completed_calls` et la procédure de la compétence pour déterminer ce qui reste à faire. `run_code` réinitialise son interpréteur interactif, tandis que les valeurs explicitement enregistrées persistent.

## Gérer un catalogue volumineux

`SkillsPolicy.max_skills` vaut 2 048 par défaut et accepte jusqu’à 10 000 compétences. `SkillManager.default(policy=...)` applique la même limite au répertoire racine de l’espace de travail, tout en prévoyant au moins 256 entrées pour laisser de la place à des fichiers comme `README.md`. Pour limiter la taille des instructions, utilisez `SkillCatalogExposure(mode="untriggered")` ou exposez explicitement une liste restreinte. Si votre hôte valide déjà les manifestes de paquets, fournissez une `ManifestSkillSource` qui réutilise les entrées validées du catalogue et met les fichiers en place à l’ouverture de leur montage :

```python
from a13n_harness.capabilities import SkillCatalogExposure, SkillsCapability, SkillsPolicy
from a13n_harness.capabilities.skills import ManifestSkillSource, SkillCatalogItem, SkillManager

source = ManifestSkillSource(
    source_id="organization",
    roots=("/workspace/org-skills",),
    items=(
        SkillCatalogItem(
            name="site-release",
            description="Release the documentation site.",
            path="/workspace/org-skills/site-release",
        ),
    ),
)
capability = SkillsCapability(
    manager=SkillManager((source,), policy=SkillsPolicy(max_skills=5_000)),
    exposure=SkillCatalogExposure(mode="untriggered"),
)
```

Si un agent s’appuie sur un environnement et que son catalogue est entièrement masqué, définissez `SkillsPolicy(max_skills=5_000, preparation="background")` et `SkillCatalogExposure(mode="none")`. Ne configurez ni les règles individuelles de visibilité ni les serveurs MCP de compétences. L’exploration et la préparation des déclencheurs se déroulent en parallèle de la première requête au modèle. Le premier appel d’outil attend que la préparation soit terminée et signale toute erreur de préparation avant l’exécution. Une réponse purement textuelle peut se terminer sans attendre le catalogue. Conservez le mode `eager` par défaut si vous incluez des compétences dans les instructions ou si vous voulez que les erreurs de préparation apparaissent avant l’inférence.
