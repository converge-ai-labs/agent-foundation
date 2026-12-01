import { FormField, Input } from "a13n-ui";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import type { Schema } from "../../shared/api";
import styles from "../../shared/shared.module.css";
import environmentStyles from "./environments.module.css";

type Capabilities = Pick<
  Schema["ProviderType"],
  "supports_stop" | "supports_destroy"
>;

/** An idle limit in the largest whole unit: 1800 seconds reads as 30 minutes. */
export function idleLimit(seconds: number | null | undefined, t: TFunction) {
  if (seconds == null) return t("Disabled");
  if (seconds % 86400 === 0)
    return t("{{count}} days", { count: seconds / 86400 });
  if (seconds % 3600 === 0)
    return t("{{count}} hours", { count: seconds / 3600 });
  if (seconds % 60 === 0)
    return t("{{count}} minutes", { count: seconds / 60 });
  return t("{{count}} seconds", { count: seconds });
}

export function idleDraft(value?: Schema["IdlePolicy"]) {
  return {
    stop: value?.stop_after_seconds?.toString() ?? "",
    destroy: value?.delete_after_seconds?.toString() ?? "",
  };
}

export function idlePolicy(
  draft: ReturnType<typeof idleDraft>,
): Schema["IdlePolicy"] {
  return {
    stop_after_seconds: draft.stop === "" ? null : Number(draft.stop),
    delete_after_seconds: draft.destroy === "" ? null : Number(draft.destroy),
  };
}

export function reclamationDraft(value?: Schema["Reclamation"]) {
  return {
    idleDelete: value ? (value.idle_delete_seconds?.toString() ?? "") : "1800",
    preparation: String(value?.preparation_seconds ?? 600),
    failedRetention: String(value?.failed_retention_seconds ?? 3600),
  };
}

export function reclamationPolicy(
  draft: ReturnType<typeof reclamationDraft>,
): Schema["Reclamation"] {
  return {
    idle_delete_seconds:
      draft.idleDelete === "" ? null : Number(draft.idleDelete),
    preparation_seconds: Number(draft.preparation),
    failed_retention_seconds: Number(draft.failedRetention),
  };
}

export function IdleTimerFields({
  value,
  onChange,
  readOnly,
  capabilities,
  stacked = false,
}: {
  value: ReturnType<typeof idleDraft>;
  onChange: (value: ReturnType<typeof idleDraft>) => void;
  readOnly?: boolean;
  capabilities?: Capabilities;
  stacked?: boolean;
}) {
  const { t } = useTranslation();
  const layout = stacked ? "stacked" : undefined;
  return (
    <div
      className={stacked ? environmentStyles.stackedFields : styles.twoColumns}
    >
      <FormField
        className="min-w-0 w-full"
        data-field-layout={layout}
        label={t("Stop after idle seconds")}
        description={t("Leave empty to disable automatic stopping.")}
        disabled={capabilities?.supports_stop === false}
      >
        <Input
          type="number"
          min={60}
          max={2592000}
          step={1}
          value={value.stop}
          readOnly={readOnly}
          onChange={(event) => onChange({ ...value, stop: event.target.value })}
        />
      </FormField>
      <FormField
        className="min-w-0 w-full"
        data-field-layout={layout}
        label={t("Delete after idle seconds")}
        description={t("Leave empty to disable automatic deletion.")}
        disabled={capabilities?.supports_destroy === false}
      >
        <Input
          type="number"
          min={60}
          max={31536000}
          step={1}
          value={value.destroy}
          readOnly={readOnly}
          onChange={(event) =>
            onChange({ ...value, destroy: event.target.value })
          }
        />
      </FormField>
    </div>
  );
}

export function ReclamationFields({
  value,
  onChange,
  readOnly,
  stacked = false,
}: {
  value: ReturnType<typeof reclamationDraft>;
  onChange: (value: ReturnType<typeof reclamationDraft>) => void;
  readOnly?: boolean;
  stacked?: boolean;
}) {
  const { t } = useTranslation();
  const layout = stacked ? "stacked" : undefined;
  return (
    <div
      className={stacked ? environmentStyles.stackedFields : styles.twoColumns}
    >
      <FormField
        className="min-w-0 w-full"
        data-field-layout={layout}
        label={t("Delete after idle seconds")}
        description={t("Leave empty to disable automatic deletion.")}
      >
        <Input
          type="number"
          min={60}
          max={31536000}
          step={1}
          readOnly={readOnly}
          value={value.idleDelete}
          onChange={(event) =>
            onChange({ ...value, idleDelete: event.target.value })
          }
        />
      </FormField>
      <FormField
        className="min-w-0 w-full"
        data-field-layout={layout}
        label={t("Preparation deadline (seconds)")}
      >
        <Input
          type="number"
          required
          min={30}
          max={86400}
          step={1}
          readOnly={readOnly}
          value={value.preparation}
          onChange={(event) =>
            onChange({ ...value, preparation: event.target.value })
          }
        />
      </FormField>
      <FormField
        className="min-w-0 w-full"
        data-field-layout={layout}
        label={t("Failed instance retention (seconds)")}
      >
        <Input
          type="number"
          required
          min={0}
          max={604800}
          step={1}
          readOnly={readOnly}
          value={value.failedRetention}
          onChange={(event) =>
            onChange({ ...value, failedRetention: event.target.value })
          }
        />
      </FormField>
    </div>
  );
}
