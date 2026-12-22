import { useState } from "react";
import { isSeq } from "yaml";
import {
  ArrowBendDownRightIcon,
  CompassIcon,
  GitDiffIcon,
  PlayCircleIcon,
  PlusIcon,
  RobotIcon,
} from "@phosphor-icons/react";
import {
  Badge,
  FormField,
  Input,
  ResourcePolicyList,
  SearchPicker,
  SegmentedControl,
  Switch,
  type ResourcePolicyLabels,
  type ResourcePolicyRow,
  type SearchOption,
} from "a13n-ui";
import { useTranslation } from "../i18n";
import { acpPresetBrand, ModelIcon } from "../shell/model-identity";
import { SettingsRow, SettingsSection } from "../shell/settings";
import { useSelectors, useSources } from "../transport/context";
import { readCreationModels, updateCreationModels } from "./creation-models";
import { readDocument, updateDocument } from "./documents";
import { acpProfileSummary } from "./acp-profile-summary";
import {
  ResourceDescriptionDialog,
  type DescriptionTarget,
} from "./resource-description";
import styles from "../shell/workbench.module.css";

const agentsPath = ["agent_creation", "allowed_agents"];
const defaultAgentPath = ["agent_creation", "default_agent"];
const rolesPath = ["subagents", "include"];
const inherit = "";

function list(value: unknown): string[] | null {
  return Array.isArray(value)
    ? value.filter((id): id is string => typeof id === "string")
    : null;
}

