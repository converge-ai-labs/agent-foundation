---
title: Models und Authentifizierung
description: Konfiguriere API-Schlüssel und OAuth-Abonnements für Codex, ChatGPT, Grok und GitHub Copilot. Stelle den Reasoning-Aufwand und das Kontextfenster ein.
---

Ein **Model** ist eine wiederverwendbare Anbieterverbindung mit Anfrageeinstellungen (`models/*.yaml`). Ein **Agent** wählt ein Model per ID aus und ergänzt Anweisungen und Tools. Zugangsdaten werden getrennt von YAML gespeichert.

## Models anlegen und verwalten

Füge ein Model in der WebUI unter **Settings → Models** oder über die CLI hinzu:

```console
a13n-harness-ui add model
```

1. Wähle einen API-Anbieter samt Protokoll oder ein Abonnement (ChatGPT, Codex, Grok oder GitHub Copilot).
2. Hinterlege die Zugangsdaten: Wähle einen gespeicherten Schlüssel, gib einen neuen ein, verweise auf eine Umgebungsvariable oder wähle eine Abonnement-Kontogruppe.
3. Wähle ein vorgeschlagenes Modell oder gib die Modell-ID des Anbieters ein. Prüfe die Vorgaben für Reasoning, Geschwindigkeitsstufe und Kontextbudget und speichere.
4. Wähle das Model in einem Gespräch aus (`/model` in der TUI oder am unteren Rand des Eingabefelds in der WebUI) und sende einen kurzen Prompt, um die Verbindung zu prüfen.

Öffne in der WebUI ein Model und wähle **Model defaults → Context**. Dort stellst du **Context budget** (das Token-Budget für die Kontextverwaltung in Harness), **Auto-compaction threshold** (standardmäßig 90 %) und **Context reminder threshold** (standardmäßig 65 %) ein. Leere ein Schwellenwertfeld, um seine Vorgabe wiederherzustellen. Ist das Kontextfenster bekannt, zeigt der Editor ungefähre Token-Zahlen an.

In der TUI:

| Befehl                               | Wirkung                                                                |
| ------------------------------------ | ---------------------------------------------------------------------- |
| `/agent` oder `/agent agent-primary` | Wählt die vollständige Agent-Konfiguration aus                         |
| `/model` oder `/model model-primary` | Überschreibt das Model und merkt es für dieses Project vor             |
| `/model default`                     | Entfernt die Überschreibung und die gespeicherte Project-Auswahl       |
| `/thinking` / `/thinking default`    | Prüft den Reasoning-Aufwand für den nächsten Run oder setzt ihn zurück |
| `/status`                            | Zeigt aktiven Agent, Model und Nutzung an                              |

## Beispiel für ein Codex-Model

1. Melde dich mit `a13n-harness-ui login codex` an.
2. Speichere `models/codex.yaml` neben deiner Hauptkonfiguration (ermittelbar per `a13n-harness-ui config path`):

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

3. Führe `a13n-harness-ui config validate` aus, wähle per `/model model-codex` das Model aus und teste einen Prompt.

Models mit Codex-Abonnement verwenden den Reasoning-Standardmodus des Anbieters. Harness UI blendet **Reasoning mode** aus und ignoriert beim Senden und Wiederholen eine ältere Pro- oder Standard-Auswahl. Reasoning-Aufwand und Geschwindigkeit kannst du weiterhin einstellen. Unterstützte Models der OpenAI Responses API bieten eine explizite Wahl des Reasoning-Modus.

## Referenz der Model-Datei

Jede Model-Datei benötigt `schema_version: "1"`, `kind: model`, eine eindeutige ID mit Präfix `model-` und `name`:

| Feld                    | Standard    | Zweck                                                            |
| ----------------------- | ----------- | ---------------------------------------------------------------- |
| `route`                 | Pflichtfeld | Anbieter und Modell-ID, etwa `openai-responses:gpt-5`            |
| `authentication`        | Pflichtfeld | Zur Route passende Quelle der Zugangsdaten                       |
| `settings`              | `{}`        | Anfrageparameter (Reasoning, `max_tokens`, `temperature` usw.)   |
| `model_configuration`   | `{}`        | Verbindungseinstellungen (`base_url`, `session_affinity_header`) |
| `model_characteristics` | `null`      | Lokales Kontextbudget sowie Regeln für Kompaktierung und Medien  |

Bei der Authentifizierung per API-Schlüssel verwendest du eine Umgebungsvariable oder einen gespeicherten Schlüssel (`a13n-harness-ui auth key set key-primary`):

```yaml
authentication:
  kind: api_key
  env: OPENAI_API_KEY # or credential_ref: key-primary
```

