import type { ReactNode } from "react";
import { useTranslation } from "../i18n";
import {
  acpModelIdentity,
  acpPresetBrand,
  ModelIcon,
  ModelIdentity,
} from "../shell/model-identity";
import { Button, ModalFrame } from "a13n-ui";
import { CaretRight, Desktop } from "@phosphor-icons/react";
import { useEffect, useState } from "react";
import type { Schema } from "../transport/client";
import { thinkingLevelLabel } from "./thinking-label";
import { acpProfileSummary } from "../configuration/acp-profile-summary";
import { ModelOptions } from "./model-picker";
import {
  EnvironmentsEditor,
  invalidEnvironments,
} from "../configuration/environments";
import {
  environmentSummary,
  hasDeviceBrowser,
  incompatibleAcpEnvironment,
  type EnvironmentSelection,
} from "../configuration/environment-selection";
import styles from "./new-conversation.module.css";
import panelStyles from "./composer-settings.module.css";
import {
  ComposerSettings,
  SettingsChoices,
  SettingsRow,
  useComposerSettings,
} from "./composer-settings";
import { ModelControlPanel, type ModelControlProps } from "./model-controls";
import { modelControlMessage } from "./model-control-messages";
import { SpeedIndicator } from "./speed-indicator";
import { selectedSpeedState, speedLabel } from "./speed-label";
import { useTaskOptionsDialog } from "./task-options";
import {
  directoryBundle,
  DirectorySourceControl,
  type FollowDirectorySource,
  rebaseDirectoryEdits,
  useEnvironmentFields,
} from "./environment-fields";
import { configurationErrorKind } from "./configuration-conflict";
import { ErrorNotice } from "../shell/ui";
import { EnvironmentsSummary } from "../configuration/environments";

export type CreationEnvironment = Pick<
  Schema<"NewThreadDefaults">,
  | "local_roots"
  | "environment_bindings"
  | "default_environment"
  | "browser_bindings"
  | "environment_profile_id"
>;

