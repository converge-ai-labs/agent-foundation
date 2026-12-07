import { useTranslation } from "../i18n";
import { ModelIcon, ModelIdentity } from "../shell/model-identity";
import { reasoningModeLabel } from "./reasoning-mode-picker";
import { acpProfileSummary } from "../configuration/acp-profile-summary";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { applyThreadMutation } from "./thread-updates";
import { refreshThread } from "./refresh";
import { useThread } from "./queries";
import { refreshActivity } from "./activity-updates";
import { Button, Checkbox, ModalFrame, SegmentedControl } from "a13n-ui";
import {
  SettingsChoice as ChoiceField,
  SettingsRow,
  SettingsSection,
  UnavailableSettingsRow,
} from "../shell/settings";
import layout from "../shell/workbench.module.css";
import { DebugData } from "../shell/debug";
import { useProjects, useSelectors, useTransport } from "../transport/context";
import { ApiError, result, type Schema } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import {
  EnvironmentsEditor,
  EnvironmentsSummary,
  invalidEnvironments,
} from "../configuration/environments";
import { incompatibleAcpEnvironment } from "../configuration/environment-selection";
import styles from "./conversation.module.css";

function useDirectoryModeLabels() {
  const { t } = useTranslation();
  return {
    custom: t("Custom"),
    project: t("Follow Project"),
    coordinator: t("Follow Coordinator"),
  };
}

