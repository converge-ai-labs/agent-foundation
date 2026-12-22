---
title: Inspecter les exécutions et améliorer les agents
description: Analysez la consommation de tokens, la latence et les traces dans Console, puis consignez des constats de diagnostic structurés pour améliorer la configuration de vos agents.
---

Ouvrez la conversation dans Console et passez à la vue **Debug** pour inspecter l’état de l’exécution, sa configuration enregistrée, ses tentatives et sa consommation. Ces données sont disponibles sans backend de traces. Pour accéder aux spans des modèles et des outils ou lancer une analyse avec Finding Agent, un opérateur doit configurer séparément un [backend de traces](configuration.md#logs-metrics-and-traces). Appuyez-vous sur les données ci-dessous pour diagnostiquer une exécution avant de proposer des changements.

## Consommation

Utilisez `GET /usage?session_id=...` pour obtenir les totaux complets par modèle et `GET /usage/runs?session_id=...&limit=50` pour obtenir le détail par exécution avec pagination. Les totaux couvrent tous les enregistrements correspondants, quelles que soient les exécutions déjà chargées dans l’interface. Les deux endpoints acceptent aussi un filtre par exécution, par fil et par heure d’ingestion.

`/usage` renvoie `{models:[...]}`. `/usage/runs` renvoie `{items:[{run_id,thread_id,run_number,models}],next_cursor}`. Suivez le curseur en gardant les mêmes filtres jusqu’à obtenir `null`. Les exécutions sont triées de la plus ancienne à la plus récente ; tous les groupes de modèles d’une même exécution sont renvoyés ensemble. `run_number` tient compte de toutes les exécutions du fil, y compris celles sans données de consommation.

Les totaux par modèle comprennent le nombre de requêtes, les nombres de tokens et le coût calculé à partir des tarifs enregistrés. Le total des tokens d’entrée inclut ceux mis en cache. Les clés de modèle non attribuées et les coûts pour lesquels aucun tarif n’est disponible valent `null`. `average_time_to_first_chunk_seconds` est le délai moyen avant le premier fragment pour les requêtes en streaming terminées qui remplissent les critères de calcul. `output_tokens_per_second` divise le total des tokens de sortie par la somme des durées complètes des requêtes terminées de durée positive. Ce calcul inclut les requêtes sans streaming ainsi que le délai avant le premier fragment. Chaque métrique vaut `null` en l’absence de données répondant à ses critères.

`usage_at_seal` enregistre la consommation à la fin de l’exécution. Les relevés tardifs restent pris en compte dans `/usage` ; les filtres temporels s’appliquent à leur heure d’ingestion.

## Traces

Configurez un [backend de traces](configuration.md#logs-metrics-and-traces), puis ouvrez **Traces** dans Console pour examiner une exécution lente, coûteuse ou en échec. Chaque tentative exporte les spans Harness, y compris ceux des exécutions enfants en ligne. Sans backend, les requêtes de traces renvoient `503 unavailable`.

1. Sélectionnez une plage horaire.
2. Filtrez par exécution, fil, session ou attribut du span racine. Ouvrez **Agent et compétences** pour affiner la recherche par identifiant d’agent enregistré et par nom exact des compétences disponibles ou consultées. Toutes les conditions s’appliquent aussi aux recherches triées et aux pages suivantes. Dans **Métadonnées**, saisissez le nom d’un attribut du span racine, comme `run.label.order_id`, ou sélectionnez une suggestion de la page en cours. Vous pouvez rechercher une clé même si elle ne figure pas sur cette page.
3. Fixez des bornes de durée en secondes ou de coût en USD, puis triez par **Duration**, **Cost** ou **Started**.
4. Ouvrez une trace et examinez les spans et les éléments pertinents.

Par exemple, une durée minimale de `60` et un coût minimal de `0.01`, avec un tri par coût décroissant, sélectionnent les traces signalées qui durent au moins une minute et coûtent au moins 0,01 USD. Les bornes sont inclusives. Le coût d’une trace additionne les coûts déclarés par les spans. Un coût absent reste inconnu, et les totaux de traces sont distincts des coûts comptabilisés par Service pour les exécutions.

Utilisez `/traces/search` avec les paramètres explicites `started_after`, `started_before`, `order_by` et `direction`. Conservez les mêmes filtres lorsque vous suivez son curseur fondé sur les clés de tri. Le volume de données collecté est limité et chaque recherche a un délai maximal de 30 secondes. Réduisez la plage horaire ou ajoutez un filtre par identifiant si vous dépassez ces limites. Les résultats dépendent de l’échantillonnage, de l’ingestion et de la rétention du backend ; les données peuvent évoluer d’une page à l’autre. La [référence de l’API](api-reference/index.md) répertorie les endpoints des traces, des spans et des tentatives.

Les endpoints `/traces` et `/traces/search` acceptent le paramètre facultatif `agent_id` via l’API et les outils MCP ou de la plateforme correspondants. Il filtre sur l’agent enregistré dans l’exécution Service à laquelle appartient la trace et se combine avec les autres filtres. Ce filtre exclut les traces sans lien avec un agent, notamment les enregistrements plus anciens. Pour examiner les traces historiques, omettez-le et filtrez par exécution, fil ou session. L’analyse des constats applique ses propres règles de sélection, décrites ci-dessous.

Pour repérer l’activité enregistrée d’une compétence, transmettez `skill_accessed=<name>` à `/traces` ou `/traces/search`. Utilisez `skill_available=<name>` pour filtrer les compétences disponibles ; si vous fournissez les deux champs, les deux conditions doivent être remplies. Par exemple, `skill_accessed=review` sélectionne les spans racines qui ont enregistré une lecture de la compétence nommée exactement `review`. Les outils MCP via HTTP ainsi que les outils natifs `list_traces` et `search_traces` acceptent les mêmes champs. Utilisez le nom enregistré avec son éventuel espace de noms, sans le remplacer par l’identifiant de la compétence managée. La comparaison respecte la casse, et les noms peuvent contenir jusqu’à 256 octets UTF-8.

Ces filtres interrogent la télémétrie du span racine, qui conserve au plus 16 noms par liste. Une lecture atteste que la compétence a été consultée ; inspectez la suite de l’exécution pour voir comment elle a été utilisée. Une télémétrie ancienne, absente ou tronquée peut masquer une correspondance, et les données des spans enfants ne déterminent pas la sélection d’un span racine. Langfuse a également besoin des alias de métadonnées de compétences de Harness. Conservez les mêmes filtres de compétences lorsque vous suivez les curseurs.

Pour retrouver les traces associées à un identifiant métier, renseignez `options.labels` à l’envoi du premier message ou d’une entrée ultérieure dans un fil. Par exemple, envoyez `{"options":{"labels":{"order_id":"order:123"}}}`, puis filtrez `/traces` ou `/traces/search` avec `attribute=run.label.order_id:order:123`. Le filtre exige une correspondance exacte de la valeur. Vous pouvez utiliser le même sélecteur dans **Findings**.

- Chaque nouvelle tentative ajoute à son span racine les libellés admissibles enregistrés à l’acceptation de l’exécution, sous la forme `run.label.<key>`. Les libellés de session et de fil sont distincts.
- La limite d’export est de 32 libellés. Utilisez des clés non vides ; le nom complet de l’attribut peut contenir jusqu’à 128 caractères et exclut les deux-points. Les valeurs peuvent contenir jusqu’à 256 octets UTF-8. Un libellé est ignoré si sa clé ou sa valeur contient des caractères de contrôle ASCII ou de l’UTF-8 invalide, ou si l’entrée ressemble à un secret d’authentification.
- Les libellés sont exportés même lorsque le contenu des traces est désactivé. Les traces existantes conservent les attributs de leur premier export.

## Repérer et corriger les problèmes d’exécution

Utilisez **Insights → Findings** pour examiner une période, vérifier les éléments relevés dans les traces et suivre les récidives d’un problème. L’analyse nécessite un backend permettant d’interroger les traces.

1. Sélectionnez **Analyze traces** et choisissez un espace de travail, un agent ou un ensemble de sessions. Définissez une plage horaire et les contrôles à effectuer. Au besoin, ajoutez des attributs de trace, les noms exacts enregistrés des compétences disponibles ou consultées, ou des consignes d’investigation. Les conditions portant sur les compétences se combinent avec les autres sélecteurs et figurent dans l’historique d’analyse. Sur une trace terminée, utilisez **Analyze trace** pour analyser cette trace directement.
2. Dans **Analysis history**, ouvrez les détails d’une analyse pour consulter son périmètre, les traces effectivement lues, les références citées, les nouveaux constats et les récidives. Ouvrez l’exécution d’analyse pour lire les conclusions et connaître les limites de couverture.
3. Ouvrez un constat et vérifiez les spans cités avant de modifier son évaluation. **Recurrences** répertorie les éléments ultérieurs relatifs au même problème et conserve le diagnostic et la note de revue d’origine.
4. Pour étudier un correctif, choisissez **Review with Composer**, envoyez le message proposé, puis examinez les modifications de configuration avant de les approuver.

Pour lancer l’analyse régulièrement, ouvrez **Automatic analysis → Configure**. Activez-la, choisissez une fréquence et, si nécessaire, limitez le périmètre à un agent. **Run now** applique les paramètres enregistrés avec vos droits dans l’espace de travail. Si la période ne comporte aucune activité, la commande passe à la suite sans lancer d’exécution. Ouvrez le lien vers la dernière analyse pour consulter le résultat. **Last covered** indique la borne à partir de laquelle la prochaine vérification reprendra. Si la réouverture automatique est activée, de nouveaux éléments vérifiés après la clôture peuvent rouvrir un constat confirmé. Les évaluations et les notes restent inchangées.

Transmettez jusqu’à huit sélecteurs `attribute` à l’API. Chacun doit correspondre exactement à un attribut du span racine. Utilisez `run.label.<key>` pour les libellés métier définis dans `options.labels`. Vous pouvez également filtrer sur des attributs personnalisés du span racine, comme `deployment`, en dehors de l’espace de noms réservé `a13n.`.

```sh
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/finding-analyses" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: analyze-order-123' \
  -d '{"attribute":["run.label.order_id:order:123","deployment:production"]}'
```

Pour lancer manuellement une analyse centrée sur une compétence via l’API, ajoutez `"skill_accessed":"review"`, `"skill_available":"review"` ou les deux au corps de la requête. Ces noms enregistrés doivent correspondre exactement. Ils se combinent avec les autres sélecteurs du span racine sur les périmètres étendus, et sont incompatibles avec une sélection par `trace_id` unique. Le champ `scope` de la réponse et l’entrée de l’exécution d’analyse conservent les conditions acceptées. Seules les analyses précédentes réussies avec les mêmes conditions de compétences peuvent servir de référence. Omettez ces champs ou transmettez `null` pour conserver le comportement sans filtre. Les [filtres de traces](#traces) précisent les règles de nommage et les limites de collecte ; une lecture enregistrée atteste la consultation, et l’exécution qui suit permet d’évaluer l’usage de la compétence.

Finding Agent interroge les exécutions, les traces et les évaluations disponibles au moment de l’analyse. Une requête manuelle peut lancer l’analyse même si aucune trace ne correspond à la période choisie. Si vous ignorez si la requête a été acceptée, réessayez avec la même clé et le même corps de requête. Les systèmes externes peuvent envoyer `POST /findings` avec une valeur `source_key` stable et des éléments provenant de la révision d’agent indiquée.
