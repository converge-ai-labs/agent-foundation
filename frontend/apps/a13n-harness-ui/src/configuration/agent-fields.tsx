import { SettingsDisclosure } from "../shell/settings";
import { WebOptions } from "./web-options";
import { useTranslation } from "react-i18next";
import { IntegerField } from "./quantity-input";
import { OptionFields } from "./option-fields";
import { ToolGroups, ToolSearchFields } from "./tool-search";
import { ModelIdentity } from "../shell/model-identity";
import { SettingsChoice as ChoiceField } from "../shell/settings";
import {
  SettingsRow,
  SettingsSection,
  SettingsToggle,
} from "../shell/settings";
import type { ReactNode } from "react";
import {
  ArrowCounterClockwise,
  Trash,
  WarningIcon,
} from "@phosphor-icons/react";
import management from "./management.module.css";
import { Link } from "react-router";
import { useRootConfiguration } from "./root-configuration";
import { useQuery } from "@tanstack/react-query";
import { Button, FormField, Textarea } from "a13n-ui";
import { ResourceChoice } from "./resource-choice";
import { capabilityLabel } from "./capability-label";
import { AgentNativeTools, nativeToolKind } from "./native-tools";
import { useSelectors, useSources, useTransport } from "../transport/context";
import { result } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import { editableAgentLists, readDocument, updateDocument } from "./documents";
import styles from "../shell/workbench.module.css";