function ConfigurationSummary({
  configuration,
  changed,
}: {
  configuration: Schema<"ResolvedThreadConfiguration">;
  changed?: readonly string[];
}) {
  const { t } = useTranslation();
  const modes = useDirectoryModeLabels();
  const { data: catalog } = useSelectors();
  const acp = configuration.agent_source.kind === "acp_agent";
  const show = (...fields: string[]) =>
    !changed || fields.some((field) => changed.includes(field));
  const resourceNames = (
    ids: string[] | undefined,
    resources: { resource_id: string; name: string }[] | undefined,
  ) =>
    ids
      ?.map(
        (id) =>
          resources?.find((resource) => resource.resource_id === id)?.name ??
          id,
      )
      .join(", ") || t("None");
  return (
    <dl className={styles.detailGrid}>
      {show("agent_id", "agent_source") && (
        <div>
          <dt>{t("Agent")}</dt>
          <dd>
            {catalog?.agents?.find(
              (agent) => agent.agent_id === configuration.agent_source.id,
            )?.name ?? configuration.agent_source.id}
          </dd>
        </div>
      )}
      {show("default_model_id", "agent_source", "agent_id") && (
        <div>
          <dt>{t("Default model")}</dt>
          <dd>
            {acp ? (
              t("Managed by the ACP agent")
            ) : configuration.default_model_id ? (
              <ModelIdentity
                model={catalog?.models?.find(
                  (model) => model.model_id === configuration.default_model_id,
                )}
                name={
                  catalog?.models?.find(
                    (model) =>
                      model.model_id === configuration.default_model_id,
                  )?.name ?? configuration.default_model_id
                }
              />
            ) : (
              t("Follow agent model")
            )}
          </dd>
        </div>
      )}
      {show(
        "working_directory_mode",
        "local_roots",
        "environment_profile_id",
        "environment_bindings",
        "default_environment",
      ) && (
        <div className={styles.detailLongRow}>
          <dt>{t("Environments")}</dt>
          <dd>
            <p>{modes[configuration.working_directory_mode ?? "custom"]}</p>
            <EnvironmentsSummary
              value={configuration}
              profiles={catalog?.environments}
            />
          </dd>
        </div>
      )}
      {show("harness_plugin_ids", "agent_source", "agent_id") && (
        <div>
          <dt>{t("Plugins")}</dt>
          <dd>
            {acp
              ? configuration.harness_plugin_ids?.length
                ? t("Saved for native agents: {{names}}", {
                    names: resourceNames(
                      configuration.harness_plugin_ids,
                      catalog?.harness_plugins,
                    ),
                  })
                : t("Unavailable")
              : resourceNames(
                  configuration.harness_plugin_ids,
                  catalog?.harness_plugins,
                )}
          </dd>
        </div>
      )}
      {show("environment_run_extension_ids") && (
        <div>
          <dt>{t("Run extensions")}</dt>
          <dd>
            {resourceNames(
              configuration.environment_run_extension_ids,
              catalog?.environment_run_extensions,
            )}
          </dd>
        </div>
      )}
      {show("mcp_server_ids") && (
        <div>
          <dt>{t("MCP servers")}</dt>
          <dd>
            {resourceNames(configuration.mcp_server_ids, catalog?.mcp_servers)}
          </dd>
        </div>
      )}
    </dl>
  );
}
export function ConversationConfiguration({
  threadId,
  reconcile,
  readOnly = false,
  actionsContainer,
}: {
  threadId: string;
  readOnly?: boolean;
  actionsContainer?: HTMLElement | null;
  reconcile: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const inspection = useQuery({
    queryKey: ["thread", threadId, "configuration"],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/configuration", {
          params: { path: { thread_id: threadId } },
          signal,
        }),
      ),
  });
  const [selectionEdits, setSelectionEdits] = useState(false);
  const [projectDialog, setProjectDialog] = useState(false);
  const applyButton = useRef<HTMLButtonElement>(null);
  const data = inspection.data;
  return (
    <div className={styles.form}>
      <ErrorNotice
        error={inspection.error}
        retry={() => void inspection.refetch()}
      />
      {inspection.isPending && <p role="status">{t("Loading settings…")}</p>}
      {data && (
        <>
          {data.next_run.configuration.agent_source.kind === "live" ? (
            <section>
              <h3>{t("Live executor")}</h3>
              <p>
                {t(
                  "Live voice has its own workspace and tools. Choose its model, voice and file access in General settings.",
                )}
              </p>
              <p>
                {t("Next model: {{model}}", {
                  model: data.next_model_id || t("Not configured"),
                })}
              </p>
            </section>
          ) : data.next_run.configuration.agent_source.kind === "bot" ? (
            <section>
              <h3>{t("Bot")}</h3>
              <p>
                <Link to="/settings/bot">{t("Bot settings")}</Link>
              </p>
              <p>
                {t("Next model: {{model}}", {
                  model: data.next_model_id || t("Not configured"),
                })}
              </p>
            </section>
          ) : data.next_run.configuration.agent_source.kind === "app" ? (
            <section>
              <h3>{data.next_run.configuration.agent_source.id}</h3>
              <Link to="/settings/apps">{t("App Plugins")}</Link>
            </section>
          ) : readOnly ? (
            <section>
              <h3>{t("Automatic organization")}</h3>
              <p>
                {t(
                  "This chat can only use its memory tools. It has no execution environment, shared tools, plugins, MCP servers or subagents.",
                )}
              </p>
              <p>
                {t("Next model: {{model}}", {
                  model: data.next_model_id || t("Not configured"),
                })}
              </p>
            </section>
          ) : (
            <section>
              <p className={styles.settingsHint}>
                {t(
                  "Changes apply to the next run, using the latest shared settings.",
                )}
              </p>
              <DebugData
                label={t("Where these settings come from")}
                value={{
                  provenance: data.next_run.provenance,
                  tool_search: data.next_tool_search,
                }}
              />
              {!readOnly && (
                <ThreadSelections
                  key={threadId}
                  threadId={threadId}
                  embedded
                  actionsContainer={actionsContainer}
                  onEditsChange={setSelectionEdits}
                  configuration={data.next_run.configuration}
                  coordinatorThreadId={data.coordinator_thread_id}
                  directoriesAvailable={data.working_directories_available}
                />
              )}
            </section>
          )}
          {!readOnly && data.next_run.configuration.project_id && (
            <section>
              <Button
                variant="outline"
                ref={applyButton}
                disabled={selectionEdits}
                onClick={() => setProjectDialog(true)}
              >
                {t("Apply Project defaults")}
              </Button>
              {selectionEdits && (
                <p className={styles.settingsHint}>
                  {t(
                    "Save or discard your chat settings before applying project defaults.",
                  )}
                </p>
              )}
              {projectDialog && (
                <ProjectDefaultsDialog
                  key={threadId}
                  threadId={threadId}
                  onClose={() => setProjectDialog(false)}
                  reconcile={reconcile}
                  trigger={applyButton}
                />
              )}
            </section>
          )}
          <details className={layout.details}>
            <summary>
              {data.capture_source === "active_operation"
                ? t("Current run settings")
                : t("Saved run settings")}
            </summary>
            {data.captured ? (
              <>
                <dl className={styles.detailGrid}>
                  <div>
                    <dt>{t("Agent")}</dt>
                    <dd>{data.captured.agent.name}</dd>
                  </div>
                  {data.captured.agent.source_kind !== "acp_agent" && (
                    <>
                      <div>
                        <dt>{t("Model")}</dt>
                        <dd>
                          {data.captured.agent.model_id || t("Not captured")}
                        </dd>
                      </div>
                      <div>
                        <dt>{t("Thinking (requested)")}</dt>
                        <dd>
                          {data.captured.agent.thinking_summary ??
                            t("Not captured")}
                        </dd>
                      </div>
                      <div>
                        <dt>{t("Reasoning mode (requested)")}</dt>
                        <dd>
                          {reasoningModeLabel(
                            data.captured.agent.reasoning_mode,
                          )}
                        </dd>
                      </div>
                    </>
                  )}
                  <div className={styles.detailLongRow}>
                    <dt>{t("Captured environments")}</dt>
                    <dd>
                      <EnvironmentsSummary
                        value={{
                          ...data.captured,
                          local_roots: data.captured.project_roots,
                        }}
                      />
                    </dd>
                  </div>
                  {(data.captured.agent.source_kind !== "acp_agent" ||
                    data.captured.capability_ids.length > 0) && (
                    <div>
                      <dt>{t("Capabilities")}</dt>
                      <dd>
                        {data.captured.capability_ids.join(", ") || t("None")}
                      </dd>
                    </div>
                  )}
                </dl>
                <DebugData
                  label={t("Configuration used")}
                  value={data.captured}
                />
              </>
            ) : (
              <p>
                {data.capture_source === "active_operation"
                  ? t("Starting the run. Its settings will appear shortly.")
                  : t("No captured configuration is available.")}
              </p>
            )}
          </details>
        </>
      )}
    </div>
  );
}
const projectDefaultsPaths = {
  defaults: "/api/threads/{thread_id}/project-defaults",
  environments: "/api/threads/{thread_id}/project-environments",
} as const;

