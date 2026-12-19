---
title: Modèles et authentification
description: Configurez les clés d’API et les abonnements OAuth (Codex, ChatGPT, Grok, GitHub Copilot), réglez l’effort de raisonnement et gérez les fenêtres de contexte dans Harness UI.
---

Un **Model** définit une connexion réutilisable à un fournisseur et les paramètres des requêtes (`models/*.yaml`). Un **Agent** choisit un Model par son identifiant et ajoute des instructions et des outils. Les identifiants secrets sont stockés séparément des fichiers YAML.

## Créer et gérer des Models

Ajoutez un Model dans **Settings → Models** (WebUI) ou via la CLI :

```console
a13n-harness-ui add model
```

1. Choisissez un fournisseur et un protocole d’API, ou un abonnement (ChatGPT, Codex, Grok ou GitHub Copilot).
2. Configurez l’authentification : choisissez une clé enregistrée, saisissez une nouvelle clé, référencez une variable d’environnement ou choisissez un groupe de comptes d’abonnement.
3. Choisissez un modèle suggéré ou saisissez son identifiant chez le fournisseur. Vérifiez les réglages par défaut (raisonnement, niveau de vitesse, budget de contexte) et enregistrez.
4. Sélectionnez le Model dans une conversation (`/model` dans le TUI ou le pied de la zone de saisie dans la WebUI) et envoyez une courte requête pour vérifier la connexion.

Dans la WebUI, ouvrez un Model et sélectionnez **Model defaults → Context** pour régler **Context budget** (le budget de jetons utilisé par Harness pour gérer le contexte), **Auto-compaction threshold** (90 % par défaut) et **Context reminder threshold** (65 % par défaut). Effacez un seuil pour rétablir sa valeur par défaut. L’éditeur affiche des nombres approximatifs de jetons si la taille de la fenêtre de contexte est connue.

Dans le TUI :

| Commande                           | Effet                                                              |
| ---------------------------------- | ------------------------------------------------------------------ |
| `/agent` ou `/agent agent-primary` | Sélectionne la configuration complète de l’Agent                   |
| `/model` ou `/model model-primary` | Remplace le Model et mémorise le choix pour ce Project             |
| `/model default`                   | Efface le Model de remplacement et le choix mémorisé du Project    |
| `/thinking` / `/thinking default`  | Consulte ou rétablit l’effort de raisonnement pour le prochain Run |
| `/status`                          | Affiche l’Agent et le Model actifs, ainsi que leur consommation    |

## Exemple de Model Codex

1. Connectez-vous avec `a13n-harness-ui login codex`.
2. Enregistrez `models/codex.yaml` à côté de votre configuration racine (`a13n-harness-ui config path`) :

```yaml title="models/codex.yaml"
schema_version: "1"
kind: model
id: model-codex
name: Codex
route: openai-codex:gpt-6.2-sol
authentication:
  kind: codex_subscription
settings:
  openai_reasoning_effort: high
  openai_reasoning_summary: detailed
  openai_store: false
model_characteristics:
  context_window_tokens: 350000
  proactive_context_management_threshold: 0.65
  compact_threshold: 0.90
```

3. Exécutez `a13n-harness-ui config validate`, sélectionnez `/model model-codex` et envoyez une requête de test.

Les Models avec abonnement Codex utilisent le mode de raisonnement par défaut du fournisseur. Harness UI masque **Reasoning mode** et ignore toute ancienne sélection Pro ou Standard à l’envoi ou lors d’une nouvelle tentative. L’effort de raisonnement et la vitesse restent réglables. Le mode de raisonnement explicite est disponible pour les Models compatibles de l’API OpenAI Responses.

## Référence des fichiers Model

Chaque fichier Model exige `schema_version: "1"`, `kind: model`, un identifiant unique qui commence par `model-` et `name` :

| Champ                   | Valeur par défaut | Usage                                                                          |
| ----------------------- | ----------------- | ------------------------------------------------------------------------------ |
| `route`                 | Obligatoire       | Fournisseur et identifiant de modèle (par exemple `openai-responses:gpt-5`)    |
| `authentication`        | Obligatoire       | Source d’identifiants correspondant à la route                                 |
| `settings`              | `{}`              | Paramètres de requête (raisonnement, `max_tokens`, `temperature`, etc.)        |
| `model_configuration`   | `{}`              | Paramètres de connexion (`base_url`, `session_affinity_header`)                |
| `model_characteristics` | `null`            | Budget de contexte local, seuils de compaction et règles de gestion des médias |

