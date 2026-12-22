import { UnitInput } from "a13n-ui";
import { useTranslation } from "../i18n";
import {
  SettingsDisclosure,
  SettingsRow,
  SettingsSection,
  SettingsToggle,
} from "../shell/settings";
import type { Schema } from "../transport/client";
import { OptionFields } from "./option-fields";
import { ByteField, useQuantityCopy } from "./quantity-input";
import { promptCacheKeys } from "./prompt-cache";

type Recipe = Schema<"ModelRecipe">;
const reserved = new Set([
  "max_tokens",
  "temperature",
  "extra_headers",
  "extra_body",
  "openai_transport",
  "openai_service_tier",
  "openai_reasoning_mode",
  "service_tier",
  ...promptCacheKeys,
]);
function mapping(value: unknown) {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}
export function ModelAdvanced({
  value,
  update,
  defaults,
}: {
  value: Recipe;
  update: (patch: Partial<Recipe>) => void;
  defaults?: Schema<"ModelCharacteristics">;
}) {
  const { t } = useTranslation();
  const copy = useQuantityCopy();
  const policy = value.model_characteristics ?? {};
  const settings = value.settings ?? {};
  const capabilities = policy.capabilities ?? defaults?.capabilities ?? [];
  const videos = (policy.url_input ?? defaults?.url_input)?.video ?? [];
  const setPolicy = (patch: Schema<"ModelCharacteristics">) =>
    update({ model_characteristics: { ...policy, ...patch } });
  const set = (key: string, v: unknown) => {
    const next = { ...settings };
    if (v === undefined) delete next[key];
    else next[key] = v;
    update({ settings: next });
  };
  const custom = Object.fromEntries(
    Object.entries(settings).filter(([key]) => !reserved.has(key)),
  );
  const media = [
    ["image_understanding", t("Image input")],
    ["video_understanding", t("Video input")],
    ["audio_understanding", t("Audio input")],
    ["document_understanding", t("Document input")],
  ] as const;
  const customized =
    !!Object.keys(custom).length ||
    ["temperature", "max_tokens", "extra_headers", "extra_body"].some(
      (k) => settings[k] != null,
    ) ||
    media.some(
      ([key]) =>
        capabilities.includes(key) !==
        (defaults?.capabilities ?? []).includes(key),
    ) ||
    videos.includes("youtube") !==
      (defaults?.url_input?.video ?? []).includes("youtube") ||
    policy.image_input === null ||
    (policy.image_input?.max_image_bytes ?? 5242880) !== 5242880 ||
    (policy.video_input?.max_video_bytes ?? 10485760) !== 10485760 ||
    (policy.audio_input?.max_audio_bytes ?? 10485760) !== 10485760;
  return (
    <SettingsSection>
      <SettingsDisclosure label={t("Advanced")} customized={customized}>
        <SettingsSection title={t("Media inputs")}>
          {media.map(([key, label]) => (
            <SettingsToggle
              key={key}
              label={label}
              checked={capabilities.includes(key)}
              onCheckedChange={(enabled) =>
                setPolicy({
                  capabilities: enabled
                    ? [...capabilities, key]
                    : capabilities.filter((c) => c !== key),
                })
              }
            />
          ))}
          <SettingsToggle
            label={t("YouTube URLs")}
            checked={videos.includes("youtube")}
            onCheckedChange={(enabled) =>
              setPolicy({ url_input: { video: enabled ? ["youtube"] : [] } })
            }
          />
          <SettingsToggle
            label={t("Prepare images")}
            checked={policy.image_input !== null}
            onCheckedChange={(enabled) =>
              setPolicy({ image_input: enabled ? {} : null })
            }
          />
          {policy.image_input !== null && (
            <ByteField
              label={t("Image size limit")}
              min={0}
              value={policy.image_input?.max_image_bytes ?? 5242880}
              onChange={(v) =>
                setPolicy({
                  image_input: { ...policy.image_input, max_image_bytes: v },
                })
              }
            />
          )}
          <ByteField
            label={t("Video size limit")}
            value={policy.video_input?.max_video_bytes ?? 10485760}
            onChange={(v) => setPolicy({ video_input: { max_video_bytes: v } })}
          />
          <ByteField
            label={t("Audio size limit")}
            value={policy.audio_input?.max_audio_bytes ?? 10485760}
            onChange={(v) => setPolicy({ audio_input: { max_audio_bytes: v } })}
          />
        </SettingsSection>
        <SettingsSection title={t("Inference")}>
          <SettingsRow label={t("Temperature")}>
            <UnitInput
              className="w-32 max-w-full"
              {...copy}
              label={t("Temperature")}
              allowFloat
              validValuesOnly
              value={
                typeof settings.temperature === "number"
                  ? settings.temperature
                  : undefined
              }
              onValueChange={(v) => set("temperature", v)}
            />
          </SettingsRow>
          <SettingsRow label={t("Maximum tokens")}>
            <UnitInput
              className="w-32 max-w-full"
              {...copy}
              label={t("Maximum tokens")}
              min={1}
              step={1}
              validValuesOnly
              value={
                typeof settings.max_tokens === "number"
                  ? settings.max_tokens
                  : undefined
              }
              onValueChange={(v) => set("max_tokens", v)}
            />
          </SettingsRow>
          <OptionFields
            label={t("Extra headers")}
            kind="string"
            values={mapping(settings.extra_headers)}
            onChange={(v) =>
              set("extra_headers", Object.keys(v).length ? v : undefined)
            }
          />
          <OptionFields
            label={t("Extra body")}
            values={mapping(settings.extra_body)}
            onChange={(v) =>
              set("extra_body", Object.keys(v).length ? v : undefined)
            }
          />
          <OptionFields
            label={t("Custom settings")}
            values={custom}
            onChange={(v) =>
              update({
                settings: {
                  ...Object.fromEntries(
                    Object.entries(settings).filter(([key]) =>
                      reserved.has(key),
                    ),
                  ),
                  ...v,
                },
              })
            }
          />
        </SettingsSection>
      </SettingsDisclosure>
    </SettingsSection>
  );
}