function ProjectDefaultsDialog({
  threadId,
  onClose,
  reconcile,
  trigger,
}: {
  threadId: string;
  onClose: () => void;
  reconcile: () => void;
  trigger: React.RefObject<HTMLButtonElement | null>;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  type Mode = keyof typeof projectDefaultsPaths;
  const [mode, setMode] = useState<Mode>("defaults");
  const params = { path: { thread_id: threadId } };
  const preview = useQuery({
    queryKey: ["thread", threadId, "project-configuration-preview", mode],
    queryFn: ({ signal }) =>
      result(client.GET(projectDefaultsPaths[mode], { params, signal })),
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
    retry: false,
  });
  const reviewed = preview.data;
  const apply = useMutation({
    mutationFn: ({
      mode,
      reviewed,
    }: {
      mode: Mode;
      reviewed: Schema<"ProjectDefaultsPreview">;
    }) =>
      result(
        client.POST(projectDefaultsPaths[mode], {
          params,
          body: {
            expected_version: reviewed.expected_version,
            defaults_digest: reviewed.defaults_digest,
          },
        }),
      ),
    onSuccess: () => {
      reconcile();
      onClose();
    },
    onError: reconcile,
  });
  const stale = apply.error instanceof ApiError && apply.error.status === 409;
  const changes = Object.keys(reviewed?.patch ?? {});
  const incompatiblePreview =
    reviewed?.replacement.agent_source.kind === "acp_agent" &&
    incompatibleAcpEnvironment(reviewed.replacement);
  const applyLabel =
    mode === "environments" ? t("Apply environments") : t("Apply defaults");
  const refresh = () => {
    apply.reset();
    void preview.refetch();
  };
  return (
    <ModalFrame
      open
      onOpenChange={(open) => {
        if (!open && !apply.isPending) onClose();
      }}
      finalFocus={trigger}
      title={t("Apply Project defaults")}
      closeLabel={t("Close")}
      size="lg"
      footer={
        <>
          <Button
            variant="outline"
            disabled={apply.isPending}
            onClick={onClose}
          >
            {t("Cancel")}
          </Button>
          <Button
            loading={apply.isPending}
            disabled={
              !reviewed ||
              !changes.length ||
              incompatiblePreview ||
              preview.isFetching ||
              !!preview.error ||
              apply.isError
            }
            onClick={() => {
              if (reviewed) apply.mutate({ mode, reviewed });
            }}
          >
            {applyLabel}
          </Button>
        </>
      }
    >
      <div className={styles.form}>
        <SegmentedControl
          label={t("Project settings to apply")}
          value={mode}
          onValueChange={(value) => {
            apply.reset();
            setMode(value as Mode);
          }}
          options={[
            {
              value: "defaults",
              label: t("Defaults"),
              disabled: apply.isPending,
            },
            {
              value: "environments",
              label: t("Environments only"),
              disabled: apply.isPending,
            },
          ]}
        />
        {mode === "environments" && (
          <p>
            {t(
              "Environments only replaces the chat’s remote environments, or clears them if the Project has none. It keeps your Agent, model and other connections.",
            )}
          </p>
        )}
        {preview.isFetching ? (
          <p role="status">{t("Previewing changes…")}</p>
        ) : preview.error ? (
          <ErrorNotice error={preview.error} retry={refresh} />
        ) : (
          reviewed &&
          (changes.length ? (
            <div className={styles.detailGrid}>
              <section>
                <h4>
                  {t("Before - version {{version}}", {
                    version: reviewed.expected_version,
                  })}
                </h4>
                <ConfigurationSummary
                  configuration={reviewed.current}
                  changed={changes}
                />
              </section>
              <section>
                <h4>{t("After")}</h4>
                <ConfigurationSummary
                  configuration={reviewed.replacement}
                  changed={changes}
                />
              </section>
            </div>
          ) : (
            <p>{t("No changes to apply.")}</p>
          ))
        )}
        {incompatiblePreview && (
          <p>
            {t(
              "These defaults cannot be applied: local ACP agents require Full Control without remote Devices.",
            )}
          </p>
        )}
        {apply.error && (
          <>
            <ErrorNotice error={apply.error} />
            <p>
              {stale
                ? t(
                    "The chat or Project defaults changed. Refresh and review the preview before applying.",
                  )
                : t(
                    "Refresh and review the preview before applying. Nothing was retried.",
                  )}
            </p>
            <Button variant="outline" onClick={refresh}>
              {t("Refresh preview")}
            </Button>
          </>
        )}
      </div>
    </ModalFrame>
  );
}

export function ThreadSelections({
  threadId,
  configuration: current,
  coordinatorThreadId,
  directoriesAvailable = true,
  embedded = false,
  actionsContainer,
  onEditsChange,
}: {
  threadId: string;
  configuration: Schema<"ResolvedThreadConfiguration">;
  coordinatorThreadId?: string | null;
  directoriesAvailable?: boolean;
  embedded?: boolean;
  actionsContainer?: HTMLElement | null;
  onEditsChange?: (dirty: boolean) => void;
}) {
  const { t } = useTranslation();
  const transport = useTransport();
  const { client } = transport;
  const queries = useQueryClient();
  const selectors = useSelectors();
  const projects = useProjects();
  const [saved, setSaved] =
    useState<Schema<"ResolvedThreadConfiguration"> | null>(null);
  const latest = saved && saved.version > current.version ? saved : current;
  const [base, setBase] =
    useState<Schema<"ResolvedThreadConfiguration"> | null>(null);
  const configuration = base ?? latest;
  const [patch, updatePatch] = useState<Schema<"ThreadConfigurationPatch">>({});
  const agentId = patch.agent_id ?? configuration.agent_source.id;
  const agent = selectors.data?.agents.find(
    (item) => item.agent_id === agentId,
  );
  const acp =
    (agent?.kind ??
      (agentId === configuration.agent_source.id
        ? configuration.agent_source.kind
        : undefined)) === "acp_agent";
  const modes = useDirectoryModeLabels();
  const projectId =
    patch.project_id === undefined
      ? configuration.project_id
      : patch.project_id;
  const clearingFollowedProject =
    patch.project_id === null &&
    configuration.working_directory_mode === "project";
  const mode =
    patch.working_directory_mode ??
    (clearingFollowedProject
      ? "custom"
      : configuration.working_directory_mode) ??
    "custom";
  const project = projects.data?.find((item) => item.project_id === projectId);
  const owner = useThread(
    mode === "coordinator" && latest.working_directory_mode !== "coordinator"
      ? (coordinatorThreadId ?? "")
      : "",
  );
  const ownerConfiguration = owner.data?.thread.configuration;
  const projectDirectories = {
    local_roots: project?.roots ?? [],
    environment_bindings: project?.defaults?.environment_bindings ?? [],
    default_environment: project?.defaults?.default_environment ?? null,
  };
  const currentMode = latest.working_directory_mode ?? "custom";
  const followsCurrent =
    mode === currentMode && projectId === latest.project_id;
  const directories =
    mode === "custom"
      ? clearingFollowedProject
        ? projectDirectories
        : configuration
      : followsCurrent
        ? latest
        : mode === "project"
          ? projectDirectories
          : ownerConfiguration;
  const unavailable =
    mode !== "custom" &&
    (followsCurrent
      ? !directoriesAvailable
      : mode === "project"
        ? !project
        : !ownerConfiguration ||
          ownerConfiguration.working_directories_available === false);
  const environments = {
    ...configuration,
    ...directories,
    ...patch,
    environment_profile_id:
      patch.environment_profile_id ?? configuration.environment_profile_id,
  };
  const selection = { ...patch };
  if (acp) {
    delete selection.default_model_id;
    delete selection.harness_plugin_ids;
  }
  const setPatch = (next: Schema<"ThreadConfigurationPatch">) => {
    setBase(Object.keys(next).length ? configuration : null);
    updatePatch(next);
  };
  const withoutDirectories = () => {
    const next = { ...patch };
    delete next.local_roots;
    delete next.environment_bindings;
    delete next.default_environment;
    return next;
  };
  const chooseProject = (value: string) => {
    const next = withoutDirectories();
    if (value === (configuration.project_id ?? "")) {
      delete next.project_id;
      delete next.working_directory_mode;
    } else {
      next.project_id = value || null;
      if (value) next.working_directory_mode = "project";
      else delete next.working_directory_mode;
    }
    setPatch(next);
  };
  const chooseDirectoryMode = (value: string) => {
    const next = withoutDirectories();
    if (value === "custom") {
      if (mode === "custom") return;
      next.working_directory_mode = "custom";
      if (!followsCurrent || unavailable) {
        next.local_roots = unavailable ? [] : (environments.local_roots ?? []);
        next.environment_bindings = unavailable
          ? []
          : (environments.environment_bindings ?? []);
        next.default_environment = unavailable
          ? null
          : (environments.default_environment ?? null);
      }
    } else if (value === "project" || value === "coordinator") {
      if (value === currentMode && projectId === latest.project_id)
        delete next.working_directory_mode;
      else next.working_directory_mode = value;
    }
    setPatch(next);
  };
  const dirty = Object.keys(patch).length > 0;
  useEffect(() => onEditsChange?.(dirty), [onEditsChange, dirty]);
  useEffect(() => () => onEditsChange?.(false), [onEditsChange]);
  const stale = base !== null && base.version !== latest.version;
  const mutation = useMutation({
    mutationFn: () =>
      result(
        client.PATCH("/api/threads/{thread_id}/configuration", {
          params: { path: { thread_id: threadId } },
          body: { expected_version: configuration.version, patch: selection },
        }),
      ),
    onSuccess: (updated) => {
      applyThreadMutation(queries, updated);
      setSaved({
        ...updated.configuration,
        agent_source:
          updated.configuration.agent_source.kind === "live"
            ? { kind: "live", id: "live" }
            : updated.configuration.agent_source.kind === "bot"
              ? { kind: "bot", id: "bot" }
              : {
                  ...updated.configuration.agent_source,
                  kind: updated.configuration.agent_source.kind,
                },
      });
      updatePatch({});
      setBase(null);
    },
    onSettled: () => {
      refreshThread(queries, threadId, "configuration");
      refreshActivity(queries, transport, threadId);
    },
  });
  const actions = (
    <div className={styles.settingsActions}>
      {dirty && (
        <Button
          variant="ghost"
          aria-label={t("Discard selection edits")}
          disabled={mutation.isPending}
          onClick={() => {
            updatePatch({});
            setBase(null);
            mutation.reset();
          }}
        >
          {t("Discard")}
        </Button>
      )}

      {(!embedded || dirty) && (
        <Button
          loading={mutation.isPending}
          disabled={
            !Object.keys(selection).length ||
            mutation.isError ||
            stale ||
            unavailable ||
            invalidEnvironments(environments) ||
            (acp && incompatibleAcpEnvironment(environments))
          }
          onClick={() => mutation.mutate()}
        >
          {t("Save for next run")}
        </Button>
      )}
    </div>
  );
  const fields = (
    <fieldset className={styles.settingsFields} disabled={mutation.isPending}>
      <SettingsSection title={t("Agent & model")}>
        <ChoiceField
          label={t("Project")}
          value={projectId ?? ""}
          disabled={!!coordinatorThreadId}
          onValueChange={chooseProject}
          options={[
            { value: "", label: t("Without a project") },
            ...(projects.data ?? []).map((project) => ({
              value: project.project_id,
              label: project.name,
            })),
          ]}
        />
        <ChoiceField
          label={t("Agent")}
          value={agentId}
          onValueChange={(agent_id) => {
            const next: Schema<"ThreadConfigurationPatch"> = {
              ...patch,
              agent_id,
            };
            if (
              selectors.data?.agents.find((item) => item.agent_id === agent_id)
                ?.kind === "acp_agent"
            ) {
              delete next.default_model_id;
            }
            if (agent_id === configuration.agent_source.id)
              delete next.agent_id;
            setPatch(next);
          }}
          options={(selectors.data?.agents ?? []).map((agent) => ({
            value: agent.agent_id,
            label: agent.name,
            hint: acpProfileSummary(agent),
          }))}
        />
        {acp ? (
          <UnavailableSettingsRow
            label={t("Default model")}
            description={t(
              "Choose ACP models and options from Agent & Model in the composer.",
            )}
          />
        ) : (
          <ChoiceField
            label={t("Default model")}
            value={
              patch.default_model_id === undefined
                ? (configuration.default_model_id ?? "")
                : (patch.default_model_id ?? "")
            }
            onValueChange={(value) =>
              setPatch({ ...patch, default_model_id: value || null })
            }
            options={[
              { value: "", label: t("Follow Agent model") },
              ...(selectors.data?.models ?? []).map((model) => ({
                value: model.model_id,
                label: model.name,
                icon: <ModelIcon model={model} />,
              })),
            ]}
          />
        )}
      </SettingsSection>
      <SettingsSection title={t("Environments")}>
        <ChoiceField
          label={t("Working directory source")}
          value={mode}
          onValueChange={chooseDirectoryMode}
          options={[
            ...(projectId ? [{ value: "project", label: modes.project }] : []),
            ...(coordinatorThreadId
              ? [{ value: "coordinator", label: modes.coordinator }]
              : []),
            { value: "custom", label: modes.custom },
          ]}
        />
        <div className={layout.fieldGroup}>
          <EnvironmentsEditor
            value={environments}
            localAcp={acp}
            readOnlyDirectories={mode !== "custom"}
            directoriesUnavailable={unavailable}
            profiles={selectors.data?.environments}
            inheritedProfile={configuration.environment_profile_id}
            inheritLabel={t("Keep chat local mode")}
            onChange={(environments) => {
              const next = { ...patch, ...environments };
              if (
                next.environment_profile_id === undefined ||
                next.environment_profile_id ===
                  configuration.environment_profile_id
              )
                delete next.environment_profile_id;
              setPatch(next);
            }}
          />
          {acp &&
            mode !== "custom" &&
            !!environments.environment_bindings?.length && (
              <p className={styles.settingsHint}>
                {t(
                  "ACP agents cannot use remote working directories. Choose Custom to edit them.",
                )}
              </p>
            )}
        </div>
      </SettingsSection>
      <section className={styles.connectionSelections}>
        <SettingsSection title={t("Connections")}>
          {(
            [
              {
                key: "harness_plugin_ids",
                label: t("Plugins"),
                options: selectors.data?.harness_plugins,
              },
              {
                key: "environment_run_extension_ids",
                label: t("Run extensions"),
                options: selectors.data?.environment_run_extensions,
              },
              {
                key: "mcp_server_ids",
                label: t("MCP servers"),
                options: selectors.data?.mcp_servers,
              },
            ] as const
          ).map(({ key, label, options }) =>
            acp && key === "harness_plugin_ids" ? (
              <UnavailableSettingsRow
                key={key}
                label={label}
                description={t(
                  "Only native Harness agents use Harness plugins. Saved selections are kept.",
                )}
              />
            ) : (
              <div key={key}>
                <SettingsRow label={label}>
                  <span className={layout.hint}>
                    {options?.length
                      ? t("{{count}} selected", {
                          count: (patch[key] ?? configuration[key] ?? [])
                            .length,
                        })
                      : t("None configured")}
                  </span>
                </SettingsRow>
                {options?.map((option) => {
                  const selected = patch[key] ?? configuration[key] ?? [];
                  return (
                    <SettingsRow
                      key={option.resource_id}
                      label={option.name}
                      description={
                        key === "mcp_server_ids" ? (
                          <>
                            <Link
                              to={`/settings/source?path=${encodeURIComponent(option.source_path)}`}
                            >
                              {option.selected_tool_count == null
                                ? t("All tools")
                                : t("{{count}} selected tools", {
                                    count: option.selected_tool_count,
                                  })}
                            </Link>
                            {agent?.tool_search_mcp_servers?.includes(
                              option.resource_id,
                            ) && t(" - On demand")}
                          </>
                        ) : undefined
                      }
                      controlId={`thread-${threadId}-${key}-${option.resource_id}`}
                    >
                      <Checkbox
                        id={`thread-${threadId}-${key}-${option.resource_id}`}
                        checked={selected.includes(option.resource_id)}
                        disabled={mutation.isPending}
                        onCheckedChange={(checked) =>
                          setPatch({
                            ...patch,
                            [key]: checked
                              ? [...selected, option.resource_id]
                              : selected.filter(
                                  (id) => id !== option.resource_id,
                                ),
                          })
                        }
                      />
                    </SettingsRow>
                  );
                })}
              </div>
            ),
          )}
        </SettingsSection>
        <Link className={layout.hint} to="/settings/connections">
          {t("Manage connections")}
        </Link>
      </section>
      <ErrorNotice
        error={mutation.error || selectors.error || projects.error}
      />
      {(stale || mutation.isError) && (
        <div className={styles.warning}>
          <p>
            {t(
              "Your edits are based on version {{version}}. Review the latest settings below, then keep your edits to apply them to that version. Nothing was retried.",
              { version: configuration.version },
            )}
          </p>
          <h4>
            {t("Latest selections - version {{version}}", {
              version: latest.version,
            })}
          </h4>
          <ConfigurationSummary configuration={latest} />
          <Button
            variant="outline"
            onClick={() => {
              setBase(latest);
              mutation.reset();
            }}
          >
            {t("Keep my edits")}
          </Button>
        </div>
      )}
      {actionsContainer ? createPortal(actions, actionsContainer) : actions}
    </fieldset>
  );
  return embedded ? (
    fields
  ) : (
    <details className={layout.details}>
      <summary>{t("Change settings for the next run")}</summary>
      {fields}
    </details>
  );
}
