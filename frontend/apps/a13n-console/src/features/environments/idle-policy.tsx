import type { idleDraft, reclamationDraft } from "./idle-policy-data";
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
