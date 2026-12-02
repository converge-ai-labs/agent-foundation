import {
  ImageIcon,
  WaveformIcon,
  FilmStripIcon,
  FilePdfIcon,
  ArrowsOutSimpleIcon,
  YoutubeLogoIcon,
} from "@phosphor-icons/react";
import { Input, SettingsSection, Switch } from "a13n-ui";
import styles from "./models.module.css";
import { useTranslation } from "react-i18next";
import {
  declaredCapabilities,
  type Characteristics,
} from "./model-characteristics";
/** The inputs a Model can declare it reads, each with its mark. */
export const inputCapabilities = [
  { capability: declaredCapabilities[0], label: "Images", Icon: ImageIcon },
  { capability: declaredCapabilities[1], label: "Audio", Icon: WaveformIcon },
  {
    capability: declaredCapabilities[2],
    label: "Video files",
    Icon: FilmStripIcon,
  },
  {
    capability: declaredCapabilities[3],
    label: "PDF documents",
    Icon: FilePdfIcon,
  },
] as const;

/** Show declared facts, without making the reader re-enter catalog metadata. */
export function ModelCapabilitySummary({ value }: { value: Characteristics }) {
  const { t, i18n } = useTranslation();
  return (
    <div className={styles.capabilitySummary} aria-label={t("Capabilities")}>
      {inputCapabilities.map(({ capability, label, Icon }) => {
        if (!value.capabilities?.includes(capability)) return null;
        return (
          <span key={capability}>
            <Icon size={15} aria-hidden="true" />
            {t(label)}
          </span>
        );
      })}
      {value.context_window_tokens != null && (
        <span>
          <ArrowsOutSimpleIcon size={15} aria-hidden="true" />
          {t("{{tokens}} token context", {
            tokens: new Intl.NumberFormat(i18n.resolvedLanguage, {
              notation: "compact",
              maximumFractionDigits: 1,
            }).format(value.context_window_tokens),
          })}
        </span>
      )}
    </div>
  );
}

/** What agents may rely on: switches edit metadata, not provider capabilities. */
export function ModelInformation({
  value,
  onChange,
}: {
  value: Characteristics;
  onChange: (value: Characteristics) => void;
}) {
  const { t } = useTranslation();
  return (
    <SettingsSection
      title={t("Capabilities")}
      description={t(
        "Declare the inputs this model supports and its context limit.",
      )}
      variant="plain"
    >
      <div className={styles.capabilityGrid}>
        {inputCapabilities.map(({ capability, label, Icon }) => (
          <div key={capability} className={styles.capabilityItem}>
            <span>
              <Icon size={16} aria-hidden="true" />
              {t(label)}
            </span>
            <Switch
              aria-label={t(label)}
              checked={value.capabilities?.includes(capability) ?? false}
              onCheckedChange={(enabled) =>
                onChange({
                  ...value,
                  capabilities: enabled
                    ? [...(value.capabilities ?? []), capability]
                    : value.capabilities?.filter((item) => item !== capability),
                })
              }
            />
          </div>
        ))}
        <div className={styles.capabilityItem}>
          <span>
            <YoutubeLogoIcon size={16} aria-hidden="true" />
            {t("YouTube URLs")}
          </span>
          <Switch
            aria-label={t("YouTube URLs")}
            checked={value.url_input?.video?.includes("youtube") ?? false}
            onCheckedChange={(enabled) =>
              onChange({
                ...value,
                url_input: {
                  ...value.url_input,
                  video: enabled ? ["youtube"] : [],
                },
              })
            }
          />
        </div>
        <div className={styles.capabilityItem}>
          <div className={styles.contextLabel}>
            <span>{t("Context window")}</span>
            <small>{t("Tokens")}</small>
          </div>
          <Input
            className={styles.contextInput}
            type="number"
            min={1}
            step={1}
            aria-label={t("Context window")}
            placeholder={t("Unknown")}
            value={value.context_window_tokens ?? ""}
            onChange={(event) =>
              onChange({
                ...value,
                context_window_tokens:
                  event.target.value === "" ? null : Number(event.target.value),
              })
            }
          />
        </div>
      </div>
    </SettingsSection>
  );
}
