import { LanguageChoice } from "../i18n/language";
import { useId } from "react";
import { Button, UnitInput } from "a13n-ui";
import {
  BUILTIN_THEMES,
  themeText,
  type ThemeEntry,
  type ThemeRef,
  type ThemeSelection,
} from "a13n-ui/themes";
import {
  ArrowCounterClockwise,
  ChatCircle,
  FolderSimple,
} from "@phosphor-icons/react";
import { useAppSkin } from "../app-plugins/skins";
import { useAppearance } from "../appearance/react";
import {
  regions,
  sizeRules,
  type SizeRegion,
  type TerminalThemeSelection,
} from "../appearance/model";
import { useTranslation } from "../i18n";
import {
  SettingsChoice,
  SettingsDisclosure,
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
  const {
    appearance,
    resolved,
    terminalDark,
    terminalSkin,
    store,
    saveFailed,
  } = useAppearance();
  const { skins, defaultRef, bypassActive, clearBypass } = useAppSkin();
  const allThemes: readonly ThemeEntry[] =
    skins.length > 0 ? skins : BUILTIN_THEMES;
  const pluginApps = new Set(
    allThemes.filter((item) => item.appId !== "core").map((item) => item.appId),
  );
  const multiApp = pluginApps.size > 1;
  const formatLabel = (entry: ThemeEntry) => {
    const base = themeText(entry.label, language);
    return entry.appId !== "core" && multiApp
      ? `${base} (${entry.appName})`
      : base;
  };

  const hasServerDefault = defaultRef !== "core";
  const defaultEntry = allThemes.find((item) => item.ref === defaultRef);
  const serverDefaultName =
    defaultRef === "system"
      ? t("Follow system")
      : defaultEntry
        ? formatLabel(defaultEntry)
        : undefined;

  const themeOptions = [
    ...(hasServerDefault
      ? [
          {
            value: "default",
            label: serverDefaultName
              ? t("Server default ({{name}})", { name: serverDefaultName })
              : t("Server default"),
          },
        ]
      : []),
    { value: "system", label: t("Follow system") },
    ...allThemes.map((entry) => ({
      value: entry.ref,
      label: formatLabel(entry),
    })),
  ];

  const selectedThemeValue =
    appearance.theme === "default" && !hasServerDefault
      ? "core:light"
      : appearance.theme;
  if (!themeOptions.some((option) => option.value === selectedThemeValue)) {
    themeOptions.push({
      value: selectedThemeValue,
      label: t("{{app}} (unavailable)", { app: selectedThemeValue }),
    });
  }

  const lightPairOptions = allThemes
    .filter(
      (entry) => entry.appearance === "light" || entry.appearance === "both",
    )
    .map((entry) => ({ value: entry.ref, label: formatLabel(entry) }));
  if (
    !lightPairOptions.some(
      (option) => option.value === appearance.systemLightTheme,
    )
  ) {
    lightPairOptions.push({
      value: appearance.systemLightTheme,
      label: t("{{app}} (unavailable)", { app: appearance.systemLightTheme }),
    });
  }

  const darkPairOptions = allThemes
    .filter(
      (entry) => entry.appearance === "dark" || entry.appearance === "both",
    )
    .map((entry) => ({ value: entry.ref, label: formatLabel(entry) }));
  if (
    !darkPairOptions.some(
      (option) => option.value === appearance.systemDarkTheme,
    )
  ) {
    darkPairOptions.push({
      value: appearance.systemDarkTheme,
      label: t("{{app}} (unavailable)", { app: appearance.systemDarkTheme }),
    });
  }

  const terminalThemeOptions = [
    { value: "system", label: t("Follow theme") },
    ...BUILTIN_THEMES.map((entry) => ({
      value: entry.ref,
      label: themeText(entry.label, language),
    })),
  ];
  if (
    !terminalThemeOptions.some(
      (option) => option.value === appearance.terminalTheme,
    )
  ) {
    terminalThemeOptions.push({
      value: appearance.terminalTheme,
      label: t("{{app}} (unavailable)", { app: appearance.terminalTheme }),
    });
  }

  const activeEntry = resolved.entry;
  const themeDescription = bypassActive
    ? t("Custom theme is bypassed via URL (?theme=core).")
    : activeEntry.description
      ? themeText(activeEntry.description, language)
      : undefined;

  return (
    <div className={styles.page}>
      <SettingsSection title={t("Appearance")}>
        <LanguageChoice settingsRow />
        <SettingsChoice
          label={t("Theme")}
          description={
            activeEntry.preview.length ? (
              <span className={styles.skinMeta}>
                {themeDescription && <span>{themeDescription}</span>}
                <span className={styles.swatches} aria-hidden="true">
                  {activeEntry.preview.map((color, index) => (
                    <span
                      key={`${color}-${index}`}
                      className={styles.swatch}
                      style={{ backgroundColor: color }}
                    />
                  ))}
                </span>
              </span>
            ) : (
              themeDescription
            )
          }
          value={selectedThemeValue}
          onValueChange={(value) => {
            clearBypass();
            store.setTheme(value as ThemeSelection);
          }}
          options={themeOptions}
        />
        {resolved.followingSystem && !bypassActive && (
          <>
            <SettingsChoice
              label={t("Light theme")}
              value={appearance.systemLightTheme}
              onValueChange={(value) => {
                clearBypass();
                store.setSystemLightTheme(value as ThemeRef);
              }}
              options={lightPairOptions}
            />
            <SettingsChoice
              label={t("Dark theme")}
              value={appearance.systemDarkTheme}
              onValueChange={(value) => {
                clearBypass();
                store.setSystemDarkTheme(value as ThemeRef);
              }}
              options={darkPairOptions}
            />
          </>
        )}
        <SettingsDisclosure
          label={t("Typography & terminal")}
          customized={
            appearance.terminalTheme !== "system" ||
            regions.some(
              (region) =>
                appearance.sizes[region] !== sizeRules[region].default,
            )
          }
        >
          <SettingsChoice
            label={t("Terminal theme")}
            value={appearance.terminalTheme}
            onValueChange={(value) =>
              store.setTerminalTheme(value as TerminalThemeSelection)
            }
            options={terminalThemeOptions}
          />
          {regions.map((region) => (
            <SizeControl key={region} region={region} />
          ))}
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
                  <p>
                    {t("Read, write and explore at a size that feels right.")}
                  </p>
                  <pre>
                    <code>{'const greeting = "Hello, 世界";'}</code>
                  </pre>
                </div>
                <div
                  className={styles.previewTerminal}
                  data-terminal-theme={terminalDark ? "dark" : "light"}
                  data-terminal-skin={terminalSkin ?? undefined}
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
            <Button
              variant="outline"
              onClick={() => {
                clearBypass();
                store.reset();
              }}
            >
              {t("Reset appearance")}
            </Button>
          </div>
        </SettingsDisclosure>
      </SettingsSection>
      {saveFailed && (
        <p role="status" className={styles.saveError}>
          {t(
            "Couldn't save appearance in this browser. Changes apply to this page only.",
          )}
        </p>
      )}
    </div>
  );
}
