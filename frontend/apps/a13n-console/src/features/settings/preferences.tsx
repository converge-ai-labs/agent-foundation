import { ChoiceField, SettingsRow, SettingsSection } from "a13n-ui";
import {
  themeText,
  type ThemeEntry,
  type ThemeRef,
  type ThemeSelection,
} from "a13n-ui/themes";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  readLanguagePreference,
  resolveLanguage,
  saveLanguage,
} from "../../i18n/preferences";
import { useAppearance } from "../../layout/appearance";
import styles from "./settings.module.css";

export function Preferences() {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? "en";
  const {
    theme,
    setTheme,
    systemLight,
    setSystemLight,
    systemDark,
    setSystemDark,
    resolved,
    themes,
    defaultRef,
    bypassActive,
    clearBypass,
  } = useAppearance();

  const pluginApps = new Set(
    themes.filter((item) => item.appId !== "core").map((item) => item.appId),
  );
  const multiApp = pluginApps.size > 1;
  const formatLabel = (entry: ThemeEntry) => {
    const base = themeText(entry.label, language);
    return entry.appId !== "core" && multiApp
      ? `${base} (${entry.appName})`
      : base;
  };

  const hasOrgDefault = !!defaultRef && defaultRef !== "core";
  const defaultEntry = themes.find((item) => item.ref === defaultRef);
  const orgDefaultName =
    defaultRef === "system"
      ? t("Follow system")
      : defaultEntry
        ? formatLabel(defaultEntry)
        : undefined;

  const themeOptions = [
    ...(hasOrgDefault
      ? [
          {
            value: "default",
            label: orgDefaultName
              ? t("Organization default ({{name}})", { name: orgDefaultName })
              : t("Organization default"),
          },
        ]
      : []),
    { value: "system", label: t("Follow system") },
    ...themes.map((entry) => ({
      value: entry.ref,
      label: formatLabel(entry),
    })),
  ];

  const selectedValue =
    theme === "default" && !hasOrgDefault ? "system" : theme;
  if (!themeOptions.some((option) => option.value === selectedValue)) {
    themeOptions.push({
      value: selectedValue,
      label: t("{{app}} (unavailable)", { app: selectedValue }),
    });
  }

  const lightPairOptions = themes
    .filter(
      (entry) => entry.appearance === "light" || entry.appearance === "both",
    )
    .map((entry) => ({ value: entry.ref, label: formatLabel(entry) }));
  if (!lightPairOptions.some((option) => option.value === systemLight)) {
    lightPairOptions.push({
      value: systemLight,
      label: t("{{app}} (unavailable)", { app: systemLight }),
    });
  }

  const darkPairOptions = themes
    .filter(
      (entry) => entry.appearance === "dark" || entry.appearance === "both",
    )
    .map((entry) => ({ value: entry.ref, label: formatLabel(entry) }));
  if (!darkPairOptions.some((option) => option.value === systemDark)) {
    darkPairOptions.push({
      value: systemDark,
      label: t("{{app}} (unavailable)", { app: systemDark }),
    });
  }

  const activeEntry = resolved.entry;
  const descriptionText = bypassActive
    ? t("Custom theme is bypassed via URL (?theme=core).")
    : activeEntry.description
      ? themeText(activeEntry.description, language)
      : undefined;

  return (
    <div className={styles.sections}>
      <SettingsSection variant="outlined" title={t("Appearance")}>
        <SettingsRow
          label={t("Theme")}
          description={
            activeEntry.preview.length ? (
              <span className={styles.themeMeta}>
                {descriptionText && <span>{descriptionText}</span>}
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
              descriptionText
            )
          }
        >
          <ChoiceField
            className="w-auto min-w-0"
            label={t("Theme")}
            hideLabel
            value={selectedValue}
            onValueChange={(value) => {
              clearBypass();
              setTheme(value as ThemeSelection);
            }}
            options={themeOptions}
          />
        </SettingsRow>
        {resolved.followingSystem && !bypassActive && (
          <>
            <SettingsRow
              label={t("Light theme")}
              description={t("Used when your system is in light mode.")}
            >
              <ChoiceField
                className="w-auto min-w-0"
                label={t("Light theme")}
                hideLabel
                value={systemLight}
                onValueChange={(value) => {
                  clearBypass();
                  setSystemLight(value as ThemeRef);
                }}
                options={lightPairOptions}
              />
            </SettingsRow>
            <SettingsRow
              label={t("Dark theme")}
              description={t("Used when your system is in dark mode.")}
            >
              <ChoiceField
                className="w-auto min-w-0"
                label={t("Dark theme")}
                hideLabel
                value={systemDark}
                onValueChange={(value) => {
                  clearBypass();
                  setSystemDark(value as ThemeRef);
                }}
                options={darkPairOptions}
              />
            </SettingsRow>
          </>
        )}
      </SettingsSection>
      <p className={styles.note}>
        {t("Preferences are saved automatically in this browser.")}
      </p>
    </div>
  );
}

export function LanguageSettings() {
  const { t, i18n } = useTranslation();
  const [language, setLanguage] = useState(readLanguagePreference);
  const changeLanguage = (value: string) => {
    if (
      value !== "system" &&
      value !== "en" &&
      value !== "zh-CN" &&
      value !== "hi"
    )
      return;
    setLanguage(value);
    saveLanguage(value);
    void i18n.changeLanguage(resolveLanguage(value));
  };
  return (
    <div className={styles.sections}>
      <SettingsSection variant="outlined">
        <SettingsRow label={t("Display language")}>
          <ChoiceField
            className="w-auto min-w-0"
            placeholder={t("Language")}
            value={language}
            onValueChange={changeLanguage}
            label={t("Display language")}
            hideLabel
            options={[
              { value: "system", label: t("System") },
              { value: "en", label: "English" },
              { value: "zh-CN", label: "简体中文" },
              { value: "hi", label: "हिन्दी" },
            ]}
          />
        </SettingsRow>
      </SettingsSection>
      <p className={styles.note}>
        {t("Preferences are saved automatically in this browser.")}
      </p>
    </div>
  );
}