Abonnements verwenden `chatgpt_subscription`, `codex_subscription`, `grok_subscription` oder `copilot_subscription`. Für Codex und Grok ist `group` optional.

### Kontextbudget und Medientypen

Konfiguriere lokale Budgets und Medienfunktionen unter `model_characteristics`:

| Feld                                     | Standard      | Bedeutung                                                                                                                 |
| ---------------------------------------- | ------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `context_window_tokens`                  | `null`        | Lokales Kontextbudget für die Ausführung                                                                                  |
| `proactive_context_management_threshold` | `0.65`        | Anteil des Kontextfensters, ab dem nach Tool-Ergebnissen ein Hinweis erscheint. `null` schaltet die Hinweise ab.          |
| `compact_threshold`                      | `0.90`        | Anteil des Kontextfensters, ab dem die Kompaktierung auslöst                                                              |
| `capabilities`                           | `[]`          | Binäre Eingabetypen: `image_understanding`, `audio_understanding`, `video_understanding`, `document_understanding`        |
| `image_input`                            | Standardwerte | Bildgrenzen (`max_images`, `image_retention_ratio`, `max_image_bytes`, `support_gif`); `null` deaktiviert die Einstellung |
| `video_input.max_video_bytes`            | `10485760`    | Budget für Base64-kodierte Videos pro Video und pro Anfrage                                                               |
| `audio_input.max_audio_bytes`            | `10485760`    | Budget für Base64-kodiertes Audio pro Datei und pro Anfrage                                                               |

## Native Anfrageparameter und Verbindungseinstellungen

Öffne **Settings → Models → Prompt caching**, um den Instanzstandard und die Aufbewahrungsdauer getrennt für Anthropic und OpenAI festzulegen. Mit **Follow default** übernimmst du die Instanzeinstellung. Mit **Off** wird für diesen Anbieter keine Vorgabe ergänzt. Die entsprechende Konfiguration in `a13n-harness-ui.yaml` lautet:

```yaml
auto_prompt_cache:
  anthropic: 5m
  openai: 12h
```

Standard ist **Provider default** (`true`). Mit `auto_prompt_cache: false` werden für alle Models keine Vorgaben ergänzt. Anthropic umfasst Anthropic Messages und OpenRouter-Routen für Claude; OpenAI umfasst die OpenAI-APIs Responses und Chat Completions. Welche Aufbewahrungsdauer verfügbar ist, hängt vom Modell und der API ab.

Überschreibe die Instanzrichtlinie für ein Model unter **Model defaults → Prompt caching**. **Automatic** übernimmt sie, **Disabled** schreibt `cache: false`. Die Route bestimmt die verfügbaren Aufbewahrungsoptionen. Steht in YAML eine Richtlinie außerhalb dieser Optionen, zeigt der Editor **Custom** an. Der Wechsel auf einen anderen Modus ändert nur die Cache-Einstellungen des Models. Beim Anthropic-Block-Caching haben explizit gesetzte Blockwerte Vorrang. Der Anbieteradapter kann die Aufbewahrungsdauer eines früheren Breakpoints an die längere Dauer eines späteren anpassen.

Verwende `settings` für Anbieterparameter (`max_tokens`, `temperature`, `thinking`, `openai_reasoning_effort`, `anthropic_thinking`, `google_thinking_config`, `service_tier`, `openai_transport: websocket|http`, `extra_headers`, `extra_body`).

Öffne bei OpenAI- oder Codex-Verbindungen **Model defaults → Service speed**, um **Provider default** (lässt `openai_service_tier` und `service_tier` weg), **Standard** (`openai_service_tier: default`) oder **Fast - priority usage** (`openai_service_tier: priority`) zu wählen. Codex-Abonnementanfragen lassen ein `auto` auf oberster Ebene als Anbieterstandard weg. Explizite Stufen wie `default` und `priority` sowie direkte Überschreibungen von `extra_body.service_tier` bleiben erhalten.

Verwende `model_configuration.base_url` für eigene HTTP-Endpunkte mit API-Schlüssel oder Gateways, etwa `route: google-cloud:<model-id>` mit `base_url: https://gateway.example.com`. Abonnementrouten und natives `xai:` per gRPC akzeptieren keine eigene `base_url`.

## Abonnement-Anmeldung und API-Schlüssel