export function AgentPolicyFields({
  source,
  onChange,
  onEdit = onChange,
}: {
  source: string;
  onEdit?: (source: string) => void;
  onChange: (source: string) => void;
}) {
  const { t } = useTranslation();
  const selectors = useSelectors();
  const sources = useSources();
  const [choosingAgents, setChoosingAgents] = useState(false);
  const [editor, setEditor] = useState<DescriptionTarget>();
  const document = readDocument(source)!;
  const read = (path: string[]) => document.getIn(path);
  const ids = (path: string[]) => {
    const value = document.getIn(path, true);
    return isSeq(value) ? list(value.toJSON()) : null;
  };
  const text = (path: string[]) => String(read(path) ?? "");
  const set = (path: string[], value: unknown) =>
    onChange(updateDocument(source, path, value));
  const allowedAgents = ids(agentsPath);
  const defaultAgent = text(defaultAgentPath);
  const { allowedModels, defaultModel } = readCreationModels(document);
  const enabledRoles = ids(rolesPath) ?? [];
  const subagentsUnavailable =
    !!selectors.data &&
    !selectors.data.agents.some((agent) => agent.kind === "agent");
  const mode =
    choosingAgents || allowedAgents?.length
      ? "selected"
      : allowedAgents === null
        ? "all"
        : "disabled";
  const updateAgents = (next: string[] | null, fallback = defaultAgent) => {
    let updated = updateDocument(source, agentsPath, next ?? undefined);
    if (next && !next.includes(fallback)) fallback = "";
    updated = updateDocument(updated, defaultAgentPath, fallback || undefined);
    onChange(updated);
  };
  const labels: ResourcePolicyLabels = {
    defaultBadge: t("Default"),
    missingDescription: t("No task guidance yet"),
    unavailable: t("Unavailable"),
    setDefault: (name) => t("Set {{name}} as default", { name }),
    clearDefault: (name) => t("Clear default for {{name}}", { name }),
    editDescription: (name) => t("Edit task guidance for {{name}}", { name }),
    remove: (name) => t("Remove {{name}}", { name }),
  };
  const modelOptions = (selectors.data?.models ?? []).map((model) => ({
    value: model.model_id,
    label: model.name,
    metadata: model.route,
    description: model.description,
    icon: <ModelIcon model={model} />,
  }));
  const agentOptions = (selectors.data?.agents ?? []).map((agent) => {
    const brand =
      agent.kind === "acp_agent" ? acpPresetBrand(agent.preset) : undefined;
    const model = selectors.data?.models?.find(
      (model) => model.model_id === agent.model_id,
    );
    return {
      value: agent.agent_id,
      label: agent.name,
      badge: agent.kind === "acp_agent" ? t("ACP") : undefined,
      metadata:
        agent.kind === "acp_agent"
          ? acpProfileSummary(agent)
          : (model?.name ?? agent.model_id ?? undefined),
      description: agent.description,
      icon: brand ? (
        <ModelIcon modelIdentity={brand} />
      ) : model ? (
        <ModelIcon model={model} />
      ) : (
        <RobotIcon size={16} />
      ),
    };
  });
  const pending = selectors.isPending;
  const editDescription = (id: string, name: string, model: boolean) => {
    const info = sources.data?.sources.find(
      (item) =>
        item.resource_ids.includes(id) &&
        item.resource_kind ===
          (model
            ? "model"
            : selectors.data?.agents.find((agent) => agent.agent_id === id)
                ?.kind),
    );
    return info?.writable
      ? () =>
          setEditor({
            id,
            kind: info.resource_kind,
            path: info.relative_path,
            name,
          })
      : undefined;
  };
  const makeRows = (
    ids: string[],
    options: SearchOption[],
    fallback: string,
    isModel: boolean,
  ): ResourcePolicyRow[] =>
    ids.map((id) => {
      const option = options.find((item) => item.value === id);
      return {
        id,
        name: option?.label ?? id,
        icon: option?.icon,
        metadata: option?.badge ? (
          <>
            <Badge size="sm" variant="secondary">
              {option.badge}
            </Badge>
            {option.metadata && ` · ${option.metadata}`}
          </>
        ) : (
          option?.metadata
        ),
        description: option?.description,
        unavailable: !pending && !option,
        isDefault: id === fallback,
        onToggleDefault: option
          ? () => {
              const next = id === fallback ? "" : id;
              if (isModel)
                onChange(updateCreationModels(source, { defaultModel: next }));
              else updateAgents(ids, next);
            }
          : undefined,
        onEditDescription: option && editDescription(id, option.label, isModel),
        onRemove: () => {
          const rest = ids.filter((item) => item !== id);
          if (isModel)
            onChange(
              updateCreationModels(source, {
                allowedModels: rest.length ? rest : undefined,
              }),
            );
          else updateAgents(rest);
        },
      };
    });
  const currentAgent: SearchOption = {
    value: inherit,
    label: t("Same as current agent"),
    icon: <ArrowBendDownRightIcon size={16} />,
  };
  const addPicker = (
    label: string,
    options: SearchOption[],
    onValueChange: (id: string) => void,
  ) => (
    <SearchPicker
      label={label}
      placeholder={label}
      placeholderIcon={
        <PlusIcon
          size={14}
          className="shrink-0 text-muted-foreground"
          aria-hidden="true"
        />
      }
      emptyMessage={t("No more options available")}
      groups={[{ label, options }]}
      onValueChange={onValueChange}
      disabled={pending || !options.length}
      popupClassName="min-w-[min(23rem,calc(100vw-2rem))]"
    />
  );
  const roles = [
    {
      id: "code-reviewer",
      Icon: GitDiffIcon,
      name: t("Code reviewer"),
      description: t("Review changes for correctness and material risks."),
    },
    {
      id: "executor",
      Icon: PlayCircleIcon,
      name: t("Executor"),
      description: t("Carry out an independent task and report the result."),
    },
    {
      id: "explorer",
      Icon: CompassIcon,
      name: t("Explorer"),
      description: t(
        "Trace unfamiliar code and find relevant implementation details.",
      ),
    },
  ];
  return (
    <>
      <SettingsSection
        title={t("New chats & workers")}
        description={t(
          "Choose which agents can be used for new chats and Coordinator workers.",
        )}
      >
        <ResourcePolicyList
          label={t("Allowed agents")}
          labels={labels}
          mode={
            <SegmentedControl
              label={t("Agent creation mode")}
              value={mode}
              options={[
                { value: "all", label: t("All configured") },
                { value: "selected", label: t("Selected only") },
                { value: "disabled", label: t("Disabled") },
              ]}
              onValueChange={(next) => {
                setChoosingAgents(next === "selected");
                if (next !== "selected")
                  updateAgents(next === "all" ? null : []);
              }}
            />
          }
          picker={
            mode === "all" ? (
              <FormField label={t("Default for agent-created chats & workers")}>
                <SearchPicker
                  label={t("Default for agent-created chats & workers")}
                  placeholder={currentAgent.label}
                  emptyMessage={t("No more options available")}
                  groups={[
                    {
                      label: t("Default for agent-created chats & workers"),
                      options: [
                        currentAgent,
                        ...agentOptions,
                        ...(defaultAgent &&
                        !agentOptions.some(
                          (item) => item.value === defaultAgent,
                        )
                          ? [
                              {
                                value: defaultAgent,
                                label: defaultAgent,
                                description: t("Unavailable"),
                                disabled: true,
                              },
                            ]
                          : []),
                      ],
                    },
                  ]}
                  value={defaultAgent}
                  disabled={pending}
                  onValueChange={(next) => updateAgents(null, next)}
                  popupClassName="min-w-[min(23rem,calc(100vw-2rem))]"
                />
              </FormField>
            ) : mode === "selected" ? (
              addPicker(
                t("Add agent"),
                agentOptions.filter(
                  (item) => !allowedAgents?.includes(item.value),
                ),
                (id) => {
                  setChoosingAgents(false);
                  updateAgents([...(allowedAgents ?? []), id]);
                },
              )
            ) : undefined
          }
          rows={
            mode === "selected" && allowedAgents?.length
              ? [
                  {
                    id: inherit,
                    name: currentAgent.label,
                    icon: currentAgent.icon,
                    description: t("Used when no default agent is selected"),
                    isDefault: !defaultAgent,
                    onToggleDefault: defaultAgent
                      ? () => updateAgents(allowedAgents, "")
                      : undefined,
                  },
                  ...makeRows(allowedAgents, agentOptions, defaultAgent, false),
                ]
              : undefined
          }
          empty={
            mode === "disabled"
              ? t(
                  "Agents cannot start new chats or workers. You can still create them manually.",
                )
              : mode === "selected"
                ? t("Add an agent to apply Selected only.")
                : undefined
          }
        />
      </SettingsSection>
      <SettingsSection
        title={t("Subagents")}
        description={
          subagentsUnavailable
            ? t(
                "Unavailable until a native Harness agent is configured. Saved settings are kept.",
              )
            : t("These settings apply only to native Harness agents.")
        }
      >
        <SettingsRow
          label={t("Let the agent create subagents")}
          controlId="dynamic-subagents-enabled"
        >
          <Switch
            id="dynamic-subagents-enabled"
            disabled={subagentsUnavailable}
            checked={read(["subagents", "dynamic", "enabled"]) === true}
            onCheckedChange={(enabled) =>
              set(["subagents", "dynamic", "enabled"], enabled || undefined)
            }
          />
        </SettingsRow>
        <div className="grid gap-1">
          <div className="pt-3 pb-1 text-sm font-medium">
            {t("Instance roles")}
          </div>
          <p className="text-xs text-muted-foreground">
            {t("Built-in roles for native root agents.")}
          </p>
          {roles.map((role) => (
            <SettingsRow
              key={role.id}
              label={
                <span className="inline-flex items-center gap-2">
                  <role.Icon
                    size={16}
                    className="shrink-0 text-muted-foreground"
                    aria-hidden="true"
                  />
                  {role.name}
                </span>
              }
              description={role.description}
              controlId={`role-${role.id}`}
            >
              <Switch
                id={`role-${role.id}`}
                disabled={subagentsUnavailable}
                checked={enabledRoles.includes(role.id)}
                onCheckedChange={(checked) => {
                  const next = checked
                    ? [...enabledRoles, role.id]
                    : enabledRoles.filter((id) => id !== role.id);
                  set(rolesPath, next.length ? next : undefined);
                }}
              />
            </SettingsRow>
          ))}
        </div>
        <SettingsRow
          label={t("Maximum running subagents")}
          controlId="subagents-max-concurrent"
        >
          <Input
            id="subagents-max-concurrent"
            disabled={subagentsUnavailable}
            type="number"
            min={1}
            step={1}
            className={styles.settingControl}
            value={Number(read(["subagents", "max_concurrent"]) ?? 8)}
            onChange={(event) => {
              const value = Number(event.target.value);
              if (Number.isInteger(value) && value > 0)
                onEdit(
                  updateDocument(
                    source,
                    ["subagents", "max_concurrent"],
                    value === 8 ? undefined : value,
                  ),
                );
            }}
          />
        </SettingsRow>
      </SettingsSection>
      <SettingsSection
        title={t("Allowed models")}
        description={t(
          "Harness models for subagents and for model overrides when starting native chats and workers. External ACP agents choose their own models.",
        )}
      >
        <ResourcePolicyList
          label={t("Allowed models")}
          labels={labels}
          picker={addPicker(
            t("Add model"),
            modelOptions.filter((item) => !allowedModels.includes(item.value)),
            (id) =>
              onChange(
                updateCreationModels(source, {
                  allowedModels: [...allowedModels, id],
                }),
              ),
          )}
          rows={[
            {
              id: inherit,
              name: t("Current chat model"),
              icon: <ArrowBendDownRightIcon size={16} />,
              description: t("Always available for subagents"),
              isDefault: !defaultModel,
              onToggleDefault: defaultModel
                ? () =>
                    onChange(updateCreationModels(source, { defaultModel: "" }))
                : undefined,
            },
            ...makeRows(allowedModels, modelOptions, defaultModel, true),
          ]}
        />
      </SettingsSection>
      {editor && (
        <ResourceDescriptionDialog
          target={editor}
          onClose={() => setEditor(undefined)}
        />
      )}
    </>
  );
}
