---
title: Model-Authentifizierung und HTTP-Clients
sidebarTitle: Authentifizierung und HTTP-Clients
description: Integriere OAuth für Abonnements von Codex, ChatGPT, Grok und GitHub Copilot, koordiniere die Token-Erneuerung und verwalte eigene HTTP-Clients.
---

Nutze diese Anleitung, wenn du OAuth-Anmeldung für Abonnements und eigene HTTP-Clients für Modelle in deinen Host einbettest. Für eine fertige Anmeldung in lokaler CLI oder WebUI siehe [Models und Authentifizierung in Harness UI](../a13n-harness-ui/models-and-authentication.md).

Bewahre Zugriffs-, Refresh- und ID-Token im Speicher des Hosts auf. `AgentSpec`, `HarnessState` und Trace-Attribute bleiben frei davon. Gib aus deinem [Run-Resolver](models.md#model-selection) authentifizierte Models zurück.

## Codex-OAuth und `CodexRequestModel`

Verwende `CodexLoginFlow` für einen lokalen Callback oder `CodexDeviceAuthorizationFlow` für einen Gerätecode ohne Browser-Callback. Baue dann `CodexRequestModel` mit einer `OpenAICodexCredentialSource`:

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

Übergib die unveränderte `thread_id`. Harness leitet die [Session-Affinität über UUID v5](models.md#model-request-affinity) automatisch ab. Setze in den Model-Einstellungen `openai_transport="websocket"`, um den Responses-WebSocket-Transport mit HTTP-Fallback zu aktivieren.

## Abonnements für Grok, GitHub Copilot und ChatGPT

- **Grok (`a13n_harness.providers.model.oauth`):** Authentifiziere dich über `GrokOAuthFlow.discover(...)` oder `GrokDeviceAuthorizationFlow.start(...)`. Kapsle deinen `load`-/`save`-Speicher in `ProcessGrokCredentialSource(store)` oder implementiere atomares `load` und `rotate` über Prozessgrenzen hinweg. Erstelle danach `build_grok_model(model_name, credential_source=source)`.
- **GitHub Copilot:** Führe `GitHubCopilotOAuthFlow` aus (siehe [Copilot-Anmeldung](../a13n-harness-ui/models-and-authentication.md#github-copilot-subscription)). Konvertiere den Grant einmalig über `CopilotCredentials.issued(grant, account_id=..., client_id=...)`, kapsle ihn in `ProcessCopilotCredentialSource` und rufe `build_copilot_model(model_name, credential_source=source)` auf.
- **ChatGPT:** Führe `OpenAIChatGPTOAuthFlow(app_name=..., host_id=..., redirect_uri="http://127.0.0.1:1456/auth/callback")` aus und übergib `OpenAIChatGPTProvider(credential_source=source)` an `OpenAIResponsesModel`.

| Öffentliche Authentifizierungsausnahme | Bedeutung                                                                                     |
| -------------------------------------- | --------------------------------------------------------------------------------------------- |
| `ModelAuthenticationError`             | Der Provider hat die Authentifizierung abgelehnt; der Fehler darf in der UI angezeigt werden. |
| `CredentialRefreshError`               | Der Refresh-Grant wurde abgelehnt oder ist abgelaufen.                                        |
| `DeviceAuthorizationError`             | Der Gerätecode-Ablauf endete mit `expired`, `denied` oder `unsupported`.                      |
| `CredentialPersistenceError`           | Erneuerte Zugangsdaten konnten vor der Nutzung nicht dauerhaft gespeichert werden.            |

## Google-AI-Plan-Abonnement

Googles [AI-Studio-Anleitung](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) und die [Ankündigung vom 9. Dezember](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/) beschreiben ein 30-tägiges Pilotprogramm bis zum 9. Januar 2027 für Amp, Vercel fx, Nous Research Hermes Agent, Stencil Labs omp, OpenClaw, OpenCode und Earendil Pi. Die [Google-FAQ](https://aistudio.google.com/docs/google-ai-plan-in-other-apps#faq-unlisted-apps) lässt nur die aufgeführten Apps zu und schließt inoffizielle Plugins und Proxys aus. Agent Foundation steht nicht auf der Liste. Verwende einen Gemini-API-Schlüssel, sofern Google die Registrierung und Nutzung deiner eigenen Anwendung nicht genehmigt hat.

- **Teilnahme:** Du brauchst ein persönliches `@gmail.com`-Konto, das als Einzelperson oder Familienadministrator für Google AI Ultra zahlt. Das Alter muss als mindestens 18 Jahre verifiziert sein, und die Region muss Ultra und die Gemini-API unterstützen. Mitnutzende Familienmitglieder sowie Pro, Plus, Workspace, Education und Ultra for Business sind ausgeschlossen. Nicht zahlende Familienmitglieder können selbst mit einem separaten Ultra-Abonnement ausgeschlossen bleiben.
- **Kontingent:** Berechtigte Apps und Modelle teilen ein Monatskontingent, das getrennt von Antigravity, der Gemini-App und AI Studio gilt. Ein Modellwechsel füllt ein verbrauchtes Kontingent nicht wieder auf. Bei einem einminütigen Burst-Limit kannst du es nach 15–60 Sekunden erneut versuchen. Ein aufgebrauchtes Kontingent und nicht unterstützte Funktionen wie Grounding über Google Search führen zu einem endgültigen Fehler. Konfiguriere bei Bedarf einen separaten Provider mit API-Schlüssel. Einen automatischen kostenpflichtigen Fallback gibt es nicht.
- **Daten:** Es gelten die [Bedingungen für unbezahlte Dienste](https://aistudio.google.com/docs/terms#unpaid-services). Google kann Prompts, Codekontext, Tool-Aufrufe und Antworten protokollieren und zur Verbesserung von Produkten und Modellen verwenden. Verwende diesen Pfad nicht für vertraulichen oder regulierten Code.

Erstelle für eine von Google genehmigte Integration die Registrierung mit `GoogleAIPlanClient.configured(client_id, client_secret)` oder `GoogleAIPlanClient.from_environment()` (`A13N_GOOGLE_AI_PLAN_CLIENT_ID` und `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Binde `GoogleAIPlanCredentialSource` an das verifizierte Konto. Speichere DPoP-Schlüssel und Grant privat auf dem Rechner, auf dem die Anmeldung erfolgt ist. Google verlangt alle sieben Tage eine erneute Verbindung. Nach `invalid_grant` oder `invalid_dpop_proof` beim Refresh musst du dich ebenfalls auf diesem Rechner erneut anmelden. Bei unvollständiger Zustimmung musst du die Gemini-Berechtigung freigeben.

Konfiguriere die Inferenz mit `GoogleAIPlanProvider(..., user_agent=..., headers=...)` oder verwende `configuration.user_agent` und `extra_headers` beim Aufbau aus der Provider-Definition. Nicht gesetzte Werte können `A13N_GOOGLE_AI_PLAN_USER_AGENT` und `A13N_GOOGLE_AI_PLAN_EXTRA_HEADERS` übernehmen. Letzteres enthält ein JSON-Objekt mit Header-Namen und Strings als Werten. Eine explizit leere Header-Map unterdrückt diesen Fallback. Der Standard-User-Agent lautet `agent-foundation/<version>`. Die Einstellungen gelten nur für Inferenz und lassen sich nicht vom Model oder Anfragekontext überschreiben. Harness setzt Autorisierungs-, Protokoll- und Routing-Header selbst.

### Implementierungsreferenzen der Pilot-Apps

Die folgenden Release-Quellen zeigen Anwendungsidentitäten und Header-Verarbeitung der sechs Open-Source-Pilot-Apps. Sie dienen als Implementierungsbeispiele. Googles Registrierungsanforderungen stehen in der offiziellen Anleitung. Google führt Amp auf; für dessen Integration liegt hier kein öffentlicher Quellcode vor.

| App                                                                                                                                                      | OAuth-Registrierung                                                                                                                              | Inferenz-Header                                                                                                                                    | Standard-`User-Agent`                          |
| -------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| OpenClaw `v2026.12.7`                                                                                                                                    | [Quelle](https://github.com/openclaw/openclaw/blob/v2026.12.7/extensions/google/plan-oauth.ts#L43-L53)                                           | [Quelle](https://github.com/openclaw/openclaw/blob/v2026.12.7/packages/ai/src/providers/google-interactions-request.ts#L32-L46)                    | `openclaw/<version>`                           |
| Pi `v1.9.0`                                                                                                                                              | [Quelle](https://github.com/earendil-works/pi/blob/v1.9.0/packages/coding-agent/src/core/client-identity.ts#L4-L25)                              | [Quelle](https://github.com/earendil-works/pi/blob/v1.9.0/packages/ai/src/utils/identity.ts#L61-L82)                                               | `pi/<version> (<platform>; <runtime>; <arch>)` |
| OpenCode `v2.5.1`                                                                                                                                        | [Quelle](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L26-L32)                          | [Quelle](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L175-L190)                          | `opencode/<semver>`                            |
| Vercel fx `v0.0.20`                                                                                                                                      | [Quelle](https://github.com/vercel-labs/fx/blob/v0.0.20/src/core/auth/google_oauth.zig#L51-L66)                                                  | [Quelle](https://github.com/vercel-labs/fx/blob/v0.0.20/src/gateway/google_gemini.zig#L1959-L1979)                                                 | `fx/<app_version>`                             |
| Nous Hermes `v1.0.0` ([offiziell angegebene Plugin-Version](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/plugin-catalog/google.yaml#L1-L13)) | [Quelle](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_auth.py#L205-L237) | [Quelle](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_client.py#L235-L244) | `hermes-agent/<base_version>`                  |
| Stencil omp `v19.4.10`                                                                                                                                   | [Quelle](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/registry/oauth/google-ai-ultra.ts#L38-L47)                            | [Quelle](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/providers/google-interactions.ts#L812-L842)                             | `omp/<semver>`                                 |

## Model-HTTP-Client und Wiederholungen verwalten

Verwende `create_model_http_client()`, um einen eigenen `httpx2.AsyncClient` mit begrenzten Timeouts und Transportwiederholungen (`429, 502, 503, 504`) anzulegen:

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

Siehe [Ausgehende HTTP-Proxys](models.md#outbound-http-proxies) und [TLS-Prüfung](models.md#outbound-tls-verification) für das Netzwerk-Routing. Stimme Wiederholungsbudgets für HTTP-Transport (`ModelHttpRetryConfig`), Validierung in der Agent-Schleife (`AgentSpec.retries`) und Wiederherstellung unterbrochener Streams (`ModelRecoveryPolicy`) bewusst aufeinander ab. Sonst kann ein einziger Fehler auf mehreren Ebenen Wiederholungen auslösen.