| Anbieter       | Anmeldebefehl                           | Hinweise                                                           |
| -------------- | --------------------------------------- | ------------------------------------------------------------------ |
| API-Schlüssel  | `a13n-harness-ui auth key set <key-id>` | Liegt im lokalen Schlüsselspeicher; Referenz über `credential_ref` |
| Codex / Grok   | `a13n-harness-ui login codex` / `grok`  | Browser-OAuth, unterstützt benannte Kontogruppen                   |
| ChatGPT        | `a13n-harness-ui login chatgpt`         | OAuth mit manuellem Einfügen der Callback-URL                      |
| GitHub Copilot | `a13n-harness-ui login copilot`         | Geräteautorisierung per öffentlicher Copilot-App-ID                |

Wenn Codex deine Autorisierung abgelehnt hat, wähle unter **Settings → Accounts → Subscription accounts** die Option **Sign in again**. Ist nur die Aktualisierung des Verbrauchs fehlgeschlagen, wähle **Retry refresh**. Die Karte zeigt, wann das gespeicherte Kontingent zuletzt abgerufen wurde.

Bei der Weiterleitung von Anfragen überspringt Harness UI Konten, die eine erneute Anmeldung erfordern. Wurde die Anmeldung aus einer CLI importiert, melde dich hier an, um eine eigene Harness-UI-Sitzung zu eröffnen. Die CLI-Anmeldung bleibt unverändert.

### GitHub-Copilot-Abonnement

Führe `a13n-harness-ui login copilot` aus, öffne die ausgegebene GitHub-Prüf-URL und gib den Gerätecode ein. Du musst keine eigene OAuth-App registrieren. Verwende `route: github-copilot:<model-id>` mit `authentication: {kind: copilot_subscription}`.

### Google-AI-Plan-Abonnement

Google beschränkt den [Ultra-Piloten](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) bis zum 9. Januar 2027 auf gelistete Apps ([Ankündigung](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)). Agent Foundation steht nicht auf der Liste. Wenn du Gemini in deiner eigenen App ohne Googles Freigabe nutzen möchtest, konfiguriere einen Gemini-API-Schlüssel. Siehe [Teilnahmeberechtigung, Kontingent und Referenzimplementierungen](../a13n-harness/model-authentication.md#google-ai-plan-subscription).

Öffne für eine genehmigte Integration **Settings → Accounts & keys → Subscription accounts**. Öffne das Google-AI-Plan-Konto, wähle **Configure** und speichere die genehmigten OAuth-Client-Zugangsdaten deiner App. Wähle **Connect account** und melde dich mit dem berechtigten persönlichen Ultra-Konto an. Auf einem entfernten Host verwendest du den manuellen Callback und fügst die vollständige Loopback-URL aus dem Browser ein. **Clear saved client** stellt das für die Bereitstellung konfigurierte Paar wieder her (`A13N_GOOGLE_AI_PLAN_CLIENT_ID` und `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Verbinde das Konto alle sieben Tage erneut oder sobald Google den Grant mit `invalid_grant` oder `invalid_dpop_proof` ablehnt.

Unter **Configure → Request headers** kannst du optional einen `User-Agent` setzen und einzelne Header hinzufügen, bearbeiten oder entfernen. Lass das Wertefeld eines bestehenden Headers leer, um den Wert beizubehalten. Wähle **Reset headers** und dann **Save**, um die Vorgaben der Bereitstellung wiederherzustellen. Gespeicherte Werte verbleiben im privaten Speicher des Hosts und werden nicht angezeigt. Änderungen an Headern lassen deine Anmeldung bestehen.

Das monatliche Kontingent gilt gemeinsam für berechtigte Apps und Modelle und ist von Antigravity getrennt. Es gelten Googles [Bedingungen für unbezahlte Dienste](https://aistudio.google.com/docs/terms#unpaid-services). Prompts, Codekontext, Tool-Aufrufe und Antworten können protokolliert und zur Verbesserung von Produkten und Modellen genutzt werden. Verwende keinen vertraulichen oder regulatorisch geschützten Code. Es gibt keinen automatischen Wechsel zu einem kostenpflichtigen Gemini-API-Schlüssel.

### Speicherorte für Konten

Zugangsdaten und Abonnementgruppen (`subscription_groups/*.yaml`) liegen im Zustandsverzeichnis von Harness UI (standardmäßig `~/.a13n-harness-ui/`) mit Dateiberechtigungen nur für den Eigentümer. Hinterlege keine API-Schlüssel oder OAuth-Tokens im Klartext in YAML-Dateien.

### Vorgaben für die Medienverarbeitung

Kann das aktive Model Bilder, Audio oder Video nicht nativ lesen, hinterlege unter **Settings → Models** oder mit `/model defaults` in der TUI Model-IDs als Ausweichoption. Die zugehörigen Einstellungen in `a13n-harness-ui.yaml` sind `media_understanding.image`, `.audio` und `.video`.
