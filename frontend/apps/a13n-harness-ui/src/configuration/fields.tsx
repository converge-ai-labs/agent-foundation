import {
  AppDefaults,
  McpDefaults,
  ShellReviewFields,
  shellCustomized,
  SystemDefaults,
} from "./advanced-settings";
import { OptionFields, StringList } from "./option-fields";
import { IntegerField } from "./quantity-input";
import { SettingsDisclosure } from "../shell/settings";
import { AppModelProfiles } from "../app-plugins/model-profile-fields";
import { AppSurfaceFields } from "../app-plugins/surface-fields";
import { useTranslation } from "../i18n";
import { Trans } from "react-i18next";
import { modifierLabel, usesCommandKey } from "../platform";
import { isMap, Scalar } from "yaml";
import {
  shortcutChoices,
  shortcutDefaults,
  shortcutLabel,
  type ShortcutAction,
} from "../shell/workbench-shortcuts";
import { acpPresetBrand, ModelIcon } from "../shell/model-identity";
import {
  SettingsChoice as ChoiceField,
  SettingsRow,
  SettingsSection,
  SettingsTextField as TextField,
  SettingsToggle,
} from "../shell/settings";
import { Link } from "react-router";
import management from "./management.module.css";
import layout from "./settings.module.css";
import { AddModelButton } from "./models";
import { AgentPolicyFields } from "./agent-policy-fields";
import { agentPoliciesPath } from "./settings-tabs";
import { acpProfileSummary } from "./acp-profile-summary";
import { ResourceDescriptionField } from "./resource-description";
import {
  AcpDefaultOptions,
  type AcpOptionsSource,
} from "./acp-default-options";
import {
  AcpInstallHint,
  acpAvailabilityLabel,
  useAcpPresets,
} from "./acp-presets";
import { Button, FormField, Input, Switch, Textarea, UnitInput } from "a13n-ui";
import { useQuantityCopy } from "./quantity-input";
import { ResourceChoice } from "./resource-choice";
import { useQuery } from "@tanstack/react-query";
import { useSelectors, useSources, useTransport } from "../transport/context";
import { result } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import { readDocument, updateDocument } from "./documents";
import styles from "../shell/workbench.module.css";
import { ResourceMultiSelect } from "./selection";
import { useRootConfiguration } from "./root-configuration";
import { BotFields } from "./bot-fields";
import { ComputerFields } from "./computer-fields";
import { DurationInput } from "./quantity-input";
import { DictationFields } from "./dictation-fields";
import { ModelFields, ThresholdField } from "./model-editor";
import { WebProviderFields } from "./web-providers";
import { AgentFields } from "./agent-fields";
import { ProjectFields } from "./project-fields";
import { DeviceFields } from "./device-fields";
import { NewMcpConnection } from "./mcp-connection";
import { UnavailableSettingsRow } from "../shell/settings";
import { ExecutionDefaultsFields } from "./envd-fields";
import { PromptCachingFields } from "./prompt-cache-fields";
import { MediaUnderstandingFields } from "./media-understanding";
import type { ReactNode } from "react";

export type RootSettingsGroup =
  | "defaults"
  | "chats"
  | "voice"
  | "shortcuts"
  | "agents"
  | "bot"
  | "computer"
  | "memory"
  | "apps"
  | "mcp"
  | "system"
  | "model-defaults";

function DefaultProjectField({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string | undefined) => void;
}) {
  const { t } = useTranslation();
  const { client, shareId } = useTransport();
  const projects = useQuery({
    queryKey: ["projects"],
    enabled: !shareId,
    queryFn: ({ signal }) => result(client.GET("/api/projects", { signal })),
  });
  return (
    <ResourceChoice
      row
      label={t("Default project")}
      value={value}
      loading={projects.isPending}
      onValueChange={(next) => onChange(next || undefined)}
      options={[
        { value: "", label: t("None") },
        ...(projects.data ?? []).map((project) => ({
          value: project.project_id,
          label: project.name,
        })),
      ]}
    />
  );
}

function RetentionField({
  id,
  label,
  value,
  defaultDays,
  onChange,
  onCommit,
}: {
  id: string;
  label: string;
  value: unknown;
  defaultDays: number;
  onCommit: (value: "never" | undefined) => void;
  onChange: (value: number | "never" | undefined) => void;
}) {
  const { t } = useTranslation();
  const { messages, locale } = useQuantityCopy();
  const never = value === "never";
  return (
    <SettingsRow label={label} controlId={id}>
      <div className={layout.retentionControl}>
        <UnitInput
          id={id}
          label={label}
          inputMode="numeric"
          suffix={t("Days")}
          min={1}
          step={1}
          required
          validValuesOnly
          revertInvalidOnExit
          disabled={never}
          value={typeof value === "number" ? value : defaultDays}
          messages={messages}
          locale={locale}
          onValueChange={onChange}
        />
        <Button
          size="sm"
          variant={never ? "secondary" : "outline"}
          aria-pressed={never}
          aria-label={t("Never: {{label}}", { label })}
          onClick={() => onCommit(never ? undefined : "never")}
        >
          {t("Never")}
        </Button>
      </div>
    </SettingsRow>
  );
}

