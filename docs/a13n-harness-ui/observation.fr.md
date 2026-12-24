---
title: Traçage dans Harness UI
sidebarTitle: Traçage
description: Exportez les traces et métriques OpenTelemetry vers Logfire, Langfuse ou un collecteur OTLP local pour inspecter les requêtes, les spans d’outils et la consommation de jetons.
---

Les traces vous indiquent où un Run a passé du temps, quels Model et outils il a utilisés, et si sa continuation a été enregistrée. Le traçage est désactivé par défaut. Commencez par une [première conversation](setup.md) fonctionnelle et un collecteur OTLP/HTTP, ou suivez le workflow de développement local ci-dessous.

## Activer l’export OTLP automatique

1. **Vérifiez l’export avec `none`.** Dans un terminal compatible Bash, configurez l’URL et les identifiants du collecteur. Pour Langfuse ou Logfire, utilisez l’URL et les en-têtes de la section correspondante.

   ```bash
   export A13N_HARNESS_TRACE_LEVEL=verbose
   export A13N_HARNESS_TRACE_CONTENT=none
   export A13N_HARNESS_METRICS=off
   export OTEL_SERVICE_NAME=a13n-harness-ui
   export OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local
   export OTEL_TRACES_EXPORTER=otlp
   export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
   export OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector.example
   export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_COLLECTOR_CREDENTIAL'
   ```

   Lancez `a13n-harness-ui` ou `a13n-harness-ui webui`, envoyez un court message de test et cherchez `harness_ui.root`, `harness.run` et les spans du modèle dans le collecteur. Avec `none`, vous voyez les durées et les identifiants, sans le texte des messages ni des réponses.

2. **Examinez le contenu avec `standard`.** Si votre politique d’export autorise l’envoi de l’historique des conversations et du contenu des outils, exécutez `export A13N_HARNESS_TRACE_CONTENT=standard`, redémarrez Harness UI et envoyez un autre message. Consultez les messages du modèle et les résultats des outils dans la nouvelle trace.

Définissez les variables d’environnement **avant** de démarrer la CLI, la WebUI ou l’application intégrée. `OTEL_EXPORTER_OTLP_ENDPOINT` désigne l’URL de base. L’URL `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, propre au signal des traces, doit inclure `/v1/traces`. Lorsque vous changez de backend, supprimez les réglages `OTEL_EXPORTER_OTLP_TRACES_*` qui entrent en conflit.

En l’absence de fournisseur sur l’hôte, l’application crée son propre fournisseur de traces OTLP/HTTP. La configuration automatique prend en charge `OTEL_TRACES_EXPORTER=otlp` ou `none` et `http/protobuf`. Les réglages OTel standard de ressources, d’échantillonnage, de traitement par lots, de TLS et de délais s’appliquent. `OTEL_SDK_DISABLED=true` désactive l’initialisation automatique du SDK. Configurez un fournisseur de métriques séparé pour exporter les métriques.

L’exportateur automatique de l’application utilise gzip et limite chaque requête à 16 Mio de protobuf non compressé. Si votre collecteur ou proxy exige une limite plus basse, indiquez-la en octets avec `A13N_OTLP_TRACES_MAX_REQUEST_BYTES`. Changez la compression avec `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` ou `OTEL_EXPORTER_OTLP_COMPRESSION`.

Si aucune trace n’arrive, vérifiez l’URL du collecteur, les identifiants, les réglages propres au signal et l’échantillonnage, puis consultez les [diagnostics locaux](automation-and-troubleshooting.md#logs-updates-and-exit). Vérifiez l’exécution du modèle avec la réponse, puis l’export avec la trace correspondante. Les conversations enregistrées restent accessibles indépendamment du traçage et de la rétention du backend.

## Langfuse

Utilisez l’URL de votre région ou de votre instance auto-hébergée. Pour l’authentification Bearer, indiquez votre jeton Langfuse et l’identifiant du projet :

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Bearer%20YOUR_TOKEN,langfuse-project-id=YOUR_PROJECT_ID,x-langfuse-ingestion-version=4'
```

Pour l’authentification Basic, remplacez les en-têtes par la ligne suivante. Encodez `public-key:secret-key` en base64 sur une seule ligne. Les deux exemples utilisent l’ingestion en temps réel de la v4 via OTLP.

