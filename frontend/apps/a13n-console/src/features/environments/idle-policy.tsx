import { DurationField } from "../../shared/forms";
import { formatDurationHuman } from "../../shared/quantity";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import type { Schema } from "../../shared/api";
import styles from "../../shared/shared.module.css";
import environmentStyles from "./environments.module.css";

type Capabilities = Pick<
  Schema["ProviderType"],
  "supports_stop" | "supports_destroy"
>;

export function idleLimit(
  seconds: number | null | undefined,
  t: TFunction,
  locale?: string,
) {
  return seconds == null
    ? t("Disabled")
    : formatDurationHuman(seconds, "seconds", t, locale);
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
      <DurationField
        className="min-w-0 w-full"
        data-field-layout={layout}
        label={t("Stop after idle")}
        description={t("Leave empty to disable automatic stopping.")}
        disabled={capabilities?.supports_stop === false}
        min={60}
        max={2592000}
        value={value.stop === "" ? undefined : Number(value.stop)}
        readOnly={readOnly}
        onValueChange={(next) =>
          onChange({ ...value, stop: next?.toString() ?? "" })
        }
        emptyLabel={t("Disabled")}
      />
      <DurationField
        className="min-w-0 w-full"
        data-field-layout={layout}
        label={t("Delete after idle")}
        description={t("Leave empty to disable automatic deletion.")}
        disabled={capabilities?.supports_destroy === false}
        min={60}
        max={31536000}
        value={value.destroy === "" ? undefined : Number(value.destroy)}
        readOnly={readOnly}
        onValueChange={(next) =>
          onChange({ ...value, destroy: next?.toString() ?? "" })
        }
        emptyLabel={t("Disabled")}
      />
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
      <DurationField
        className="min-w-0 w-full"
        data-field-layout={layout}
        label={t("Delete after idle")}
        description={t("Leave empty to disable automatic deletion.")}
        min={60}
        max={31536000}
        readOnly={readOnly}
        value={value.idleDelete === "" ? undefined : Number(value.idleDelete)}
        onValueChange={(next) =>
          onChange({ ...value, idleDelete: next?.toString() ?? "" })
        }
        emptyLabel={t("Disabled")}
      />
      <DurationField
        className="min-w-0 w-full"
        data-field-layout={layout}
        label={t("Preparation deadline")}
        required
        min={30}
        max={86400}
        readOnly={readOnly}
        value={value.preparation === "" ? undefined : Number(value.preparation)}
        onValueChange={(next) =>
          onChange({ ...value, preparation: next?.toString() ?? "" })
        }
      />
      <DurationField
        className="min-w-0 w-full"
        data-field-layout={layout}
        label={t("Failed instance retention")}
        required
        min={0}
        max={604800}
        readOnly={readOnly}
        value={
          value.failedRetention === ""
            ? undefined
            : Number(value.failedRetention)
        }
        onValueChange={(next) =>
          onChange({ ...value, failedRetention: next?.toString() ?? "" })
        }
      />
    </div>
  );
}
