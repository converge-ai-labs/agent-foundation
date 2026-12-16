import {
  Button,
  ChoiceField,
  Collapsible,
  CollapsibleTrigger,
  CollapsiblePanel,
  DisclosureSection,
  SettingsSection,
} from "a13n-ui";
import { CaretRightIcon, XIcon } from "@phosphor-icons/react";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../../auth/context";
import { useWorkspace } from "../../../layout/workspace";
import {
  ListRow,
  ListRows,
  ListRowsEmpty,
  ResourcePicker,
} from "../../../shared/collection";
import { useResourceRows } from "../../../shared/dialogs";
import { ByteSizeField, FieldHelp } from "../../../shared/forms";
import formStyles from "../../../shared/forms/forms.module.css";
import { Section } from "../../../shared/page";
import {
  mediaDefaultsQuery,
  workspaceModelsQuery,
  workspaceProvidersQuery,
} from "../../models/api";
import { connectionState } from "../../connections/api";
import { useConnectionStateLabels } from "../../connections/status";
import { revisionsQuery } from "../../skills/revisions";
import { SkillAvatar } from "../../skills/source";
import type { useAgentChoices } from "../choices";
import {
  ConnectionGroup,
  connectionEndpoint,
  displayName,
} from "../connections";
import agentStyles from "../agents.module.css";
import { OptionsRefresh } from "../../../shared/forms/options-refresh";
import styles from "./editor.module.css";
import type { ReviewTarget } from "../reviewer";
import type { AgentDraft } from "./draft";
import {
  enableConnectionDiscovery,
  usesToolDiscovery,
  validToolSearchGroupName,
} from "../tool-search";
import { useToolsetCatalog } from "../toolsets";
import { BuiltinSkillRows } from "./builtin-skills";
import { SkillSettings } from "./skill-settings";
import {
  DEFAULT_MAX_INLINE_BYTES,
  MAX_INLINE_BYTES,
  normalizeSkillPolicy,
  skillRowSummary,
  type GateMode,
  type InstructionCatalogMode,
  type SkillOverride,
  type SkillTrigger,
} from "./skill-triggers";
import {
  MediaUnderstandingFields,
  useWorkspaceMediaDefault,
} from "../../models/media-understanding-fields";

