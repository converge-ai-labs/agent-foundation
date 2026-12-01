import Decimal from "decimal.js-light";
import { useTranslation } from "react-i18next";
import {
  formSectionStyles,
  SwitchField,
  UnitNumberField,
} from "../../../shared/forms";
import type { AgentDraft } from "./draft";

export function CompactionSection({
  draft,
  readOnly,
  error,
}: {
  draft: AgentDraft;
  readOnly: boolean;
  error?: string;
}) {
  const { t } = useTranslation();
  const policy = draft.backgroundCompaction;
  const enabled = policy.enabled ?? false;
  return (
    <div data-slot="compaction-fields" className={formSectionStyles.fieldRows}>
      <SwitchField
        label={t("Enabled")}
        readOnly={readOnly}
        checked={enabled}
        onCheckedChange={(enabled) =>
          draft.setBackgroundCompaction({ ...policy, enabled })
        }
      />
      <UnitNumberField
        data-field-layout="setting"
        label={t("Wait for compaction at")}
        suffix="%"
        description={
          error
            ? undefined
            : t(
                "Wait when input uses this much of the context window. The model may wait sooner to leave room for its reply. Empty uses 95%.",
              )
        }
        validationError={error}
        readOnly={readOnly}
        disabled={!enabled}
        allowFloat
        min={0}
        max={100}
        defaultValue={95}
        value={
          policy.blocking_threshold === undefined
            ? readOnly
              ? 95
              : undefined
            : new Decimal(policy.blocking_threshold).times(100).toNumber()
        }
        onValueChange={(next) =>
          draft.setBackgroundCompaction({
            ...policy,
            blocking_threshold:
              next === undefined
                ? undefined
                : new Decimal(next).div(100).toNumber(),
          })
        }
      />
    </div>
  );
}