export function RunEnvironments({
  catalog,
  configuration,
  inheritedDirectories,
  inheritedProfile: projectProfile,
  follow,
  directoriesAvailable = true,
  localAcp = false,
  value,
  onChange,
  disabled,
}: {
  catalog?: Schema<"ThreadSelectorCatalog">;
  configuration?:
    Schema<"ThreadConfigurationView"> | Schema<"ResolvedThreadConfiguration">;
  inheritedDirectories?: Omit<EnvironmentSelection, "environment_profile_id">;
  inheritedProfile?: string;
  follow?: FollowDirectorySource;
  directoriesAvailable?: boolean;
  localAcp?: boolean;
  value?: CreationEnvironment;
  onChange: (value: CreationEnvironment) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const source =
    follow ??
    (configuration?.working_directory_mode === "project" ||
    configuration?.working_directory_mode === "coordinator"
      ? configuration.working_directory_mode
      : undefined);
  const effective = configuration ?? inheritedDirectories;
  const followed = inheritedDirectories ?? configuration;
  const [editing, setEditing] = useState<{
    custom: EnvironmentSelection | undefined;
    profile: string | undefined;
  }>();
  useTaskOptionsDialog(editing !== undefined);
  const hasCustomDirectories =
    value?.local_roots != null ||
    value?.environment_bindings != null ||
    value?.default_environment !== undefined ||
    value?.browser_bindings != null;
  const directories = {
    local_roots: value?.local_roots ?? effective?.local_roots ?? [],
    browser_bindings: value?.browser_bindings ?? effective?.browser_bindings,
    environment_bindings:
      value?.environment_bindings ?? effective?.environment_bindings ?? [],
    default_environment:
      value?.default_environment === undefined
        ? (effective?.default_environment ?? null)
        : value.default_environment,
  };
  const unavailable = !!source && !directoriesAvailable && !editing?.custom;
  const selected = {
    ...(editing?.custom ?? directoryBundle(unavailable ? undefined : followed)),
    environment_profile_id: editing?.profile,
  };
  const inheritedProfile =
    projectProfile ??
    (value?.environment_profile_id == null
      ? configuration?.environment_profile_id
      : undefined);
  const invalid =
    unavailable ||
    invalidEnvironments(selected) ||
    (localAcp &&
      incompatibleAcpEnvironment({
        ...selected,
        environment_profile_id: editing?.profile ?? inheritedProfile,
      }));
  const closeEditor = () => setEditing(undefined);
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        disabled={disabled}
        aria-label={t("Environments")}
        title={environmentSummary(directories)}
        className={panelStyles.optionAction}
        onClick={() =>
          setEditing({
            custom: hasCustomDirectories ? directories : undefined,
            profile: value?.environment_profile_id ?? undefined,
          })
        }
      >
        <Desktop aria-hidden />
        <span className={panelStyles.optionCopy}>
          <span>{t("Environment")}</span>
          <small className={panelStyles.environmentLabel}>
            {directories.environment_bindings.length
              ? t("{{count}} remote", {
                  count: directories.environment_bindings.length,
                })
              : hasDeviceBrowser(directories)
                ? t("Device Browser")
                : t("Local")}
          </small>
        </span>
        <CaretRight aria-hidden="true" size={14} />
      </Button>
      <ModalFrame
        open={editing !== undefined}
        onOpenChange={(open) => {
          if (!open) closeEditor();
        }}
        title={t("Environments")}
        closeLabel={t("Close")}
        description={t("Applies when this chat is created.")}
        footer={
          <div className={panelStyles.confirmActions}>
            <Button type="button" variant="outline" onClick={closeEditor}>
              {t("Cancel")}
            </Button>
            <Button
              type="button"
              aria-label={t("Apply")}
              disabled={disabled || invalid || !editing}
              onClick={() => {
                if (!editing || disabled || invalid) return;
                onChange({
                  ...(editing.custom ? directoryBundle(editing.custom) : {}),
                  ...(editing.profile
                    ? { environment_profile_id: editing.profile }
                    : {}),
                });
                closeEditor();
              }}
            >
              {t("Apply")}
            </Button>
          </div>
        }
      >
        <fieldset className="min-w-0" disabled={disabled}>
          {editing && (
            <>
              <DirectorySourceControl
                value={editing.custom ? "custom" : (source ?? "custom")}
                sources={source ? [source] : []}
                onChange={(mode) =>
                  setEditing({
                    ...editing,
                    custom:
                      mode === "custom" ? directoryBundle(selected) : undefined,
                  })
                }
              />
              <EnvironmentsEditor
                value={selected}
                profiles={catalog?.environments}
                inheritedProfile={inheritedProfile}
                localAcp={localAcp}
                directoriesUnavailable={unavailable}
                onChange={(patch) => {
                  const { environment_profile_id, ...directories } = patch;
                  setEditing({
                    custom: Object.keys(directories).length
                      ? { ...directoryBundle(selected), ...directories }
                      : editing.custom,
                    profile:
                      "environment_profile_id" in patch
                        ? (environment_profile_id ?? undefined)
                        : editing.profile,
                  });
                }}
              />
            </>
          )}
        </fieldset>
      </ModalFrame>
    </>
  );
}

type Configuration = Schema<"ThreadConfigurationView">;
type Patch = Schema<"ThreadConfigurationPatch">;

export function SavedEnvironments({
  configuration,
  coordinatorThreadId,
  disabled,
  active,
  save,
  refresh,
}: {
  configuration: Configuration;
  coordinatorThreadId?: string | null;
  disabled: boolean;
  active: boolean;
  save: (version: number, patch: Patch) => Promise<unknown>;
  refresh: () => Promise<Configuration | undefined>;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  useTaskOptionsDialog(open);
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        disabled={disabled}
        aria-label={t("Environments")}
        title={environmentSummary(configuration)}
        className={panelStyles.optionAction}
        onClick={() => setOpen(true)}
      >
        <Desktop aria-hidden />
        <span className={panelStyles.optionCopy}>
          <span>{t("Environment")}</span>
          <small className={panelStyles.environmentLabel}>
            {configuration.environment_bindings?.length
              ? t("{{count}} remote", {
                  count: configuration.environment_bindings.length,
                })
              : hasDeviceBrowser(configuration)
                ? t("Device Browser")
                : t("Local")}
          </small>
        </span>
      </Button>
      {open && (
        <SavedEnvironmentEditor
          latest={configuration}
          coordinatorThreadId={coordinatorThreadId}
          active={active}
          save={save}
          refresh={refresh}
          close={() => setOpen(false)}
        />
      )}
    </>
  );
}

