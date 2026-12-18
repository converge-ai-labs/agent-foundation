---
title: Lire les résultats volumineux de l’API
description: Récupérez des résumés compacts, des sections Markdown précises et des fragments de taille limitée en octets sans saturer la fenêtre de contexte.
---

Consultez les [conventions HTTP](http.md) pour l’authentification et le [guide d’intégration d’une conversation](connect-application.md) pour démarrer.

## Lire les résumés et récupérer les détails utiles

Dans un historique volumineux, repérez d’abord l’élément, puis récupérez le champ dont vous avez besoin. Par exemple :

```http
GET /api/v1/runs?status=failed&limit=10
GET /api/v1/runs/{run_id}?section=failure
GET /api/v1/runs/{run_id}/items?view=compact&kind=tool_call&state=failed
GET /api/v1/runs/{run_id}/items/{item_id}/content?ordinal={ordinal}&field=result&offset=0
```

Remplacez les paramètres par les identifiants d’exécution et d’élément renvoyés, ainsi que par la valeur `ordinal` réelle de l’élément. En vue compacte, la lecture commence à l’ordinal le plus ancien, sauf si vous fournissez `before` ou `after`. Suivez `next_before` ou `next_after`, même si une page filtrée est vide. Les lectures détaillées sans filtre renvoient les éléments les plus récents et toute la fin de l’historique.

Les listes d’exécutions et leurs liens de filiation renvoient les métadonnées et `input_preview: {text, truncated}`, avec au plus 200 points de code Unicode (sans paramètre `view` ; lisez `/runs/{run_id}` pour obtenir les détails complets). Les pages d’exécutions d’un fil acceptent aussi `anchor=<run_id>` comme point de départ. Elles renvoient `total`, le `number` de chaque exécution dans l’ordre chronologique (à partir de 1), ainsi que des curseurs vers les exécutions plus anciennes (`next_cursor`) et plus récentes (`previous_cursor`). Les résumés d’utilisation incluent déjà le `run_number` de chaque exécution.

Les révisions, les modèles, les entrées de boîte de réception, les éléments d’affichage, les spans et le détail d’une exécution acceptent `view=compact`. Sans ce paramètre, la vue reste `view=detailed`. Les listes compactes contiennent dix éléments par défaut. Les listes compactes comme les pages de recherche d’exécutions peuvent s’arrêter plus tôt dès qu’elles atteignent la limite commune de 10 000 caractères par réponse. Poursuivez avec le curseur renvoyé jusqu’à ce qu’il n’y ait plus de résultats.

Vérifiez les métadonnées de réponse pour savoir si l’aperçu est complet :

- `truncated` signale un aperçu raccourci ; `omitted_sections` indique les champs disponibles séparément.
- `source_truncated` signale un contenu raccourci avant son stockage. Les lectures suivantes ne peuvent pas récupérer la partie écartée.
- `representation: fragment` fournit `text`, la `version` du contenu, `next_offset` et `has_more`. Pour poursuivre, transmettez à la fois la position et la version renvoyées. Les positions sont exprimées en points de code Unicode. Si vous recevez `409 conflict` avec le motif `content_changed`, reprenez la lecture depuis le début. Assemblez les fragments JSON avant d’analyser la valeur complète.
- Les recherches littérales via `query` renvoient des extraits contenant les correspondances et leur contexte. Transmettez le `next_offset` renvoyé pour trouver les correspondances suivantes.

Choisissez la route de détail selon votre objectif :

| Objectif                          | Route de lecture                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| --------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Modifier une configuration        | Lisez `section=all` d’une révision ou un champ précis comme `instructions`. La route `/agent` d’une exécution accepte les sections `original`, `effective` et `overrides`, ainsi que `part` pour `original` et `effective`. La route `/compare` d’une révision accepte `base_revision_id` et une section facultative. Avant toute modification, récupérez la configuration d’origine complète et l’ETag de la dernière révision. Conservez les champs sans rapport avec la modification. |
| Examiner des définitions d’outils | Effectuez la recherche via `/toolsets/index`, `/connections/{connection_id}/tools/index` ou `/connector-providers/{provider_id}/apps/{app}/actions/index`. Appelez la route `/definitions` correspondante avec jusqu’à cinq occurrences du paramètre `name`, chacune contenant un nom exact. Vérifiez `missing` et `oversized`. Pour une définition trop volumineuse, transmettez un seul nom et récupérez-la par fragments versionnés.                                                  |
| Examiner un modèle                | Recherchez dans le catalogue de modèles en vue compacte avec les filtres de capacités et la pagination. Sélectionnez ensuite le fournisseur et le modèle exacts pour consulter leurs caractéristiques ou leurs tarifs.                                                                                                                                                                                                                                                                   |
| Examiner un span de trace         | Filtrez les listes de traces par `status`, `kind` ou `tool_name`. Lisez `/traces/{trace_id}/spans/{span_id}/content?section=input` ou `section=output`. Pour poursuivre la lecture par fragments, transmettez la version et la position.                                                                                                                                                                                                                                                 |

Les requêtes de contenu d’un span de trace récupèrent uniquement ce span. Un champ `items` vide indique que le span est absent de la trace. Si un span dépasse la limite de réponse de 8 Mio du backend, la requête renvoie `413 payload_too_large`. Les données de trace dépendent de la disponibilité du backend et de sa politique de conservation. Récupérez la configuration ou la définition d’origine dans son intégralité avant d’enregistrer des modifications.
