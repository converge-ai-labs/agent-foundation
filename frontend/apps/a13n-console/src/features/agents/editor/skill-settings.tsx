import { PlusIcon, XIcon } from "@phosphor-icons/react";
import {
  Badge,
  Button,
  ChoiceField,
  FormField,
  Input,
  ModalFrame,
  SegmentedControl,
} from "a13n-ui";
import { useQueries } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../../auth/context";
import { data, type Schema } from "../../../shared/api";
import type { ResourceEditorControl } from "../../../shared/dialogs";
import { displayName } from "../connections";
import {
  MAX_SKILL_TRIGGERS,
  cleanSkillOverride,
  connectionToolId,
  dedupeTriggers,
  describeTrigger,
  effectiveTriggers,
  toolsetNamespacePattern,
  triggerKey,
  validateFilePathTrigger,
  validateShellTrigger,
  validateToolGroupTrigger,
  validateToolTrigger,
  type SkillOverride,
  type SkillTrigger,
  type TriggerOverrideMode,
} from "./skill-triggers";
import styles from "./skill-settings.module.css";

const CUSTOM_TOOL_VALUE = "__custom__";
const GROUP_VALUE_PREFIX = "@group:"; // @ is outside the tool ID alphabet.

type BuilderKind = "tool" | "shell_command" | "file_path";
type VisibilityChoice = "inherit" | "show" | "hide";

function toVisibilityChoice(value?: boolean | null): VisibilityChoice {
  if (value === true) return "show";
  if (value === false) return "hide";
  return "inherit";
}

function fromVisibilityChoice(choice: VisibilityChoice): boolean | undefined {
  if (choice === "show") return true;
  if (choice === "hide") return false;
  return undefined;
}

