---
title: Référence des fournisseurs de modèles
description: Configurez OpenAI, Anthropic, Gemini, Bedrock, Vertex AI, Azure, Codex, ChatGPT et des passerelles personnalisées dans Service.
---

Une fois votre [mode d’utilisation des modèles](models.md) choisi, consultez cette référence pour configurer le fournisseur correspondant.

## Fournisseurs de modèles

1. Ouvrez **Modèles → Ajouter un modèle**. Dans un espace de travail vide, le formulaire de connexion s’ouvre directement. Si des fournisseurs existent déjà, sélectionnez-en un ou choisissez **Connecter un nouveau fournisseur**.
2. Choisissez le type de fournisseur, puis saisissez les paramètres de connexion. Placez les clés API dans les champs d’identification prévus à cet effet.
3. Enregistrez le fournisseur, puis passez à l’étape [Ajouter un modèle](models.md#add-a-model). Pour gérer le compte par la suite, ouvrez **Paramètres de l’espace de travail → Fournisseurs**.

![Catalogue des fournisseurs de modèles dans Console](../../.github/assets/console-model-providers.webp)

Le type de fournisseur détermine les API utilisables par un modèle. La première API de chaque ligne est celle par défaut :

| Type de fournisseur                                                | API de modèles                                                                                                                |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------- |
| `openai`                                                           | `openai.responses`, `openai.chat_completions`, `openai.realtime`, `openai.live`, [`nexushub.live`](realtime.md#nexushub-live) |
| `azure_openai`                                                     | `openai.responses`, `openai.chat_completions`, `azure.realtime`                                                               |
| `anthropic`                                                        | `anthropic.messages`                                                                                                          |
| `google_gemini`                                                    | `google.generate_content`, `google.realtime`                                                                                  |
| `google_vertex`                                                    | `google.generate_content`                                                                                                     |
| `aws_bedrock`                                                      | `bedrock.converse`, `bedrock_mantle.responses`, `bedrock_mantle.chat_completions`                                             |
| `openrouter`                                                       | `openrouter.chat_completions`                                                                                                 |
| `fireworks`, `together`, `cerebras`, `sambanova`, `vercel`         | `openai.chat_completions`                                                                                                     |
| `xai`                                                              | `openai.chat_completions`, `xai.realtime`                                                                                     |
| `ollama`                                                           | `ollama.chat_completions`                                                                                                     |
| `alibaba_model_studio`, `deepseek`, `moonshot`, `minimax`, `zhipu` | `openai.chat_completions`                                                                                                     |
| `cloudflare_ai_gateway`                                            | `openai.chat_completions`                                                                                                     |
| `typesafe`                                                         | `typesafe.system_one`                                                                                                         |
| `openai_chatgpt`                                                   | `openai.responses` ; suivez la procédure d’autorisation ci-dessous                                                            |

Les modèles Realtime utilisent les endpoints officiels. Pour Azure OpenAI, configurez `resource_endpoint` sur `*.openai.azure.com`. Consultez l’[API Realtime (alpha)](realtime.md#choose-a-provider-and-transport) pour connaître les restrictions relatives aux endpoints et aux en-têtes.

Les clients API créent les comptes dans `/api/v1/model-providers`. Appelez `GET /api/v1/provider-types/model` pour consulter les schémas de configuration, d’identifiants et de paramètres des requêtes propres au déploiement. La plupart des types qui utilisent une clé API acceptent `credential: {"api_key": "..."}` et une valeur `config.base_url` facultative. La section [Fournisseurs](resources.md#providers) explique comment enregistrer et tester un fournisseur et comment renouveler ses identifiants.

Pour ces fournisseurs Chat Completions, conservez l’identifiant complet du modèle chez le fournisseur et utilisez l’endpoint par défaut, sauf si votre compte requiert une autre configuration :

| Type de fournisseur | Endpoint par défaut                     | Canal du catalogue |
| ------------------- | --------------------------------------- | ------------------ |
| `fireworks`         | `https://api.fireworks.ai/inference/v1` | `fireworks-ai`     |
| `together`          | `https://api.together.xyz/v1`           | `togetherai`       |
| `cerebras`          | `https://api.cerebras.ai/v1`            | `cerebras`         |
| `sambanova`         | `https://api.sambanova.ai/v1`           | `sambanova`        |
| `vercel`            | `https://ai-gateway.vercel.sh/v1`       | `vercel`           |
| `xai`               | `https://api.x.ai/v1`                   | `xai`, `x-ai`      |

Par exemple, Fireworks utilise des identifiants comme `accounts/fireworks/models/llama-v3p3-70b-instruct`, Together utilise `meta-llama/Llama-3.3-70B-Instruct-Turbo` et Vercel utilise des identifiants de passerelle comme `anthropic/claude-sonnet-4.6`. Choisissez un identifiant accessible à votre compte. Ces endpoints servent à l’API HTTP Chat Completions, qui n’expose ni Responses ni les outils de recherche natifs côté serveur de xAI. Pour Grok Voice, utilisez `xai.realtime`. Tous ces fournisseurs, sauf Vercel, permettent de tester la connexion seule. Le catalogue public de Vercel ne valide pas les identifiants : pour vérifier l’accès, envoyez une requête au modèle.

Pour **Google Vertex AI**, choisissez les identifiants qui correspondent à votre mode d’accès :

- **Clé API :** utilisez-la pour une passerelle qui attend une clé API ou pour Vertex Express Mode. Laissez l’identifiant du projet et l’emplacement vides. Pour une passerelle, renseignez son origine comme URL de base, sans `/v1beta1` ni chemin de modèle. Le SDK envoie `x-goog-api-key` à `/v1beta1/publishers/google/models/...`.
- **Compte de service :** saisissez l’objet d’identifiants du compte de service à plat, ainsi que l’identifiant du projet et l’emplacement, tous deux obligatoires. Un changement de type d’identifiant efface le brouillon du formulaire précédent.

Pour **Cloudflare AI Gateway**, définissez `account_id` sur l’identifiant de compte Cloudflare de 32 caractères et enregistrez son jeton API dans `api_key`. Le jeton doit disposer de l’autorisation **Account → Workers AI → Read**. Dans Cloudflare, configurez les identifiants BYOK de l’alias par défaut ou la facturation unifiée. Renseignez `gateway_id` pour choisir une passerelle ou omettez-le pour utiliser les modèles tiers de la passerelle par défaut. Utilisez des identifiants complets tels que `openai/gpt-5.4` ou `anthropic/claude-sonnet-4.6` ; les deux utilisent `openai.chat_completions`. Une valeur `base_url` personnalisée remplace l’endpoint dérivé du compte et doit se terminer par `/ai`, sans `/v1`, chemin de méthode, paramètres de requête ni fragment. Pour tester l’intégration, envoyez une requête à un modèle. L’intégration ne fournit ni test de connexion seul, ni outils natifs côté serveur, ni catalogue Workers AI distinct. Consultez l’[API REST unifiée de Cloudflare](https://developers.cloudflare.com/ai-gateway/usage/rest-api/).

Si une passerelle utilise des en-têtes pour le routage ou la facturation, ajoutez au fournisseur jusqu’à 32 **en-têtes de requête supplémentaires**. Leurs valeurs sont chiffrées ; la lecture expose uniquement `header_names`. Dans un `PATCH` du fournisseur, fournir une valeur définit l’en-tête correspondant, `null` le retire et son omission le conserve. Les noms d’en-tête liés au transport, à l’authentification et au protocole sont réservés. Placez les secrets dans ces en-têtes chiffrés : les [en-têtes définis au niveau de la requête](models.md#advanced-request-settings) sont lisibles dans la configuration.

## Fournisseur avec abonnement ChatGPT

Utilisez `openai_chatgpt` pour autoriser l’utilisation d’un abonnement ChatGPT dans tout l’espace de travail. L’autorisation est enregistrée sur la ressource fournisseur.

1. Sous **Paramètres de l’espace de travail → Fournisseurs**, ajoutez un fournisseur **ChatGPT**. Le parcours par défaut enregistre dynamiquement un client OAuth public et ne nécessite aucun identifiant statique.
2. Sélectionnez **Continuer avec ChatGPT** et ouvrez le lien d’autorisation. Pendant la connexion, autorisez l’utilisation de l’abonnement ChatGPT pour que le fournisseur puisse appeler les modèles.
3. Copiez l’URL de retour complète depuis la barre d’adresse du navigateur dans **URL de retour complète**, puis sélectionnez **Terminer la connexion**. Copiez-la même si la page sur l’interface de bouclage est inaccessible. Ne partagez pas cette URL.
4. Ajoutez un modèle qui utilise `openai.responses` et un slug de modèle accessible au compte. Sélectionnez un choix visible pour le compte ou saisissez manuellement un identifiant, puis envoyez un message de test via un agent.

Service peut s’exécuter à distance : il valide le retour d’autorisation collé et échange le code sans ouvrir cette URL ni exiger que le navigateur accède à l’écouteur de bouclage du serveur. Si l’URL saisie est invalide, corrigez-la et réessayez. Une fois l’échange de code lancé, un échec de connexion nécessite une nouvelle demande d’autorisation.

Pour une intégration API, effectuez ces opérations dans l’ordre :

| Tâche                        | Requête sous `/api/v1/model-providers/{id}`                                             | Informations à conserver ou à vérifier                                                                          |
| ---------------------------- | --------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| Démarrer la connexion        | `POST /authorize` avec `{}`                                                             | Ouvrez `authorization_url` et conservez `attempt_id`.                                                           |
| Terminer la connexion        | `POST /authorization/callback` avec `attempt_id` et `callback_url` dans son intégralité | État de l’autorisation                                                                                          |
| Vérifier l’état              | `GET /authorization`                                                                    | État sans identifiants et métadonnées du compte                                                                 |
| Lister les modèles du compte | `GET /models`                                                                           | `slug` et `display_name` visibles pour le compte ; l’accès à l’inférence dépend des droits liés à l’abonnement. |
| Déconnecter le compte        | `DELETE /authorization`                                                                 | Les jetons locaux sont effacés. Gérez l’accès distant dans les paramètres de ChatGPT.                           |

Une connexion ultérieure réutilise les métadonnées d’enregistrement. **Utiliser un autre compte ChatGPT**, ou `POST /authorize` avec `{"new_registration": true}`, ignore les indications de compte conservées. L’opération enregistre dynamiquement un nouveau client si aucun n’est configuré, et conserve le client s’il a été configuré explicitement. Les identifiants Codex ne remplacent pas cette autorisation.

Ce fournisseur utilise un endpoint fixe et conserve ses jetons et autorisations en attente dans son propre état chiffré. Ses requêtes utilisent toujours `store: false` et le streaming. Un appelant qui ne demande pas de streaming reçoit le résultat agrégé du flux. La température, Top P et les limites de tokens en sortie sont omis. Les autres paramètres et outils suivent le profil officiel de ChatGPT. Le comportement d’un modèle utilisé avec une clé API ne se transpose donc pas automatiquement.

### URL de retour en auto-hébergement

Utilisez un client public avec `http://127.0.0.1:<port>/auth/callback`. Le champ **ID du client OAuth** et la configuration de l’URL de retour sur l’interface de bouclage dans l’éditeur du fournisseur priment sur les valeurs par défaut du déploiement. Laissez les champs vides pour hériter de ces valeurs. Enregistrez les changements avant de relancer la connexion.

```sh
export A13N_PROVIDERS__CHATGPT_REDIRECT_URI="http://127.0.0.1:1456/auth/callback"
# Optional: reuse an issued public-client registration.
export A13N_PROVIDERS__CHATGPT_CLIENT_ID="issued-public-client"
```

Si vous migrez depuis un client confidentiel ou une URL de retour HTTPS hébergée, effacez les anciens identifiants, configurez le parcours avec un client public et une adresse de bouclage, puis renouvelez l’autorisation. Les secrets de client et l’ancienne route hébergée de retour ne sont pas pris en charge. Les jetons de clients publics existants restent lisibles. Après une mise à niveau, recommencez les connexions en attente. En changeant d’identifiant client, vous évitez de réutiliser les indications de compte conservées pour un autre client.

Le fournisseur officiel gère l’expiration et le renouvellement après un `401`. Service enregistre les nouveaux identifiants complets et rejette les enregistrements périmés après une déconnexion ou un remplacement. Plusieurs workers peuvent tout de même tenter de consommer le même jeton de renouvellement en parallèle. Surveillez les échecs de renouvellement lors des utilisations simultanées d’un abonnement et renouvelez l’autorisation si nécessaire. Un fournisseur actif peut conserver des jetons en cache après la déconnexion locale. L’inférence, le renouvellement et la découverte utilisent les limites de transport de Service pour les modèles. L’échange du code d’autorisation utilise le client officiel à endpoint fixe. L’[authentification des modèles](../a13n-harness/model-authentication.md) décrit l’intégration commune.

## Fournisseur avec abonnement Google AI Plan

Le [programme pilote Ultra](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) de Google est ouvert jusqu’au 9 janvier 2027 pour [sept applications répertoriées](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/). Agent Foundation ne figure pas sur cette liste. Utilisez une clé API Gemini, sauf si Google a approuvé le déploiement et l’utilisation prévue dans l’espace de travail. La FAQ de Google exclut les applications non répertoriées, les plugins non officiels et les proxys. Consultez les [conditions d’admissibilité, quotas et implémentations de référence du programme pilote](../a13n-harness/model-authentication.md#google-ai-plan-subscription).

Pour une intégration approuvée, créez un fournisseur de modèles `google_ai_plan`. Saisissez les données d’enregistrement de votre application sous **Client OAuth Google** ou laissez les deux champs vides pour utiliser la paire définie dans le déploiement. Les identifiants du fournisseur sont chiffrés et priment sur `providers.google_ai_plan_client_id` et `providers.google_ai_plan_client_secret` (ou `A13N_GOOGLE_AI_PLAN_CLIENT_ID` et `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Enregistrez le fournisseur et connectez-vous avec le compte Ultra personnel admissible, puis collez l’intégralité de l’URL de retour sur l’interface de bouclage. Remplacer ou effacer la paire révoque le rattachement de l’autorisation locale. Google demande de se reconnecter tous les sept jours et après une erreur de renouvellement `invalid_grant` ou `invalid_dpop_proof`.

Ouvrez **En-têtes de requête** pour définir **User-Agent** (`config.user_agent`) ou configurer les en-têtes supplémentaires (`extra_headers`). À défaut d’une valeur de User-Agent explicite, Service utilise `A13N_GOOGLE_AI_PLAN_USER_AGENT`, puis `agent-foundation/<version>`. Service chiffre les valeurs des en-têtes supplémentaires pour chaque fournisseur. Ces réglages s’appliquent uniquement à `google.interactions`. Les valeurs par défaut des modèles et les requêtes individuelles ne peuvent pas les redéfinir.

Toutes les applications et tous les modèles admissibles partagent un quota mensuel distinct de celui d’Antigravity. Les [conditions des services gratuits](https://aistudio.google.com/docs/terms#unpaid-services) s’appliquent : Google peut journaliser les prompts, le contexte de code, les appels d’outils et les réponses, puis les utiliser pour améliorer ses produits et modèles. N’envoyez pas de code confidentiel ou réglementé via cette intégration. L’ancrage des réponses dans Google Search exige une clé API configurée séparément. Service ne bascule pas automatiquement vers l’inférence payante.
