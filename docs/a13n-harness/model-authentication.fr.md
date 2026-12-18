---
title: Authentification des modèles et clients HTTP
sidebarTitle: Authentification et clients HTTP
description: Intégrez les parcours OAuth des abonnements Codex, ChatGPT, Grok et GitHub Copilot, coordonnez le renouvellement des identifiants et gérez le cycle de vie des clients HTTP personnalisés.
---

Ce guide explique comment intégrer dans votre application hôte la connexion OAuth sur abonnement et des clients HTTP personnalisés pour les modèles. Pour une connexion locale prête à l’emploi en CLI ou sur le WebUI, consultez [Modèles et authentification dans Harness UI](../a13n-harness-ui/models-and-authentication.md).

Conservez les jetons d’accès, d’actualisation et d’identité dans un stockage géré par l’hôte. Gardez-les hors de `AgentSpec`, de `HarnessState` et des attributs de trace, et renvoyez des modèles authentifiés depuis le [résolveur de l’exécution](models.md#model-selection).

## OAuth Codex et `CodexRequestModel`

Utilisez `CodexLoginFlow` pour un rappel local ou `CodexDeviceAuthorizationFlow` pour un code d’appareil en mode sans interface. Construisez ensuite `CodexRequestModel` avec un `OpenAICodexCredentialSource` :

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.models.codex import CodexRequestModel
from a13n_harness.providers.model.oauth import CodexDeviceAuthorizationFlow


async def device_login(show_device_code, publish_login):
    auth = await CodexDeviceAuthorizationFlow.start()
    await show_device_code(auth.verification_uri, auth.user_code)
    await publish_login(await auth.wait_for_login())


async def run_codex(prompt: str, *, model_name: str, source) -> str:
    async def resolve(context, model_id):
        return CodexRequestModel(
            model_name,
            credential_source=source,
            thread_id=context.deps.thread_id,
        )

    executable = HarnessBuilder().build(AgentSpec(model="logical:codex"), output_type=str)
    result = await executable.run(prompt, bindings=RunBindings.embedded(model_resolver=resolve))
    return result.output_or_raise()
```

Passez le `thread_id` brut : Harness en dérive automatiquement l’[identifiant d’affinité de session au format UUID v5](models.md#model-request-affinity). Définissez `openai_transport="websocket"` dans les réglages du modèle pour activer le transport Responses sur WebSocket, avec repli sur HTTP.

## Abonnements Grok, GitHub Copilot et ChatGPT

- **Grok (`a13n_harness.providers.model.oauth`) :** authentifiez-vous avec `GrokOAuthFlow.discover(...)` ou `GrokDeviceAuthorizationFlow.start(...)`. Encapsulez votre stockage `load`/`save` dans `ProcessGrokCredentialSource(store)`, ou implémentez des opérations `load`/`rotate` atomiques entre les processus. Construisez le modèle avec `build_grok_model(model_name, credential_source=source)`.
- **GitHub Copilot :** lancez `GitHubCopilotOAuthFlow` (voir [Connexion à Copilot](../a13n-harness-ui/models-and-authentication.md#github-copilot-subscription)). Convertissez l’autorisation une seule fois avec `CopilotCredentials.issued(grant, account_id=..., client_id=...)`, encapsulez-la dans `ProcessCopilotCredentialSource`, puis appelez `build_copilot_model(model_name, credential_source=source)`.
- **ChatGPT :** exécutez `OpenAIChatGPTOAuthFlow(app_name=..., host_id=..., redirect_uri="http://127.0.0.1:1456/auth/callback")`, puis passez `OpenAIChatGPTProvider(credential_source=source)` à `OpenAIResponsesModel`.

| Exception d’authentification publique | Signification                                                                              |
| ------------------------------------- | ------------------------------------------------------------------------------------------ |
| `ModelAuthenticationError`            | Le fournisseur a rejeté l’authentification (peut être affichée dans l’interface)           |
| `CredentialRefreshError`              | L’autorisation de renouvellement a été rejetée ou a expiré                                 |
| `DeviceAuthorizationError`            | L’autorisation par code d’appareil s’est terminée sur `expired`, `denied` ou `unsupported` |
| `CredentialPersistenceError`          | Impossible de sauvegarder les nouveaux identifiants avant leur utilisation                 |

## Abonnement Google AI Plan

Le [guide d’AI Studio](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) et l’[annonce du 9 décembre](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/) de Google décrivent un pilote de 30 jours, jusqu’au 9 janvier 2027, pour Amp, Vercel fx, Nous Research Hermes Agent, Stencil Labs omp, OpenClaw, OpenCode et Earendil Pi. La [FAQ](https://aistudio.google.com/docs/google-ai-plan-in-other-apps#faq-unlisted-apps) de Google limite l’accès aux applications de cette liste et exclut les plugins et proxys non officiels. Agent Foundation ne figure pas sur cette liste. Utilisez une clé API Gemini, sauf si Google a approuvé l’enregistrement et l’utilisation de votre application.

- **Éligibilité :** utilisez un compte personnel `@gmail.com` qui paie l’abonnement Google AI Ultra à titre individuel ou en tant que gestionnaire d’un forfait familial. Le titulaire doit avoir au moins 18 ans, avec vérification de l’âge, et résider dans une région où Ultra et l’API Gemini sont disponibles. Les autres membres du groupe familial et les offres Pro, Plus, Workspace, Education et Ultra for Business sont exclus. Un membre non payeur du groupe familial peut rester bloqué même s’il dispose d’un abonnement Ultra distinct.
- **Quota :** les applications et modèles éligibles puisent dans un même quota mensuel, distinct de ceux d’Antigravity, de l’application Gemini et d’AI Studio. Changer de modèle ne rétablit pas un quota épuisé. Si vous atteignez la limite de débit sur une minute, réessayez après 15 à 60 secondes. Un quota à zéro ou une fonctionnalité non prise en charge, comme l’ancrage dans les résultats de Google Search, entraîne un échec définitif. Si nécessaire, configurez un fournisseur séparé avec une clé API : le repli payant n’est pas automatique.
- **Données :** les [conditions des services gratuits](https://aistudio.google.com/docs/terms#unpaid-services) s’appliquent. Google peut journaliser les prompts, le contexte de code, les appels d’outils et les réponses, puis les utiliser pour améliorer ses produits et ses modèles. N’envoyez pas de code confidentiel ou réglementé par cette route.

Pour une intégration approuvée par Google, créez la configuration d’enregistrement avec `GoogleAIPlanClient.configured(client_id, client_secret)` ou `GoogleAIPlanClient.from_environment()` (`A13N_GOOGLE_AI_PLAN_CLIENT_ID` et `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Associez `GoogleAIPlanCredentialSource` au compte vérifié et conservez la clé DPoP et l’autorisation dans un stockage privé sur la machine où la connexion a été effectuée. Google exige de se reconnecter tous les sept jours. Un renouvellement qui renvoie `invalid_grant` ou `invalid_dpop_proof` vous oblige aussi à vous reconnecter sur cette machine. Si le consentement est incomplet, accordez l’autorisation Gemini.

Configurez l’inférence avec `GoogleAIPlanProvider(..., user_agent=..., headers=...)`, ou utilisez `configuration.user_agent` et `extra_headers` si vous construisez le fournisseur à partir de sa définition. Les valeurs non renseignées peuvent être héritées de `A13N_GOOGLE_AI_PLAN_USER_AGENT` et de `A13N_GOOGLE_AI_PLAN_EXTRA_HEADERS`, un objet JSON associant des noms d’en-têtes à des chaînes. Passez un objet d’en-têtes explicitement vide pour désactiver ce repli. L’agent utilisateur par défaut est `agent-foundation/<version>`. Ces réglages s’appliquent uniquement à l’inférence. Ni le modèle ni le contexte de requête ne peuvent les modifier. Harness fournit les en-têtes d’autorisation, de protocole et de routage.

### Références d’implémentation du pilote

Les sources de versions ci-dessous indiquent comment les six applications open source du pilote s’identifient et gèrent leurs en-têtes. Pour connaître les exigences d’enregistrement, consultez Google. Amp figure sur la liste de Google ; aucune source publique de son intégration n’a été trouvée.

| Application                                                                                                                                     | Enregistrement OAuth                                                                                                                             | En-têtes d’inférence                                                                                                                               | `User-Agent` par défaut                        |
| ----------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| OpenClaw `v2026.12.7`                                                                                                                           | [Source](https://github.com/openclaw/openclaw/blob/v2026.12.7/extensions/google/plan-oauth.ts#L43-L53)                                           | [Source](https://github.com/openclaw/openclaw/blob/v2026.12.7/packages/ai/src/providers/google-interactions-request.ts#L32-L46)                    | `openclaw/<version>`                           |
| Pi `v1.9.0`                                                                                                                                     | [Source](https://github.com/earendil-works/pi/blob/v1.9.0/packages/coding-agent/src/core/client-identity.ts#L4-L25)                              | [Source](https://github.com/earendil-works/pi/blob/v1.9.0/packages/ai/src/utils/identity.ts#L61-L82)                                               | `pi/<version> (<platform>; <runtime>; <arch>)` |
| OpenCode `v2.5.1`                                                                                                                               | [Source](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L26-L32)                          | [Source](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L175-L190)                          | `opencode/<semver>`                            |
| Vercel fx `v0.0.20`                                                                                                                             | [Source](https://github.com/vercel-labs/fx/blob/v0.0.20/src/core/auth/google_oauth.zig#L51-L66)                                                  | [Source](https://github.com/vercel-labs/fx/blob/v0.0.20/src/gateway/google_gemini.zig#L1959-L1979)                                                 | `fx/<app_version>`                             |
| Nous Hermes `v1.0.0` ([version du plugin officiel](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/plugin-catalog/google.yaml#L1-L13)) | [Source](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_auth.py#L205-L237) | [Source](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_client.py#L235-L244) | `hermes-agent/<base_version>`                  |
| Stencil omp `v19.4.10`                                                                                                                          | [Source](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/registry/oauth/google-ai-ultra.ts#L38-L47)                            | [Source](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/providers/google-interactions.ts#L812-L842)                             | `omp/<semver>`                                 |

## Gérer le client HTTP du modèle et les niveaux de relance

Utilisez `create_model_http_client()` pour gérer un `httpx2.AsyncClient` avec des délais bornés et des relances au niveau du transport (`429, 502, 503, 504`) :

```python
from a13n_harness.models import ModelHttpRetryConfig, create_model_http_client

async with create_model_http_client(
    timeout=120,
    connect=5,
    retry=ModelHttpRetryConfig(attempts=3, max_wait_seconds=30.0),
) as client:
    # Construct your native Provider with client and await the Run inside this scope.
    ...
```

Pour le routage réseau, consultez [Proxys HTTP sortants](models.md#outbound-http-proxies) et [Vérification TLS](models.md#outbound-tls-verification). Répartissez les budgets de relance entre le transport HTTP (`ModelHttpRetryConfig`), la validation dans la boucle d’agent (`AgentSpec.retries`) et la reprise après interruption du flux (`ModelRecoveryPolicy`) pour qu’un seul échec ne multiplie pas les tentatives entre les couches.
