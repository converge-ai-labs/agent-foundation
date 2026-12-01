import { FormField, Input } from "a13n-ui";
import { useTranslation } from "react-i18next";
import type { Schema } from "../../shared/api";
import styles from "../../shared/shared.module.css";

type Capabilities = Pick<
  Schema["ProviderType"],
  "supports_stop" | "supports_destroy"
>;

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
}: {
  value: ReturnType<typeof idleDraft>;
  onChange: (value: ReturnType<typeof idleDraft>) => void;
  readOnly?: boolean;
  capabilities?: Capabilities;
}) {
  const { t } = useTranslation();
  return (
    <div className={styles.twoColumns}>
      <FormField
        className="min-w-0 w-full"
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
}: {
  value: ReturnType<typeof reclamationDraft>;
  onChange: (value: ReturnType<typeof reclamationDraft>) => void;
  readOnly?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className={styles.twoColumns}>
      <FormField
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
      <FormField label={t("Preparation deadline (seconds)")}>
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
      <FormField label={t("Failed instance retention (seconds)")}>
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
