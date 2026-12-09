import { useId } from "react";
import { Button, UnitInput } from "a13n-ui";
import {
  ArrowCounterClockwise,
  ChatCircle,
  FolderSimple,
} from "@phosphor-icons/react";
import { appText } from "../app-plugins/contract";
import { useAppSkin } from "../app-plugins/skins";
import { useAppearance } from "../appearance/react";
import {
  regions,
  sizeRules,
  type SizeRegion,
  type SkinSelection,
  type Theme,
} from "../appearance/model";
import { useTranslation } from "../i18n";
import {
  SettingsChoice,
  SettingsRow,
  SettingsSection,
} from "../shell/settings";
import markdown from "../conversations/markdown.module.css";
import navigation from "../shell/navigation-row.module.css";
import styles from "./appearance.module.css";
import { useQuantityCopy } from "./quantity-input";

const labels: Record<SizeRegion, string> = {
  navigation: "Navigation",
  interface: "Interface",
  conversation: "Conversation",
  composer: "Composer",
  code: "Code",
  terminal: "Terminal",
};
const descriptions: Record<SizeRegion, string> = {
  navigation: "Projects, chats and settings navigation",
  interface: "Menus, buttons, forms and tool labels",
  conversation: "Messages, thoughts and Markdown tables",
  composer: "Message input text",
  code: "Code blocks, source editors, diffs and logs",
  terminal: "Terminal text and grid",
};
function SizeControl({ region }: { region: SizeRegion }) {
  const { t } = useTranslation();
  const { appearance, store } = useAppearance();
  const value = appearance.sizes[region];
  const rule = sizeRules[region];
  const id = useId();
  const { messages, locale } = useQuantityCopy();
  return (
    <SettingsRow
      label={t(labels[region])}
      description={t(descriptions[region])}
      controlId={id}
      className={styles.sizeRow}
    >
      <div className={styles.sizeControl}>
        <UnitInput
          id={id}
          label={t(labels[region])}
          aria-describedby={`${id}-description`}
          inputMode="numeric"
          suffix="px"
          min={rule.min}
          max={rule.max}
          step={1}
          value={value}
          messages={messages}
          locale={locale}
          required
          validValuesOnly
          revertInvalidOnExit
          onValueChange={(size) => {
            if (size !== undefined) store.setSize(region, size);
          }}
        />
        <Button
          variant="ghost"
          size="icon"
          aria-label={t("Reset {{region}} font size", {
            region: t(labels[region]),
          })}
          disabled={value === rule.default}
          onClick={() => store.setSize(region, rule.default)}
        >
          <ArrowCounterClockwise size={16} />
        </Button>
      </div>
    </SettingsRow>
  );
}
export function AppearanceSettings() {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? "en";
  const { appearance, dark, darkLocked, terminalDark, store, saveFailed } =
    useAppearance();
  const { activeSkin, skins, defaultRef, bypassActive, clearBypass } =
    useAppSkin();
  const pluginApps = new Set(
    skins.filter((skin) => skin.appId !== "core").map((skin) => skin.appId),
  );
  const multiApp = pluginApps.size > 1;
  const defaultSkin = skins.find((skin) => skin.ref === defaultRef);
  const skinLabel = (skin: (typeof skins)[number]) => {
    const base = appText(skin.theme.label, language);
    return skin.appId !== "core" && multiApp
      ? `${base} (${skin.appName})`
      : base;
  };
  const showSkinRow =
    skins.length > 0 || appearance.skin !== "default" || bypassActive;
  const skinOptions = [
    ...(defaultRef !== "core"
      ? [
          {
            value: "default",
            label: defaultSkin
              ? t("Server default ({{name}})", { name: skinLabel(defaultSkin) })
              : t("Server default"),
          },
        ]
      : []),
    { value: "core", label: t("Built-in") },
    ...skins.map((skin) => ({ value: skin.ref, label: skinLabel(skin) })),
  ];
  const selectedSkinValue =
    appearance.skin === "default" && defaultRef === "core"
      ? "core"
      : appearance.skin;
  if (!skinOptions.some((option) => option.value === selectedSkinValue)) {
    skinOptions.push({
      value: selectedSkinValue,
      label: t("{{app}} (unavailable)", { app: selectedSkinValue }),
    });
  }
  const activeEntry = activeSkin
    ? skins.find((skin) => skin.ref === activeSkin.ref)
    : undefined;
  const skinDescription = bypassActive
    ? t("Custom skin is bypassed via URL (?skin=core).")
    : activeEntry?.theme.description
      ? appText(activeEntry.theme.description, language)
      : undefined;
  const colorThemeDescription = darkLocked
    ? dark
      ? t("Locked to Dark by the active skin.")
      : t("Locked to Light by the active skin.")
    : undefined;
  return (
    <div className={styles.page}>
      <SettingsSection title={t("Theme")}>
        {showSkinRow && (
          <SettingsChoice
            label={t("Skin")}
            description={
              activeEntry?.theme.preview?.length ? (
                <span className={styles.skinMeta}>
                  {skinDescription && <span>{skinDescription}</span>}
                  <span className={styles.swatches} aria-hidden="true">
                    {activeEntry.theme.preview.map((color, index) => (
                      <span
                        key={`${color}-${index}`}
                        className={styles.swatch}
                        style={{ backgroundColor: color }}
                      />
                    ))}
                  </span>
                </span>
              ) : (
                skinDescription
              )
            }
            value={selectedSkinValue}
            onValueChange={(value) => {
              clearBypass();
              store.setSkin(
                (defaultRef === "core" && value === "core"
                  ? "default"
                  : value) as SkinSelection,
              );
            }}
            options={skinOptions}
          />
        )}
        <SettingsChoice
          label={t("Color theme")}
          description={colorThemeDescription}
          disabled={darkLocked}
          value={darkLocked ? (dark ? "dark" : "light") : appearance.theme}
          onValueChange={(value) => store.setTheme(value as Theme)}
          options={[
            { value: "light", label: t("Light") },
            { value: "dark", label: t("Dark") },
            { value: "system", label: t("System") },
          ]}
        />
        <SettingsChoice
          label={t("Terminal theme")}
          value={appearance.terminalTheme}
          onValueChange={(value) => store.setTerminalTheme(value as Theme)}
          options={[
            { value: "system", label: t("Follow theme") },
            { value: "light", label: t("Light") },
            { value: "dark", label: t("Dark") },
          ]}
        />
      </SettingsSection>
      <SettingsSection
        title={t("Text sizes")}
        description={t(
          "Adjust each area independently. System fonts stay unchanged.",
        )}
      >
        {regions.map((region) => (
          <SizeControl key={region} region={region} />
        ))}
      </SettingsSection>
      {saveFailed && (
        <p role="status" className={styles.saveError}>
          {t(
            "Couldn't save appearance in this browser. Changes apply to this page only.",
          )}
        </p>
      )}
      <section
        aria-label={t("Appearance preview")}
        className={styles.previewSection}
      >
        <h2>{t("Preview")}</h2>
        <div className={styles.preview}>
          <div className={styles.previewNav}>
            <div className={navigation.row}>
              <FolderSimple size={16} />
              {t("My project")}
            </div>
            <div className={`${navigation.row} ${styles.selected}`}>
              <ChatCircle size={16} />
              {t("A new idea")}
            </div>
          </div>
          <div className={styles.previewBody}>
            <div className={markdown.markdown}>
              <h3>{t("Make room for your ideas")}</h3>
              <p>{t("Read, write and explore at a size that feels right.")}</p>
              <pre>
                <code>{'const greeting = "Hello, 世界";'}</code>
              </pre>
            </div>
            <div
              className={styles.previewTerminal}
              data-terminal-theme={terminalDark ? "dark" : "light"}
            >
              <span aria-hidden="true">$ </span>echo "Hello, 世界"
            </div>
            <div className={styles.previewComposer}>
              {t("What would you like to work on?")}
            </div>
            <div className={styles.previewMetadata}>
              {t("Ready when you are")}
            </div>
          </div>
        </div>
      </section>
      <div>
        <Button variant="outline" onClick={store.reset}>
          {t("Reset appearance")}
        </Button>
      </div>
    </div>
  );
}