L’authentification par clé d’API accepte une variable d’environnement ou une clé enregistrée (`a13n-harness-ui auth key set key-primary`) :

```yaml
authentication:
  kind: api_key
  env: OPENAI_API_KEY # or credential_ref: key-primary
```

L’authentification par abonnement utilise `chatgpt_subscription`, `codex_subscription`, `grok_subscription` ou `copilot_subscription` (`group` est facultatif pour Codex et Grok).

### Règles de contexte et de modalités

Configurez les budgets locaux et les capacités de lecture des médias sous `model_characteristics` :

| Champ                                    | Valeur par défaut  | Signification                                                                                                          |
| ---------------------------------------- | ------------------ | ---------------------------------------------------------------------------------------------------------------------- |
| `context_window_tokens`                  | `null`             | Budget de contexte local                                                                                               |
| `proactive_context_management_threshold` | `0.65`             | Fraction du contexte qui déclenche des rappels après les résultats d’outils ; `null` les désactive                     |
| `compact_threshold`                      | `0.90`             | Fraction à partir de laquelle la compaction se déclenche                                                               |
| `capabilities`                           | `[]`               | Types d’entrée binaire : `image_understanding`, `audio_understanding`, `video_understanding`, `document_understanding` |
| `image_input`                            | Valeurs par défaut | Limites des images (`max_images`, `image_retention_ratio`, `max_image_bytes`, `support_gif`) ; `null` les désactive    |
| `video_input.max_video_bytes`            | `10485760`         | Budget en base64 par vidéo et par requête                                                                              |
| `audio_input.max_audio_bytes`            | `10485760`         | Budget en base64 par fichier audio et par requête                                                                      |

## Paramètres natifs des requêtes et connexions

Ouvrez **Settings → Models → Prompt caching** pour définir le réglage par défaut de l’instance et choisir séparément la durée de rétention pour Anthropic et OpenAI. Utilisez **Follow default** pour hériter du réglage de l’instance ou **Off** pour cesser d’ajouter les valeurs par défaut pour ce fournisseur. La configuration équivalente dans `a13n-harness-ui.yaml` est :

```yaml
auto_prompt_cache:
  anthropic: 5m
  openai: 12h
```

Le réglage par défaut est **Provider default** (`true`). Définissez `auto_prompt_cache: false` pour cesser d’ajouter les valeurs par défaut à tous les modèles. Anthropic couvre Anthropic Messages et les routes OpenRouter vers Claude. OpenAI couvre les API OpenAI Responses et Chat Completions. Les durées disponibles dépendent du modèle et de l’API.

Ouvrez **Model defaults → Prompt caching** sur un modèle pour remplacer la politique de l’instance. **Automatic** en hérite ; **Disabled** écrit `cache: false`. La route détermine les options de rétention. L’éditeur affiche **Custom** si le YAML contient une politique qui ne correspond à aucune de ces options. Choisir un autre mode ne remplace que les réglages de cache du modèle. Pour le cache de blocs Anthropic, les valeurs explicitement déclarées ont priorité. L’adaptateur du fournisseur peut prolonger la rétention d’un point de coupure pour l’aligner sur celle d’un point ultérieur.

Utilisez `settings` pour les paramètres spécifiques au fournisseur (`max_tokens`, `temperature`, `thinking`, `openai_reasoning_effort`, `anthropic_thinking`, `google_thinking_config`, `service_tier`, `openai_transport: websocket|http`, `extra_headers`, `extra_body`).

Pour une connexion OpenAI ou Codex, ouvrez **Model defaults → Service speed** sur le modèle. Choisissez **Provider default** (omet `openai_service_tier` et `service_tier`), **Standard** (`openai_service_tier: default`) ou **Fast - priority usage** (`openai_service_tier: priority`). Les requêtes avec abonnement Codex omettent `auto` au premier niveau pour suivre le réglage par défaut du fournisseur. Elles conservent les niveaux explicites tels que `default` et `priority`, ainsi que les remplacements bruts dans `extra_body.service_tier`.

Utilisez `model_configuration.base_url` pour les points d’accès HTTP personnalisés, avec clé d’API, ou les passerelles (par exemple `route: google-cloud:<model-id>` avec `base_url: https://gateway.example.com`). Les routes d’abonnement et `xai:` en gRPC natif n’acceptent pas de `base_url` personnalisée.

