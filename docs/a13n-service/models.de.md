---
title: Modelle
description: Binde LLM-Anbieter in Service an, registriere Modelle im Workspace, lege Standardwerte für Reasoning und Kontext sowie eigene Tokenpreise fest und aktiviere die Medienanalyse.
---

[Binde zuerst einen Modellanbieter an](model-providers.md#model-providers) und hinterlege die Zugangsdaten des Anbieters. Registriere dann im Workspace die **Modelle**, auf die Agenten über ihren unveränderlichen `key` zugreifen.

## Ein Modell hinzufügen

Öffne in Console **Models → Add model**. Wähle den Anbieter und ein Modell aus dem Katalog oder gib die Modell-ID des Anbieters von Hand ein. Prüfe die Funktionen, Einstellungen und Preise und speichere das Modell.

Per API (`POST /api/v1/models`, setzt `write` für den Workspace und den Anbieter voraus):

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

- Rufe die öffentlichen Metadaten mit `GET /api/v1/model-catalog?provider=openai&model=gpt-5.5` ab, um `characteristics`, `pricing` und `catalog_ref` vorzubelegen.
- Aktualisiere ein Modell mit `PATCH /api/v1/models/{key}` und `If-Match`. `config` ersetzt das gesamte Objekt; mit `{"enabled": false}` deaktivierst du das Modell.
- Gib unter `config.characteristics` an, welche binären Eingaben das Modell nativ unterstützt (`image_understanding`, `video_understanding`, `audio_understanding`, `document_understanding`). Optional kannst du mit `image_input` Grenzen festlegen (siehe [gemeinsame Richtlinie für Bildeingaben](../a13n-harness/models.md#image-input-policy)).

Wähle für Sprachdialoge bei der Registrierung eine [Echtzeit-Modell-API](model-providers.md#model-providers) und nutze das Modell als Hauptmodell des Agenten in einem [Echtzeitanruf](realtime.md). Wähle für normale Text-Runs ein Modell ohne Echtzeitmodus. Der API-Antwort zur Verfügbarkeit entnimmst du, ob das Echtzeitmodell Bildeingaben unterstützt. Maßgeblich dafür ist das Profil des Echtzeitmodells.

### Erweiterte Anfrageeinstellungen

Lege modellweite Standardwerte in `config.settings` fest und überschreibe sie bei Bedarf für einzelne Agenten in `agent.config.model_settings` (zum Beispiel `openai_reasoning_effort`, `max_tokens`, `temperature`, `cache: "12h"`, `openai_store: false`, `extra_headers`, `extra_body`).

Reihenfolge vom allgemeinen Standard zur spezifischen Einstellung: Service → `config.settings` des Modells → `model_settings` des Agenten. Gibst du `model_settings` für einen einzelnen Run an, ersetzt dieses Objekt die `model_settings` des Agenten und baut auf den Modellstandards auf.

Service aktiviert Prompt-Caching standardmäßig für Modelle, die es unterstützen. Um für Anthropic und OpenAI getrennte Cache-Laufzeiten festzulegen, ergänze die TOML-Konfiguration von Service so:

```toml
[providers.auto_prompt_cache]
anthropic = "5m"
openai = "12h"
```

Dieselbe Richtlinie kannst du als `A13N_PROVIDERS__AUTO_PROMPT_CACHE='{"anthropic":"5m","openai":"12h"}'` angeben. Die Einstellung für Anthropic gilt für Anthropic Messages und Anthropic-Modelle über OpenRouter und Bedrock. Die Einstellung für OpenAI gilt für Responses und Chat Completions, auch für Azure-Modelle, die diese APIs verwenden. Nicht gesetzte Einträge übernehmen `default` (`true`, wenn auch `default` fehlt). Setze `auto_prompt_cache = false` unter `[providers]`, damit Service keine Standardwerte mehr ergänzt. Explizite Modell- und Agenteneinstellungen gelten weiterhin. Die verfügbaren Werte findest du in der [Konfigurationsreferenz](configuration-reference.md#providers).

Für das Routing zur Nutzung des Prompt-Caches über ein kompatibles Gateway ohne Echtzeitmodus setzt du `config.session_affinity_header` beim Modellanbieter.

## Medienanalyse

Lege für Bilder, Audio oder Video Ersatzmodelle ohne Echtzeitmodus im Workspace fest, falls das Hauptmodell des aktiven Agenten eines dieser Formate nicht nativ verarbeiten kann. Nutze dafür **Workspace settings → Media understanding** oder `GET` und `PUT /api/v1/media-understanding-defaults` mit `If-Match` und `{"image": "model-key", "video": null, "audio": null}`. Ein explizit gesetztes `media_understanding`-Feld des Agenten hat Vorrang vor den Workspace-Standards.

## Nutzung und Preise

Service ordnet jeden Modellaufruf dem `key` des ausgewählten Workspace-Modells zu. Das gilt auch für Kontextkomprimierung, Tool-Risikoprüfung, Medienanalyse und Sub-Agenten. Im [Nutzungsdatensatz](inspect-runs.md#usage) hält Service die zu diesem Zeitpunkt gespeicherten Werte aus `pricing` fest.

## Modellanbieter

<span id="chatgpt-subscription-provider"></span> <span id="self-hosted-callback"></span>

- [Referenz für Modellanbieter](model-providers.md)
