import type { ComponentProps } from "react";
import { ResourceChoice } from "../configuration/resource-choice";
import { useTranslation } from "../i18n";
import { ModelIcon } from "../shell/model-identity";
import type { Schema } from "../transport/client";
import { useSelectors } from "../transport/context";

const models = (catalog: Schema<"ThreadSelectorCatalog">) =>
  catalog.models ?? [];
const agents = (catalog: Schema<"ThreadSelectorCatalog">) =>
  catalog.agents.filter(({ kind }) => kind === "agent");

export function useModels() {
  return useSelectors(models);
}

export function useAgents() {
  return useSelectors(agents);
}

type PickerProps = Omit<
  ComponentProps<typeof ResourceChoice>,
  | "label"
  | "value"
  | "options"
  | "onValueChange"
  | "loading"
  | "searchThreshold"
> & {
  label?: string;
  value: string | null;
  onValueChange(value: string | null): void;
  inheritLabel?: string;
};

export function ModelPicker({
  value,
  onValueChange,
  label,
  inheritLabel,
  inheritedModel,
  row = false,
  ...props
}: PickerProps & { inheritedModel?: Schema<"ModelSummary"> }) {
  const { t } = useTranslation();
  const models = useModels();
  return (
    <ResourceChoice
      {...props}
      label={label ?? t("Model")}
      value={value ?? ""}
      onValueChange={(id) => onValueChange(id || null)}
      loading={models.isLoading}
      row={row}
      searchThreshold={6}
      options={[
        {
          value: "",
          label: inheritLabel ?? t("Workspace default"),
          icon: inheritedModel && <ModelIcon model={inheritedModel} />,
        },
        ...(models.data ?? []).map((model) => ({
          value: model.model_id,
          label: model.name,
          icon: <ModelIcon model={model} />,
        })),
      ]}
    />
  );
}

export function AgentPicker({
  value,
  onValueChange,
  label,
  inheritLabel,
  row = false,
  ...props
}: PickerProps) {
  const { t } = useTranslation();
  const agents = useAgents();
  return (
    <ResourceChoice
      {...props}
      label={label ?? t("Agent")}
      value={value ?? ""}
      onValueChange={(id) => onValueChange(id || null)}
      loading={agents.isLoading}
      row={row}
      searchThreshold={6}
      options={[
        { value: "", label: inheritLabel ?? t("Built-in · conversation only") },
        ...(agents.data ?? []).map((agent) => ({
          value: agent.agent_id,
          label: agent.name,
        })),
      ]}
    />
  );
}