/** Reusable knowledge and procedures the agent can load. */
export function SkillsSection({
  draft,
  choices,
  readOnly,
  mark,
}: {
  draft: AgentDraft;
  choices: ReturnType<typeof useAgentChoices>;
  readOnly: boolean;
  /** Says how a read-only view's value differs, beside the title. */
  mark?: ReactNode;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace, basePath } = useWorkspace();
  const items = choices.data?.skills ?? [];
  const connections = choices.data?.connections ?? [];
  const toolsets = useToolsetCatalog();
  const [policyExpanded, setPolicyExpanded] = useState(false);
  const skillEditor = useResourceRows<
    | {
        kind: "workspace";
        skillId: string;
        skillName: string;
        declaredExpose?: boolean | null;
        declaredTriggers: readonly SkillTrigger[];
        initial?: SkillOverride | null;
      }
    | {
        kind: "builtin";
        name: string;
        initial?: SkillOverride | null;
      }
  >();
  const selected = new Set(draft.skills.map((item) => item.skill_id));
  const revisions = useQueries({
    queries: draft.skills.map((item) =>
      revisionsQuery(client, workspace.id, item.skill_id),
    ),
  });
  const activePolicy = draft.skillPolicy;
  const catalogChoice = activePolicy.instruction_catalog ?? "default";
  const gateChoice: GateMode = activePolicy.gate_mode ?? "reject";
  const maxInlineBytes =
    activePolicy.max_inline_bytes ?? DEFAULT_MAX_INLINE_BYTES;
  const hasSkillsOrPolicy =
    draft.skills.length > 0 ||
    draft.builtinSkills.length > 0 ||
    normalizeSkillPolicy(activePolicy, draft.builtinSkills) !== undefined;
  const catalogLabels: Record<string, string> = {
    default: t("Follow each skill"),
    all: t("Show all skills"),
    untriggered: t("Hide triggered skills"),
    none: t("Hide all skills"),
  };
  const gateLabels: Record<GateMode, string> = {
    reject: t("Pause and link SKILL.md"),
    reject_and_inline: t("Pause and inline short SKILL.md"),
    off: t("Off"),
  };
  return (
    <Section
      title={t("Skills")}
      titleActions={
        <OptionsRefresh
          onRefresh={() =>
            Promise.all([
              choices.skills.refetch({ throwOnError: true }),
              ...revisions.map((revision) =>
                revision.refetch({ throwOnError: true }),
              ),
            ])
          }
        />
      }
      titleLink={{ href: `${basePath}/skills`, label: t("Manage skills") }}
      description={t(
        "Reusable knowledge and procedures the agent loads when relevant.",
      )}
      actions={
        readOnly ? (
          mark
        ) : (
          <ResourcePicker
            label={t("Add skill")}

            searchLabel={t("Search skills")}
            emptyLabel={t(
              choices.skills?.error
                ? "Could not load resource choices."
                : "No skills in this workspace yet.",
            )}
            loading={choices.skills?.isPending}
            manageHref={`${basePath}/skills`}
            manageLabel={t("Manage skills")}
            // Archived skills cannot be added; a selected one can still be removed.
            items={items
              .filter((skill) => !skill.archived_at || selected.has(skill.id))
              .map((skill) => ({
                id: skill.id,
                name: skill.name,
                detail: skill.description,
              }))}
            selected={selected}
            onToggle={(id, checked) =>
              draft.setSkills((previous) =>
                checked
                  ? [...previous, { skill_id: id }]
                  : previous.filter((item) => item.skill_id !== id),
              )
            }
          />
        )
      }
    >
      {draft.skills.length || draft.builtinSkills.length ? (
        <ListRows>
          <BuiltinSkillRows
            names={draft.builtinSkills}
            readOnly={readOnly}
            summarize={(name) =>
              skillRowSummary({
                override: activePolicy.builtin_overrides?.[name],
                policy: activePolicy,
                t,
              })
            }
            onConfigure={(name, trigger) =>
              skillEditor.activate(
                {
                  kind: "builtin",
                  name,
                  initial: activePolicy.builtin_overrides?.[name],
                },
                trigger,
              )
            }
          />
          {draft.skills.map((selection, index) => {
            const skill = items.find((item) => item.id === selection.skill_id);
            const versions = revisions[index]?.data?.items ?? [];
            const activeRevision =
              (selection.revision_id
                ? versions.find((rev) => rev.id === selection.revision_id)
                : versions[0]) ?? versions[0];
            const declaredExpose =
              activeRevision?.config?.expose_in_instructions;
            const declaredTriggers = activeRevision?.config?.triggers ?? [];
            const selectionOverride: SkillOverride | undefined =
              selection.expose_in_instructions != null ||
              selection.trigger_override != null
                ? {
                    expose_in_instructions: selection.expose_in_instructions,
                    trigger_override: selection.trigger_override,
                  }
                : undefined;
            const summary = skillRowSummary({
              declaredExpose,
              declaredTriggers,
              override: selectionOverride,
              policy: activePolicy,
              t,
            });
            const baseSecondary = skill
              ? skill.description
              : t("Not in this workspace");
            const secondary = [summary, baseSecondary]
              .filter(Boolean)
              .join(" · ");
            return (
              <ListRow
                key={selection.skill_id}
                icon={
                  <SkillAvatar
                    name={skill?.name ?? selection.skill_id}
                    id={selection.skill_id}
                    className="size-8 rounded-[inherit]"
                  />
                }
                name={skill?.name ?? selection.skill_id}
                secondary={secondary}
                control={
                  <label className={styles.rowSelect}>
                    {t("Version")}
                    <select
                      disabled={readOnly}
                      value={selection.revision_id ?? ""}
                      onChange={(event) =>
                        draft.setSkills((previous) =>
                          previous.map((item) =>
                            item.skill_id === selection.skill_id
                              ? {
                                  ...item,
                                  revision_id: event.target.value || null,
                                }
                              : item,
                          ),
                        )
                      }
                    >
                      <option value="">{t("Latest")}</option>
                      {versions.map((revision) => (
                        <option key={revision.id} value={revision.id}>
                          v{revision.number}
                        </option>
                      ))}
                      {selection.revision_id &&
                        !versions.some(
                          (revision) => revision.id === selection.revision_id,
                        ) && (
                          <option value={selection.revision_id}>
                            {selection.revision_id}
                          </option>
                        )}
                    </select>
                  </label>
                }
                actions={
                  <>
                    {(!readOnly || summary) && (
                      <Button
                        type="button"
                        variant="outline"
                        size="xs"
                        aria-label={t("Configure {{name}}", {
                          name: skill?.name ?? selection.skill_id,
                        })}
                        onClick={(event) =>
                          skillEditor.activate(
                            {
                              kind: "workspace",
                              skillId: selection.skill_id,
                              skillName: skill?.name ?? selection.skill_id,
                              declaredExpose,
                              declaredTriggers,
                              initial: selectionOverride,
                            },
                            event.currentTarget,
                          )
                        }
                      >
                        {readOnly ? t("View") : t("Configure")}
                      </Button>
                    )}
                    {!readOnly && (
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-xs"
                        aria-label={t("Remove {{name}}", {
                          name: skill?.name ?? selection.skill_id,
                        })}
                        onClick={() =>
                          draft.setSkills((previous) =>
                            previous.filter(
                              (item) => item.skill_id !== selection.skill_id,
                            ),
                          )
                        }
                      >
                        <XIcon />
                      </Button>
                    )}
                  </>
                }
              />
            );
          })}
        </ListRows>
      ) : (
        // Editable, the title, summary and Add say it all.
        readOnly &&
        !draft.builtinSkills.length && (
          <ListRowsEmpty>{t("No skills attached.")}</ListRowsEmpty>
        )
      )}

      {hasSkillsOrPolicy && (
        <DisclosureSection
          className={`${agentStyles.outlinedDisclosure} ${styles.skillPolicy}`}
          title={t("Prompt visibility & review")}
          summary={
            policyExpanded
              ? undefined
              : `${catalogLabels[catalogChoice]} · ${gateLabels[gateChoice]}`
          }
          open={policyExpanded}
          onOpenChange={setPolicyExpanded}
        >
          <div className={styles.skillPolicyFields}>
            <ChoiceField
              popupClassName={formStyles.compactChoicePopup}
              label={t("Prompt catalog")}
              readOnly={readOnly}
              value={catalogChoice}
              labelAction={
                <FieldHelp label={t("About prompt catalog")}>
                  <p>
                    {t(
                      "Choose which selected skills appear in the agent's initial prompt. Hidden skills remain readable when triggered or referenced.",
                    )}
                  </p>
                </FieldHelp>
              }
              options={[
                { value: "default", label: catalogLabels.default },
                { value: "all", label: catalogLabels.all },
                { value: "untriggered", label: catalogLabels.untriggered },
                { value: "none", label: catalogLabels.none },
              ]}
              onValueChange={(value) =>
                draft.setSkillPolicy((current) => ({
                  ...current,
                  instruction_catalog:
                    value === "default"
                      ? null
                      : (value as InstructionCatalogMode),
                }))
              }
            />
            <ChoiceField
              popupClassName={formStyles.compactChoicePopup}
              label={t("When a trigger matches")}
              readOnly={readOnly}
              value={gateChoice}
              labelAction={
                <FieldHelp label={t("About review checkpoints")}>
                  <p>
                    {t(
                      "Pause a matching tool or command before execution so the model reviews SKILL.md first, then reissues or adjusts its call.",
                    )}
                  </p>
                </FieldHelp>
              }
              options={[
                { value: "reject", label: gateLabels.reject },
                {
                  value: "reject_and_inline",
                  label: gateLabels.reject_and_inline,
                },
                { value: "off", label: gateLabels.off },
              ]}
              onValueChange={(value) =>
                draft.setSkillPolicy((current) => ({
                  ...current,
                  gate_mode: value as GateMode,
                }))
              }
            />
            {gateChoice === "reject_and_inline" && (
              <ByteSizeField
                label={t("Max inline size")}
                description={t(
                  "Single-match SKILL.md files up to this size are included directly in the review checkpoint (at most 20,000 B).",
                )}
                readOnly={readOnly}
                value={maxInlineBytes}
                min={1}
                max={MAX_INLINE_BYTES}
                defaultUnit="B"
                onValueChange={(value) =>
                  draft.setSkillPolicy((current) => ({
                    ...current,
                    max_inline_bytes: value ?? DEFAULT_MAX_INLINE_BYTES,
                  }))
                }
              />
            )}
          </div>
        </DisclosureSection>
      )}

      {skillEditor.selected && (
        <SkillSettings
          key={
            skillEditor.selected.kind === "workspace"
              ? `ws:${skillEditor.selected.skillId}`
              : `builtin:${skillEditor.selected.name}`
          }
          skillName={
            skillEditor.selected.kind === "workspace"
              ? skillEditor.selected.skillName
              : skillEditor.selected.name
          }
          declaredExpose={
            skillEditor.selected.kind === "workspace"
              ? skillEditor.selected.declaredExpose
              : undefined
          }
          declaredTriggers={
            skillEditor.selected.kind === "workspace"
              ? skillEditor.selected.declaredTriggers
              : []
          }
          initial={skillEditor.selected.initial}
          attachedConnectionIds={draft.connections.map(
            (item) => item.connection_id,
          )}
          connections={connections}
          toolsets={toolsets.data?.items ?? []}
          toolSearchGroupNames={
            draft.toolSearch.mode === "proxy" &&
            draft.toolSearch.automatic == null
              ? [
                  ...new Set(
                    draft.toolSearch.groups
                      .map(({ name }) => name)
                      .filter(validToolSearchGroupName),
                  ),
                ]
              : []
          }
          readOnly={readOnly}
          control={skillEditor.control}
          onApply={(override) => {
            const currentSelection = skillEditor.selected;
            if (!currentSelection) return;
            if (currentSelection.kind === "workspace") {
              const targetId = currentSelection.skillId;
              draft.setSkills((previous) =>
                previous.map((item) => {
                  if (item.skill_id !== targetId) return item;
                  const next = { ...item };
                  if (override?.expose_in_instructions !== undefined) {
                    next.expose_in_instructions =
                      override.expose_in_instructions;
                  } else {
                    delete next.expose_in_instructions;
                  }
                  if (override?.trigger_override !== undefined) {
                    next.trigger_override = override.trigger_override;
                  } else {
                    delete next.trigger_override;
                  }
                  return next;
                }),
              );
            } else {
              const targetName = currentSelection.name;
              draft.setSkillPolicy((current) => {
                const nextBuiltins = { ...(current.builtin_overrides ?? {}) };
                if (override) {
                  nextBuiltins[targetName] = override;
                } else {
                  delete nextBuiltins[targetName];
                }
                return {
                  ...current,
                  builtin_overrides: nextBuiltins,
                };
              });
            }
          }}
        />
      )}
    </Section>
  );
}

