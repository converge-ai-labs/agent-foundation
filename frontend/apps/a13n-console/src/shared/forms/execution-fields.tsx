import { DurationField } from "./quantity-input";
import formStyles from "./forms.module.css";
import { ChoiceField, ReadOnlyField } from "a13n-ui";
import { useId } from "react";
import { useTranslation } from "react-i18next";
import { EnvironmentVariables } from "./environment-variables";

import { type ExecutionOverride } from "./execution-values";
export {
  executionOverride,
  executionPatch,
  type ExecutionOverride,
} from "./execution-values";

export function ExecutionFields({
  value,
  onChange,
  readOnly = false,
  compact = false,
  scope = "run",
}: {
  value: ExecutionOverride;
  onChange?: (value: ExecutionOverride) => void;
  readOnly?: boolean;
  compact?: boolean;
  scope?: "agent" | "thread" | "run";
}) {
  const { t } = useTranslation();
  const id = useId();
  const agentDefaults = scope === "agent";
  const inheritedLabel = t(
    scope === "thread" ? "Use agent settings" : "Use thread settings",
  );
  const toolMode = value.tools?.mode ?? (agentDefaults ? "auto" : "inherit");
  const steeringMode =
    value.steering ?? (agentDefaults ? "immediate" : "inherit");
  const toolModes = [
    ...(!agentDefaults ? [{ value: "inherit", label: inheritedLabel }] : []),
    {
      value: "inline",
      label: t(compact ? "Wait for tools" : "Inline — wait for tools"),
    },
    {
      value: "auto",
      label: t(compact ? "Auto" : "Auto — continue after foreground wait"),
    },
  ];
  const steeringModes = [
    ...(!agentDefaults ? [{ value: "inherit", label: inheritedLabel }] : []),
    {
      value: "boundary",
      label: t(compact ? "Between steps" : "At the next boundary"),
    },
    { value: "immediate", label: t("Immediately") },
  ];
  return (
    <div data-slot="execution-fields" className="grid gap-4">
      <EnvironmentVariables
        value={value.environment ?? {}}
        onChange={(environment) => onChange?.({ ...value, environment })}
        readOnly={readOnly}
      />
      {readOnly ? (
        <ReadOnlyField
          data-field-layout="setting"
          label={t("Long-running tools")}
          description={t(
            "Choose whether the agent waits for tools to finish or continues while supported tools run in the background.",
          )}
        >
          {toolModes.find((item) => item.value === toolMode)?.label}
        </ReadOnlyField>
      ) : (
        <ChoiceField
          popupClassName={compact ? formStyles.compactChoicePopup : undefined}
          id={`${id}-tools`}
          label={t("Long-running tools")}
          description={t(
            "Choose whether the agent waits for tools to finish or continues while supported tools run in the background.",
          )}
          value={toolMode}
          options={toolModes}
          onValueChange={(mode) =>
            onChange?.({
              ...value,
              tools: {
                ...value.tools,
                mode: mode === "inherit" ? null : (mode as "inline" | "auto"),
              },
            })
          }
        />
      )}
      {readOnly ? (
        <ReadOnlyField
          data-field-layout="setting"
          label={t("When new messages arrive")}
          description={t(
            "Choose whether new input waits for the next model step or interrupts the current response. Unsupported calls still wait for a safe boundary.",
          )}
        >
          {steeringModes.find((item) => item.value === steeringMode)?.label}
        </ReadOnlyField>
      ) : (
        <ChoiceField
          popupClassName={compact ? formStyles.compactChoicePopup : undefined}
          id={`${id}-steering`}
          label={t("When new messages arrive")}
          description={t(
            "Choose whether new input waits for the next model step or interrupts the current response. Unsupported calls still wait for a safe boundary.",
          )}
          value={steeringMode}
          options={steeringModes}
          onValueChange={(steering) =>
            onChange?.({
              ...value,
              steering:
                steering === "inherit"
                  ? null
                  : (steering as "boundary" | "immediate"),
            })
          }
        />
      )}
      <DurationField
        data-field-layout="setting"
        label={t("Wait before backgrounding")}
        readOnly={readOnly}
        min={0}
        max={300}
        allowFloat
        description={
          readOnly
            ? undefined
            : t(
                agentDefaults
                  ? "Wait before letting a tool continue in the background. Applies to Auto and process-backed shell commands; does not stop the tool. Empty uses the default (normally 5 seconds)."
                  : "Wait before letting a tool continue in the background. Applies to Auto and process-backed shell commands; does not stop the tool. Empty uses the parent settings.",
              )
        }
        emptyLabel={agentDefaults ? t("Default") : inheritedLabel}
        placeholder={agentDefaults ? t("Default") : inheritedLabel}
        value={value.tools?.foreground_wait_seconds ?? undefined}
        onValueChange={(next) =>
          onChange?.({
            ...value,
            tools: { ...value.tools, foreground_wait_seconds: next ?? null },
          })
        }
      />
    </div>
  );
}
