import { useTranslation } from "../i18n";
import { readDocument, updateDocument } from "../configuration/documents";
import { SettingsChoice, SettingsSection } from "../shell/settings";
import { useAppRegistry } from "./registry";
import styles from "./settings.module.css";

export function AppSurfaceFields({
  source,
  onChange,
}: {
  source: string;
  onChange(source: string): void;
}) {
  const { t } = useTranslation();
  const { inventory } = useAppRegistry();
  const document = readDocument(source);
  return (
    <SettingsSection title={t("Exclusive surfaces")} variant="grouped">
      {(
        [
          ["home", t("Home")],
          ["notification_presenter", t("Notification presenter")],
          ["notification_urgent", t("Urgent alerts")],
        ] as const
      ).map(([surface, label]) => {
        const path = ["app_plugins", "surfaces", surface];
        const selected = document?.getIn(path);
        const urgent = surface === "notification_urgent";
        const options = [{ value: "core", label: t("Built-in") }];
        if (urgent)
          options.push({ value: "presenter", label: t("App presenter") });
        else {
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
        const activeName =
          active === "core"
            ? t("Built-in")
            : active === "presenter"
              ? t("App presenter")
              : (inventory?.apps.find(({ app_id }) => app_id === active)
                  ?.name ?? active);
        return (
          <SettingsChoice
            key={surface}
            label={label}
            options={options}
            value={
              typeof selected === "string" ? selected : urgent ? "core" : ""
            }
            description={
              activeName
                ? t("Currently active: {{name}}", { name: activeName })
                : undefined
            }
            onValueChange={(value) =>
              onChange(updateDocument(source, path, value || undefined))
            }
          />
        );
      })}
      <p className={styles.surfaceNote}>
        {t(
          "Home and presenter changes apply after restarting WebUI. Urgent alert routing updates while WebUI is running.",
        )}
      </p>
    </SettingsSection>
  );
}
