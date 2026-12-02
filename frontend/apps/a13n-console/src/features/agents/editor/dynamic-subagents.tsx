import { PlusIcon } from "@phosphor-icons/react";
import { useState } from "react";
import {
  ChoiceField,
  ResourcePolicyList,
  SearchPicker,
  type ResourcePolicyRow,
} from "a13n-ui";
import { useTranslation } from "react-i18next";
import { ErrorNotice } from "../../../shared/feedback";
import { SwitchField } from "../../../shared/forms";
import { useAgentChoices } from "../choices";
import {
  InheritIcon,
  modelOption,
  modelPopupWidth,
} from "../../models/media-understanding-fields";
import { realtimeModelApis } from "../../models/model-options";
import { ModelDescriptionDialog } from "../../models/model-description";
import { useWorkspace } from "../../../layout/workspace";
import { useModelProviderDefinitions } from "../../models/provider-definitions";
import { thinkingEfforts, thinkingSelection, type AgentDraft } from "./draft";
import styles from "./subagents.module.css";

export function DynamicSubagentsSettings({
  draft,
  readOnly,
}: {
  draft: AgentDraft;
  readOnly: boolean;
}) {
  const { t } = useTranslation();
  const { can } = useWorkspace();
  const [descriptionEditor, setDescriptionEditor] = useState<{
    key: string;
    name: string;
  }>();
  const choices = useAgentChoices();
  const definitions = useModelProviderDefinitions();
  const policy = draft.dynamicSubagents;
  const update = (changes: Partial<typeof policy>) =>
    draft.setDynamicSubagents({ ...policy, ...changes });
  const allowed = policy.allowed_models ?? [];
  const modelLookupError = choices.models?.error ?? choices.providers?.error;
  const modelLookupPending =
    choices.models?.isPending || choices.providers?.isPending;
  const models = choices.data?.models ?? [];
  const provider = (id: string) =>
    choices.data?.providers.find((item) => item.id === id);
  const realtimeApis = realtimeModelApis(definitions.data?.items);
  const parent = models.find((item) => item.key === draft.model);
  const realtimeParent = realtimeApis.has(parent?.config.model_api ?? "");
  const eligible = models.filter(
    (item) =>
      provider(item.provider_id)?.enabled &&
      !!definitions.data &&
      !realtimeApis.has(item.config.model_api),
  );
  const selected = models.find(
    (item) => item.key === (policy.default_model ?? draft.model),
  );
  const schema = definitions.data?.items
    .map((item) => item.settings_schemas?.[selected?.config.model_api ?? ""])
    .find(Boolean);
  const thinking = thinkingSelection(policy.default_thinking);
  const thinkingOptions = [
    { value: "default", label: t("Inherit") },
    { value: "true", label: t("On (default effort)") },
    { value: "false", label: t("Off") },
    ...thinkingEfforts(schema).map((value) => ({
      value,
      label: t(value.charAt(0).toUpperCase() + value.slice(1)),
    })),
  ];
  if (!thinkingOptions.some((option) => option.value === thinking))
    thinkingOptions.push({ value: thinking, label: thinking });
  const hasParent = !!draft.model && !realtimeParent;
  const extraKeys = allowed.filter((key) => !hasParent || key !== draft.model);
  const invalidDefault =
    !!policy.default_model &&
    !(
      (hasParent && policy.default_model === draft.model) ||
      extraKeys.includes(policy.default_model)
    );
  const modelPending = modelLookupPending || definitions.isPending;
  const options = eligible
    .filter(
      (model) => model.key !== draft.model && !allowed.includes(model.key),
    )
    .map((model) => {
      const option = modelOption(model, provider(model.provider_id));
      return {
        ...option,
        metadata: option.description,
        description: model.description,
      };
    });
  const rows: ResourcePolicyRow[] = [];
  if (hasParent) {
    const isDefault =
      !policy.default_model || policy.default_model === draft.model;
    rows.push({
      id: draft.model,
      name: t("Parent model"),
      metadata: parent ? `${parent.name} · ${parent.key}` : draft.model,
      icon: <InheritIcon />,
      description: parent?.description,
      unavailable:
        !modelPending && !eligible.some((item) => item.key === draft.model),
      isDefault,
      onToggleDefault: policy.default_model
        ? () => update({ default_model: null })
        : undefined,
      onEditDescription:
        parent && can("write")
          ? () => setDescriptionEditor({ key: parent.key, name: parent.name })
          : undefined,
    });
  }
  for (const key of invalidDefault
    ? [...extraKeys, policy.default_model!]
    : extraKeys) {
    const model = models.find((item) => item.key === key);
    const option = model && modelOption(model, provider(model.provider_id));
    const isDefault = policy.default_model === key;
    rows.push({
      id: key,
      name: option?.label ?? key,
      metadata: option?.description,
      icon: option?.icon,
      description: model?.description,
      unavailable:
        (invalidDefault && isDefault) ||
        (!modelPending && !eligible.some((item) => item.key === key)),
      isDefault,
      onToggleDefault: () => update({ default_model: isDefault ? null : key }),
      onEditDescription:
        model && can("write")
          ? () => setDescriptionEditor({ key, name: model.name })
          : undefined,
      onRemove: () =>
        update({
          allowed_models: allowed.filter((item) => item !== key),
          default_model: isDefault ? null : policy.default_model,
        }),
    });
  }
  return (
    <div className={styles.dynamic}>
      <SwitchField
        label={t("Dynamic subagents")}
        description={t(
          "Let this agent create task-specific agents using its own capabilities.",
        )}
        readOnly={readOnly}
        checked={policy.enabled ?? false}
        onCheckedChange={(enabled) => update({ enabled })}
      />
      {policy.enabled && (
        <>
          <div className={styles.settings}>
            <section className="grid gap-3">
              <div>
                <h3 className="font-medium">{t("Allowed models")}</h3>
                <p className={styles.hint}>
                  {t(
                    "Choose which models this agent can use for dynamic subagents.",
                  )}
                </p>
              </div>
              <ResourcePolicyList
                label={t("Allowed models")}
                labels={{
                  defaultBadge: t("Default"),
                  unavailable: t("Unavailable"),
                  missingDescription: t("No task guidance yet"),
                  setDefault: (name) => t("Set {{name}} as default", { name }),
                  clearDefault: (name) =>
                    t("Clear default for {{name}}", { name }),
                  editDescription: (name) =>
                    t("Edit task guidance for {{name}}", { name }),
                  remove: (name) => t("Remove {{name}}", { name }),
                }}
                rows={rows}
                readOnly={readOnly}
                picker={
                  <SearchPicker
                    label={t("Add allowed model")}
                    placeholder={t("Add model")}
                    placeholderIcon={
                      <PlusIcon
                        size={14}
                        className="shrink-0 text-muted-foreground"
                        aria-hidden="true"
                      />
                    }
                    emptyMessage={t("No additional models available.")}
                    popupClassName={modelPopupWidth}
                    disabled={!!modelPending || !options.length}
                    groups={[{ label: t("Available models"), options }]}
                    onValueChange={(value) =>
                      update({ allowed_models: [...allowed, value] })
                    }
                  />
                }
                empty={readOnly ? t("No models selected.") : undefined}
              />
              {((realtimeParent && !policy.default_model) ||
                invalidDefault) && (
                <p role="alert" className={styles.error}>
                  {invalidDefault
                    ? t(
                        "The default model must be the parent model or an allowed model.",
                      )
                    : t(
                        "Choose a non-realtime model as the default for subagents.",
                      )}
                </p>
              )}
            </section>
            <ChoiceField
              label={t("Thinking effort")}
              description={t(
                "Default effort when the agent does not choose one.",
              )}
              readOnly={readOnly}
              value={thinking}
              options={thinkingOptions}
              onValueChange={(value) =>
                update({
                  default_thinking:
                    value === "default"
                      ? null
                      : value === "true"
                        ? true
                        : value === "false"
                          ? false
                          : value,
                })
              }
            />
          </div>
          {draft.subagentMode !== "async" && (
            <p role="alert" className={styles.error}>
              {t("Dynamic subagents require Async mode.")}
            </p>
          )}
          <ErrorNotice
            error={modelLookupError ?? definitions.error}
            retry={() => {
              if (choices.models?.error) void choices.models.refetch();
              if (choices.providers?.error) void choices.providers.refetch();
              if (definitions.error) void definitions.refetch();
            }}
          />
        </>
      )}
      {!readOnly && descriptionEditor && (
        <ModelDescriptionDialog
          modelKey={descriptionEditor.key}
          name={descriptionEditor.name}
          onClose={() => setDescriptionEditor(undefined)}
        />
      )}
    </div>
  );
}