/** External services and MCP servers whose tools the agent may call. */
export function ConnectionsSection({
  draft,
  choices,
  readOnly,
  mark,
  onReview,
  onRequireReviewer,
}: {
  onReview?: (target?: ReviewTarget) => void;
  onRequireReviewer?: () => void;
  draft: AgentDraft;
  choices: ReturnType<typeof useAgentChoices>;
  readOnly: boolean;
  /** Says how a read-only view's value differs, beside the title. */
  mark?: ReactNode;
}) {
  const { t } = useTranslation();
  const { basePath } = useWorkspace();
  const cache = useQueryClient();
  const catalog = useToolsetCatalog();
  const stateLabels = useConnectionStateLabels();
  const connections = choices.data?.connections ?? [];
  const available = connections.filter((connection) => !connection.archived);
  const selected = new Set(draft.connections.map((item) => item.connection_id));
  return (
    <Section
      title={t("Connections")}
      titleActions={
        <OptionsRefresh
          onRefresh={() =>
            Promise.all([
              choices.connections.refetch({ throwOnError: true }),
              ...draft.connections.map((selection) =>
                cache.invalidateQueries(
                  {
                    queryKey: [
                      "connection-tool-catalog",
                      selection.connection_id,
                    ],
                  },
                  { throwOnError: true },
                ),
              ),
            ])
          }
        />
      }
      titleLink={{
        href: `${basePath}/connections`,
        label: t("Manage connections"),
      }}
      description={t(
        "External services and MCP servers whose tools the agent can call.",
      )}
      actions={
        readOnly ? (
          mark
        ) : (
          <ResourcePicker
            label={t("Add connection")}

            searchLabel={t("Search connections")}
            emptyLabel={t(
              choices.connections?.error
                ? "Could not load resource choices."
                : "No connections in this workspace yet.",
            )}
            loading={choices.connections?.isPending}
            manageHref={`${basePath}/connections`}
            manageLabel={t("Manage connections")}
            items={available.map((connection) => {
              const state = connectionState(connection);
              // A connection that cannot be chosen says why in its own line.
              return {
                id: connection.id,
                name: displayName(connection),
                detail:
                  state === "ready"
                    ? connectionEndpoint(connection)
                    : `${stateLabels[state]} · ${connectionEndpoint(connection)}`,
                disabled: state !== "ready",
                disabledReason: stateLabels[state],
              };
            })}
            selected={selected}
            onToggle={(id, checked) =>
              draft.setConnections((previous) =>
                checked
                  ? [
                      ...previous,
                      {
                        connection_id: id,
                        tools: null,
                        tool_prefix: true,
                      },
                    ]
                  : previous.filter((item) => item.connection_id !== id),
              )
            }
          />
        )
      }
    >
      {draft.connections.length ? (
        <div className={agentStyles.toolsetCard}>
          {draft.connections.map((selection) => {
            const connection = connections.find(
              (item) => item.id === selection.connection_id,
            );
            const covered = usesToolDiscovery(draft.toolSearch, {
              kind: "connections",
              id: selection.connection_id,
              defaultDiscovery: catalog.data
                ? catalog.data.discovery_defaults.connections === true
                : true,
            });
            const canEnableCustomGroup =
              draft.toolSearch.mode !== "proxy" ||
              draft.toolSearch.automatic != null ||
              draft.toolSearch.groups.length < 128;
            return (
              <ConnectionGroup
                key={selection.connection_id}
                connection={connection}
                selection={selection}
                discovery={
                  covered
                    ? draft.toolSearch.mode === "native"
                      ? "native"
                      : "proxy"
                    : undefined
                }
                onEnableDiscovery={
                  canEnableCustomGroup
                    ? () =>
                        draft.setToolSearch((current) =>
                          enableConnectionDiscovery(
                            current,
                            selection.connection_id,
                            connection ? displayName(connection) : undefined,
                          ),
                        )
                    : undefined
                }
                readOnly={readOnly}
                onReview={onReview}
                onRequireReviewer={onRequireReviewer}
                onChange={(change) =>
                  draft.setConnections((previous) =>
                    previous.map((item) =>
                      item.connection_id === selection.connection_id
                        ? change(item)
                        : item,
                    ),
                  )
                }
                onRemove={() =>
                  draft.setConnections((previous) =>
                    previous.filter(
                      (item) => item.connection_id !== selection.connection_id,
                    ),
                  )
                }
              />
            );
          })}
        </div>
      ) : (
        readOnly && (
          <ListRowsEmpty>{t("No connections attached.")}</ListRowsEmpty>
        )
      )}
    </Section>
  );
}