```bash
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Basic%20BASE64_PUBLIC_KEY_COLON_SECRET_KEY,x-langfuse-ingestion-version=4'
```

Dans Langfuse, cherchez l’identifiant du Thread dans `session.id`. Chaque tour a sa propre trace. Les Runs enfants exécutés en ligne partagent la session. Les enfants asynchrones démarrent des traces liées avec leur propre identifiant de Thread comme `session.id`. Filtrez par `root_thread_id` pour retrouver toute la famille.

## Logfire

Conservez la même politique de traçage et remplacez l’URL et les en-têtes :

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://logfire-us.pydantic.dev
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_LOGFIRE_WRITE_TOKEN'
```

Utilisez le jeton d’écriture et la région de votre projet. Les projets européens utilisent `https://logfire-eu.pydantic.dev`. Harness instrumente déjà ses Agents : n’appelez pas aussi `logfire.instrument_pydantic_ai()`.

Si l’hôte de votre application intégrée gère déjà un fournisseur Logfire ou OTel, transmettez-le à l’application. Dans le point d’entrée asynchrone de l’[intégration](embedding.md), chargez `settings` et `configuration_path`, puis ajoutez ce fragment :

```python
from a13n_harness import HarnessInstrumentation, HarnessTraceContent
from a13n_harness_ui.app import open_harness_ui_app

instrumentation = HarnessInstrumentation(
    tracer_provider=provider,
    trace_content=HarnessTraceContent.NONE,
)
async with open_harness_ui_app(
    settings,
    configuration_path=configuration_path,
    instrumentation=instrumentation,
) as app:
    thread = await app.create_thread()
    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Say hello.")
    operation = await app.wait_root_operation(receipt.receipt_id)
    print(operation.status)
```

`provider` désigne le fournisseur de traces déjà configuré par l’hôte. Une instrumentation explicite est prioritaire sur le choix par l’environnement. Passer `None` explicitement désactive l’observation de Harness UI et de Harness. Dans le mode par défaut, la politique `A13N_HARNESS_*` peut s’appuyer sur un fournisseur OTel global existant. Dans les deux cas, l’hôte externe gère l’export et l’arrêt de son fournisseur. L’application le conserve tel quel, sans lui ajouter d’exportateurs.

L’enrichissement des métadonnées par Harness UI et Harness fonctionne dans les deux modes. L’hôte qui intègre l’application reste responsable des SDK instrumentés séparément. L’ancien `HarnessUiSpanProcessor` n’est plus fourni.

## Développement dans le dépôt

