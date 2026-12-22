---
title: Referenz für Modellanbieter
description: Vollständige Konfigurationsreferenz zur Anbindung von OpenAI, Anthropic, Gemini, Bedrock, Vertex AI, Azure, Codex, ChatGPT und eigenen Gateways in Service.
---

Wähle zuerst den passenden [Ablauf zur Modelleinrichtung](models.md). Diese Referenz zeigt dir dann, wie du den jeweiligen Anbieter konfigurierst.

## Modellanbieter

1. Öffne **Models → Add model**. In einem leeren Workspace öffnet sich direkt das Verbindungsformular. Wenn es bereits Anbieter gibt, wähle einen aus oder klicke auf **Connect a new provider**.
2. Wähle den Anbietertyp und gib die Verbindungsdaten ein. Trage API-Schlüssel in die dafür vorgesehenen Felder für Zugangsdaten ein.
3. Speichere den Anbieter und fahre mit [Ein Modell hinzufügen](models.md#add-a-model) fort. Das Anbieterkonto verwaltest du später unter **Workspace settings → Providers**.

![Katalog der Modellanbieter in Console](../../.github/assets/console-model-providers.webp)

Der Anbietertyp legt fest, über welche APIs ein Modell aufgerufen werden kann. Die erste API in jeder Zeile ist der Standard:

| Anbietertyp                                                        | Modell-APIs                                                                                                                   |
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
| `openai_chatgpt`                                                   | `openai.responses`; die Autorisierung ist weiter unten beschrieben                                                            |

Echtzeitmodelle verwenden die offiziellen Endpunkte. Setze für Azure OpenAI in `resource_endpoint` einen Endpunkt unter `*.openai.azure.com`. Einschränkungen bei Endpunkten und Headern findest du in der [Realtime API (Alpha)](realtime.md#choose-a-provider-and-transport).

API-Clients erstellen Anbieterkonten unter `/api/v1/model-providers`. Mit `GET /api/v1/provider-types/model` rufst du die Schemas der Instanz für Konfiguration, Zugangsdaten und Anfrageeinstellungen ab. Die meisten Anbietertypen mit API-Schlüssel akzeptieren `credential: {"api_key": "..."}` und optional `config.base_url`. Wie du Zugangsdaten speicherst, testest und rotierst, steht unter [Anbieter verwalten](resources.md#providers).

Verwende bei diesen Chat-Completions-Anbietern die vollständige Modell-ID des Anbieters und den Standardendpunkt, sofern dein Konto keinen abweichenden Endpunkt erfordert:

| Anbietertyp | Standardendpunkt                        | Katalogkanal   |
| ----------- | --------------------------------------- | -------------- |
| `fireworks` | `https://api.fireworks.ai/inference/v1` | `fireworks-ai` |
| `together`  | `https://api.together.xyz/v1`           | `togetherai`   |
| `cerebras`  | `https://api.cerebras.ai/v1`            | `cerebras`     |
| `sambanova` | `https://api.sambanova.ai/v1`           | `sambanova`    |
| `vercel`    | `https://ai-gateway.vercel.sh/v1`       | `vercel`       |
| `xai`       | `https://api.x.ai/v1`                   | `xai`, `x-ai`  |

Fireworks verwendet zum Beispiel IDs wie `accounts/fireworks/models/llama-v3p3-70b-instruct`, Together verwendet `meta-llama/Llama-3.3-70B-Instruct-Turbo` und Vercel nutzt Gateway-IDs wie `anthropic/claude-sonnet-4.6`. Wähle eine ID, die für dein Konto verfügbar ist. Diese Endpunkte sind für Chat Completions über HTTP vorgesehen. Die API bietet weder Responses noch die nativen serverseitigen Suchtools von xAI. Nutze für Grok Voice `xai.realtime`. Bei allen Anbietern außer Vercel kannst du die Verbindung separat testen. Die öffentliche Modellliste von Vercel erlaubt keine Prüfung der Zugangsdaten. Teste den Zugriff dort mit einer Modellanfrage.

Wähle für **Google Vertex AI** die Zugangsdaten passend zur Zugriffsmethode:

- **API key:** Nutze diese Option für ein Gateway mit API-Schlüssel oder für Vertex Express Mode. Lass **Project ID** und **Location** leer. Trage für ein Gateway dessen Origin in **Base URL** ein, ohne `/v1beta1` oder Modellpfad. Das SDK sendet `x-goog-api-key` an `/v1beta1/publishers/google/models/...`.
- **Service account:** Gib das flache Objekt mit den Zugangsdaten des Dienstkontos sowie die Pflichtfelder **Project ID** und **Location** an. Beim Wechsel des Zugangsdaten-Typs wird die bisherige Eingabe im Formular verworfen.

Setze für **Cloudflare AI Gateway** `account_id` auf die 32-stellige Cloudflare-Konto-ID und speichere das API-Token als `api_key`. Das Token braucht die Berechtigung **Account → Workers AI → Read**. Konfiguriere in Cloudflare BYOK-Zugangsdaten für den Standardalias oder eine einheitliche Abrechnung. Wähle mit `gateway_id` ein Gateway aus oder lass das Feld weg, um Drittanbietermodelle des Standardgateways zu nutzen. Gib vollständige IDs wie `openai/gpt-5.4` oder `anthropic/claude-sonnet-4.6` an. Beide verwenden `openai.chat_completions`. Eine eigene `base_url` ersetzt den aus dem Konto abgeleiteten Endpunkt und muss auf `/ai` enden, ohne `/v1`, Methodenpfad, Query-String oder Fragment. Teste die Verbindung mit einer Modellanfrage: Diese Integration hat weder einen separaten Verbindungstest noch native serverseitige Tools oder einen eigenen Workers-AI-Katalog. Siehe [Cloudflares einheitliche REST-API](https://developers.cloudflare.com/ai-gateway/usage/rest-api/).

Wenn ein Gateway Anfragen anhand von Headern weiterleitet oder abrechnet, kannst du beim Anbieter bis zu 32 **zusätzliche Anfrage-Header** hinterlegen. Service verschlüsselt die Werte. Beim Abrufen sind nur die `header_names` sichtbar. Bei einem `PATCH` am Anbieter setzt ein Wert den entsprechenden Header, `null` entfernt ihn, und ein ausgelassener Eintrag lässt ihn unverändert. Header-Namen für Transport, Authentifizierung und Protokolle sind reserviert. Nutze diese verschlüsselten Header für vertrauliche Daten. [Header auf Anfrageebene](models.md#advanced-request-settings) sind dagegen als Konfiguration lesbar.

## Anbieter für ChatGPT-Abonnements

Mit `openai_chatgpt` autorisierst du den gesamten Workspace, ein ChatGPT-Abonnement zu nutzen. Service speichert die Autorisierung an der Anbieterressource.

1. Füge unter **Workspace settings → Providers** einen Anbieter vom Typ **ChatGPT** hinzu. Der Standardablauf registriert dynamisch einen öffentlichen OAuth-Client und kommt ohne statisch hinterlegte Zugangsdaten aus.
2. Wähle **Continue with ChatGPT** und öffne den Autorisierungslink. Stimme beim Anmelden der Nutzung deines ChatGPT-Abonnements zu, damit die Verbindung Modelle aufrufen kann.
3. Kopiere die vollständige Callback-URL aus der Adressleiste des Browsers in **Complete callback URL** und wähle **Complete sign-in**. Kopiere die URL auch dann, wenn die Loopback-Seite nicht erreichbar ist. Behandle sie vertraulich.
4. Füge ein Modell mit `openai.responses` und einem Modell-Slug deines Kontos hinzu. Wähle ein für das Konto sichtbares Modell aus oder gib seine ID von Hand ein. Sende dann über einen Agenten eine Testnachricht.

Service kann auf einem entfernten Server laufen: Service prüft die eingefügte Callback-URL und tauscht den enthaltenen Code ein. Dabei ruft Service die URL nicht ab, und der Browser muss den Loopback-Listener des Servers nicht erreichen. Eine ungültige Callback-Eingabe kannst du korrigieren und erneut absenden. Schlägt die Anmeldung fehl, nachdem der Code-Austausch begonnen hat, starte einen neuen Autorisierungsversuch.

Für die API-Integration verwendest du diese Aufrufe in der angegebenen Reihenfolge:

| Aufgabe                | Anfrage unter `/api/v1/model-providers/{id}`                                     | Speichern oder prüfen                                                                                     |
| ---------------------- | -------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| Anmeldung starten      | `POST /authorize` mit `{}`                                                       | `authorization_url` öffnen und `attempt_id` speichern                                                     |
| Anmeldung abschließen  | `POST /authorization/callback` mit `attempt_id` und vollständiger `callback_url` | Autorisierungsstatus                                                                                      |
| Status prüfen          | `GET /authorization`                                                             | Status ohne Zugangsdaten und Metadaten des Kontos                                                         |
| Kontomodelle auflisten | `GET /models`                                                                    | Für das Konto sichtbare Werte von `slug` und `display_name` (der Inferenzzugriff hängt vom Abonnement ab) |
| Verbindung trennen     | `DELETE /authorization`                                                          | Service löscht die lokalen Tokens. Den Zugriff beim Anbieter verwaltest du in den ChatGPT-Einstellungen.  |

Bei einer erneuten Anmeldung verwendet Service die Registrierungsdaten wieder. **Use another ChatGPT account** oder `POST /authorize` mit `{"new_registration": true}` lässt gespeicherte Kontohinweise weg. Wenn kein Client konfiguriert ist, erstellt Service eine neue dynamische Registrierung. Einen ausdrücklich konfigurierten Client behält Service bei. Codex-Zugangsdaten sind kein Ersatz für diese Autorisierung.

Dieser Anbieter hat einen festen Endpunkt. Tokens und ausstehende Autorisierungen speichert Service verschlüsselt im Zustand der Anbieterressource. Anfragen nutzen immer `store: false` und Streaming. Ein Aufrufer ohne Streaming erhält die gesammelte Ausgabe des Streams. Temperatur, Top P und Obergrenzen für Ausgabe-Tokens werden nicht mitgesendet. Weitere Einstellungen und Tools richten sich nach dem offiziellen ChatGPT-Profil. Das Verhalten von Modellen mit API-Schlüssel gilt hier daher nicht automatisch.

### Selbst gehosteter Callback

Verwende einen öffentlichen Client mit `http://127.0.0.1:<port>/auth/callback`. Die **OAuth client ID** und die Einstellungen für den Loopback-Callback im Anbieter-Editor haben Vorrang vor den Standardwerten der Instanz. Leere Felder übernehmen diese Standardwerte. Speichere deine Änderungen, bevor du die Anmeldung neu startest.

```sh
export A13N_PROVIDERS__CHATGPT_REDIRECT_URI="http://127.0.0.1:1456/auth/callback"
# Optional: reuse an issued public-client registration.
export A13N_PROVIDERS__CHATGPT_CLIENT_ID="issued-public-client"
```

Wenn du von einem vertraulichen Client oder einem gehosteten HTTPS-Callback umsteigst, entferne die alten Zugangsdaten, konfiguriere einen öffentlichen Client mit Loopback-Callback und autorisiere ihn erneut. Client-Secrets und die frühere Route für gehostete Callbacks werden nicht unterstützt. Vorhandene Tokens öffentlicher Clients bleiben lesbar. Starte nach einem Upgrade ausstehende Anmeldungen neu. Mit einer anderen Client-ID vermeidest du, dass gespeicherte Kontohinweise eines anderen Clients verwendet werden.

Der offizielle Anbieter behandelt abgelaufene Tokens und erneuert sie bei einer `401`-Antwort. Service speichert die vollständigen neuen Zugangsdaten und lehnt veraltete Speichervorgänge nach dem Trennen der Verbindung oder dem Austausch der Zugangsdaten ab. Mehrere Worker können trotzdem gleichzeitig versuchen, dasselbe Refresh-Token einzulösen. Überwache bei gleichzeitiger Nutzung eines Abonnements Fehler beim Erneuern und autorisiere das Konto bei Bedarf erneut. Ein aktiver Anbieter kann Tokens nach dem lokalen Trennen der Verbindung noch im Cache halten. Für Inferenz, Token-Erneuerung und Modellsuche gelten die Modelltransportgrenzen von Service. Den Autorisierungscode tauscht der offizielle Client mit festem Endpunkt ein. Weitere Informationen zur gemeinsamen Integration findest du unter [Modellauthentifizierung](../a13n-harness/model-authentication.md).

## Anbieter für Google-AI-Plan-Abonnements

Googles [Ultra-Pilotprogramm](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) läuft bis zum 9. Januar 2027 und gilt für [sieben aufgeführte Apps](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/). Agent Foundation steht nicht auf dieser Liste. Verwende einen Gemini-API-Schlüssel, solange Google die Instanz und die geplante Nutzung im Workspace nicht genehmigt hat. Googles FAQ schließt nicht gelistete Apps, inoffizielle Plugins und Proxys aus. Siehe [Teilnahmebedingungen, Kontingent und Referenzimplementierungen des Pilotprogramms](../a13n-harness/model-authentication.md#google-ai-plan-subscription).

Erstelle für eine genehmigte Integration einen Modellanbieter vom Typ `google_ai_plan`. Trage unter **Google OAuth client** die Registrierungsdaten deiner App ein oder lass beide Felder leer, um die Zugangsdaten der Instanz zu übernehmen. Service verschlüsselt die Zugangsdaten der Anbieterressource. Sie haben Vorrang vor `providers.google_ai_plan_client_id` und `providers.google_ai_plan_client_secret` beziehungsweise `A13N_GOOGLE_AI_PLAN_CLIENT_ID` und `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`. Speichere die Konfiguration, melde dich mit dem teilnahmeberechtigten persönlichen Ultra-Konto an und füge dann die vollständige Loopback-URL ein. Wenn du das Zugangsdatenpaar austauschst oder entfernst, wird die Autorisierung getrennt. Google verlangt alle sieben Tage und nach einem Fehler vom Typ `invalid_grant` oder `invalid_dpop_proof` beim Erneuern der Tokens eine erneute Verbindung.

Öffne **Request headers**, um **User-Agent** (`config.user_agent`) oder zusätzliche Header (`extra_headers`) zu konfigurieren. Ohne expliziten User-Agent verwendet Service `A13N_GOOGLE_AI_PLAN_USER_AGENT` und danach als letzten Standard `agent-foundation/<version>`. Service verschlüsselt die Werte zusätzlicher Header je Anbieterressource. Diese Einstellungen gelten ausschließlich für `google.interactions`. Modellstandardwerte und einzelne Anfragen können sie nicht überschreiben.

Alle teilnahmeberechtigten Apps und Modelle teilen sich ein monatliches Kontingent, das vom Antigravity-Kontingent getrennt ist. Es gelten die [Bedingungen für kostenlose Dienste](https://aistudio.google.com/docs/terms#unpaid-services): Google kann Prompts, Codekontext, Tool-Aufrufe und Antworten protokollieren und zur Verbesserung von Produkten und Modellen verwenden. Nutze diese Anbindung nicht für vertraulichen Code oder Code, der regulatorischen Vorgaben unterliegt. Wenn du Google Search für Grounding nutzt, brauchst du einen separat konfigurierten API-Schlüssel. Service wechselt nicht automatisch auf kostenpflichtige Inferenz.
