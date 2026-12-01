import {
  Button,
  ChoiceField,
  DisclosureSection,
  FormField,
  Input,
  Label,
  ModalFrame,
  SearchPicker,
  Switch,
} from "a13n-ui";
import { MonitorIcon, StackIcon } from "@phosphor-icons/react";
import { useQuery } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../../auth/context";
import { useWorkspace } from "../../../layout/workspace";
import { allPages, data, type Schema } from "../../../shared/api";
import { ErrorNotice } from "../../../shared/feedback";
import {
  FormSection,
  ExecutionFields,
  executionOverride,
  jsonObject,
  runOverride,
  TextAreaField,
} from "../../../shared/forms";
import { firstInvalidInput } from "../../../shared/forms/validation";
import { environmentTemplates } from "../../environments/api";
import { WorkingDirectory } from "../../environments/working-directory";
import { modelApi } from "../../models/api";
import {
  InheritIcon,
  mediaSelected,
} from "../../models/media-understanding-fields";
import {
  type AllowedHostsDraft,
  parseAllowedHosts,
  unrestrictedHosts,
} from "../run-configuration";
import { ModelOptions, MediaOptions } from "./model-options";
import { MemoryOptions } from "./memory-options";
import styles from "./composer.module.css";

export type OptionField =
  "agent" | "environment" | "run-environment" | "memories";

export function optionFieldId(field: OptionField) {
  return `run-option-${field}`;
}

/**
 * The environment a new Thread mounts as its primary one: a new environment
 * reserved from a template, or an existing one. Without a choice the agent's
 * own template is reserved when its first Run is accepted.
 */
export type EnvironmentChoice =
  Schema["ManagedEnvironmentCreate"] | Omit<Schema["MountCreate"], "name">;

/** What a message chooses for the Run it starts, beside its payload. */
type Options = Pick<
  Schema["NewThread"],
  "agent_revision_id" | "options" | "memories"
> & {
  agent_id?: string;
  environment?: EnvironmentChoice;
};

/** Overrides with their own controls; advanced JSON must not restate them. */
const dedicatedOverrides = ["model", "instructions", "media_understanding"];

function hostRulesError(
  result: ReturnType<typeof parseAllowedHosts>,
  t: TFunction,
) {
  if (!("error" in result)) return;
  if (result.error === "empty")
    return t(
      "Enter at least one host rule, or choose Deny all or Unrestricted.",
    );
  const { line } = result;
  return result.error === "regex"
    ? t("Line {{line}}: Enter a valid Python pattern after regex:.", { line })
    : t(
        "Line {{line}}: Enter an exact DNS hostname or IP address, without a URL, port, path, or wildcard.",
        { line },
      );
}

