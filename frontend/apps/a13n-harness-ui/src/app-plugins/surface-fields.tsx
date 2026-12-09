import { BUILTIN_THEMES, themeText } from "a13n-ui/themes";
import { useTranslation } from "../i18n";
import { readDocument, updateDocument } from "../configuration/documents";
import { SettingsChoice, SettingsSection } from "../shell/settings";
import { appText } from "./contract";
import { useAppRegistry } from "./registry";
import styles from "./settings.module.css";

export function AppSurfaceFields({
  source,
  onChange,
}: {
  source: string;
  onChange(source: string): void;
}) {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? "en";
  const { inventory } = useAppRegistry();
  const document = readDocument(source);
  return (
    <SettingsSection title={t("Exclusive surfaces")} variant="grouped">
      {(
        [
          ["home", t("Home")],
          ["notification_presenter", t("Notification presenter")],
          ["notification_urgent", t("Urgent alerts")],
          ["theme", t("Default theme")],
        ] as const
      ).map(([surface, label]) => {
        const path = ["app_plugins", "surfaces", surface];
        const selected = document?.getIn(path);
        const urgent = surface === "notification_urgent";
        const isTheme = surface === "theme";
        const options = [{ value: "core", label: t("Built-in") }];
        if (urgent)
          options.push({ value: "presenter", label: t("App presenter") });
        else if (isTheme) {
          options.push({ value: "system", label: t("Follow system") });
          for (const builtin of BUILTIN_THEMES)
            options.push({
              value: builtin.ref,
              label: themeText(builtin.label, language),
            });
          for (const app of inventory?.apps ?? [])
            if (app.enabled)
              for (const theme of app.themes ?? [])
                options.push({
                  value: `${app.app_id}:${theme.id}`,
                  label: `${appText(theme.label, language)} (${app.name})`,
                });
        } else {
          options.unshift({ value: "", label: t("Automatic") });
          for (const app of inventory?.apps ?? [])
            if (app.surfaces?.includes(surface))
              options.push({ value: app.app_id, label: app.name });
        }
        if (
          typeof selected === "string" &&
          !options.some(({ value }) => value === selected)
        )
          options.push({
            value: selected,
            label: t("{{app}} (unavailable)", { app: selected }),
          });
        const active = inventory?.surfaces[surface];
        const activeThemeOption = isTheme
          ? options.find(({ value }) => value === active)?.label
          : undefined;
        const activeName =
          active === "core"
            ? t("Built-in")
            : active === "presenter"
              ? t("App presenter")
              : (activeThemeOption ??
                inventory?.apps.find(({ app_id }) => app_id === active)?.name ??
                active);
        return (
          <SettingsChoice
            key={surface}
            label={label}
            options={options}
            value={
              typeof selected === "string"
                ? selected
                : urgent || isTheme
                  ? "core"
                  : ""
            }
            description={
              activeName
                ? t("Currently active: {{name}}", { name: activeName })
                : undefined
            }
            onValueChange={(value) =>
              onChange(
                updateDocument(
                  source,
                  path,
                  isTheme && value === "core" ? undefined : value || undefined,
                ),
              )
            }
          />
        );
      })}
      <p className={styles.surfaceNote}>
        {t(
          "Home and presenter changes apply after restarting WebUI. Urgent alert routing and default theme update while WebUI is running.",
        )}
      </p>
    </SettingsSection>
  );
}