## Connexion aux abonnements et clés d’API

| Fournisseur    | Commande de connexion                   | Détails                                                                    |
| -------------- | --------------------------------------- | -------------------------------------------------------------------------- |
| Clés d’API     | `a13n-harness-ui auth key set <key-id>` | Stockées dans le magasin local de clés ; référencées par `credential_ref`  |
| Codex / Grok   | `a13n-harness-ui login codex` / `grok`  | OAuth dans le navigateur ; groupes de comptes nommés pris en charge        |
| ChatGPT        | `a13n-harness-ui login chatgpt`         | Parcours OAuth avec collage de l’URL de retour                             |
| GitHub Copilot | `a13n-harness-ui login copilot`         | Autorisation d’appareil avec l’identifiant public de l’application Copilot |

Dans **Settings → Accounts → Subscription accounts**, choisissez **Sign in again** si Codex a rejeté votre autorisation. Si seule l’actualisation de la consommation a échoué, choisissez **Retry refresh**. La carte indique quand le quota affiché a été récupéré pour la dernière fois.

Harness UI écarte du routage les comptes qui doivent se réauthentifier. Si la connexion a été importée depuis une CLI, reconnectez-vous ici pour créer une session Harness UI indépendante et conserver la connexion de la CLI.

### Abonnement GitHub Copilot

Exécutez `a13n-harness-ui login copilot`, ouvrez l’URL GitHub de vérification affichée et saisissez le code d’appareil. Vous n’avez pas besoin d’enregistrer votre propre application OAuth. Utilisez `route: github-copilot:<model-id>` avec `authentication: {kind: copilot_subscription}`.

### Abonnement Google AI Plan

Google réserve le [pilote Ultra](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) aux applications répertoriées jusqu’au 9 janvier 2027 ([annonce](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)). Agent Foundation ne figure pas dans la liste. Pour utiliser Gemini sans approbation de Google pour votre application, configurez une clé d’API Gemini. Consultez les [conditions d’éligibilité, quotas et implémentations de référence](../a13n-harness/model-authentication.md#google-ai-plan-subscription).

Pour une intégration approuvée, ouvrez **Settings → Accounts & keys → Subscription accounts**. Ouvrez le compte Google AI Plan, choisissez **Configure** et enregistrez les deux identifiants du client OAuth approuvé de votre application. Sélectionnez **Connect account** et connectez-vous avec l’abonnement personnel Ultra éligible. Si l’hôte est distant, utilisez le retour manuel et collez l’URL de boucle locale complète du navigateur. **Clear saved client** rétablit les identifiants de déploiement (`A13N_GOOGLE_AI_PLAN_CLIENT_ID` et `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Reconnectez-vous tous les sept jours ou lorsque Google rejette l’autorisation avec `invalid_grant` ou `invalid_dpop_proof`.

Dans **Configure → Request headers**, vous pouvez définir un `User-Agent` ou ajouter, modifier ou supprimer des en-têtes. Laissez la valeur d’un en-tête existant vide pour la conserver. Choisissez **Reset headers**, puis **Save**, pour rétablir les valeurs par défaut du déploiement. Les valeurs enregistrées restent dans le stockage privé de l’hôte et ne sont pas affichées. La modification des en-têtes conserve la connexion.

Le quota mensuel est partagé entre les applications et les modèles éligibles et reste distinct de celui d’Antigravity. Les [conditions de Google pour les services gratuits](https://aistudio.google.com/docs/terms#unpaid-services) s’appliquent : les requêtes, le contexte de code, les appels d’outils et les réponses peuvent être journalisés et utilisés pour améliorer les produits et les modèles. Évitez le code confidentiel ou soumis à réglementation. Il n’existe pas de bascule automatique vers une clé Gemini payante.

### Emplacement du stockage des comptes

Les identifiants secrets et les groupes d’abonnement (`subscription_groups/*.yaml`) se trouvent dans le répertoire d’état de Harness UI (`~/.a13n-harness-ui/` par défaut), avec des permissions réservées au propriétaire. Ne placez pas de clés d’API ou de jetons OAuth en clair dans les fichiers YAML.

### Réglages par défaut de la compréhension des médias

Si le Model actif ne sait pas lire nativement les images, l’audio ou la vidéo, configurez des identifiants de Models de secours dans **Settings → Models** (ou `/model defaults` dans le TUI), sous `media_understanding.image`, `.audio` et `.video` dans `a13n-harness-ui.yaml`.