export function SkillSettings({
  skillName,
  declaredExpose,
  declaredTriggers,
  initial,
  attachedConnectionIds,
  connections,
  toolsets,
  toolSearchGroupNames,
  readOnly,
  control,
  onApply,
}: {
  skillName: string;
  declaredExpose?: boolean | null;
  declaredTriggers: readonly SkillTrigger[];
  initial?: SkillOverride | null;
  attachedConnectionIds: readonly string[];
  connections: readonly Schema["Connection"][];
  toolsets: readonly Schema["ToolsetDefinition"][];
  toolSearchGroupNames: readonly string[];
  readOnly: boolean;
  control: ResourceEditorControl;
  onApply: (override: SkillOverride | undefined) => void;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const formId = useId();

  const [visibility, setVisibility] = useState<VisibilityChoice>(
    toVisibilityChoice(initial?.expose_in_instructions),
  );
  const [mode, setMode] = useState<TriggerOverrideMode>(
    initial?.trigger_override?.mode ?? "inherit",
  );
  const [rules, setRules] = useState<SkillTrigger[]>(() => [
    ...(initial?.trigger_override?.rules ?? []),
  ]);
  const [builderKind, setBuilderKind] = useState<BuilderKind>("tool");
  const [selectedTool, setSelectedTool] = useState("");
  const [customToolId, setCustomToolId] = useState("");
  const [command, setCommand] = useState("");
  const [subcommands, setSubcommands] = useState("");
  const [filePath, setFilePath] = useState("");
  const [builderError, setBuilderError] = useState<string>();
  const [submitError, setSubmitError] = useState<string>();

  const attachedConnections = attachedConnectionIds
    .map((id) => connections.find((item) => item.id === id))
    .filter((item): item is Schema["Connection"] => item !== undefined);

  const connectionToolQueries = useQueries({
    queries: attachedConnections.map((connection) => ({
      queryKey: ["connection-tool-catalog", connection.id, connection.version],
      enabled: control.controlledOpen && !readOnly,
      retry: false,
      refetchOnWindowFocus: false,
      queryFn: async ({ signal }: { signal: AbortSignal }) => {
        const result = await client
          .workspace(connection.workspace_id)
          .GET("/api/v1/connections/{connection_id}/tools", {
            params: { path: { connection_id: connection.id } },
            signal,
          })
          .then(data);
        return result.items.map((tool) => ({
          name: tool.name,
          description: tool.description ?? "",
        }));
      },
    })),
  });

  const displayContext = { connections, toolsets, t };
  const close = () => control.onClose?.();

  function addRule() {
    setBuilderError(undefined);
    setSubmitError(undefined);
    let parsed:
      { ok: true; trigger: SkillTrigger } | { ok: false; error: string };
    if (builderKind === "tool") {
      const value =
        selectedTool === CUSTOM_TOOL_VALUE ? customToolId : selectedTool;
      parsed = selectedTool.startsWith(GROUP_VALUE_PREFIX)
        ? validateToolGroupTrigger(
            selectedTool.slice(GROUP_VALUE_PREFIX.length),
          )
        : validateToolTrigger(value);
    } else if (builderKind === "shell_command") {
      parsed = validateShellTrigger(command, subcommands);
    } else {
      parsed = validateFilePathTrigger(filePath);
    }
    if (!parsed.ok) {
      setBuilderError(t(parsed.error));
      return;
    }
    const candidate = dedupeTriggers([...rules, parsed.trigger]);
    if (candidate.length === rules.length) {
      setBuilderError(t("This trigger is already in the list."));
      return;
    }
    const mergedCount =
      mode === "append"
        ? dedupeTriggers([...declaredTriggers, ...candidate]).length
        : candidate.length;
    if (mergedCount > MAX_SKILL_TRIGGERS) {
      setBuilderError(
        t("A skill can have at most {{max}} triggers.", {
          max: MAX_SKILL_TRIGGERS,
        }),
      );
      return;
    }
    setRules(candidate);
    if (builderKind === "shell_command") {
      setSubcommands("");
    } else if (builderKind === "file_path") {
      setFilePath("");
    } else if (selectedTool === CUSTOM_TOOL_VALUE) {
      setCustomToolId("");
    } else {
      setSelectedTool("");
    }
  }

  function removeRule(key: string) {
    setRules((previous) => previous.filter((item) => triggerKey(item) !== key));
    setSubmitError(undefined);
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitError(undefined);
    if (mode === "replace" || mode === "append") {
      if (!rules.length) {
        setSubmitError(
          t("Add at least one trigger rule, or switch the trigger mode."),
        );
        return;
      }
      const total = effectiveTriggers(declaredTriggers, {
        mode,
        rules,
      }).length;
      if (total > MAX_SKILL_TRIGGERS) {
        setSubmitError(
          t("A skill can have at most {{max}} triggers.", {
            max: MAX_SKILL_TRIGGERS,
          }),
        );
        return;
      }
    }
    const next = cleanSkillOverride({
      expose_in_instructions: fromVisibilityChoice(visibility),
      trigger_override:
        mode === "inherit"
          ? undefined
          : mode === "none"
            ? { mode: "none" }
            : { mode, rules },
    });
    onApply(next);
    close();
  }

  const showEditor = mode === "replace" || mode === "append";
  const inheritedLabel =
    declaredExpose === false
      ? t("Hidden from prompt")
      : declaredExpose === true
        ? t("Shown in prompt")
        : t("Follows agent catalog policy");

  return (
    <ModalFrame
      open={control.controlledOpen}
      onOpenChange={(open) => {
        if (!open) close();
      }}
      finalFocus={control.finalFocus}
      size="lg"
      title={t("Skill visibility & triggers")}
      closeLabel={t("Close")}
      description={skillName}
      footer={
        <>
          <Button type="button" variant="outline" onClick={close}>
            {readOnly ? t("Close") : t("Cancel")}
          </Button>
          {!readOnly && (
            <Button type="submit" form={formId}>
              {t("Apply to draft")}
            </Button>
          )}
        </>
      }
    >
      <form id={formId} className={styles.form} onSubmit={handleSubmit}>
        <div className={styles.defaultsCard}>
          <div className={styles.defaultsHeader}>
            <span>{t("Package defaults")}</span>
            <span>{inheritedLabel}</span>
          </div>
          {declaredTriggers.length ? (
            <div className={styles.ruleList}>
              {declaredTriggers.map((trigger) => {
                const info = describeTrigger(trigger, displayContext);
                return (
                  <div key={triggerKey(trigger)} className={styles.ruleRow}>
                    <span className={styles.ruleCopy}>
                      <Badge variant="outline">{info.badge}</Badge>
                      <span className={styles.ruleLabel}>{info.label}</span>
                      {info.detail && (
                        <span className={styles.ruleCode}>{info.detail}</span>
                      )}
                    </span>
                  </div>
                );
              })}
            </div>
          ) : (
            <span>{t("No triggers declared in SKILL.md.")}</span>
          )}
        </div>

        <ChoiceField
          label={t("Prompt visibility")}
          description={t(
            "Choose whether this skill appears in the agent's initial prompt catalog.",
          )}
          readOnly={readOnly}
          value={visibility}
          options={[
            { value: "inherit", label: t("Follow default") },
            { value: "show", label: t("Show in prompt") },
            { value: "hide", label: t("Hide from prompt") },
          ]}
          onValueChange={(value) => setVisibility(value as VisibilityChoice)}
        />

        <ChoiceField
          label={t("Review triggers")}
          description={t(
            "Pause matching tool calls before execution so the agent can review SKILL.md.",
          )}
          readOnly={readOnly}
          value={mode}
          options={[
            { value: "inherit", label: t("Use skill defaults") },
            { value: "none", label: t("Disable triggers") },
            { value: "append", label: t("Add to skill defaults") },
            { value: "replace", label: t("Replace skill defaults") },
          ]}
          onValueChange={(value) => {
            setMode(value as TriggerOverrideMode);
            setSubmitError(undefined);
            setBuilderError(undefined);
          }}
        />

        {showEditor && (
          <div className={styles.form}>
            <div className={styles.ruleList}>
              {rules.length ? (
                rules.map((trigger) => {
                  const key = triggerKey(trigger);
                  const info = describeTrigger(trigger, displayContext);
                  return (
                    <div key={key} className={styles.ruleRow}>
                      <span className={styles.ruleCopy}>
                        <Badge variant="outline">{info.badge}</Badge>
                        <span className={styles.ruleLabel}>{info.label}</span>
                        {info.detail && (
                          <span className={styles.ruleCode}>{info.detail}</span>
                        )}
                      </span>
                      {!readOnly && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon-xs"
                          aria-label={t("Remove trigger {{label}}", {
                            label: info.label,
                          })}
                          onClick={() => removeRule(key)}
                        >
                          <XIcon />
                        </Button>
                      )}
                    </div>
                  );
                })
              ) : (
                <p className={styles.emptyRules}>
                  {mode === "append"
                    ? t("No extra triggers added yet.")
                    : t("No replacement triggers added yet.")}
                </p>
              )}
            </div>

            {!readOnly && (
              <div className={styles.builder}>
                <SegmentedControl
                  label={t("Trigger type")}
                  size="sm"
                  value={builderKind}
                  onValueChange={(value) => {
                    setBuilderKind(value as BuilderKind);
                    setBuilderError(undefined);
                  }}
                  options={[
                    { value: "tool", label: t("Tool") },
                    { value: "shell_command", label: t("Shell command") },
                    { value: "file_path", label: t("File path") },
                  ]}
                />

                {builderKind === "tool" && (
                  <>
                    <FormField
                      label={t("Choose a tool")}
                      description={t(
                        "Matches the underlying tool even when prefixed or routed through Tool Search.",
                      )}
                    >
                      <select
                        className={styles.selectInput}
                        aria-label={t("Choose a tool")}
                        value={selectedTool}
                        onChange={(event) => {
                          setSelectedTool(event.target.value);
                          setBuilderError(undefined);
                        }}
                      >
                        <option value="">{t("Select a tool…")}</option>
                        {toolSearchGroupNames.length > 0 && (
                          <optgroup label={t("Tool Search groups")}>
                            {toolSearchGroupNames.map((group) => (
                              <option
                                key={group}
                                value={`${GROUP_VALUE_PREFIX}${group}`}
                              >
                                {t("{{group}} · All tools in group", { group })}
                              </option>
                            ))}
                          </optgroup>
                        )}
                        {attachedConnections.map((connection, index) => {
                          const tools =
                            connectionToolQueries[index]?.data ?? [];
                          const connLabel = displayName(connection);
                          return (
                            <optgroup key={connection.id} label={connLabel}>
                              <option value={connectionToolId(connection)}>
                                {connLabel} · {t("All tools")}
                              </option>
                              {tools.map((tool) => (
                                <option
                                  key={tool.name}
                                  value={connectionToolId(
                                    connection,
                                    tool.name,
                                  )}
                                >
                                  {connLabel} · {tool.name}
                                </option>
                              ))}
                            </optgroup>
                          );
                        })}
                        {toolsets.map((group) => {
                          const allPattern = toolsetNamespacePattern(group);
                          const groupLabel = t(group.display_name);
                          return (
                            <optgroup key={group.key} label={groupLabel}>
                              {allPattern && (
                                <option value={allPattern}>
                                  {groupLabel} · {t("All tools")}
                                </option>
                              )}
                              {group.tools.map((tool) => (
                                <option
                                  key={tool.execution_id}
                                  value={tool.execution_id}
                                >
                                  {groupLabel} · {t(tool.display_name)}
                                </option>
                              ))}
                            </optgroup>
                          );
                        })}
                        <optgroup label={t("Other")}>
                          <option value={CUSTOM_TOOL_VALUE}>
                            {t("Custom tool ID…")}
                          </option>
                        </optgroup>
                      </select>
                    </FormField>
                    {selectedTool === CUSTOM_TOOL_VALUE && (
                      <FormField
                        label={t("Tool ID")}
                        description={t(
                          "Enter a canonical tool ID or namespace such as filesystem.* or mcp/<connection_id>/*.",
                        )}
                      >
                        <Input
                          value={customToolId}
                          placeholder={t("For example: filesystem.edit")}
                          onChange={(event) => {
                            setCustomToolId(event.target.value);
                            setBuilderError(undefined);
                          }}
                          onKeyDown={(event) => {
                            if (event.key === "Enter") {
                              event.preventDefault();
                              addRule();
                            }
                          }}
                        />
                      </FormField>
                    )}
                  </>
                )}

                {builderKind === "shell_command" && (
                  <>
                    <div className={styles.builderRow}>
                      <FormField label={t("Command")}>
                        <Input
                          value={command}
                          placeholder={t("For example: site-cli")}
                          onChange={(event) => {
                            setCommand(event.target.value);
                            setBuilderError(undefined);
                          }}
                          onKeyDown={(event) => {
                            if (event.key === "Enter") {
                              event.preventDefault();
                              addRule();
                            }
                          }}
                        />
                      </FormField>
                      <FormField label={t("Subcommands (optional)")}>
                        <Input
                          value={subcommands}
                          placeholder={t("For example: publish")}
                          onChange={(event) => {
                            setSubcommands(event.target.value);
                            setBuilderError(undefined);
                          }}
                          onKeyDown={(event) => {
                            if (event.key === "Enter") {
                              event.preventDefault();
                              addRule();
                            }
                          }}
                        />
                      </FormField>
                    </div>
                    <p className={styles.helper}>
                      {t(
                        "Leave subcommands blank to match every invocation of this command. Add separate rules to cover multiple subcommands.",
                      )}
                    </p>
                  </>
                )}

                {builderKind === "file_path" && (
                  <FormField
                    label={t("Path or glob")}
                    description={t(
                      "Start with a literal path segment such as docs/** or deploy/*.yaml.",
                    )}
                  >
                    <Input
                      value={filePath}
                      placeholder={t("For example: docs/**")}
                      onChange={(event) => {
                        setFilePath(event.target.value);
                        setBuilderError(undefined);
                      }}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") {
                          event.preventDefault();
                          addRule();
                        }
                      }}
                    />
                  </FormField>
                )}

                {builderError && (
                  <p className={styles.error} role="alert">
                    {builderError}
                  </p>
                )}

                <div className={styles.builderActions}>
                  <p className={styles.helper}>
                    {t(
                      "Multiple triggers use OR matching: any matching call pauses for review.",
                    )}
                  </p>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={addRule}
                  >
                    <PlusIcon aria-hidden="true" />
                    {t("Add trigger")}
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}

        {submitError && (
          <p className={styles.error} role="alert">
            {submitError}
          </p>
        )}
      </form>
    </ModalFrame>
  );
}