/** The next run's overrides, held beside the message they will be sent with. */
export function useRunOptions() {
  const { t } = useTranslation();
  const [agent, setAgent] = useState(""),
    [revision, setRevision] = useState(""),
    [model, setModel] = useState("");
  const [mediaUnderstanding, setMediaUnderstanding] = useState<
    Schema["MediaUnderstandingSelection"]
  >({});
  const [instructions, setInstructions] = useState("");
  const [overrideInstructions, setOverrideInstructions] = useState(false);
  const [environment, setEnvironment] = useState("inherit"),
    [workingDirectory, setWorkingDirectory] = useState("");
  const [runEnvironment, setRunEnvironment] = useState("inherit");
  const [runWorkingDirectory, setRunWorkingDirectory] = useState("");
  const [memories, setMemories] = useState<Schema["MemoryMount"][]>([]);
  /** Chips name what was chosen, so the picked labels travel with the values. */
  const [labels, setLabels] = useState<{
    environment?: string;
    runEnvironment?: string;
    agent?: string;
  }>({});
  const [requestLimit, setRequestLimit] = useState("");
  const [advanced, setAdvanced] = useState("{}");
  const [execution, setExecution] = useState<Schema["ExecutionOverride"]>({});
  const [allowedHosts, setAllowedHosts] = useState(unrestrictedHosts);
  const values = {
    requestLimit,
    execution,
    allowedHosts,
    agent,
    revision,
    model,
    mediaUnderstanding,
    instructions,
    overrideInstructions,
    environment,
    workingDirectory,
    runEnvironment,
    runWorkingDirectory,
    memories,
    labels,
    advanced,
  };
  let modified = true;
  try {
    modified = !!(
      agent ||
      revision ||
      requestLimit ||
      model ||
      overrideInstructions ||
      memories.length ||
      environment !== "inherit" ||
      runEnvironment !== "inherit" ||
      allowedHosts.mode !== "unrestricted" ||
      mediaSelected(mediaUnderstanding).length ||
      executionOverride(execution, t) ||
      Object.keys(jsonObject(advanced)).length
    );
  } catch {
    /* Invalid draft still counts as a local change. */
  }
  return {
    modified,
    realtimeDisabledReason:
      allowedHosts.mode !== "unrestricted"
        ? t(
            "Voice calls cannot use these host rules. Choose Unrestricted in Run options or switch to a text model.",
          )
        : undefined,
    reset: () => {
      setAgent("");
      setRevision("");
      setRequestLimit("");
      setModel("");
      setInstructions("");
      setOverrideInstructions(false);
      setMediaUnderstanding({});
      setExecution({});
      setEnvironment("inherit");
      setWorkingDirectory("");
      setRunEnvironment("inherit");
      setRunWorkingDirectory("");
      setMemories([]);
      setLabels({});
      setAdvanced("{}");
      setAllowedHosts(unrestrictedHosts);
    },
    /** Every choice at once, so a dialog dismissed without applying can put them back. */
    values,
    restore: (saved: typeof values) => {
      setAgent(saved.agent);
      setRevision(saved.revision);
      setRequestLimit(saved.requestLimit);
      setModel(saved.model);
      setMediaUnderstanding(saved.mediaUnderstanding);
      setInstructions(saved.instructions);
      setOverrideInstructions(saved.overrideInstructions);
      setEnvironment(saved.environment);
      setWorkingDirectory(saved.workingDirectory);
      setRunEnvironment(saved.runEnvironment);
      setRunWorkingDirectory(saved.runWorkingDirectory);
      setMemories(saved.memories);
      setLabels(saved.labels);
      setAdvanced(saved.advanced);
      setExecution(saved.execution);
      setAllowedHosts(saved.allowedHosts);
    },
    allowedHosts,
    setAllowedHosts,
    execution,
    setExecution,
    mediaUnderstanding,
    setMediaUnderstanding,
    overrideInstructions,
    setOverrideInstructions,
    agent,
    setAgent,
    revision,
    setRevision,
    requestLimit,
    setRequestLimit,
    model,
    setModel,
    instructions,
    setInstructions,
    environment,
    setEnvironment: (value: string) => {
      setEnvironment(value);
      setWorkingDirectory("");
    },
    workingDirectory,
    setWorkingDirectory,
    runEnvironment,
    setRunEnvironment: (value: string) => {
      setRunEnvironment(value);
      setRunWorkingDirectory("");
    },
    runWorkingDirectory,
    setRunWorkingDirectory,
    memories,
    setMemories,
    advanced,
    setAdvanced,
    labels,
    setLabels,
    build: ({ realtime = false } = {}): Options => {
      const limit = realtime && requestLimit ? Number(requestLimit) : undefined;
      if (
        limit !== undefined &&
        (!Number.isInteger(limit) || limit < 1 || limit > 10000)
      )
        throw new Error(t("Enter a model request limit between 1 and 10,000."));
      const extra = jsonObject(advanced);
      for (const key of dedicatedOverrides)
        if (key in extra)
          throw new Error(
            t(
              "The {{field}} field cannot be edited in advanced run configuration.",
              { field: key },
            ),
          );
      const override = runOverride({
        ...extra,
        ...(model ? { model } : {}),
        ...(mediaSelected(mediaUnderstanding).length
          ? { media_understanding: mediaUnderstanding }
          : {}),
        ...(overrideInstructions ? { instructions } : {}),
      });
      const policy = executionOverride(execution, t);
      const hostRules = parseAllowedHosts(
        realtime ? unrestrictedHosts : allowedHosts,
      );
      if ("error" in hostRules) throw new Error(hostRulesError(hostRules, t));
      const runOptions: NonNullable<Schema["NewThread"]["options"]> = {
        ...(Object.keys(override).length ? { overrides: override } : {}),
        ...(limit ? { max_usage: { requests: limit } } : {}),
        ...(policy ? { execution: policy } : {}),
        ...(hostRules.hosts !== undefined
          ? { configuration: { allowed_hosts: hostRules.hosts } }
          : {}),
      };
      if (runEnvironment === "none") {
        runOptions.environment = { mode: "none" };
      } else if (runEnvironment.startsWith("template:")) {
        runOptions.environment = {
          mode: "fresh",
          template_id: runEnvironment.slice(9),
        };
      } else if (runEnvironment.startsWith("instance:")) {
        runOptions.environment = {
          mode: "existing",
          environment_id: runEnvironment.slice(9),
          ...(runWorkingDirectory
            ? { working_directory: runWorkingDirectory }
            : {}),
        };
      }
      return {
        agent_id: agent || undefined,
        agent_revision_id: revision || undefined,
        ...(Object.keys(runOptions).length ? { options: runOptions } : {}),
        ...(memories.length ? { memories } : {}),
        ...(environment === "inherit"
          ? {}
          : {
              environment: environment.startsWith("template:")
                ? { template_id: environment.slice(9) }
                : {
                    environment_id: environment.slice(9),
                    ...(workingDirectory
                      ? { working_directory: workingDirectory }
                      : {}),
                  },
            }),
      };
    },
  };
}