function SavedEnvironmentEditor({
  latest: observed,
  coordinatorThreadId,
  active,
  save,
  refresh,
  close,
}: {
  latest: Configuration;
  coordinatorThreadId?: string | null;
  active: boolean;
  save: (version: number, patch: Patch) => Promise<unknown>;
  refresh: () => Promise<Configuration | undefined>;
  close: () => void;
}) {
  const { t } = useTranslation();
  const [base, setBase] = useState(observed);
  const [read, setRead] = useState<Configuration>();
  const latest = read && read.version > observed.version ? read : observed;
  const [patch, setPatch] = useState<Patch>({});
  const [error, setError] = useState<unknown>();
  const [saving, setSaving] = useState(false);
  const [reading, setReading] = useState(false);
  const kind = configurationErrorKind(error);
  const stale = base.version !== latest.version;
  const environment = useEnvironmentFields({
    configuration: base,
    latest,
    patch,
    coordinatorThreadId,
    directoriesAvailable: latest.working_directories_available !== false,
    acp: base.agent_source.kind === "acp_agent",
    onChange: (next) => {
      setPatch(next);
      if (kind === "validation") setError(undefined);
    },
  });
  const reread = async () => {
    setReading(true);
    try {
      const current = await refresh();
      if (current) {
        setRead(current);
        setError(undefined);
      }
    } finally {
      setReading(false);
    }
  };
  const submit = async () => {
    setSaving(true);
    setError(undefined);
    try {
      await save(base.version, patch);
      close();
    } catch (failure) {
      setError(failure);
      if (configurationErrorKind(failure) === "conflict") await reread();
    } finally {
      setSaving(false);
    }
  };
  return (
    <ModalFrame
      open
      onOpenChange={(open) => {
        if (!open && !saving) close();
      }}
      title={t("Environments")}
      closeLabel={t("Close")}
      footer={
        <div className={panelStyles.confirmActions}>
          <Button variant="outline" disabled={saving} onClick={close}>
            {t("Cancel")}
          </Button>
          <Button
            loading={saving}
            disabled={
              reading ||
              stale ||
              environment.invalid ||
              !Object.keys(patch).length ||
              kind === "conflict" ||
              kind === "uncertain"
            }
            onClick={() => void submit()}
          >
            {t("Save")}
          </Button>
        </div>
      }
    >
      {active && <p role="status">{t("Applies to next run")}</p>}
      <fieldset className="min-w-0" disabled={saving}>
        {environment.fields}
      </fieldset>
      {error != null && <ErrorNotice error={error} />}
      {(kind === "uncertain" || kind === "conflict") && !stale && (
        <Button
          variant="outline"
          loading={reading}
          onClick={() => void reread()}
        >
          {t("Refresh settings")}
        </Button>
      )}
      {stale && (
        <div role="status">
          <p>
            {t("Latest selections - version {{version}}", {
              version: latest.version,
            })}
          </p>
          <p>
            {t("Working directory source")}:{" "}
            {directoryModeLabel(latest.working_directory_mode, t)}
          </p>
          <EnvironmentsSummary value={latest} />
          <Button
            variant="outline"
            disabled={saving}
            onClick={() => {
              setPatch(rebaseDirectoryEdits(base, latest, patch));
              setBase(latest);
              setError(undefined);
            }}
          >
            {t("Keep my edits")}
          </Button>
        </div>
      )}
    </ModalFrame>
  );
}

function directoryModeLabel(
  mode: Configuration["working_directory_mode"],
  t: ReturnType<typeof useTranslation>["t"],
) {
  return mode === "project"
    ? t("Follow Project")
    : mode === "coordinator"
      ? t("Follow Coordinator")
      : t("Custom");
}

type RunChoiceProps = ModelControlProps & {
  catalog?: Schema<"ThreadSelectorCatalog">;
  agentId: string;
  defaultAgentId?: string;
  defaultModelId?: string | null;
  modelId?: string;
  disabled: boolean;
  onAgentChange: (value: string) => void;
  onModelChange: (value: string | undefined) => void;
  externalOptions?: ReactNode;
  quota?: ReactNode;
  quotaAlert?: string;
  externalModel?: string;
  externalModelId?: string;
  externalThinking?: string;
  externalLoading?: boolean;
  onExternalOptionsOpen?: () => void;
  active?: boolean;
  settingsError?: unknown;
  modelControlsError?: string | null;
  onClearControls?: () => void;
  onRefreshSettings?: () => void;
};