Depuis une [copie locale des sources](installation.md#run-from-source) prête à l’emploi, démarrez Langfuse en local et lancez le test de bon fonctionnement de l’application :

```bash
make langfuse-up
make harness-ui-smoke
```

Le test utilise un modèle local scripté et affiche les identifiants de Thread et de Run. Repérez deux traces racines et une trace enfant liée dans Langfuse. Le test conserve son instance jetable sous `var/harness-ui-smoke/<id>/` et ne nécessite pas d’identifiants de fournisseur de modèles réels.

Pour tracer votre travail interactif, exécutez `make cli`. Le lanceur utilise la configuration et les données de la copie locale et charge explicitement `dev/harness-ui/.env`, ignoré par Git. S’il manque, le lanceur le crée à partir de son exemple ; un fichier existant est conservé. Vérifiez sa politique de capture avant d’utiliser de vraies conversations. `CLI_ARGS` transmet les options CLI habituelles ; `HARNESS_UI_ENV` sélectionne un autre fichier d’environnement privé.

Le workflow distinct de développement de Harness utilise `dev/harness/.env` et `make harness-dev HARNESS_ARGS=summary`. Ce lanceur initialise son fournisseur avec `opentelemetry-instrument`. Le lanceur Harness UI utilise la configuration automatique de l’application.

## Environnement de déploiement

Définissez `OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local` pour marquer les nouvelles observations comme `local`. Le modèle de configuration de développement contient déjà cette valeur. Ajoutez-la aux autres attributs de ressource dans le fichier d’environnement privé existant, puis redémarrez l’application. Les valeurs exportées dans le shell ont priorité sur ce fichier.

Cette étiquette décrit le déploiement, indépendamment des profils d’environnement d’exécution et des noms de montages. Les traces existantes conservent leurs étiquettes. Si le fournisseur est externe, son hôte doit définir la ressource de déploiement sur ce fournisseur.

## Lire l’exécution depuis la racine

1. Ouvrez `harness_ui.root`, ou `harness_ui.subagent` pour un segment enfant. Vérifiez l’état de l’opération et les identifiants de Thread et de Run. Le span de l’application couvre la préparation, l’exécution et l’enregistrement de la continuation.
2. Dépliez `configuration` pour vérifier l’Agent, le Model, les capacités, les intégrations et l’environnement capturés. Le résumé ne contient ni requêtes, ni identifiants secrets, ni URL de service, ni racines du système de fichiers.
3. Suivez `harness.run` et les spans du modèle et des outils pour connaître les durées, la reprise, la consommation et le coût. Les champs du modèle au niveau de la requête indiquent les modifications apportées par un résolveur de Model.
4. Pour le travail délégué, filtrez par `root_thread_id`. Identifiez le segment enfant avec `parent_thread_id`, `subagent_role`, `execution_id` et `segment_index`. Un enfant repris conserve son identifiant de Thread ou de session et ajoute `resumed_from_execution_id`, mais démarre une autre trace.

Le lien créé lors de la délégation d’un enfant relie des contextes de traces actifs et valides. La filiation d’exécution durable peut survivre à ce contexte. Un enfant repris démarre donc une nouvelle trace si le contexte parent n’est plus actif. Une annulation normale est enregistrée comme telle et ne marque pas le span en erreur.

### Phases de l’hôte et inspection des compétences

| Span ou champ                                                            | Question à laquelle il répond                                                                   |
| ------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------- |
| `harness_ui.prepare`                                                     | La configuration, le chargement de l’état et la préparation de l’environnement ont-ils abouti ? |
| `harness_ui.finalize`                                                    | La finalisation de l’environnement et l’enregistrement de la continuation ont-ils abouti ?      |
| `a13n.phase.step`                                                        | Quelle étape de préparation ou de finalisation a échoué ?                                       |
| `a13n.ui.continuation.status`                                            | Une continuation a-t-elle été choisie pour le prochain Run ?                                    |
| Résumés des compétences à la racine de l’opération et dans `harness.run` | Quelles compétences étaient disponibles et ont été lues dans ce Thread ?                        |

Si une réponse est visible malgré l’échec de l’opération applicative, inspectez la finalisation avant de relancer la tâche : le Run Harness peut réussir alors que l’enregistrement échoue. Le span indique que `SKILL.md` a été lu ; examinez les appels d’outils et leurs sorties pour voir comment l’Agent a appliqué la procédure.

## Contenu et limites

Choisissez la politique de capture avant d’exporter de vraies conversations :

| `A13N_HARNESS_TRACE_CONTENT` | Contenu capturé                                                                                         |
| ---------------------------- | ------------------------------------------------------------------------------------------------------- |
| `none`                       | Diagnostics structurels, hors corps habituels d’exécution                                               |
| `standard`                   | Requête en cours et résultat final à la racine des opérations, plus contenu natif des modèles et outils |
| `full`                       | Contenu standard, données binaires et paramètres de requête capturés en amont                           |

La taille de l’entrée et celle de la sortie à la racine de chaque opération sont limitées à 8 Kio chacune. Consultez `a13n.input.capture`, `a13n.output.capture` et les indicateurs de troncature pour repérer les valeurs absentes ou partielles. Les racines décrivent les médias natifs sans copier leurs données binaires, l’historique complet, les identifiants secrets, les exceptions brutes ni le contenu des points de contrôle. Les spans en amont des modèles et outils appliquent leurs propres règles de capture. Même sous `none`, des exceptions, descriptions d’Agents, métadonnées et schémas d’outils peuvent apparaître. Consultez le [traçage Harness](../a13n-harness/observation.md) pour choisir une politique d’export.

À l’arrêt, l’application vide son propre exportateur après la fin du travail actif et la fermeture des collaborateurs, hors de la boucle événementielle et dans le délai prévu. L’export est effectué au mieux ; pour reprendre le travail, référez-vous à l’état du Thread enregistré localement.
