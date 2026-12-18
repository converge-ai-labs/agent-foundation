---
title: Modèles
description: Connectez des fournisseurs de LLM à Service, enregistrez les modèles de votre espace de travail, configurez le raisonnement et le contexte par défaut, personnalisez les tarifs par token et activez l’analyse des médias.
---

[Connectez d’abord un fournisseur de modèles](model-providers.md#model-providers) avec les identifiants qu’il vous a fournis. Enregistrez ensuite les **modèles** de l’espace de travail : les agents y font référence par leur clé immuable `key`.

## Ajouter un modèle

Dans Console, ouvrez **Models → Add model**. Choisissez un fournisseur, sélectionnez un modèle du catalogue (ou saisissez l’identifiant chez le fournisseur), vérifiez les capacités, les réglages et les tarifs, puis enregistrez le modèle.

Via l’API (`POST /api/v1/models`, permission `write` requise sur l’espace de travail et le fournisseur) :

```json
{
  "provider_id": "mprov_...",
  "key": "local-llama",
  "name": "Llama (local)",
  "config": {
    "model_name": "llama3.3",
    "model_api": "ollama.chat_completions",
    "characteristics": {"context_window_tokens": 131072},
    "settings": {"max_tokens": 4096}
  }
}
```

- Récupérez les métadonnées publiques avec `GET /api/v1/model-catalog?provider=openai&model=gpt-5.5` pour préremplir `characteristics`, `pricing` et `catalog_ref`.
- Modifiez un modèle avec `PATCH /api/v1/models/{key}` et `If-Match`. Le champ `config` remplace l’objet entier. Pour désactiver le modèle, envoyez `{"enabled": false}`.
- Déclarez dans `config.characteristics` les entrées binaires prises en charge nativement (`image_understanding`, `video_understanding`, `audio_understanding`, `document_understanding`) et, si nécessaire, les limites de `image_input` ([politique commune pour les images](../a13n-harness/models.md#image-input-policy)).

Pour la voix, choisissez une [API de modèle en temps réel](model-providers.md#model-providers) lors de l’enregistrement du modèle, puis sélectionnez-le comme modèle principal de l’agent pour un [appel en temps réel](realtime.md). Pour les exécutions textuelles ordinaires, utilisez un modèle qui ne fonctionne pas en temps réel. Vérifiez la prise en charge des images en temps réel dans la réponse de disponibilité : elle dépend du profil du modèle temps réel.

### Paramètres avancés des requêtes

Définissez les valeurs par défaut du modèle dans `config.settings` et les réglages propres à l’agent dans `agent.config.model_settings` (par exemple `openai_reasoning_effort`, `max_tokens`, `temperature`, `cache: "12h"`, `openai_store: false`, `extra_headers`, `extra_body`).

Ordre de priorité, du plus faible au plus élevé : valeurs de base de Service → `config.settings` du modèle → `model_settings` de l’agent. Si une exécution fournit son propre `model_settings`, cet objet remplace celui de l’agent et s’applique sur les valeurs par défaut du modèle.

Service active par défaut la mise en cache automatique des prompts pour les modèles qui la prennent en charge dans les requêtes. Pour régler séparément la durée de conservation chez Anthropic et OpenAI, ajoutez ceci au fichier TOML de Service :

```toml
[providers.auto_prompt_cache]
anthropic = "5m"
openai = "12h"
```

Vous pouvez aussi définir cette politique avec `A13N_PROVIDERS__AUTO_PROMPT_CACHE='{"anthropic":"5m","openai":"12h"}'`. Le réglage Anthropic couvre l’API Anthropic Messages et les modèles Anthropic accessibles via OpenRouter et Bedrock. Le réglage OpenAI couvre les API Responses et Chat Completions, y compris pour les modèles Azure qui les utilisent. Les réglages omis héritent de `default` (`true` si `default` est omis). Pour que Service cesse d’ajouter ces valeurs par défaut, définissez `auto_prompt_cache = false` sous `[providers]`. Les réglages définis explicitement pour les modèles et les agents restent applicables. Consultez la [référence des paramètres](configuration-reference.md#providers) pour connaître les valeurs possibles.

Pour acheminer les requêtes de façon à réutiliser le cache de prompts via une passerelle compatible hors temps réel, définissez `config.session_affinity_header` sur le fournisseur de modèles.

## Analyse des médias

Configurez des modèles de secours hors temps réel dans l’espace de travail pour les images, l’audio ou la vidéo quand le modèle principal de l’agent actif ne peut pas traiter cette modalité nativement (**Workspace settings → Media understanding**, ou `GET` puis `PUT /api/v1/media-understanding-defaults` avec `If-Match` et `{"image": "model-key", "video": null, "audio": null}`). Si le champ `media_understanding` est défini explicitement sur l’agent, il prévaut sur les valeurs par défaut de l’espace de travail.

## Utilisation et tarifs

Service attribue chaque appel (y compris la compaction, la revue des outils, l’analyse des médias et les appels des sous-agents) à la `key` du modèle sélectionné dans l’espace de travail. Le [relevé d’utilisation](inspect-runs.md#usage) conserve une copie du `pricing` enregistré pour ce modèle au moment de l’appel.

## Fournisseurs de modèles

<span id="chatgpt-subscription-provider"></span> <span id="self-hosted-callback"></span>

- [Référence des fournisseurs de modèles](model-providers.md)