export function GuestModelBadge({
  model,
}: {
  model?: Schema<"ThreadModelDisplay"> | null;
}) {
  const { t } = useTranslation();
  if (!model) return null;
  const external = model.external;
  const agentName = model.agent_name || t("Default agent");
  const modelName =
    model.model_name ?? (external ? t("External ACP agent") : undefined);
  if (!modelName && !model.agent_name) return null;
  const displayName = external
    ? model.model_name || model.agent_name || t("External ACP agent")
    : (modelName ?? agentName);
  const thinking = model.thinking_summary
    ? modelControlMessage(model.thinking_summary, t)
    : undefined;
  const speed = model.fast;
  const speedDescription =
    speed === "on" || speed === "ultrafast"
      ? modelControlMessage(speedLabel(speed), t)
      : undefined;
  const label = t("Agent: {{agent}}. Model: {{model}}", {
    agent: agentName,
    model: modelName ?? agentName,
  });
  const title = [
    `${agentName} - ${modelName ?? agentName}`,
    thinking,
    speedDescription,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <div
      className={`${panelStyles.identity} ${panelStyles.readOnlyModel}`}
      aria-label={label}
      title={title}
    >
      <span className={panelStyles.modelSummary}>
        <ModelIdentity
          name={displayName}
          modelIdentity={
            external
              ? acpModelIdentity(
                  model.model_name ?? undefined,
                  model.model_id ?? undefined,
                  model.model_identity ?? undefined,
                )
              : (model.model_identity ?? undefined)
          }
        />
        {thinking && <small>{thinking}</small>}
        {!external && <SpeedIndicator speed={speed} />}
      </span>
    </div>
  );
}

export function ThreadRunChoices(props: RunChoiceProps) {
  const { t } = useTranslation();
  const { catalog, agentId, defaultAgentId, defaultModelId, modelId } = props;
  const agent = catalog?.agents.find(
    (item) => item.agent_id === (agentId || defaultAgentId),
  );
  const inheritedModelId = defaultModelId ?? agent?.model_id;
  const selectedModelId = modelId ?? inheritedModelId;
  const model = catalog?.models?.find(
    (item) => item.model_id === selectedModelId,
  );
  const thinking = thinkingLevelLabel(
    model?.thinking,
    props.controls.thinking,
    t,
  );
  const speed = selectedSpeedState(model?.fast?.state, props.controls.fast);
  const speedDescription =
    speed === "on" || speed === "ultrafast"
      ? modelControlMessage(speedLabel(speed), t)
      : undefined;
  const isAcp = agent?.kind === "acp_agent";
  const modelName =
    (isAcp ? (props.externalModel ?? t("External ACP agent")) : model?.name) ??
    (selectedModelId
      ? t("{{name}} (unavailable)", { name: selectedModelId })
      : t("Model unavailable"));
  const triggerDescription =
    [
      props.externalLoading ? t("Loading Agent options…") : undefined,
      !isAcp ? speedDescription : undefined,
      props.quotaAlert,
    ]
      .filter(Boolean)
      .join(" · ") || undefined;
  return (
    <div
      className={panelStyles.identity}
      aria-label={t("Agent: {{agent}}. Model: {{model}}", {
        agent: agent?.name ?? t("Default agent"),
        model: modelName,
      })}
      title={`${agent?.name ?? t("Default agent")} - ${modelName}`}
    >
      <ComposerSettings
        onOpen={isAcp ? props.onExternalOptionsOpen : undefined}
        loading={props.externalLoading}
        triggerDescription={triggerDescription}
        label={
          <span className={panelStyles.modelSummary}>
            {isAcp ? (
              <ModelIdentity
                name={props.externalModel || agent.name}
                modelIdentity={acpModelIdentity(
                  props.externalModel,
                  props.externalModelId,
                  agent.preset,
                )}
              />
            ) : (
              <ModelIdentity model={model} name={modelName} />
            )}
            {isAcp && props.externalThinking && (
              <small>{props.externalThinking}</small>
            )}
            {!isAcp && thinking && <small>{thinking}</small>}
            {!isAcp && <SpeedIndicator speed={speed} />}
            {props.quotaAlert && (
              <span
                className={panelStyles.quotaAlert}
                aria-hidden="true"
                data-quota-alert=""
              />
            )}
          </span>
        }
      >
        <AgentModelChoices {...props} />
      </ComposerSettings>
    </div>
  );
}