export function MediaUnderstandingSection({
  draft,
  readOnly,
}: {
  draft: AgentDraft;
  readOnly: boolean;
}) {
  const { t } = useTranslation();
  const { workspace, basePath } = useWorkspace();
  const client = useClient();
  const cache = useQueryClient();
  const workspaceDefault = useWorkspaceMediaDefault();
  return (
    <Collapsible>
      <Section
        title={
          <CollapsibleTrigger className={styles.mediaTrigger}>
            {t("Media understanding")}
            <CaretRightIcon size={14} aria-hidden="true" />
          </CollapsibleTrigger>
        }
        titleActions={
          <OptionsRefresh
            onRefresh={() =>
              Promise.all(
                [
                  workspaceModelsQuery(client, workspace.id),
                  workspaceProvidersQuery(client, workspace.id),
                  mediaDefaultsQuery(client, workspace.id),
                ].map(({ queryKey }) =>
                  cache.invalidateQueries({ queryKey }, { throwOnError: true }),
                ),
              )
            }
          />
        }
        titleLink={{ href: `${basePath}/models`, label: t("Manage models") }}
        description={t(
          "Models that read the images, video and audio the agent opens.",
        )}
        className={styles.mediaSection}
      >
        <CollapsiblePanel>
          <SettingsSection variant="plain">
            <MediaUnderstandingFields
              value={draft.mediaUnderstanding}
              onChange={draft.setMediaUnderstanding}
              inherit={{
                label: t("Workspace default"),
                describe: (kind) =>
                  workspaceDefault(kind) ?? t("Not configured"),
              }}
              disabled={readOnly}
            />
          </SettingsSection>
        </CollapsiblePanel>
      </Section>
    </Collapsible>
  );
}
