import { useTranslation } from "react-i18next";
import { SettingsChoice, SettingsSection } from "../shell/settings";
import { editAutoPromptCache, readAutoPromptCacheSource } from "./prompt-cache";

export function PromptCachingFields({
  source,
  onChange,
}: {
  source: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation();
  const cache = readAutoPromptCacheSource(source);
  const retentionLabels = {
    "5m": t("5 min"),
    "30m": t("30 min"),
    "1h": t("1 hour"),
    "12h": t("12 hours"),
  };
  const defaultOptions = [
    { value: "provider", label: t("Provider default") },
    { value: "off", label: t("Off") },
  ];
  const cacheValue = (value: boolean | string | null) =>
    value === null
      ? "inherit"
      : value === true
        ? "provider"
        : value === false
          ? "off"
          : value;
  const longDefault = cache.default === "1h" || cache.default === "12h";
  const inheritedAnthropic =
    cache.default === false
      ? t("Off")
      : retentionLabels[longDefault ? "1h" : "5m"];
  const inheritedOpenAI =
    cache.default === false
      ? t("Off")
      : retentionLabels[cache.default === "12h" ? "12h" : "30m"];

  return (
    <SettingsSection title={t("Prompt caching")}>
      <SettingsChoice
        label={t("Default for supported models")}
        value={cacheValue(cache.default)}
        options={
          typeof cache.default === "string"
            ? [
                ...defaultOptions,
                {
                  value: cache.default,
                  label: retentionLabels[cache.default],
                },
              ]
            : defaultOptions
        }
        onValueChange={(mode) => {
          if (mode === "provider" || mode === "off")
            onChange(
              editAutoPromptCache(source, {
                slot: "default",
                value: mode === "provider",
              }),
            );
        }}
      />
      <SettingsChoice
        label={t("Anthropic")}
        description={t("Anthropic API and OpenRouter Claude routes.")}
        value={cacheValue(cache.anthropic)}
        options={[
          {
            value: "inherit",
            label: t("Follow default ({{retention}})", {
              retention: inheritedAnthropic,
            }),
          },
          { value: "5m", label: retentionLabels["5m"] },
          { value: "1h", label: retentionLabels["1h"] },
          { value: "off", label: t("Off") },
          ...(cache.anthropic === true ? defaultOptions.slice(0, 1) : []),
        ]}
        onValueChange={(mode) => {
          if (
            mode === "inherit" ||
            mode === "off" ||
            mode === "5m" ||
            mode === "1h"
          ) {
            onChange(
              editAutoPromptCache(source, {
                slot: "anthropic",
                value:
                  mode === "inherit" ? null : mode === "off" ? false : mode,
              }),
            );
          }
        }}
      />
      <SettingsChoice
        label={t("OpenAI")}
        description={t("OpenAI API models with explicit caching.")}
        value={cacheValue(cache.openai)}
        options={[
          {
            value: "inherit",
            label: t("Follow default ({{retention}})", {
              retention: inheritedOpenAI,
            }),
          },
          { value: "30m", label: retentionLabels["30m"] },
          { value: "12h", label: retentionLabels["12h"] },
          { value: "off", label: t("Off") },
          ...(cache.openai === true ? defaultOptions.slice(0, 1) : []),
        ]}
        onValueChange={(mode) => {
          if (
            mode === "inherit" ||
            mode === "off" ||
            mode === "30m" ||
            mode === "12h"
          ) {
            onChange(
              editAutoPromptCache(source, {
                slot: "openai",
                value:
                  mode === "inherit" ? null : mode === "off" ? false : mode,
              }),
            );
          }
        }}
      />
    </SettingsSection>
  );
}