export function AgentFields({
  source,
  onChange,
  connections,
}: {
  connections?: ReactNode;
  source: string;
  onChange: (source: string) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const sources = useSources();
  const selectors = useSelectors();
  const root = useRootConfiguration();
  const agentName = (id: string) =>
    selectors.data?.agents.find((item) => item.agent_id === id)?.name ?? id;
  const catalog = useQuery({
    queryKey: ["catalog"],
    queryFn: ({ signal }) => result(client.GET("/api/catalog", { signal })),
  });
  const document = readDocument(source);
  const raw = document?.toJS() ?? {};
  const capabilities: { capability: string }[] = Array.isArray(raw.capabilities)
    ? raw.capabilities
    : [];
  const children: { agent?: string; markdown?: string }[] = Array.isArray(
    raw.subagents,
  )
    ? raw.subagents
    : [];
  const remove = (axis: string, index: number) => {
    if (!document) return;
    document.deleteIn([axis, index]);
    onChange(document.toString());
  };
  const add = (axis: string, value: object) => {
    if (!document) return;
    if (!document.has(axis)) document.set(axis, []);
    document.addIn([axis], value);
    onChange(document.toString());
  };
  if (!document) return <p>{t("Fix the YAML before editing tools.")}</p>;
  if (!editableAgentLists(raw))
    return (
      <p>{t("Fix the tool and subagent lists in YAML to use these fields.")}</p>
    );
  const workingIndex = capabilities.findIndex(
    (item) => item.capability === "working_state",
  );
  const working = raw.capabilities?.[workingIndex]?.configuration ?? {};
  const setWorking = (key: string, value: boolean) => {
    if (workingIndex < 0)
      add("capabilities", {
        capability: "working_state",
        configuration: { [key]: value },
      });
    else {
      document.setIn(
        ["capabilities", workingIndex, "configuration", key],
        value,
      );
      onChange(document.toString());
    }
  };
  return (
    <>
      <ErrorNotice error={catalog.error} />
      <SettingsSection title={t("Tools & capabilities")}>
        <SettingsToggle
          label={t("Tasks")}
          description={t("Track the work this agent plans and completes.")}
          checked={working.tasks_enabled ?? true}
          onCheckedChange={(checked) => setWorking("tasks_enabled", checked)}
        />
        <SettingsToggle
          label={t("Notes")}
          description={t("Keep working notes during a chat.")}
          checked={working.notes_enabled ?? true}
          onCheckedChange={(checked) => setWorking("notes_enabled", checked)}
        />
        <SettingsSection
          variant="plain"
          className={management.toolSubsection}
          title={t("Model tools")}
        >
          <div>
            <AgentNativeTools source={source} onChange={onChange} />
          </div>
        </SettingsSection>
        <SettingsSection
          variant="plain"
          className={management.toolSubsection}
          title={t("Capabilities")}
        >
          <div className={management.capabilities}>
            {capabilities.map(
              (item, index) =>
                !nativeToolKind(item) &&
                item.capability !== "working_state" && (
                  <div className={management.capability} key={index}>
                    <div className={management.capabilityHeader}>
                      <span className={management.inlineLabel}>
                        {capabilityLabel(item.capability, t)}
                      </span>
                      <Button
                        variant="ghost"
                        aria-label={
                          [
                            "file_context",
                            "user_interaction",
                            "codeact",
                          ].includes(item.capability)
                            ? t("Reset capability {{name}}", {
                                name: capabilityLabel(item.capability, t),
                              })
                            : t("Remove capability {{name}}", {
                                name: capabilityLabel(item.capability, t),
                              })
                        }
                        onClick={() => remove("capabilities", index)}
                      >
                        {[
                          "file_context",
                          "user_interaction",
                          "codeact",
                        ].includes(item.capability) ? (
                          <ArrowCounterClockwise aria-hidden="true" />
                        ) : (
                          <Trash aria-hidden="true" />
                        )}
                        {[
                          "file_context",
                          "user_interaction",
                          "codeact",
                        ].includes(item.capability)
                          ? t("Reset to default")
                          : t("Remove")}
                      </Button>
                    </div>
                    <CapabilityOptions
                      source={source}
                      index={index}
                      onChange={onChange}
                    />
                  </div>
                ),
            )}
            <ResourceChoice
              loading={catalog.isPending}
              label={t("Add capability")}
              value=""
              onValueChange={(capability) => {
                if (capability)
                  add("capabilities", {
                    capability,
                    configuration:
                      capability === "web"
                        ? {
                            search: { backends: ["default"] },
                            scrape: { backends: ["default"] },
                          }
                        : {},
                  });
              }}
              options={[
                { value: "", label: t("Choose capability") },
                ...(catalog.data ?? [])
                  .filter(
                    (item) =>
                      item.kind === "capability" &&
                      item.configurable &&
                      !["native_image_generation", "working_state"].includes(
                        item.key,
                      ) &&
                      !capabilities.some(
                        (selected) => selected.capability === item.key,
                      ),
                  )
                  .map((item) => ({
                    value: item.key,
                    label: capabilityLabel(item.key, t),
                  })),
              ]}
            />
          </div>
        </SettingsSection>
      </SettingsSection>
      {connections && (
        <SettingsSection title={t("Connections")}>
          {connections}
        </SettingsSection>
      )}
      <SettingsSection title={t("Advanced tools")}>
        <ToolSearchFields source={source} onChange={onChange} />
        <ToolGroups
          source={source}
          onChange={onChange}
          capabilities={(catalog.data ?? [])
            .filter((item) => item.kind === "capability")
            .map((item) => ({
              value: item.key,
              label: capabilityLabel(item.key, t),
            }))}
        />
        <SettingsDisclosure
          label={t("File understanding")}
          customized={raw.file_understanding != null}
        >
          <SettingsToggle
            label={t("Override defaults")}
            checked={raw.file_understanding != null}
            onCheckedChange={(v) =>
              onChange(
                updateDocument(
                  source,
                  ["file_understanding"],
                  v ? { enabled: true } : undefined,
                ),
              )
            }
          />
          {raw.file_understanding != null && (
            <>
              <SettingsToggle
                label={t("Enabled")}
                checked={raw.file_understanding.enabled ?? true}
                onCheckedChange={(v) =>
                  onChange(
                    updateDocument(
                      source,
                      ["file_understanding", "enabled"],
                      v,
                    ),
                  )
                }
              />
              <IntegerField
                label={t("Files per request")}
                value={raw.file_understanding.max_files_per_request ?? 4}
                onChange={(v) =>
                  onChange(
                    updateDocument(
                      source,
                      ["file_understanding", "max_files_per_request"],
                      v,
                    ),
                  )
                }
              />
              <IntegerField
                label={t("Maximum output characters")}
                value={raw.file_understanding.max_output_chars ?? 16384}
                onChange={(v) =>
                  onChange(
                    updateDocument(
                      source,
                      ["file_understanding", "max_output_chars"],
                      v,
                    ),
                  )
                }
              />
            </>
          )}
        </SettingsDisclosure>
        <SettingsDisclosure
          label={t("Delegation")}
          customized={children.length > 0}
          defaultOpen={children.length > 0}
        >
          {children.map((item, index) => {
            const childModelId = item.agent
              ? selectors.data?.agents.find(
                  (agent) => agent.agent_id === item.agent,
                )?.model_id
              : undefined;
            const allowed =
              root.configuration?.agent_creation?.allowed_models ??
              root.configuration?.subagents?.dynamic?.allowed_models ??
              [];
            const excluded = Boolean(
              root.configuration &&
              childModelId &&
              childModelId !== raw.model &&
              !allowed.includes(childModelId),
            );
            const model = selectors.data?.models?.find(
              (model) => model.model_id === childModelId,
            );
            return (
              <SettingsRow
                key={index}
                label={item.agent ? agentName(item.agent) : item.markdown!}
                description={
                  item.agent ? (
                    <span className="grid gap-1">
                      <ModelIdentity
                        model={model}
                        name={
                          model?.name ?? childModelId ?? t("No model selected")
                        }
                      />
                      {excluded && (
                        <span className="flex items-start gap-1">
                          <WarningIcon
                            className="mt-0.5 size-3.5 shrink-0 text-[var(--a13n-warning)]"
                            aria-hidden="true"
                          />
                          <span>
                            {t(
                              "This model is outside the allowed list. This subagent can run only when the chat uses that model.",
                            )}{" "}
                            <Link
                              className="underline"
                              to="/settings/agents?tab=policies"
                            >
                              {t("Manage allowed models")}
                            </Link>
                          </span>
                        </span>
                      )}
                    </span>
                  ) : (
                    t("Markdown - inherits this Agent's model")
                  )
                }
              >
                <Button
                  variant="ghost"
                  aria-label={t("Remove subagent {{name}}", {
                    name: item.agent ?? item.markdown,
                  })}
                  onClick={() => remove("subagents", index)}
                >
                  <Trash aria-hidden="true" />
                  {t("Remove")}
                </Button>
              </SettingsRow>
            );
          })}
          <ResourceChoice
            loading={sources.isPending}
            label={t("Add subagent")}
            value=""
            onValueChange={(child) => {
              if (child) {
                const [kind, id] = child.split(":");
                add("subagents", { [kind]: id });
              }
            }}
            options={[
              {
                value: "",
                label: t("Choose subagent"),
              },
              ...(sources.data?.sources ?? [])
                .filter(
                  (item) =>
                    item.resource_kind === "agent" ||
                    item.resource_kind === "subagent",
                )
                .flatMap((item) =>
                  item.resource_ids
                    .filter(
                      (id) =>
                        id !== raw.id &&
                        !children.some(
                          (child) => (child.agent ?? child.markdown) === id,
                        ),
                    )
                    .map((id) => ({
                      value: `${item.resource_kind === "agent" ? "agent" : "markdown"}:${id}`,
                      label:
                        item.resource_kind === "agent"
                          ? t("Agent - {{name}}", { name: agentName(id) })
                          : `Markdown - ${id}`,
                    })),
                ),
            ]}
          />
          {root.configuration && (
            <div className={styles.sectionNote}>
              <h3>{t("Instance roles")}</h3>
              {!!root.configuration.subagents?.include?.length && (
                <p>{root.configuration.subagents.include.join(", ")}</p>
              )}
              <small>
                {t("Appended when this Agent runs as a root.")}{" "}
                <Link
                  to="/settings/agents?tab=policies"
                  className="underline underline-offset-2"
                >
                  {t("Manage instance roles")}
                </Link>
              </small>
            </div>
          )}
          {root.error && (
            <div className={styles.sectionNote}>
              <ErrorNotice error={root.error} />
            </div>
          )}
        </SettingsDisclosure>
        <SettingsDisclosure
          label={t("Tool restrictions")}
          customized={Array.isArray(raw.tools)}
        >
          <div className={styles.stack}>
            <SettingsToggle
              label={t("Restrict tool names")}
              description={t("Allow only the optional tools named below.")}
              checked={Array.isArray(raw.tools)}
              onCheckedChange={(checked) =>
                onChange(
                  updateDocument(source, ["tools"], checked ? [] : undefined),
                )
              }
            />
            {Array.isArray(raw.tools) && (
              <FormField
                label={t("Allowed tool names")}
                description={t(
                  "One tool name per line. Leave empty to disable optional tools. Required tools stay available.",
                )}
              >
                <Textarea
                  variant="soft"
                  rows={3}
                  onBlur={(event) =>
                    onChange(
                      updateDocument(
                        source,
                        ["tools"],
                        event.target.value.split("\n").filter(Boolean),
                      ),
                    )
                  }
                  value={raw.tools.join("\n")}
                  onChange={(event) =>
                    onChange(
                      updateDocument(
                        source,
                        ["tools"],
                        event.target.value
                          ? event.target.value.split("\n")
                          : [],
                      ),
                    )
                  }
                />
              </FormField>
            )}
          </div>
        </SettingsDisclosure>
      </SettingsSection>
    </>
  );
}

function CapabilityOptions({
  source,
  index,
  onChange,
}: {
  source: string;
  index: number;
  onChange: (source: string) => void;
}) {
  const { t } = useTranslation();
  const document = readDocument(source)!;
  const item = document.toJS().capabilities[index];
  const config = item.configuration ?? {};
  const set = (path: string[], value: unknown) => {
    document.setIn(["capabilities", index, "configuration", ...path], value);
    onChange(document.toString());
  };
  if (item.capability === "skills")
    return (
      <SettingsDisclosure
        label={t("Options")}
        customized={!!config.roots?.length}
      >
        <FormField
          label={t("Additional skill directories")}
          description={t(
            "One folder per line. Adds to automatically found skills.",
          )}
        >
          <Textarea
            variant="soft"
            rows={2}
            onBlur={(event) =>
              set(["roots"], event.target.value.split("\n").filter(Boolean))
            }
            value={(config.roots ?? []).join("\n")}
            onChange={(event) =>
              set(
                ["roots"],
                event.target.value ? event.target.value.split("\n") : [],
              )
            }
          />
        </FormField>
      </SettingsDisclosure>
    );
  if (item.capability === "web")
    return <WebOptions source={source} index={index} onChange={onChange} />;
  return (
    <SettingsDisclosure
      label={t("Options")}
      customized={!!Object.keys(config).length}
    >
      <OptionFields
        label={t("Options")}
        values={config}
        onChange={(v) => set([], v)}
      />
    </SettingsDisclosure>
  );
}