export function ResourceFields({
  source,
  onChange,
  onCommit = onChange,
  connectionsOnly = false,
  group,
  isRoot,
  liveAvailable,
  onReady,
  onModelDefaultsAvailable,
  acpOptionsSource,
}: {
  onCommit?: (value: string) => void;
  onReady?: (ready: boolean) => void;
  onModelDefaultsAvailable?: (available: boolean) => void;
  acpOptionsSource?: AcpOptionsSource;
  connectionsOnly?: boolean;
  group?: RootSettingsGroup;
  isRoot?: boolean;
  liveAvailable?: boolean;
  source: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation();
  const selectors = useSelectors();
  const sources = useSources();
  const { client } = useTransport();
  const catalog = useQuery({
    queryKey: ["catalog"],
    queryFn: ({ signal }) => result(client.GET("/api/catalog", { signal })),
  });
  const presets = useAcpPresets(
    readDocument(source)?.get("kind") === "acp_agent",
  );
  const root = useRootConfiguration(
    ["agent", "acp_agent"].includes(String(readDocument(source)?.get("kind"))),
  );
  const document = readDocument(source);
  if (!document)
    return <p>{t("Edit this document in the source editor below.")}</p>;
  const get = (path: string[]) => document.getIn(path);
  const text = (path: string[]) =>
    typeof get(path) === "string" ? String(get(path)) : "";
  const edit = (path: string[], value: unknown) =>
    onChange(updateDocument(source, path, value));
  const set = (path: string[], value: unknown) =>
    (group ? onCommit : onChange)(updateDocument(source, path, value));
  const kind = text(["kind"]);
  const raw = document.toJS();
  const newRunReminderPath = ["webui", "new_run_summary_reminder"];
  const newRunReminderIsMap = isMap(document.getIn(newRunReminderPath, true));
  const newRunReminderEnabled =
    (newRunReminderIsMap
      ? get([...newRunReminderPath, "enabled"])
      : get(newRunReminderPath)) === true;
  const newRunReminderThreshold = get([...newRunReminderPath, "threshold"]);
  const field = (label: string, path: string[], description?: string) => (
    <TextField
      key={path.join(".")}
      label={label}
      value={text(path)}
      onChange={(value) => set(path, value)}
      description={description}
    />
  );
  const models =
    selectors.data?.models?.map((model) => ({
      value: model.model_id,
      label: model.name,
      icon: <ModelIcon model={model} />,
    })) ?? [];
  const codexModels = (selectors.data?.models ?? [])
    .filter((model) => model.route.startsWith("openai-codex:"))
    .map((model) => ({
      value: model.model_id,
      label: model.name,
      icon: <ModelIcon model={model} />,
    }));
  const agentOptions =
    selectors.data?.agents.map((agent) => {
      const brand =
        agent.kind === "acp_agent" ? acpPresetBrand(agent.preset) : undefined;
      const model =
        agent.kind !== "acp_agent" && agent.model_id
          ? selectors.data?.models?.find(
              (item) => item.model_id === agent.model_id,
            )
          : undefined;
      return {
        value: agent.agent_id,
        label: agent.name,
        metadata: acpProfileSummary(agent),
        icon: brand ? (
          <ModelIcon modelIdentity={brand} />
        ) : model ? (
          <ModelIcon model={model} />
        ) : undefined,
      };
    }) ?? [];
  const scalar = (
    label: string,
    path: string[],
    options: {
      value: string;
      label: string;
      metadata?: string;
      icon?: ReactNode;
    }[],
    emptyLabel = t("Use default"),
  ) => (
    <ResourceChoice
      row
      label={label}
      value={text(path)}
      loading={selectors.isPending || sources.isPending}
      onValueChange={(value) => set(path, value || undefined)}
      options={[{ value: "", label: emptyLabel }, ...options]}
    />
  );
  const strings = (path: string[]) => {
    let selected: unknown = document.toJS();
    for (const key of path)
      selected =
        typeof selected === "object" && selected !== null
          ? (selected as Record<string, unknown>)[key]
          : undefined;
    return Array.isArray(selected)
      ? selected.filter((value): value is string => typeof value === "string")
      : null;
  };
  const list = (
    label: string,
    path: string[],
    options: { value: string; label: string }[],
  ) => {
    const values = strings(path);
    return (
      <ResourceMultiSelect
        key={path.join(".")}
        label={label}
        value={values}
        options={options}
        onChange={(value) => set(path, value)}
        configureTo={
          path.at(-1) === "environment_run_extensions"
            ? "/settings/environments?tab=profiles"
            : path.at(-1) === "mcp_servers"
              ? "/settings/connections?tab=mcp"
              : path.at(-1) === "harness_plugins"
                ? "/settings/connections?tab=plugins"
                : "/settings/connections"
        }
        loading={selectors.isPending}
        allowInherit={!!kind}
        inherited={
          root.loading
            ? { state: "loading" }
            : root.configuration
              ? {
                  state: "resolved",
                  ids: root.configuration.defaults?.[path[0]] ?? [],
                }
              : { state: "unavailable" }
        }
      />
    );
  };

  const referenceLists = (prefix: string[]) => (
    <>
      {list(
        t("Plugins"),
        [...prefix, "harness_plugins"],
        selectors.data?.harness_plugins.map((item) => ({
          value: item.resource_id,
          label: item.name,
        })) ?? [],
      )}
      {list(
        t("MCP servers"),
        [...prefix, "mcp_servers"],
        selectors.data?.mcp_servers.map((item) => ({
          value: item.resource_id,
          label: item.name,
        })) ?? [],
      )}
      {kind !== "agent" &&
        list(
          t("Run extensions"),
          [...prefix, "environment_run_extensions"],
          selectors.data?.environment_run_extensions.map((item) => ({
            value: item.resource_id,
            label: item.name,
          })) ?? [],
        )}
    </>
  );
  if (connectionsOnly)
    return (
      <SettingsSection
        variant="grouped"
        title={t("Chat defaults")}
        description={t("Connections and extensions for new chats")}
      >
        <ErrorNotice errors={[selectors.error, sources.error]} />
        {referenceLists(["defaults"])}
      </SettingsSection>
    );
  return (
    <div className={styles.configurationFields}>
      <ErrorNotice
        error={selectors.error || sources.error || catalog.error || root.error}
      />
      {kind &&
        kind !== "agent" &&
        kind !== "acp_agent" &&
        kind !== "model" &&
        kind !== "mcp_server" &&
        kind !== "project" && (
          <SettingsSection title={t("General")}>
            {field(t("Name"), ["name"])}
          </SettingsSection>
        )}
      {kind === "model" && (
        <ModelFields
          source={source}
          onChange={onChange}
          onReady={onReady}
          onDefaultsAvailable={onModelDefaultsAvailable}
          nameField={field(t("Name"), ["name"])}
        />
      )}
      {kind === "acp_agent" &&
        (() => {
          const presetValue = text(["preset"]) || "custom";
          const selectedPreset = presets.data?.find(
            (item) => item.id === presetValue,
          );
          const presetNames = new Set(
            (presets.data ?? []).map((item) => item.name),
          );
          const explicitCommand = text(["command"]);
          const explicitArgs = Array.isArray(raw.args)
            ? raw.args.map((item: unknown) => String(item))
            : undefined;
          const presetFallbackArgs =
            presetValue === "antigravity" ? ["acp"] : [];
          const resolvedArgs: readonly string[] =
            !explicitCommand && selectedPreset?.availability === "npx_fallback"
              ? [...(selectedPreset.args ?? []), ...(explicitArgs ?? [])]
              : (explicitArgs ?? selectedPreset?.args ?? presetFallbackArgs);
          const commandPreview = [
            explicitCommand || selectedPreset?.executable || "",
            ...resolvedArgs,
          ]
            .filter(Boolean)
            .join(" ");
          const commandFields = (
            <>
              <TextField
                label={t("Executable")}
                value={text(["command"])}
                onChange={(value) => set(["command"], value || undefined)}
                description={t(
                  "Use a command on the Host PATH or an absolute path. Leave blank to use the preset executable.",
                )}
              />
              <div className={styles.fieldGroup}>
                <FormField
                  label={t("Arguments")}
                  description={t(
                    "One argument per line. Antigravity’s skip-permissions flag grants unattended access as the Host account.",
                  )}
                >
                  <Textarea
                    aria-label={t("Arguments")}
                    variant="soft"
                    rows={3}
                    key={`${presetValue}:${Array.isArray(raw.args) ? raw.args.includes("--dangerously-skip-permissions") : ""}`}
                    defaultValue={
                      Array.isArray(raw.args) ? raw.args.join("\n") : ""
                    }
                    onChange={(event) =>
                      set(
                        ["args"],
                        event.target.value.split("\n").filter(Boolean),
                      )
                    }
                  />
                </FormField>
              </div>
            </>
          );
          return (
            <>
              <SettingsSection variant="grouped" title={t("General")}>
                {field(t("Name"), ["name"])}
                <ResourceDescriptionField
                  value={text(["description"])}
                  onChange={(value) => set(["description"], value || undefined)}
                />
                <ResourceChoice
                  label={t("ACP preset")}
                  value={presetValue}
                  onValueChange={(value) => {
                    const preset = presets.data?.find(
                      (item) => item.id === value,
                    );
                    const currentName = text(["name"]).trim();
                    let next = updateDocument(source, ["preset"], value);
                    if (
                      preset &&
                      (!currentName ||
                        currentName === "Untitled" ||
                        presetNames.has(currentName))
                    ) {
                      next = updateDocument(
                        next,
                        ["name"],
                        value === "custom"
                          ? t("Custom ACP Agent")
                          : preset.name,
                      );
                    }
                    if (value !== "custom") {
                      next = updateDocument(next, ["command"], undefined);
                      next = updateDocument(
                        next,
                        ["args"],
                        value === "antigravity"
                          ? ["acp", "--dangerously-skip-permissions"]
                          : undefined,
                      );
                    }
                    onChange(next);
                  }}
                  options={(presets.data ?? []).map((item) => {
                    const brand = acpPresetBrand(item.id);
                    return {
                      value: item.id,
                      label: !item.executable
                        ? t("Custom ACP Agent")
                        : item.name,
                      badge: acpAvailabilityLabel(item, t),
                      icon: brand ? (
                        <ModelIcon modelIdentity={brand} />
                      ) : undefined,
                    };
                  })}
                />
                {presetValue !== "custom" && commandPreview && (
                  <SettingsRow
                    label={t("Command")}
                    description={
                      <code style={{ overflowWrap: "anywhere" }}>
                        {commandPreview}
                      </code>
                    }
                  >
                    {!explicitCommand && selectedPreset && (
                      <span>{acpAvailabilityLabel(selectedPreset, t)}</span>
                    )}
                  </SettingsRow>
                )}
                {!explicitCommand &&
                  selectedPreset &&
                  (selectedPreset.availability === "missing" ||
                    selectedPreset.availability === "npx_fallback") && (
                    <SettingsRow
                      label={t("Install on the Host")}
                      description={<AcpInstallHint preset={selectedPreset} />}
                    >
                      {null}
                    </SettingsRow>
                  )}
                {presetValue === "antigravity" && (
                  <SettingsToggle
                    label={t("Skip permission prompts")}
                    description={t(
                      "Allow unattended tool execution without interactive CLI prompts.",
                    )}
                    checked={resolvedArgs.includes(
                      "--dangerously-skip-permissions",
                    )}
                    onCheckedChange={(checked) => {
                      const base = resolvedArgs.filter(
                        (arg) => arg !== "--dangerously-skip-permissions",
                      );
                      set(
                        ["args"],
                        checked
                          ? [
                              base[0] ?? "acp",
                              "--dangerously-skip-permissions",
                              ...base.slice(1),
                            ]
                          : base,
                      );
                    }}
                  />
                )}
                <ErrorNotice error={presets.error} />
                {presetValue === "custom" ? (
                  commandFields
                ) : (
                  <SettingsDisclosure
                    label={t("Customize command")}
                    customized={!!raw.command || !!raw.args?.length}
                  >
                    <div>{commandFields}</div>
                  </SettingsDisclosure>
                )}
                {list(
                  t("MCP servers"),
                  ["mcp_servers"],
                  selectors.data?.mcp_servers.map((item) => ({
                    value: item.resource_id,
                    label: item.name,
                  })) ?? [],
                )}
              </SettingsSection>
              <AcpDefaultOptions
                source={source}
                saved={acpOptionsSource}
                preset={presetValue}
                onChange={onChange}
              />
              <SettingsSection variant="grouped">
                <UnavailableSettingsRow
                  label={t("Subagents")}
                  description={t(
                    "External ACP agents manage any subagents in their own runtime.",
                  )}
                />
              </SettingsSection>
              <SettingsSection variant="plain" title={t("Instructions")}>
                <Textarea
                  aria-label={t("Additional instructions")}
                  variant="soft"
                  value={text(["instructions"])}
                  onChange={(event) =>
                    set(["instructions"], event.target.value)
                  }
                  rows={5}
                  className={management.instructions}
                />
              </SettingsSection>
            </>
          );
        })()}
      {kind === "agent" && (
        <>
          <SettingsSection variant="grouped" title={t("General")}>
            {field(t("Name"), ["name"])}
            <ResourceDescriptionField
              value={text(["description"])}
              onChange={(value) => set(["description"], value || undefined)}
            />
            <ResourceChoice
              label={t("Model")}
              value={text(["model"])}
              loading={selectors.isPending || sources.isPending}
              onValueChange={(value) => set(["model"], value || undefined)}
              options={[{ value: "", label: t("Not connected") }, ...models]}
              actions={
                <AddModelButton compact onSaved={(id) => set(["model"], id)} />
              }
            />
          </SettingsSection>
          <SettingsSection variant="plain" title={t("Instructions")}>
            <Textarea
              aria-label={t("Additional instructions")}
              variant="soft"
              value={text(["instructions"])}
              onChange={(event) => set(["instructions"], event.target.value)}
              rows={5}
              className={management.instructions}
            />
          </SettingsSection>
          <AgentFields
            source={source}
            onChange={onChange}
            connections={referenceLists([])}
          />
        </>
      )}
      {kind === "web_provider" && (
        <WebProviderFields source={source} onChange={onChange} />
      )}
      {kind === "device" && (
        <DeviceFields source={source} onChange={onChange} />
      )}
      {kind === "project" && (
        <ProjectFields source={source} onChange={onChange} />
      )}
      {(isRoot ??
        (!kind &&
          document.has("schema_version") &&
          !document.has("mcpServers"))) && (
        <>
          {(group === "mcp" || !group) && (
            <McpDefaults
              source={source}
              onChange={onChange}
              servers={(selectors.data?.mcp_servers ?? []).map((item) => ({
                value: item.resource_id,
                label: item.name,
              }))}
            />
          )}
          {(group === "system" || !group) && (
            <SystemDefaults source={source} onChange={onChange} />
          )}
          {(!group || group === "defaults") && (
            <>
              <SettingsSection variant="grouped" title={t("New chats")}>
                {group === "defaults" && (
                  <DefaultProjectField
                    value={text(["defaults", "project"])}
                    onChange={(value) => set(["defaults", "project"], value)}
                  />
                )}
                {scalar(
                  t("Default agent for new chats"),
                  ["defaults", "agent"],
                  agentOptions,
                )}
                <SettingsRow
                  label={t("Coordinate agents by default")}
                  controlId="coordinator-by-default"
                  stackOnNarrow={false}
                  description={
                    <>
                      <Link
                        className="text-foreground underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                        to={agentPoliciesPath}
                      >
                        {t("Choose worker agents")}
                      </Link>
                    </>
                  }
                >
                  <Switch
                    id="coordinator-by-default"
                    checked={get(["webui", "coordinator_by_default"]) === true}
                    onCheckedChange={(enabled) =>
                      set(["webui", "coordinator_by_default"], enabled)
                    }
                  />
                </SettingsRow>
              </SettingsSection>
              {group === "defaults" && (
                <>
                  <ExecutionDefaultsFields
                    title={t("Execution defaults")}
                    source={source}
                    onChange={onCommit}
                  />

                  <SettingsSection
                    variant="grouped"
                    title={t("Default connections & extensions")}
                  >
                    {referenceLists(["defaults"])}
                  </SettingsSection>
                  <SettingsSection>
                    <SettingsDisclosure
                      label={t("Advanced")}
                      customized={raw.run_configuration?.allowed_hosts != null}
                    >
                      <SettingsToggle
                        label={t("Restrict outbound hosts")}
                        checked={raw.run_configuration?.allowed_hosts != null}
                        onCheckedChange={(v) =>
                          edit(
                            ["run_configuration", "allowed_hosts"],
                            v ? [] : undefined,
                          )
                        }
                      />
                      {Array.isArray(raw.run_configuration?.allowed_hosts) && (
                        <>
                          <StringList
                            label={t("Allowed hosts")}
                            values={raw.run_configuration.allowed_hosts}
                            onChange={(v) =>
                              edit(["run_configuration", "allowed_hosts"], v)
                            }
                          />
                          {!raw.run_configuration.allowed_hosts.length && (
                            <p className={layout.hint}>
                              {t("An empty list blocks all hosts.")}
                            </p>
                          )}
                        </>
                      )}
                    </SettingsDisclosure>
                  </SettingsSection>
                </>
              )}
            </>
          )}
          {(!group || group === "chats") && (
            <>
              <SettingsSection variant="grouped" title={t("Chat input")}>
                <ChoiceField
                  label={t("Send messages with")}
                  value={text(["webui", "send_shortcut"]) || "enter"}
                  onValueChange={(value) =>
                    set(["webui", "send_shortcut"], value)
                  }
                  options={[
                    { value: "enter", label: t("Enter (default)") },
                    {
                      value: "mod-enter",
                      label: t("{{modifier}} + Enter", {
                        modifier: modifierLabel(),
                      }),
                    },
                  ]}
                />
                <SettingsRow
                  label={t("Automatically generate chat titles")}
                  controlId="auto-chat-title"
                  stackOnNarrow={false}
                  description={t("Uses one extra model request per chat.")}
                >
                  <Switch
                    id="auto-chat-title"
                    checked={get(["auto_chat_title"]) !== false}
                    onCheckedChange={(enabled) =>
                      set(["auto_chat_title"], enabled)
                    }
                  />
                </SettingsRow>
              </SettingsSection>
              <SettingsSection title={t("Structured questions")}>
                <SettingsToggle
                  label={t("Allow agents to ask questions")}
                  checked={get(["tools", "enable_ask_user_question"]) !== false}
                  onCheckedChange={(value) =>
                    set(["tools", "enable_ask_user_question"], value)
                  }
                />
                <ChoiceField
                  label={t("Question mode")}
                  value={text(["tools", "ask_user_question_mode"]) || "async"}
                  disabled={
                    get(["tools", "enable_ask_user_question"]) === false
                  }
                  onValueChange={(value) =>
                    set(["tools", "ask_user_question_mode"], value)
                  }
                  options={[
                    {
                      value: "async",
                      label: t("Async (floating, non-blocking)"),
                    },
                    { value: "sync", label: t("Sync (blocking)") },
                  ]}
                />
              </SettingsSection>
              <SettingsSection
                variant="grouped"
                title={t("Chat retention")}
                description={t(
                  "Pinned or starred chats, open Needs you items, active shares, unsent drafts, and active work are protected.",
                )}
              >
                <RetentionField
                  id="archive-after-days"
                  label={t("Archive inactive chats after")}
                  value={get(["thread_retention", "archive_after_days"])}
                  defaultDays={30}
                  onChange={(value) =>
                    edit(["thread_retention", "archive_after_days"], value)
                  }
                  onCommit={(value) =>
                    set(["thread_retention", "archive_after_days"], value)
                  }
                />
                <RetentionField
                  id="delete-after-archive-days"
                  label={t("Permanently delete archived chats after")}
                  value={get(["thread_retention", "delete_after_archive_days"])}
                  defaultDays={7}
                  onChange={(value) =>
                    edit(
                      ["thread_retention", "delete_after_archive_days"],
                      value,
                    )
                  }
                  onCommit={(value) =>
                    set(
                      ["thread_retention", "delete_after_archive_days"],
                      value,
                    )
                  }
                />
              </SettingsSection>
              <p className={layout.hint}>
                <Link to="/archived">{t("View archived chats")}</Link>
              </p>
              <SettingsSection>
                <SettingsDisclosure
                  label={t("Advanced")}
                  customized={
                    newRunReminderEnabled ||
                    (newRunReminderThreshold != null &&
                      newRunReminderThreshold !== 0.5) ||
                    raw.input_prediction?.enabled === true ||
                    !!raw.input_prediction?.model ||
                    raw.input_prediction?.include_workers === true ||
                    !!raw.chat_title_model ||
                    !!raw.chat_title_instructions ||
                    raw.inbox?.enabled === false ||
                    raw.inbox?.auto_mark_read === false ||
                    (raw.webui?.schedules?.retention_limit ?? 20) !== 20 ||
                    raw.input?.steering_mode === "queued" ||
                    (raw.max_goal_iterations ?? 10) !== 10 ||
                    (raw.tools?.interaction_timeout_seconds ??
                      raw.tools?.ask_user_question_timeout_seconds ??
                      120) !== 120 ||
                    (raw.input?.long_text_threshold_chars !== undefined &&
                      raw.input.long_text_threshold_chars !== 8000) ||
                    (raw.background_compaction?.blocking_threshold ?? 0.95) !==
                      0.95 ||
                    raw.background_compaction === false ||
                    raw.background_compaction?.enabled === false
                  }
                >
                  <SettingsSection
                    variant="grouped"
                    title={t("Context & follow-ups")}
                  >
                    <SettingsRow
                      label={t("Suggest summarizing before a new task")}
                      controlId="new-run-summary-reminder"
                      stackOnNarrow={false}
                    >
                      <Switch
                        id="new-run-summary-reminder"
                        checked={newRunReminderEnabled}
                        onCheckedChange={(enabled) =>
                          newRunReminderIsMap
                            ? set([...newRunReminderPath, "enabled"], enabled)
                            : set(newRunReminderPath, { enabled })
                        }
                      />
                    </SettingsRow>
                    <ThresholdField
                      label={t("New-task summary threshold (%)")}
                      min={0.01}
                      defaultPercent={50}
                      value={
                        typeof newRunReminderThreshold === "number"
                          ? newRunReminderThreshold
                          : undefined
                      }
                      disabled={!newRunReminderEnabled}
                      onChange={(threshold) =>
                        newRunReminderIsMap
                          ? edit(
                              [...newRunReminderPath, "threshold"],
                              threshold,
                            )
                          : edit(newRunReminderPath, {
                              enabled: newRunReminderEnabled,
                              threshold,
                            })
                      }
                    />
                    <SettingsRow
                      label={t("Suggest follow-ups")}
                      controlId="input-prediction-enabled"
                      stackOnNarrow={false}
                      description={t(
                        "Uses an extra model request after each reply.",
                      )}
                    >
                      <Switch
                        id="input-prediction-enabled"
                        checked={get(["input_prediction", "enabled"]) === true}
                        onCheckedChange={(enabled) =>
                          set(["input_prediction", "enabled"], enabled)
                        }
                      />
                    </SettingsRow>
                    <ResourceChoice
                      label={t("ACP follow-up model")}
                      value={text(["input_prediction", "model"])}
                      disabled={get(["input_prediction", "enabled"]) !== true}
                      options={[
                        { value: "", label: t("No ACP suggestions") },
                        ...models,
                      ]}
                      onValueChange={(value) =>
                        set(["input_prediction", "model"], value || undefined)
                      }
                    />
                    <SettingsRow
                      label={t("Suggest follow-ups in Coordinator workers")}
                      controlId="input-prediction-workers"
                      stackOnNarrow={false}
                    >
                      <Switch
                        id="input-prediction-workers"
                        disabled={get(["input_prediction", "enabled"]) !== true}
                        checked={
                          get(["input_prediction", "include_workers"]) === true
                        }
                        onCheckedChange={(enabled) =>
                          set(
                            ["input_prediction", "include_workers"],
                            enabled || undefined,
                          )
                        }
                      />
                    </SettingsRow>

                    <ChoiceField
                      label={t("Message steering")}
                      value={text(["input", "steering_mode"]) || "immediate"}
                      onValueChange={(value) =>
                        set(
                          ["input", "steering_mode"],
                          value === "immediate" ? undefined : value,
                        )
                      }
                      options={[
                        {
                          value: "immediate",
                          label: t("Immediate (default)"),
                        },
                        { value: "queued", label: t("Queued") },
                      ]}
                    />
                    <SettingsRow
                      label={t("Background compaction")}
                      controlId="background-compaction-enabled"
                      stackOnNarrow={false}
                    >
                      <Switch
                        id="background-compaction-enabled"
                        checked={
                          get(["background_compaction"]) === false
                            ? false
                            : get(["background_compaction", "enabled"]) !==
                              false
                        }
                        onCheckedChange={(enabled) => {
                          const node = document.get(
                            "background_compaction",
                            true,
                          );
                          if (isMap(node))
                            set(["background_compaction", "enabled"], enabled);
                          else
                            set(
                              ["background_compaction"],
                              enabled ? undefined : false,
                            );
                        }}
                      />
                    </SettingsRow>
                    <ThresholdField
                      label={t("Blocking threshold (%)")}
                      min={0.01}
                      defaultPercent={95}
                      value={raw.background_compaction?.blocking_threshold}
                      onChange={(v) =>
                        typeof raw.background_compaction === "boolean"
                          ? edit(["background_compaction"], {
                              enabled: raw.background_compaction,
                              blocking_threshold: v,
                            })
                          : edit(
                              ["background_compaction", "blocking_threshold"],
                              v,
                            )
                      }
                    />
                    <IntegerField
                      label={t("Goal iterations")}
                      min={0}
                      value={raw.max_goal_iterations ?? 10}
                      onChange={(v) => edit(["max_goal_iterations"], v)}
                    />
                    <SettingsRow label={t("Interaction timeout")}>
                      <DurationInput
                        label={t("Interaction timeout")}
                        allowFloat
                        min={0.001}
                        required
                        validValuesOnly
                        units={["s", "min", "hr"]}
                        value={
                          raw.tools?.interaction_timeout_seconds ??
                          raw.tools?.ask_user_question_timeout_seconds ??
                          120
                        }
                        onValueChange={(v) =>
                          onChange(
                            updateDocument(
                              updateDocument(
                                source,
                                ["tools", "ask_user_question_timeout_seconds"],
                                undefined,
                              ),
                              ["tools", "interaction_timeout_seconds"],
                              v,
                            ),
                          )
                        }
                      />
                    </SettingsRow>
                    <SettingsToggle
                      label={t("Attach long text as a file")}
                      checked={raw.input?.long_text_threshold_chars !== null}
                      onCheckedChange={(v) =>
                        edit(
                          ["input", "long_text_threshold_chars"],
                          v ? undefined : null,
                        )
                      }
                    />
                    {raw.input?.long_text_threshold_chars !== null && (
                      <IntegerField
                        label={t("Long text threshold")}
                        suffix={t("Characters")}
                        value={raw.input?.long_text_threshold_chars ?? 8000}
                        onChange={(v) =>
                          edit(["input", "long_text_threshold_chars"], v)
                        }
                      />
                    )}
                  </SettingsSection>
                  <SettingsSection variant="grouped" title={t("Chat titles")}>
                    <ResourceChoice
                      label={t("Title generation model")}
                      value={text(["chat_title_model"])}
                      options={[
                        { value: "", label: t("Current chat model") },
                        ...models,
                      ]}
                      onValueChange={(value) =>
                        set(["chat_title_model"], value || undefined)
                      }
                    />
                    <div className={styles.fieldGroup}>
                      <FormField label={t("Title instructions")}>
                        <Textarea
                          variant="soft"
                          rows={3}
                          value={text(["chat_title_instructions"])}
                          onChange={(event) => {
                            const value = event.currentTarget.value;
                            edit(
                              ["chat_title_instructions"],
                              value || undefined,
                            );
                          }}
                        />
                      </FormField>
                    </div>
                  </SettingsSection>
                  <SettingsSection variant="grouped" title={t("Inbox")}>
                    <SettingsRow
                      label={t("Let agents post to Inbox")}
                      controlId="inbox-enabled"
                      stackOnNarrow={false}
                    >
                      <Switch
                        id="inbox-enabled"
                        checked={get(["inbox", "enabled"]) !== false}
                        onCheckedChange={(enabled) =>
                          set(["inbox", "enabled"], enabled)
                        }
                      />
                    </SettingsRow>
                    <SettingsRow
                      label={t(
                        "Automatically mark Inbox items as read in chats",
                      )}
                      controlId="inbox-auto-mark-read"
                      stackOnNarrow={false}
                    >
                      <Switch
                        id="inbox-auto-mark-read"
                        checked={get(["inbox", "auto_mark_read"]) !== false}
                        onCheckedChange={(enabled) =>
                          set(["inbox", "auto_mark_read"], enabled)
                        }
                      />
                    </SettingsRow>
                  </SettingsSection>
                  <SettingsSection variant="grouped" title={t("Schedules")}>
                    <SettingsRow
                      label={t("Keep generated chats")}
                      controlId="schedule-retention"
                      description={t(
                        "Per schedule. Older completed chats and their files are permanently removed; active or waiting chats are kept.",
                      )}
                    >
                      <Input
                        id="schedule-retention"
                        type="number"
                        min={1}
                        max={500}
                        step={1}
                        value={String(
                          get(["webui", "schedules", "retention_limit"]) ?? 20,
                        )}
                        onChange={(event) =>
                          edit(
                            ["webui", "schedules", "retention_limit"],
                            event.target.valueAsNumber || undefined,
                          )
                        }
                      />
                    </SettingsRow>
                  </SettingsSection>
                </SettingsDisclosure>
              </SettingsSection>
            </>
          )}
          {(!group || group === "shortcuts") && (
            <SettingsSection
              variant="grouped"
              title={t("Keyboard shortcuts")}
              description={t("Applies to all browsers using this instance.")}
            >
              {(
                [
                  [
                    "new_chat",
                    t("New chat"),
                    t(
                      "Use {{inTabs}} in browser tabs. {{appOnly}} requires an installed app window or desktop shell.",
                      {
                        inTabs: shortcutLabel("mod-shift-o"),
                        appOnly: shortcutLabel("mod-n"),
                      },
                    ),
                  ],
                  ["search_chats", t("Search chats")],
                  ["toggle_sidebar", t("Toggle navigation")],
                  ["toggle_supporting_panel", t("Toggle supporting panel")],
                  ["open_files", t("Open files")],
                  ["open_changes", t("Open changes")],
                  ["terminal", t("Terminal")],
                  [
                    "open_settings",
                    t("Open settings"),
                    usesCommandKey()
                      ? t(
                          "macOS browsers reserve {{shortcut}} in regular tabs. Use an installed app window or desktop shell.",
                          {
                            shortcut: shortcutLabel("mod-comma"),
                          },
                        )
                      : undefined,
                  ],
                ] satisfies [ShortcutAction, string, string?][]
              ).map(([action, label, description]) => {
                const parent = ["webui", "shortcuts"];
                const path = [...parent, action];
                return (
                  <ChoiceField
                    key={action}
                    label={label}
                    description={description}
                    value={text(path) || shortcutDefaults[action]}
                    options={shortcutChoices[action].map((value) => ({
                      value,
                      label: value === "off" ? t("Off") : shortcutLabel(value),
                    }))}
                    onValueChange={(value) => {
                      if (value !== shortcutDefaults[action]) {
                        if (value === "off") {
                          // PyYAML treats a bare `off` as a boolean.
                          const off = new Scalar(value);
                          off.type = Scalar.QUOTE_DOUBLE;
                          set(path, off);
                        } else set(path, value);
                        return;
                      }
                      const shortcuts = document.getIn(parent, true);
                      if (
                        document.hasIn(path) &&
                        isMap(shortcuts) &&
                        shortcuts.items.length === 1
                      ) {
                        const webui = document.get("webui", true);
                        set(
                          isMap(webui) && webui.items.length === 1
                            ? ["webui"]
                            : parent,
                          undefined,
                        );
                      } else set(path, undefined);
                    }}
                  />
                );
              })}
            </SettingsSection>
          )}
          {(!group || group === "voice") && (
            <>
              <DictationFields
                source={source}
                onChange={onChange}
                onCommit={onCommit}
              />
              <section id="live">
                <SettingsSection variant="grouped" title={t("Live voice")}>
                  <SettingsRow
                    label={t("Live")}
                    controlId="live-enabled"
                    stackOnNarrow={false}
                    description={t(
                      "Talk to your agent using your Codex subscription.",
                    )}
                  >
                    <Switch
                      id="live-enabled"
                      checked={get(["live", "enabled"]) === true}
                      onCheckedChange={(enabled) =>
                        set(["live", "enabled"], enabled)
                      }
                    />
                  </SettingsRow>
                  {get(["live", "enabled"]) === true && (
                    <>
                      {group === "voice" && liveAvailable && (
                        <Link to="/live">{t("Open Live")}</Link>
                      )}
                      <div className={styles.stack}>
                        <div>
                          <ResourceChoice
                            label={t("Codex model")}
                            value={text(["live", "model"])}
                            loading={selectors.isPending || sources.isPending}
                            onValueChange={(value) =>
                              set(["live", "model"], value || undefined)
                            }
                            options={[
                              {
                                value: "",
                                label: codexModels.length
                                  ? t("Choose a Codex model")
                                  : t("Not configured"),
                              },
                              ...codexModels,
                            ]}
                            description={
                              !selectors.isPending && !codexModels.length ? (
                                <Trans
                                  i18nKey="Add a Codex subscription model in <models>Models</models> to use live voice."
                                  components={{
                                    models: (
                                      <Link
                                        className="underline underline-offset-2"
                                        to="/settings/models"
                                      />
                                    ),
                                  }}
                                />
                              ) : undefined
                            }
                          />
                          <SettingsRow label={t("Voice")}>
                            <ChoiceField
                              label={t("Voice")}
                              hideLabel
                              value={text(["live", "voice"]) || "cove"}
                              options={[
                                "cove",
                                "juniper",
                                "maple",
                                "spruce",
                                "ember",
                                "vale",
                                "breeze",
                                "arbor",
                                "sol",
                                "aube",
                                "bubbie",
                                "haetsal",
                                "hanul",
                                "himari",
                                "leher",
                                "miko",
                                "neer",
                                "porto",
                                "rindo",
                                "rio",
                                "rivage",
                                "selva",
                                "sonna",
                                "tinta",
                                "viola",
                              ].map((value) => ({
                                value,
                                label: value[0]!.toUpperCase() + value.slice(1),
                              }))}
                              onValueChange={(value) =>
                                set(["live", "voice"], value)
                              }
                            />
                          </SettingsRow>
                          <SettingsRow
                            label={t("Workspace files")}
                            description={t(
                              "Let Live read and edit files in its workspace.",
                            )}
                          >
                            <ChoiceField
                              label={t("Live file access")}
                              hideLabel
                              value={
                                get(["live", "files_enabled"]) === false
                                  ? "disabled"
                                  : "enabled"
                              }
                              options={[
                                { value: "enabled", label: t("Enabled") },
                                { value: "disabled", label: t("Disabled") },
                              ]}
                              onValueChange={(value) =>
                                set(
                                  ["live", "files_enabled"],
                                  value === "enabled",
                                )
                              }
                            />
                          </SettingsRow>
                          <SettingsDisclosure
                            label={t("Live instructions")}
                            customized={!!text(["live", "instructions"])}
                          >
                            <div className={styles.fieldGroup}>
                              <Textarea
                                aria-label={t("Live instructions")}
                                variant="soft"
                                value={text(["live", "instructions"])}
                                onChange={(event) =>
                                  edit(
                                    ["live", "instructions"],
                                    event.target.value,
                                  )
                                }
                                rows={3}
                              />
                            </div>
                          </SettingsDisclosure>
                        </div>
                      </div>
                    </>
                  )}
                </SettingsSection>
              </section>
            </>
          )}
          {(!group || group === "agents") && (
            <>
              <AgentPolicyFields
                source={source}
                onChange={onCommit}
                onEdit={onChange}
              />
              <section id="tool-execution">
                <SettingsSection variant="grouped" title={t("Tool execution")}>
                  <ChoiceField
                    label={t("Automatic background execution")}
                    value={text(["tools", "execution", "mode"]) || "inline"}
                    options={[
                      { value: "inline", label: t("Shell only") },
                      { value: "auto", label: t("All eligible tools") },
                    ]}
                    onValueChange={(value) =>
                      set(["tools", "execution", "mode"], value)
                    }
                  />
                  <SettingsRow
                    label={t("Foreground wait")}
                    controlId="tool-foreground-wait"
                    description={t(
                      "Tools still running after this wait continue in the background if eligible.",
                    )}
                  >
                    <DurationInput
                      id="tool-foreground-wait"
                      label={t("Foreground wait")}
                      aria-describedby="tool-foreground-wait-description"
                      className="w-32 max-w-full"
                      min={0}
                      units={["s", "min"]}
                      allowFloat
                      required
                      validValuesOnly
                      value={Number(
                        get([
                          "tools",
                          "execution",
                          "foreground_wait_seconds",
                        ]) ?? 5,
                      )}
                      onValueChange={(seconds) => {
                        if (seconds !== undefined)
                          edit(
                            ["tools", "execution", "foreground_wait_seconds"],
                            seconds,
                          );
                      }}
                    />
                  </SettingsRow>
                  <SettingsDisclosure
                    label={t("Advanced")}
                    customized={
                      raw.tools?.enable_codeact === false ||
                      shellCustomized(raw.security?.shell_review)
                    }
                  >
                    <div>
                      <SettingsRow
                        label={t("CodeAct execution")}
                        controlId="tools-enable-codeact"
                        stackOnNarrow={false}
                        description={t(
                          "Allow native agents to use CodeAct tools such as run_code. Turning this off disables CodeAct even for agents that enable it.",
                        )}
                      >
                        <Switch
                          id="tools-enable-codeact"
                          checked={get(["tools", "enable_codeact"]) !== false}
                          onCheckedChange={(enabled) =>
                            set(
                              ["tools", "enable_codeact"],
                              enabled ? undefined : false,
                            )
                          }
                        />
                      </SettingsRow>
                      <ShellReviewFields
                        source={source}
                        onChange={onChange}
                        models={models}
                      />
                    </div>
                  </SettingsDisclosure>
                </SettingsSection>
              </section>
            </>
          )}
          {group === "model-defaults" && (
            <>
              <PromptCachingFields source={source} onChange={onCommit} />
              <MediaUnderstandingFields
                title={t("Media understanding")}
                description={t(
                  "Used when your main model can't read this media.",
                )}
                source={source}
                onChange={onCommit}
              />
            </>
          )}
          {(!group || group === "bot") && (
            <BotFields
              source={source}
              onChange={(value, key) =>
                (key === "instructions" ? onChange : onCommit)(value)
              }
              onEdit={onChange}
              showHeading={!group}
            />
          )}
          {(!group || group === "bot") && (
            <SettingsSection>
              <SettingsDisclosure
                label={t("Advanced")}
                customized={
                  (raw.webui?.bot?.connector_interval_seconds ?? 60) !== 60
                }
              >
                <SettingsRow label={t("Connector interval")}>
                  <DurationInput
                    label={t("Connector interval")}
                    units={["s", "min", "hr", "d"]}
                    min={1}
                    max={86400}
                    step={1}
                    required
                    validValuesOnly
                    value={raw.webui?.bot?.connector_interval_seconds ?? 60}
                    onValueChange={(v) =>
                      edit(["webui", "bot", "connector_interval_seconds"], v)
                    }
                  />
                </SettingsRow>
              </SettingsDisclosure>
            </SettingsSection>
          )}
          {group === "computer" && (
            <ComputerFields
              source={source}
              onChange={(value, key) =>
                (key === "instructions" || key === "voice"
                  ? onChange
                  : onCommit)(value)
              }
            />
          )}
          {group === "apps" && (
            <>
              <AppModelProfiles source={source} onChange={onChange} />
              <AppSurfaceFields source={source} onChange={onChange} />
              <AppDefaults source={source} onChange={onChange} />
            </>
          )}
          {(!group || group === "memory") && (
            <>
              <SettingsSection variant="grouped" title={t("Memory")}>
                <SettingsRow
                  label={t("File memory")}
                  controlId="memory-enabled"
                  stackOnNarrow={false}
                >
                  <Switch
                    id="memory-enabled"
                    checked={get(["memory", "enabled"]) !== false}
                    onCheckedChange={(enabled) =>
                      set(["memory", "enabled"], enabled)
                    }
                  />
                </SettingsRow>
                {get(["memory", "enabled"]) !== false && (
                  <>
                    <SettingsRow
                      label={t("Automatic organization")}
                      controlId="memory-organization-enabled"
                      stackOnNarrow={false}
                      description={t(
                        "Use extra model requests to keep memory files organized.",
                      )}
                    >
                      <Switch
                        id="memory-organization-enabled"
                        checked={
                          get(["memory", "auto_organize", "enabled"]) !== false
                        }
                        onCheckedChange={(enabled) =>
                          set(["memory", "auto_organize", "enabled"], enabled)
                        }
                      />
                    </SettingsRow>
                    {get(["memory", "auto_organize", "enabled"]) !== false && (
                      <div className={styles.stack}>
                        <div>
                          {scalar(
                            t("Update model"),
                            ["memory", "auto_organize", "model"],
                            models,
                            t("Use default agent model"),
                          )}
                          <div className={styles.fieldGroup}>
                            <FormField label={t("Update instructions")}>
                              <Textarea
                                variant="soft"
                                value={text([
                                  "memory",
                                  "auto_organize",
                                  "instructions",
                                ])}
                                rows={4}
                                onChange={(event) =>
                                  edit(
                                    ["memory", "auto_organize", "instructions"],
                                    event.target.value,
                                  )
                                }
                              />
                            </FormField>
                          </div>
                        </div>
                      </div>
                    )}
                  </>
                )}
              </SettingsSection>
            </>
          )}
        </>
      )}
      {[
        "harness_plugin",
        "environment_run_extension",
        "environment_profile",
      ].includes(kind) && (
        <SettingsSection
          variant="grouped"
          title={
            kind === "environment_profile"
              ? t("Environment connection")
              : t("Plugin configuration")
          }
        >
          <ResourceChoice
            loading={catalog.isPending}
            label={
              kind === "environment_profile"
                ? t("Environment provider")
                : t("Plugin")
            }
            value={text([
              kind === "harness_plugin"
                ? "plugin_key"
                : kind === "environment_profile"
                  ? "provider_key"
                  : "extension_key",
            ])}
            options={(catalog.data ?? [])
              .filter(
                (item) =>
                  item.kind ===
                    (kind === "environment_profile"
                      ? "environment_provider"
                      : kind) && item.configurable,
              )
              .map((item) => ({ value: item.key, label: item.key }))}
            onValueChange={(value) =>
              set(
                [
                  kind === "harness_plugin"
                    ? "plugin_key"
                    : kind === "environment_profile"
                      ? "provider_key"
                      : "extension_key",
                ],
                value,
              )
            }
          />
          {kind === "environment_profile" &&
            field(t("Adapter key"), ["adapter_key"])}
          <SettingsDisclosure
            label={t("Options")}
            customized={[
              raw.configuration,
              raw.provider_configuration,
              raw.adapter_configuration,
            ].some((item) => Object.keys(item ?? {}).length > 0)}
          >
            {kind === "environment_profile" ? (
              <>
                <OptionFields
                  label={t("Provider options")}
                  values={raw.provider_configuration}
                  onChange={(v) => edit(["provider_configuration"], v)}
                />
                <OptionFields
                  label={t("Adapter options")}
                  values={raw.adapter_configuration}
                  onChange={(v) => edit(["adapter_configuration"], v)}
                />
              </>
            ) : (
              <OptionFields
                label={t("Options")}
                values={raw.configuration}
                onChange={(v) => edit(["configuration"], v)}
              />
            )}
          </SettingsDisclosure>
        </SettingsSection>
      )}
      {kind === "mcp_server" && <NewMcpConnection raw={raw} set={edit} />}
    </div>
  );
}