function AgentModelChoices({
  catalog,
  agentId,
  defaultAgentId,
  defaultModelId,
  modelId,
  controls,
  onControlsChange,
  disabled,
  onAgentChange,
  onModelChange,
  externalOptions,
  quota,
  active,
  settingsError,
  modelControlsError,
  onClearControls,
  onRefreshSettings,
}: RunChoiceProps) {
  const { t } = useTranslation();
  const settings = useComposerSettings()!;
  const agent = catalog?.agents.find(
    (item) => item.agent_id === (agentId || defaultAgentId),
  );
  const isAcp = agent?.kind === "acp_agent";
  const inheritedAgent = catalog?.agents.find(
    (item) => item.agent_id === defaultAgentId,
  );
  const inheritedModelId = defaultModelId ?? agent?.model_id;
  const agentGroups = [
    {
      label: t("Agents"),
      options: [
        ...(defaultAgentId
          ? [
              {
                value: "",
                label: inheritedAgent?.name ?? t("Default agent"),
                badge: t("Default"),
                metadata: acpProfileSummary(inheritedAgent),
                description:
                  inheritedAgent?.kind === "acp_agent"
                    ? `${t("Follow the project or app default.")} · ${inheritedAgent.agent_id}`
                    : t("Follow the project or app default."),
              },
            ]
          : []),
        ...(catalog?.agents ?? []).map((item) => {
          const itemModel = catalog?.models?.find(
            (candidate) => candidate.model_id === item.model_id,
          );
          const presetBrand = acpPresetBrand(item.preset);
          return {
            value: item.agent_id,
            label: item.name,
            description: item.agent_id,
            metadata: acpProfileSummary(item),
            badge: item.kind === "acp_agent" ? t("ACP agent") : undefined,
            icon:
              item.kind === "acp_agent" ? (
                presetBrand ? (
                  <ModelIcon modelIdentity={presetBrand} />
                ) : undefined
              ) : itemModel ? (
                <ModelIcon model={itemModel} />
              ) : undefined,
          };
        }),
        ...(agentId && !agent
          ? [
              {
                value: agentId,
                label: t("{{name}} (unavailable)", { name: agentId }),
                disabled: true,
              },
            ]
          : []),
      ],
    },
  ];
  const model = catalog?.models?.find(
    (item) => item.model_id === (modelId ?? inheritedModelId),
  );
  useEffect(() => {
    if (settings.page === "quota" && !quota) {
      settings.navigate("root");
    }
  }, [quota, settings]);
  if (settings.page === "model" && !isAcp)
    return (
      <ModelOptions
        models={catalog?.models ?? []}
        defaultModelId={inheritedModelId ?? undefined}
        defaultSource={defaultModelId != null ? "thread" : "agent"}
        value={modelId}
        disabled={disabled || !catalog}
        onChange={(next) => {
          onModelChange(next);
          settings.navigate("root");
        }}
      />
    );
  if (settings.page === "agent")
    return (
      <SettingsChoices
        searchLabel={t("Search agents")}
        searchPlaceholder={t("Search agents…")}
        emptyLabel={t("No matching agents.")}
        options={agentGroups[0].options}
        value={agentId}
        disabled={disabled || !catalog}
        onChange={(next) => {
          if (next !== agentId) onAgentChange(next);
          settings.navigate("root");
        }}
      />
    );
  return (
    <>
      {settings.page !== "quota" && active && (
        <p role="status">{t("Applies to next run")}</p>
      )}
      {settings.page !== "quota" && settingsError != null && (
        <ErrorNotice error={settingsError} retry={onRefreshSettings} />
      )}
      {settings.page !== "quota" && modelControlsError && (
        <div role="alert">
          <p>{modelControlsError}</p>
          <Button
            variant="outline"
            disabled={disabled}
            onClick={onClearControls}
          >
            {t("Clear saved model controls")}
          </Button>
        </div>
      )}
      {settings.page === "root" && (
        <SettingsRow
          label={t("Agent")}
          value={agent?.name ?? (agentId || t("Default agent"))}
          disabled={disabled || !catalog}
          onClick={() => settings.navigate("agent")}
        />
      )}
      {isAcp && externalOptions}
      {!isAcp && settings.page === "root" && (
        <SettingsRow
          label={t("Model")}
          value={
            <ModelIdentity
              model={model}
              name={
                model?.name ??
                t("{{name}} (unavailable)", {
                  name: modelId ?? inheritedModelId ?? t("Model"),
                })
              }
            />
          }
          disabled={disabled || !catalog}
          onClick={() => settings.navigate("model")}
        />
      )}
      {!isAcp && (
        <ModelControlPanel
          model={model}
          controls={controls}
          onControlsChange={onControlsChange}
          disabled={disabled || !catalog}
        />
      )}
      {quota}
    </>
  );
}
