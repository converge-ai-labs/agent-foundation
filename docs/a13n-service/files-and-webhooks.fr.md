---
title: Envoyer et récupérer des fichiers
description: Joignez des fichiers aux messages d’un fil Service, téléchargez les fichiers publiés par les agents et abonnez-vous aux webhooks signés du cycle de vie.
---

Enregistrez des fichiers comme ressources (`assets`) pour les joindre à une conversation ou récupérer ceux qu’un agent produit. Pour les notifications de cycle de vie, consultez le [guide des webhooks](webhooks.md).

## Téléverser un fichier

Pour joindre un fichier local, téléversez-le, puis créez une ressource à partir de l’identifiant de téléversement renvoyé. Vous avez besoin d’une clé API d’espace de travail avec la permission `write`. Affectez l’origine de votre instance Service à `A13N_SERVICE_URL` et cette clé à `A13N_API_KEY`.

1. Sélectionnez un fichier local, par exemple `report.pdf`. La taille maximale par défaut est de 8 Mio (`objects.upload_bytes`).
2. Choisissez une clé d’idempotence pour ce téléversement. Réutilisez-la si vous renvoyez la même requête.
3. Envoyez un formulaire multipart avec une partie nommée `file` :

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: report-upload-1" \
  -F 'file=@report.pdf;type=application/pdf'
```

Conservez l’`upload_id` de la réponse pour l’étape suivante. La réponse indique également le nom, le type de contenu, la taille et l’empreinte SHA-256 (`digest`) du fichier. Le téléversement stocke les octets dans l’espace de travail en vue de créer une ressource ou un [paquet de compétence](skills.md#add-a-skill).

Un nouveau téléversement renvoie `201`. Une nouvelle tentative renvoie `200` et le même téléversement si l’appelant, l’espace de travail, la clé, le contenu, le nom du fichier et le type de contenu sont identiques. Si vous modifiez le fichier ou ses métadonnées tout en gardant la même clé, l’API renvoie `409 conflict` avec le motif `idempotency_key_reused`. Les téléversements comptent aussi dans le quota par identité de `objects.upload_limit` requêtes par période de `objects.upload_window_seconds` secondes.

## Fichiers enregistrés

Utilisez l’identifiant de téléversement pour créer une ressource nommée et immuable. Affectez à `UPLOAD` la valeur `upload_id` renvoyée à l’étape précédente :

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/assets" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"upload_id\": \"$UPLOAD\", \"name\": \"report.pdf\"}"
```

La première création renvoie `201` et l’`id` de la ressource. Une nouvelle requête avec le même téléversement et le même nom renvoie cette ressource avec `200`. Chaque téléversement produit au plus une ressource ; si vous utilisez un nom différent dans une nouvelle requête, l’API signale un conflit.

Ajoutez l’identifiant de la ressource au [contenu d’un message](agents-and-runs.md#submit-a-message), avec votre question :

```json
[
  {"type": "text", "text": "Summarize the attached report."},
  {"type": "asset", "asset_id": "ast_..."}
]
```

Envoyez le message avec une identité autorisée à exécuter l’agent. L’exécution lit la pièce jointe avec les droits de l’expéditeur et la transmet sous forme de média, de texte ou de fichier dans l’environnement, selon le [type de pièce jointe](agents-and-runs.md#attached-files).

Pour récupérer ou retirer des ressources :

| Tâche                                  | Requête                                                     |
| -------------------------------------- | ----------------------------------------------------------- |
| Lister les ressources                  | `GET /api/v1/assets`                                        |
| Lire les métadonnées et leur ETag      | `GET /api/v1/assets/{asset_id}`                             |
| Télécharger le contenu en pièce jointe | `GET /api/v1/assets/{asset_id}/content`                     |
| Retirer une ressource                  | `POST /api/v1/assets/{asset_id}/retire` avec son `If-Match` |

Le retrait renvoie `200` avec la ressource retirée et son nouvel `ETag`. Le contenu reste accessible dans l’historique existant, mais vous ne pouvez plus le joindre aux nouveaux messages.

Pour publier des fichiers produits par un agent, activez l’ensemble d’outils `assets` et donnez à l’agent accès à un environnement contenant le fichier. L’agent appelle `publish_asset` ; la ressource renvoyée enregistre dans `source` l’exécution, la tentative et l’appel d’outil à l’origine du fichier. La taille des fichiers publiés est limitée par `objects.max_bytes`.

Dans le chat de Console, téléchargez un fichier publié par un agent depuis la pièce jointe dans la conversation, même après avoir rouvert l’exécution. Le chat signale les fichiers retirés et désactive leur téléchargement.

## Webhooks

<span id="manage-in-console"></span> <span id="create-through-the-api"></span> <span id="payload-and-signature"></span> <span id="delivery-and-retries"></span>

Utilisez `GET /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}` pour examiner un envoi. Ajoutez `/redeliver` et envoyez une requête `POST` pour réessayer un envoi en échec définitif qui remplit les conditions de renvoi. Le code `202` indique que la nouvelle tentative est en file d’attente. Consultez [Recevoir des webhooks de cycle de vie](webhooks.md#delivery-and-retries) pour la configuration et les règles de nouvelle tentative.