export type RunOptionsState = ReturnType<typeof useRunOptions>;
export type RunOptionValues = RunOptionsState["values"];

export function RunOptionsDialog({
  options,
  showAgent = true,
  newThread = true,
  agentId,
  open,
  onOpenChange,
  onCancel,
  focus,
  realtime = false,
}: {
  realtime?: boolean;
  options: RunOptionsState;
  showAgent?: boolean;
  newThread?: boolean;
  agentId?: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Closes the dialog and puts back the choices it opened with. */
  onCancel: () => void;
  focus?: OptionField;
}) {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace } = useWorkspace();
  const [validation, setValidation] = useState<unknown>();
  const [configurationOpen, setConfigurationOpen] = useState(false);
  const [executionOpen, setExecutionOpen] = useState(false);
  const executionFields = useRef<HTMLDivElement>(null);
  const [hostValidationAttempt, setHostValidationAttempt] = useState(0);
  const hostRulesField = useRef<HTMLTextAreaElement>(null);
  const initialHostRestriction = useRef(
    options.allowedHosts.mode !== "unrestricted",
  );
  initialHostRestriction.current = options.allowedHosts.mode !== "unrestricted";
  useEffect(() => {
    if (open) {
      setValidation(undefined);
      setConfigurationOpen(initialHostRestriction.current);
      setExecutionOpen(false);
      setHostValidationAttempt(0);
    }
  }, [open]);
  useEffect(() => {
    if (!hostValidationAttempt) return;
    const field = hostRulesField.current;
    field?.focus({ preventScroll: true });
    field?.closest('[data-slot="field"]')?.scrollIntoView({ block: "nearest" });
  }, [hostValidationAttempt]);
  const hostError = realtime
    ? undefined
    : hostRulesError(parseAllowedHosts(options.allowedHosts), t);
  const choices = useQuery({
    queryKey: ["run-options", workspace.id, newThread],
    enabled: open,
    queryFn: async ({ signal }) => {
      const api = modelApi(client, workspace.id);
      const [agents, models, templates, environments] = await Promise.all([
        allPages((cursor) =>
          client
            .workspace(workspace.id)
            .GET("/api/v1/agents", {
              params: { query: { cursor, archived: false } },
              signal,
            })
            .then(data),
        ),
        allPages((cursor) =>
          api.models(signal, cursor, undefined, undefined, true),
        ),
        allPages((cursor) =>
          environmentTemplates(client, workspace.id, signal, cursor),
        ),
        allPages((cursor) =>
          client
            .workspace(workspace.id)
            .GET("/api/v1/environments", {
              params: { query: { cursor } },
              signal,
            })
            .then(data),
        ),
      ]);
      return { agents, models, templates, environments };
    },
  });
  const selectedEnvironment = choices.data?.environments.find(
    (item) => options.environment === `instance:${item.id}`,
  );
  useEffect(() => {
    if (!open || !focus) return;
    const timer = setTimeout(
      () => document.getElementById(optionFieldId(focus))?.focus(),
      0,
    );
    return () => clearTimeout(timer);
  }, [open, focus]);
  // Each choice is its name, with what choosing it does on a quieter line.
  const inheritEnvironment = {
    value: "inherit",
    label: t("Inherit"),
    icon: <InheritIcon />,
  };
  const environmentOptions = [
    ...(choices.data?.templates ?? []).map((template) => ({
      value: `template:${template.id}`,
      label: template.name,
      description: template.enabled ? t("Create from template") : t("Disabled"),
      disabled: !template.enabled,
      icon: <StackIcon size={20} className={styles.optionGlyph} />,
    })),
    // A deleted environment is never mounted again.
    ...(choices.data?.environments ?? [])
      .filter((item) => item.status !== "deleting" && item.status !== "deleted")
      .map((item) => ({
        value: `instance:${item.id}`,
        label: item.name,
        description: `${t("Reuse existing")} · ${item.id}`,
        keywords: [item.id],
        icon: <MonitorIcon size={20} className={styles.optionGlyph} />,
      })),
  ];
  const runEnvironmentOptions = [
    inheritEnvironment,
    { value: "none", label: t("No primary environment") },
    ...environmentOptions,
  ];
  return (
    <ModalFrame
      open={open}
      // Dismissing is cancelling; only Apply keeps the changes.
      onOpenChange={(next) => (next ? onOpenChange(true) : onCancel())}
      size="md"
      title={t("Run options")}
      description={t(
        "Changes apply to the next run only. Unchanged settings are inherited.",
      )}
      closeLabel={t("Close")}
      footer={
        <div className={styles.settingsFooter}>
          <Button
            type="button"
            variant="ghost"
            disabled={!options.modified}
            onClick={() => {
              options.reset();
              setValidation(undefined);
              setHostValidationAttempt(0);
            }}
          >
            {t("Restore defaults")}
          </Button>
          <div className={styles.settingsActions}>
            <Button type="button" variant="outline" onClick={onCancel}>
              {t("Cancel")}
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                if (hostError) {
                  setValidation(undefined);
                  setConfigurationOpen(true);
                  setHostValidationAttempt((attempt) => attempt + 1);
                  return;
                }
                const invalid = firstInvalidInput(executionFields.current);
                if (invalid) {
                  setExecutionOpen(true);
                  if (executionOpen) invalid.reportValidity();
                  setValidation(new Error(invalid.validationMessage));
                  return;
                }
                try {
                  options.build({ realtime });
                  setValidation(undefined);
                  onOpenChange(false);
                } catch (error) {
                  setValidation(error);
                }
              }}
            >
              {t("Apply")}
            </Button>
          </div>
        </div>
      }
    >
      <div className={styles.settingsPanel}>
        <ErrorNotice error={choices.error} />
        <FormSection title={t("Model and instructions")}>
          <ModelOptions
            options={options}
            models={choices.data?.models}
            agentId={options.agent || agentId}
            revisionId={
              options.revision ||
              choices.data?.agents.find(
                (agent) => agent.id === (options.agent || agentId),
              )?.default_revision_id ||
              undefined
            }
          />
          <div className={styles.instructionsRow}>
            <div className={styles.instructionsLabel}>
              <Label htmlFor="run-option-instructions">
                {t("Override instructions")}
              </Label>
              <p
                id="run-option-instructions-hint"
                className={styles.settingsHint}
              >
                {t("Replace the agent's instructions for this run.")}
              </p>
            </div>
            <Switch
              id="run-option-instructions"
              aria-describedby="run-option-instructions-hint"
              checked={options.overrideInstructions}
              onCheckedChange={(value) =>
                options.setOverrideInstructions(value === true)
              }
            />
          </div>
          {options.overrideInstructions && (
            <TextAreaField
              label={t("Instructions override")}
              value={options.instructions}
              onChange={options.setInstructions}
              rows={4}
            />
          )}
        </FormSection>
        <div className={styles.settingsDisclosures}>
          <DisclosureSection
            className={styles.settingsGroup}
            title={t("Run environment")}
            defaultOpen={focus === "run-environment"}
          >
            <FormField
              data-field-layout="stacked"
              label={t("Primary environment for this run")}
              description={t(
                "Inherit follows the conversation. Create from template reserves a fresh instance for this run; reuse selects an exact existing instance. Retries keep the accepted instance. Conversation mounts are unchanged.",
              )}
            >
              <SearchPicker
                id="run-option-run-environment"
                label={t("Primary environment for this run")}
                placeholder={t("Search environments")}
                emptyMessage={t("No matching environments")}
                value={options.runEnvironment}
                groups={[
                  { label: t("Environment"), options: runEnvironmentOptions },
                ]}
                onValueChange={(value) => {
                  options.setRunEnvironment(value);
                  options.setLabels((previous) => ({
                    ...previous,
                    runEnvironment: runEnvironmentOptions.find(
                      (item) => item.value === value,
                    )?.label,
                  }));
                }}
              />
            </FormField>
            {open && options.runEnvironment.startsWith("instance:") && (
              <WorkingDirectory
                key={options.runEnvironment}
                value={options.runWorkingDirectory}
                onChange={options.setRunWorkingDirectory}
              />
            )}
          </DisclosureSection>
          <DisclosureSection
            className={styles.settingsGroup}
            title={t("Execution policy")}
            open={executionOpen}
            onOpenChange={setExecutionOpen}
            keepMounted
          >
            <div ref={executionFields}>
              <ExecutionFields
                value={options.execution}
                onChange={options.setExecution}
              />
            </div>
          </DisclosureSection>
          <DisclosureSection
            className={styles.settingsGroup}
            title={t("Run configuration")}
            open={configurationOpen}
            onOpenChange={setConfigurationOpen}
          >
            {realtime && (
              <p className={styles.settingsHint}>
                {t("Host rules are unavailable for realtime voice calls.")}
              </p>
            )}
            {(!realtime || options.allowedHosts.mode !== "unrestricted") && (
              <>
                <ChoiceField
                  data-field-layout="stacked"
                  label={t("Allowed hosts")}
                  value={options.allowedHosts.mode}
                  onValueChange={(mode) => {
                    setHostValidationAttempt(0);
                    options.setAllowedHosts((draft) => ({
                      ...draft,
                      mode: mode as AllowedHostsDraft["mode"],
                    }));
                  }}
                  options={[
                    { value: "unrestricted", label: t("Unrestricted") },
                    {
                      value: "deny-all",
                      label: t("Deny all"),
                      disabled: realtime,
                    },
                    {
                      value: "specific",
                      label: t("Allow specific hosts"),
                      disabled: realtime,
                    },
                  ]}
                  description={
                    realtime
                      ? undefined
                      : t(
                          "Host rules check the normalized hostname only. They do not isolate DNS or IP traffic. Rules are frozen when the run is accepted and cannot change during steering.",
                        )
                  }
                />
                {!realtime && options.allowedHosts.mode === "specific" && (
                  <TextAreaField
                    ref={hostRulesField}
                    label={t("Host rules")}
                    hint={t(
                      "One rule per line: an exact DNS hostname, an IP address, or regex:<pattern>. A pattern must match the entire normalized hostname.",
                    )}
                    placeholder={
                      "api.example.com\n192.0.2.10\nregex:.*\\.example\\.com"
                    }
                    value={options.allowedHosts.text}
                    onChange={(text) =>
                      options.setAllowedHosts((draft) => ({ ...draft, text }))
                    }
                    error={hostValidationAttempt ? hostError : undefined}
                    rows={4}
                    code
                  />
                )}
              </>
            )}
          </DisclosureSection>
          <DisclosureSection
            className={styles.settingsGroup}
            title={t("Advanced overrides")}
          >
            <MediaOptions options={options} />
            <TextAreaField
              label={t("Overrides (JSON)")}
              hint={t(
                "Model parameters, tools, skills and other agent overrides. Model, instructions and media use the controls above.",
              )}
              value={options.advanced}
              onChange={options.setAdvanced}
              code
              rows={7}
            />
            {realtime && (
              <FormField label={t("Model request limit")}>
                <Input
                  type="number"
                  min={1}
                  max={10000}
                  value={options.requestLimit}
                  onChange={(event) =>
                    options.setRequestLimit(event.target.value)
                  }
                />
              </FormField>
            )}
            <FormField label={t("Pinned agent revision ID")}>
              <Input
                value={options.revision}
                onChange={(event) => options.setRevision(event.target.value)}
              />
            </FormField>
          </DisclosureSection>
          {newThread && (
            <DisclosureSection
              className={styles.settingsGroup}
              title={t("Conversation setup")}
              defaultOpen={
                !!focus && ["agent", "environment", "memories"].includes(focus)
              }
            >
              <p className={styles.settingsHint}>
                {t("Agent, environment and memories for the new conversation.")}
              </p>
              {showAgent && (
                <ChoiceField
                  id="run-option-agent"
                  placeholder={t("Inherit")}
                  value={options.agent || "inherit"}
                  onValueChange={(value) => {
                    options.setAgent(value === "inherit" ? "" : value);
                    options.setRevision("");
                    options.setLabels((previous) => ({
                      ...previous,
                      agent: choices.data?.agents.find(
                        (item) => item.id === value,
                      )?.name,
                    }));
                  }}
                  label={t("Agent")}
                  options={[
                    { value: "inherit", label: t("Inherit") },
                    ...(choices.data?.agents ?? []).map((agent) => ({
                      value: agent.id,
                      label: agent.name,
                    })),
                  ]}
                />
              )}
              <FormField
                label={t("Environment")}
                description={t(
                  "Create from template allocates a new environment. Reuse existing keeps the same environment and its retained files, including across sessions. A stopped environment starts again when the run needs it.",
                )}
              >
                <SearchPicker
                  id="run-option-environment"
                  label={t("Environment")}
                  placeholder={t("Search environments")}
                  emptyMessage={t("No matching environments")}
                  value={options.environment}
                  groups={[
                    {
                      label: t("Environment"),
                      options: [inheritEnvironment, ...environmentOptions],
                    },
                  ]}
                  onValueChange={(value) => {
                    options.setEnvironment(value);
                    options.setLabels((previous) => ({
                      ...previous,
                      environment: environmentOptions.find(
                        (option) => option.value === value,
                      )?.label,
                    }));
                  }}
                />
              </FormField>
              {selectedEnvironment && open && (
                <WorkingDirectory
                  key={selectedEnvironment.id}
                  value={options.workingDirectory}
                  onChange={options.setWorkingDirectory}
                />
              )}
              {open && <MemoryOptions options={options} focus={focus} />}
            </DisclosureSection>
          )}
        </div>
        <ErrorNotice error={validation} />
      </div>
    </ModalFrame>
  );
}
