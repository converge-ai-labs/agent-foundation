import { groupDraftPath, groupPath } from "./settings-tabs";
import { SubscriptionGroupFields, GroupModelLinks } from "./subscription-group";
import { useSubscriptions } from "../setup/subscription-catalog";
import {
  SettingsDisclosure,
  SettingsSection,
  SettingsRow,
} from "../shell/settings";
import { useTranslation } from "../i18n";
import { acpPresetBrand, ModelIdentity } from "../shell/model-identity";
import { useCallback, useContext, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import {
  Button,
  Menu,
  MenuTrigger,
  MenuPopup,
  MenuItem,
  MenuSeparator,
  ModalFrame,
  TabsPanel,
  useMediaQuery,
} from "a13n-ui";
import {
  Copy,
  Plus,
  DotsThree,
  Trash,
  ChatCircle,
  ShareNetwork,
} from "@phosphor-icons/react";
import { useSelectors, useSources } from "../transport/context";
import {
  EmptyList,
  ErrorNotice,
  PageHeader,
  Panel,
  SearchField,
  TextField as ModalTextField,
} from "../shell/ui";
import { inlineLabel } from "../shell/text";
import {
  isNativeInputTarget,
  useWorkbenchKeydown,
} from "../shell/workbench-shortcuts";
import { useSourceDocument } from "./use-source-document";
import {
  SettingsHeaderActions,
  SettingsSaveDock,
  SettingsSaveDockContext,
} from "./settings-save-dock";
import {
  ResourceEditorShell,
  ResourceEditorTabs,
  CopyableValue,
} from "./resource-editor-shell";
import editorStyles from "./resource-editor.module.css";
import { newConversationPath } from "../conversations/new-conversation";
import { SharePanel } from "../sharing";
import { SourceEditor } from "./editor";
import { MarkdownFields, splitSubagent } from "./markdown-fields";
import { SavedMcpConnection } from "./mcp-connection";
import { McpTools } from "./mcp-tools";
import { AcpAuth, type AcpConnectionStatus } from "./acp-auth";
import { AcpQuotaSection } from "./acp-usage";
import { useAcpPresets } from "./acp-presets";
import { ResourceFields, type RootSettingsGroup } from "./fields";
import { BrowserConfigurationFields } from "./browser-runtime";
import {
  duplicateAgentSource,
  readDocument,
  resourceKinds,
  template,
  updateDocument,
  type ResourceKind,
} from "./documents";
import { useRootConfiguration } from "./root-configuration";
import { MediaUnderstandingFields } from "./media-understanding";
import {
  EnvdConfigurationFields,
  ExecutionDefaultsFields,
} from "./envd-fields";
import styles from "../shell/workbench.module.css";
import layout from "./settings.module.css";
import {
  SettingsChoice as ChoiceField,
  SettingsTextField as TextField,
} from "../shell/settings";

import { DraftContext, useDraftStoreVersion, type SourceDraft } from "./drafts";
import { acpProfileSummary } from "./acp-profile-summary";
import { resourceOwnership, summarizeRootDraftChanges } from "./routes";

function resourceLocation(kind: ResourceKind, suffix: string) {
  const choice = resourceKinds.find((item) => item.value === kind)!;
  const id = `${choice.prefix}-${suffix}`;
  return {
    id,
    path: `${choice.directory}/${id}.${kind === "subagent" ? "md" : "yaml"}`,
  };
}

function newDraftPath(path: string) {
  return path.startsWith("subscription_groups/")
    ? groupDraftPath(path)
    : `/settings/source?path=${encodeURIComponent(path)}&new=1`;
}

function openResourceDraft(
  drafts: Map<string, SourceDraft>,
  navigate: ReturnType<typeof useNavigate>,
  path: string,
  content: string,
) {
  drafts.set(path, { content, base: null, digest: null, replacement: true });
  navigate(newDraftPath(path));
}

export function GlobalInstructions() {
  const { t } = useTranslation();
  const sources = useSources();
  const drafts = useContext(DraftContext);
  const navigate = useNavigate();
  const path = "AGENTS.md";
  const exists = sources.data?.sources.some(
    (item) => item.relative_path === path,
  );
  return (
    <SettingsRow label={t("Global instructions")}>
      <Button
        variant="ghost"
        disabled={!sources.data}
        onClick={() => {
          if (exists || drafts.has(path))
            navigate(`/settings/source?path=${path}${exists ? "" : "&new=1"}`);
          else openResourceDraft(drafts, navigate, path, "");
        }}
      >
        {path}
      </Button>
    </SettingsRow>
  );
}

export function NewResourceButton({
  kind,
  label,
  initial = {},
  variant = "default",
}: {
  kind: ResourceKind;
  label?: string;
  variant?: "default" | "outline" | "ghost";
  initial?: Record<string, unknown>;
}) {
  const { t } = useTranslation();
  const drafts = useContext(DraftContext);
  const navigate = useNavigate();
  return (
    <Button
      variant={variant}
      onClick={() => {
        const { id, path } = resourceLocation(
          kind,
          crypto.randomUUID().slice(0, 8),
        );
        let content = template(kind, id);
        for (const [key, value] of Object.entries(initial))
          content = updateDocument(content, [key], value);
        openResourceDraft(drafts, navigate, path, content);
      }}
    >
      <Plus />
      {label ??
        t("Add {{resource}}", {
          resource: t(
            inlineLabel(
              resourceKinds.find((item) => item.value === kind)!.label,
            ),
          ),
        })}
    </Button>
  );
}

export function DraftLinks({
  kinds,
  search = "",
}: {
  kinds?: ResourceKind[];
  search?: string;
}) {
  const { t } = useTranslation();
  const drafts = useContext(DraftContext);
  useDraftStoreVersion();
  const sources = useSources();
  return (
    <div className={styles.resourceList}>
      {[...drafts.entries()]
        .filter(
          ([path, draft]) =>
            draft.digest === null &&
            !sources.data?.sources.some(
              (source) => source.relative_path === path,
            ) &&
            (!kinds ||
              kinds.includes(
                (readDocument(draft.content)?.get("kind") ??
                  (path.startsWith("subagents/")
                    ? "subagent"
                    : "")) as ResourceKind,
              )) &&
            `${path} ${draft.content}`
              .toLowerCase()
              .includes(search.toLowerCase()),
        )
        .map(([path, draft]) => (
          <Link
            key={path}
            className={styles.resourceRow}
            to={newDraftPath(path)}
          >
            <div>
              <strong>
                {String(readDocument(draft.content)?.get("name") ?? path)}
              </strong>
              <small>{path}</small>
            </div>
            <span>{t("Unsaved draft")}</span>
          </Link>
        ))}
    </div>
  );
}

export function SourcesPage({
  kinds,
  title = "Configuration files",
  description = kinds
    ? undefined
    : "The YAML and Markdown files behind every setting.",
  headingLevel = 1,
  extraAction,
}: {
  kinds?: ResourceKind[];
  title?: string;
  description?: string;
  headingLevel?: 1 | 2;
  extraAction?: React.ReactNode;
}) {
  const { t } = useTranslation();
  useDraftStoreVersion();
  const sources = useSources();
  const selectors = useSelectors();
  const root = useRootConfiguration(kinds?.includes("agent"));
  const agents = new Map(
    (selectors.data?.agents ?? []).map((agent) => [agent.agent_id, agent]),
  );
  const names = new Map([
    ...[...agents].map(([id, agent]) => [id, agent.name] as const),
    ...(selectors.data?.models ?? []).map(
      (item) => [item.model_id, item.name] as const,
    ),
    ...(selectors.data?.environments ?? []).map(
      (item) => [item.profile_id, item.name] as const,
    ),
    ...(selectors.data?.harness_plugins ?? []).map(
      (item) => [item.resource_id, item.name] as const,
    ),
    ...(selectors.data?.mcp_servers ?? []).map(
      (item) => [item.resource_id, item.name] as const,
    ),
    ...(selectors.data?.environment_run_extensions ?? []).map(
      (item) => [item.resource_id, item.name] as const,
    ),
  ]);
  const displayName = (source: {
    relative_path: string;
    resource_ids: string[];
  }) =>
    source.resource_ids.map((id) => names.get(id) ?? id).join(", ") ||
    source.relative_path;
  const [search, setSearch] = useState("");
  const [creating, setCreating] = useState(false);
  const [kind, setKind] = useState<ResourceKind>("model");
  const listed = sources.data?.sources.filter(
    (source) => !kinds || kinds.includes(source.resource_kind as ResourceKind),
  );
  const [id, setId] = useState("model-primary");
  const drafts = useContext(DraftContext);
  const navigate = useNavigate();
  const visible = listed?.filter((source) =>
    `${displayName(source)} ${source.relative_path} ${source.resource_ids.join(" ")} ${acpProfileSummary(agents.get(source.resource_ids[0])) ?? ""}`
      .toLowerCase()
      .includes(search.toLowerCase()),
  );
  const addAction = kinds ? (
    kinds.map((kind, index) => (
      <NewResourceButton
        key={kind}
        kind={kind}
        variant={headingLevel === 2 || index > 0 ? "outline" : "default"}
      />
    ))
  ) : (
    <Button onClick={() => setCreating(true)}>
      <Plus />
      {t("Add configuration")}
    </Button>
  );
  return (
    <section
      className={[
        headingLevel === 2 ? layout.collection : layout.collectionPage,
        !kinds && layout.configurationFiles,
      ]
        .filter(Boolean)
        .join(" ")}
    >
      <PageHeader
        title={
          title === "Configuration files" ? t("Configuration files") : title
        }
        level={headingLevel}
        description={
          description === "The YAML and Markdown files behind every setting."
            ? t(description)
            : description
        }
        actions={
          <>
            {extraAction}
            {addAction}
          </>
        }
      />
      <div className={layout.collection}>
        {!!listed?.length && (
          <div className={layout.toolbar}>
            {!!listed?.length && (
              <SearchField
                label={t("Search {{name}}", {
                  name:
                    title === "Configuration files"
                      ? t("configuration files")
                      : inlineLabel(title),
                })}
                value={search}
                onChange={setSearch}
              />
            )}
          </div>
        )}
        <ErrorNotice
          errors={[sources.error, selectors.error]}
          retry={() => {
            void sources.refetch();
            void selectors.refetch();
          }}
        />
        {sources.isPending && <p role="status">{t("Loading resources…")}</p>}
        <DraftLinks kinds={kinds} search={search} />
        <div className={styles.resourceList}>
          {visible?.map((source) => (
            <Link
              key={source.relative_path}
              className={styles.resourceRow}
              to={`/settings/source?path=${encodeURIComponent(source.relative_path)}`}
            >
              <div>
                <strong>
                  {kinds ? displayName(source) : source.relative_path}
                </strong>
                <small>
                  {source.resource_kind === "acp_agent" ? (
                    (() => {
                      const agent = agents.get(source.resource_ids[0]);
                      const brand = acpPresetBrand(agent?.preset);
                      const summary = acpProfileSummary(agent);
                      return (
                        <>
                          {brand ? (
                            <ModelIdentity
                              name={t("ACP agent")}
                              modelIdentity={brand}
                            />
                          ) : (
                            t("ACP agent")
                          )}
                          {summary && ` · ${summary}`}
                        </>
                      );
                    })()
                  ) : kinds?.includes("agent") &&
                    source.resource_kind === "agent" ? (
                    source.resource_ids.map((id) => {
                      const model = selectors.data?.agents.find(
                        (agent) => agent.agent_id === id,
                      )?.model_id;
                      return model ? (
                        <ModelIdentity
                          key={id}
                          model={selectors.data?.models?.find(
                            (item) => item.model_id === model,
                          )}
                          name={names.get(model) ?? model}
                        />
                      ) : (
                        t("No model selected")
                      );
                    })
                  ) : kinds ? (
                    source.resource_ids.join(", ") === displayName(source) ? (
                      ""
                    ) : (
                      source.resource_ids.join(", ")
                    )
                  ) : displayName(source) === source.relative_path ? (
                    ""
                  ) : source.resource_kind === "model" ? (
                    <ModelIdentity
                      model={selectors.data?.models?.find((model) =>
                        source.resource_ids.includes(model.model_id),
                      )}
                      name={displayName(source)}
                    />
                  ) : (
                    displayName(source)
                  )}
                </small>
              </div>
              {(source.resource_kind === "agent" ||
                source.resource_kind === "acp_agent") &&
                source.resource_ids.includes(
                  root.configuration?.defaults?.agent,
                ) && <span className={styles.tag}>{t("Default")}</span>}
              {!source.writable && (
                <span className={styles.tag}>{t("Read only")}</span>
              )}
              {!kinds && (
                <span className={styles.kind}>
                  {(() => {
                    const kind = resourceKinds.find(
                      (item) => item.value === source.resource_kind,
                    );
                    return kind
                      ? t(inlineLabel(kind.label))
                      : source.resource_kind.replaceAll("_", " ");
                  })()}
                </span>
              )}
            </Link>
          ))}
        </div>
        {!!listed?.length && !visible?.length && (
          <EmptyList>
            {t("No matching {{name}}.", { name: t(inlineLabel(title)) })}
          </EmptyList>
        )}
        {kinds && listed?.length === 0 && (
          <p
            className={
              headingLevel === 2 ? layout.emptySection : styles.emptyList
            }
          >
            {t("No {{name}} yet. Add one to get started.", {
              name: t(inlineLabel(title)),
            })}
          </p>
        )}
        {sources.data && !kinds && !sources.data.sources.length && (
          <Panel title={t("No saved configuration")}>
            <p>{t("Finish setup before adding configurations.")}</p>
            <Link to="/setup">{t("Open setup")}</Link>
          </Panel>
        )}
      </div>
      <ModalFrame
        open={creating}
        onOpenChange={setCreating}
        title={t("Add configuration")}
        closeLabel={t("Close")}
        footer={
          <>
            <Button variant="outline" onClick={() => setCreating(false)}>
              {t("Cancel")}
            </Button>
            <Button
              disabled={!/^[a-z][a-z0-9]*(?:-[a-z0-9]+)+$/.test(id)}
              onClick={() => {
                const choice = resourceKinds.find(
                  (item) => item.value === kind,
                )!;
                const path = `${choice.directory}/${id}.${kind === "subagent" ? "md" : "yaml"}`;
                if (
                  sources.data?.sources.some(
                    (source) => source.relative_path === path,
                  ) ||
                  drafts.has(path)
                ) {
                  const unpublished =
                    drafts.get(path)?.digest === null &&
                    !sources.data?.sources.some(
                      (source) => source.relative_path === path,
                    );
                  navigate(
                    `/settings/source?path=${encodeURIComponent(path)}${unpublished ? "&new=1" : ""}`,
                  );
                } else {
                  drafts.set(path, {
                    content: template(kind, id),
                    base: null,
                    digest: null,
                    replacement: true,
                  });
                  navigate(
                    `/settings/source?path=${encodeURIComponent(path)}&new=1`,
                  );
                }
                setCreating(false);
              }}
            >
              {t("Continue")}
            </Button>
          </>
        }
      >
        <div className={styles.stack}>
          <ChoiceField
            label={t("Type")}
            layout="stacked"
            value={kind}
            options={resourceKinds.map((item) => ({
              ...item,
              label: t(item.label),
            }))}
            onValueChange={(value) => {
              const choice = resourceKinds.find(
                (item) => item.value === value,
              )!;
              setKind(choice.value);
              setId(`${choice.prefix}-new`);
            }}
          />
          <ModalTextField
            label="ID"
            value={id}
            onChange={setId}
            description={t(
              "Use the resource prefix and a lowercase hyphenated name.",
            )}
          />
        </div>
      </ModalFrame>
    </section>
  );
}

export function SourcePage() {
  const location = useLocation();
  const [params] = useSearchParams();
  const path = params.get("path") ?? "";
  const initialTab = params.get("view") === "yaml" ? "yaml" : undefined;
  return (
    <SourceDocument
      key={path}
      path={path}
      isNew={params.get("new") === "1"}
      initialTab={initialTab}
      initialTabKey={location.key}
    />
  );
}
export function SourceDocument({
  path,
  isNew = false,
  accountGroup = false,
  initialTab,
  initialTabKey,
  title,
  mediaOnly = false,
  embedded = false,
  group,
  section,
  projectId,
}: {
  path: string;
  isNew?: boolean;
  accountGroup?: boolean;
  initialTab?: string;
  initialTabKey?: string;
  title?: string | null;
  mediaOnly?: boolean;
  embedded?: boolean;
  group?: RootSettingsGroup;
  section?: "envd" | "execution" | "connections" | "browser";
  projectId?: string;
}) {
  const { t } = useTranslation();
  const selectors = useSelectors();
  const navigate = useNavigate();
  const narrow = useMediaQuery("(max-width: 600px)");
  const drafts = useContext(DraftContext);
  const [tab, setTab] = useState<string | null>(initialTab ?? null);
  useEffect(() => {
    if (initialTab) setTab(initialTab);
  }, [initialTab, initialTabKey]);
  const [modelReady, setModelReady] = useState(false);
  const [modelDefaultsAvailable, setModelDefaultsAvailable] = useState(false);
  const [editorRevision, setEditorRevision] = useState(0);
  const configurationForm = useRef<HTMLDivElement>(null);
  const errorNotice = useRef<HTMLDivElement>(null);
  const [invalidQuantity, setInvalidQuantity] = useState(false);
  const [folderEdited, setFolderEdited] = useState(false);
  const invalidInput = () =>
    configurationForm.current?.querySelector<HTMLInputElement>(
      '[data-slot="quantity-control"] input:invalid, input[data-option]:invalid',
    );
  const updateInputState = (target: EventTarget) => {
    setInvalidQuantity(!!invalidInput());
    if (
      target instanceof HTMLInputElement &&
      target.dataset.folderDraft !== undefined
    )
      setFolderEdited(target.value !== target.dataset.folderDraft);
  };
  const [deleting, setDeleting] = useState(false);
  const [replacing, setReplacing] = useState<
    "reload" | "discard" | "leave" | null
  >(null);
  const [reloading, setReloading] = useState(false);
  const [sharing, setSharing] = useState(false);
  const directory = resourceKinds.find(({ directory }) =>
    path.startsWith(`${directory}/`),
  );
  const backFor = (resourceKind: string): [string, string] => {
    const owner = resourceOwnership(resourceKind, projectId);
    return [owner.backPath, owner.backLabel];
  };
  const {
    draft,
    source,
    writable,
    canEdit,
    dirty,
    conflict,
    overwriteDigest,
    notice,
    saving,
    autoSaving,
    saveError,
    update,
    validate,
    submit,
    discard,
    remove,
    pending,
  } = useSourceDocument(
    path,
    isNew,
    (kind) => backFor(kind || directory?.value || "")[0],
    invalidQuantity || folderEdited,
    embedded,
    accountGroup
      ? (content) => groupPath(String(readDocument(content)?.get("id")))
      : undefined,
  );
  const sourceInfo = source.data;
  const markdown =
    path.startsWith("subagents/") && path.endsWith(".md")
      ? splitSubagent(draft?.content ?? "")
      : null;
  const draftDocument = path.endsWith(".md")
    ? null
    : readDocument(draft?.content ?? "");
  const savedDocument = readDocument(sourceInfo?.content ?? "");
  const kind = String(
    (path === "AGENTS.md" ? "instructions" : draftDocument?.get("kind")) ??
      sourceInfo?.resource_kind ??
      directory?.value ??
      "",
  );
  const [back, backLabel] = backFor(kind);
  const hidden =
    !!sourceInfo && !sourceInfo.content_available && !draft?.replacement;
  const structured =
    (kind === "subagent" || !path.endsWith(".md")) &&
    (kind === "root" || resourceKinds.some((item) => item.value === kind));
  const model = kind === "model";
  const sourceAppearance = path.endsWith(".md")
    ? { language: "plain" as const, label: t("Source") }
    : {};
  const currentTab =
    tab ??
    (!draftDocument && !markdown ? "yaml" : model ? "connection" : "settings");
  const modelTab =
    currentTab === "settings" ||
    (currentTab === "defaults" && !modelDefaultsAvailable)
      ? "connection"
      : currentTab;
  const newGroup = isNew && kind === "subscription_group";
  const subscriptionCatalog = useSubscriptions(newGroup);
  const ready =
    (!model || !draftDocument || modelReady) &&
    (!newGroup ||
      !!subscriptionCatalog.data?.providers?.some(
        (item) =>
          item.supports_groups &&
          item.provider === draftDocument?.get("provider"),
      ));
  const checkFields = () => {
    const folder = configurationForm.current?.querySelector<HTMLInputElement>(
      "[data-folder-draft]",
    );
    const quantity = invalidInput();
    setInvalidQuantity(!!quantity);
    const invalid = folder && !folder.validity.valid ? folder : quantity;
    if (invalid) {
      const owner =
        invalid.closest<HTMLElement>("[data-editor-tab]")?.dataset.editorTab;
      if (owner && owner !== currentTab) flushSync(() => setTab(owner));
      return invalid.reportValidity();
    }
    if (folder && document.activeElement === folder)
      flushSync(() => folder.blur());
    return true;
  };
  const saveDocument = (options?: { overwrite?: boolean }) =>
    submit(ready, checkFields, options);
  const modalOpen = () => document.querySelector('[aria-modal="true"]');
  const saveFromSource = () => {
    if (!modalOpen()) saveDocument();
  };
  useWorkbenchKeydown((event) => {
    if (
      !canEdit ||
      event.defaultPrevented ||
      event.repeat ||
      event.isComposing ||
      isNativeInputTarget(event.target) ||
      event.altKey ||
      event.shiftKey ||
      !(event.metaKey || event.ctrlKey) ||
      event.key.toLowerCase() !== "s"
    )
      return;
    if (
      modalOpen() ||
      (event.target instanceof Element &&
        event.target.closest(
          '[role="dialog"], [role="menu"], [data-slot="popover-popup"]',
        ))
    )
      return;
    event.preventDefault();
    saveDocument();
  });
  const acpAgentId =
    source.data?.resource_kind === "acp_agent"
      ? source.data.resource_ids[0]
      : undefined;
  const acpRevision = JSON.stringify(
    ["preset", "command", "args"].map((key) => savedDocument?.get(key, false)),
  );
  const acpPresets = useAcpPresets(!!acpAgentId);
  const savedAcpPresetId =
    typeof savedDocument?.get("preset", false) === "string"
      ? String(savedDocument?.get("preset", false))
      : selectors.data?.agents?.find((item) => item.agent_id === acpAgentId)
          ?.preset;
  const acpPreset = savedDocument?.get("command", false)
    ? undefined
    : acpPresets.data?.find(
        (preset) => preset.id === savedDocument?.get("preset", false),
      );
  const executableDirty =
    !!acpAgentId &&
    ["id", "preset", "command", "args"].some((key) => {
      const fallback = key === "preset" ? "custom" : null;
      return (
        JSON.stringify(draftDocument?.get(key, false) ?? fallback) !==
        JSON.stringify(savedDocument?.get(key, false) ?? fallback)
      );
    });
  const [acpStatus, setAcpStatus] = useState<{
    key: string;
    status: AcpConnectionStatus;
  }>();
  const acpKey = `${acpAgentId}:${acpRevision}`;
  const onAcpStatus = useCallback(
    (status: AcpConnectionStatus) => {
      setAcpStatus({ key: acpKey, status });
    },
    [acpKey],
  );
  const resourceLabel = inlineLabel(
    resourceKinds.find((item) => item.value === kind)?.label ?? "configuration",
  );
  const mcpName =
    sourceInfo?.resource_kind === "mcp_server"
      ? sourceInfo.resource_ids
          .map(
            (id) =>
              selectors.data?.mcp_servers.find(
                (item) => item.resource_id === id,
              )?.name ?? id,
          )
          .join(", ")
      : undefined;
  const displayTitle =
    (projectId && String(draftDocument?.get("name") ?? "")) ||
    title ||
    (path === "AGENTS.md" && t("Global instructions")) ||
    (isNew
      ? t("Add {{resource}}", { resource: t(resourceLabel) })
      : String(
          draftDocument?.get("name") || mcpName || path || t("Configuration"),
        ));
  const deleteAllowed =
    !!sourceInfo?.writable &&
    !["root", "instructions"].includes(sourceInfo.resource_kind);
  const documentError = validate.error || saveError;
  const localEdits = dirty || invalidQuantity || folderEdited;
  const savedKind = sourceInfo?.resource_kind;
  const duplicateKind =
    !isNew &&
    sourceInfo?.writable &&
    sourceInfo.content_available &&
    savedDocument &&
    (savedKind === "agent" || savedKind === "acp_agent")
      ? savedKind
      : undefined;
  const sources = useSources(!!duplicateKind);
  const duplicate = () => {
    if (!duplicateKind || !sourceInfo?.content || !savedDocument || pending)
      return;
    let location: ReturnType<typeof resourceLocation>;
    do {
      location = resourceLocation(duplicateKind, crypto.randomUUID());
    } while (
      drafts.has(location.path) ||
      sources.data?.sources.some(
        (item) =>
          item.relative_path === location.path ||
          item.resource_ids.includes(location.id),
      )
    );
    const copyName = (name: string) => t("{{name}} (copy)", { name });
    const nameLimit = 256 - [...copyName("")].length;
    const content = duplicateAgentSource(
      sourceInfo.content,
      savedDocument,
      location.id,
      (name) => copyName([...name].slice(0, nameLimit).join("")),
    );
    if (content !== null)
      openResourceDraft(drafts, navigate, location.path, content);
  };
  const saveSlots = useContext(SettingsSaveDockContext);
  const useHeaderActions = embedded && !narrow && !!saveSlots?.headerSlot;
  const actionsDocked = narrow || (embedded && !useHeaderActions);
  const rootSummary =
    kind === "root" && dirty && draft
      ? summarizeRootDraftChanges(draft.base, draft.content)
      : null;
  const status = localEdits
    ? rootSummary
      ? rootSummary.invalidYaml
        ? t("Fix YAML syntax before saving")
        : rootSummary.restartSections.length
          ? t("Unsaved: {{sections}} · Restart required: {{restart}}", {
              sections: rootSummary.sections.map((item) => t(item)).join(", "),
              restart: rootSummary.restartSections
                .map((item) => t(item))
                .join(", "),
            })
          : rootSummary.sections.length
            ? t("Unsaved: {{sections}}", {
                sections: rootSummary.sections
                  .map((item) => t(item))
                  .join(", "),
              })
            : t("Unsaved changes")
      : t("Unsaved changes")
    : notice
      ? t(notice)
      : "";
  const showActions =
    canEdit && ((!autoSaving && localEdits) || isNew || !!documentError);
  const feedback = embedded &&
    canEdit &&
    !showActions &&
    (saving || notice === "Saved") && (
      <span
        className={`${editorStyles.status} ${layout.feedback}`}
        role="status"
        data-saved={!saving || undefined}
      >
        {saving ? t("Saving…") : t("Saved")}
      </span>
    );
  const saveActions = canEdit && (
    <>
      {status && (
        <span className={editorStyles.status} role="status">
          {localEdits && (
            <span className={editorStyles.statusDot} aria-hidden="true" />
          )}
          {status}
        </span>
      )}
      <div className={editorStyles.actions}>
        {!actionsDocked && !!documentError && (
          <Button
            variant="ghost"
            size="sm"
            className={editorStyles.errorAction}
            onClick={() => {
              errorNotice.current?.focus({ preventScroll: true });
              errorNotice.current?.scrollIntoView({ block: "nearest" });
            }}
          >
            {t("View error")}
          </Button>
        )}
        {(localEdits || isNew) && (
          <Button
            variant="ghost"
            disabled={pending}
            onClick={() => setReplacing("discard")}
          >
            {isNew ? t("Cancel") : t("Discard")}
          </Button>
        )}
        <Button
          loading={saving}
          disabled={pending || (!invalidQuantity && (!localEdits || !ready))}
          onClick={() => saveDocument()}
          aria-keyshortcuts="Control+S Meta+S"
        >
          {isNew ? t("Create") : t("Save")}
        </Button>
      </div>
    </>
  );
  const menu = (deleteAllowed || projectId) && (
    <Menu>
      <MenuTrigger
        aria-label={t("More configuration actions")}
        render={
          <Button
            variant="ghost"
            size="icon"
            className={editorStyles.headerIcon}
          />
        }
      >
        <DotsThree />
      </MenuTrigger>
      <MenuPopup align="end">
        {projectId && (
          <>
            <MenuItem onClick={() => navigate(newConversationPath(projectId))}>
              <ChatCircle />
              {t("New chat in project")}
            </MenuItem>
            <MenuItem onClick={() => setSharing(true)}>
              <ShareNetwork />
              {t("Share")}
            </MenuItem>
            {deleteAllowed && <MenuSeparator />}
          </>
        )}
        {duplicateKind && (
          <MenuItem disabled={pending} onClick={duplicate}>
            <Copy />
            {localEdits ? t("Duplicate saved version") : t("Duplicate")}
          </MenuItem>
        )}
        {deleteAllowed && (
          <MenuItem variant="destructive" onClick={() => setDeleting(true)}>
            <Trash />
            {t("Delete")}
          </MenuItem>
        )}
      </MenuPopup>
    </Menu>
  );
  const sourceEditor = draft && (
    <section className={styles.sourceCode}>
      <div className={editorStyles.sourceToolbar}>
        <CopyableValue value={path} label={t("Copy source path")} />
        <Button
          variant="outline"
          loading={validate.isPending}
          disabled={pending}
          onClick={() => {
            if (checkFields()) validate.mutate(draft.content);
          }}
        >
          {t("Check settings")}
        </Button>
      </div>
      <SourceEditor
        {...sourceAppearance}
        value={draft.content}
        onChange={(content) => {
          if (tab == null) setTab("yaml");
          update({ ...draft, content });
        }}
        onSave={saveFromSource}
      />
      {notice === "Configuration valid - not saved" && (
        <p role="status">{t(notice)}</p>
      )}
      {draftDocument?.has("kind") && (
        <TextField
          label="ID"
          value={String(draftDocument.get("id") ?? "")}
          description={t("Changing this ID can break references.")}
          onChange={(id) =>
            update({
              ...draft,
              content: updateDocument(draft.content, ["id"], id),
            })
          }
        />
      )}
      {!path.endsWith(".md") && (
        <p>{t("Use credential references for API keys.")}</p>
      )}
    </section>
  );
  const recovery = (
    <div className={styles.notice}>
      <p>{t("Fix the YAML syntax before editing settings.")}</p>
      <Button variant="outline" onClick={() => setTab("yaml")}>
        {t("Open YAML")}
      </Button>
    </div>
  );
  const changeField = (content: string) => update({ ...draft!, content });
  const commitChoice = (content: string) =>
    update(
      { ...draft!, content },
      embedded &&
        !isNew &&
        sourceInfo?.resource_kind === "root" &&
        !conflict &&
        !documentError &&
        !invalidInput() &&
        group !== "apps" &&
        section !== "browser",
    );
  const structuredFields =
    draft &&
    (markdown ? (
      <MarkdownFields parts={markdown} onChange={changeField} />
    ) : draftDocument ? (
      <div key={editorRevision} className={styles.configurationForm}>
        {acpAgentId && !executableDirty && (
          <>
            <AcpAuth
              key={acpKey}
              agentId={acpAgentId}
              revision={acpRevision}
              preset={acpPreset}
              onStatus={onAcpStatus}
            />
            {savedAcpPresetId === "antigravity" && (
              <AcpQuotaSection agentId={acpAgentId} />
            )}
          </>
        )}
        {kind === "subscription_group" ? (
          <SubscriptionGroupFields
            doc={draftDocument}
            isNew={isNew}
            onChange={changeField}
          />
        ) : section === "browser" ? (
          <BrowserConfigurationFields
            source={draft!.content}
            onChange={changeField}
          />
        ) : section === "envd" ? (
          <EnvdConfigurationFields
            onCommit={commitChoice}
            source={draft!.content}
            onChange={changeField}
          />
        ) : section === "execution" ? (
          <ExecutionDefaultsFields
            source={draft!.content}
            onChange={commitChoice}
          />
        ) : mediaOnly ? (
          <MediaUnderstandingFields
            title={t("Media models")}
            description={t("Used when your main model can't read this media.")}
            source={draft!.content}
            onChange={changeField}
          />
        ) : (
          <ResourceFields
            onCommit={commitChoice}
            group={group}
            isRoot={kind === "root"}
            liveAvailable={
              (group === "voice" || group === "chats") &&
              readDocument(source.data?.content ?? "")?.getIn([
                "live",
                "enabled",
              ]) === true
            }
            onReady={setModelReady}
            onModelDefaultsAvailable={
              model && !embedded ? setModelDefaultsAvailable : undefined
            }
            acpOptionsSource={
              acpAgentId
                ? {
                    agentId: acpAgentId,
                    revision: source.data?.source_digest ?? "",
                    content: source.data?.content ?? "",
                    executableDirty,
                    status:
                      acpStatus?.key === acpKey
                        ? acpStatus.status
                        : "unavailable",
                  }
                : undefined
            }
            connectionsOnly={section === "connections"}
            source={draft!.content}
            onChange={changeField}
          />
        )}
      </div>
    ) : embedded ? (
      <p>
        {t("Fix the YAML syntax before editing settings.")}{" "}
        <Link to={`/settings/source?path=${encodeURIComponent(path)}`}>
          {t("Open YAML")}
        </Link>
      </p>
    ) : (
      recovery
    ));
  const contents = (
    <>
      <ErrorNotice error={source.error} />
      {conflict && (
        <div className={styles.notice}>
          <p>
            {t(
              "This file changed elsewhere. Your edits are kept. Reload the saved file or overwrite it intentionally.",
            )}
          </p>
          <div className={editorStyles.actions}>
            <Button
              variant="outline"
              disabled={pending}
              onClick={() => setReplacing("reload")}
            >
              {t("Reload saved")}
            </Button>
            {canEdit && localEdits && (
              <Button
                variant="outline"
                disabled={pending || !ready || !overwriteDigest}
                onClick={() => saveDocument({ overwrite: true })}
              >
                {t("Overwrite")}
              </Button>
            )}
          </div>
        </div>
      )}
      {!actionsDocked && !!documentError && (
        <div
          className={editorStyles.documentError}
          ref={errorNotice}
          tabIndex={-1}
        >
          <ErrorNotice error={documentError} />
        </div>
      )}
      {!canEdit &&
        !writable &&
        sourceInfo?.resource_kind === "acp_agent" &&
        !dirty &&
        sourceInfo.resource_ids.map((id) => (
          <div
            key={`${id}:${acpRevision}`}
            className={styles.configurationForm}
          >
            <AcpAuth agentId={id} revision={acpRevision} preset={acpPreset} />
            {(savedAcpPresetId === "antigravity" ||
              selectors.data?.agents?.find((item) => item.agent_id === id)
                ?.preset === "antigravity") && <AcpQuotaSection agentId={id} />}
          </div>
        ))}
      {sourceInfo?.resource_kind === "mcp_server" &&
        !draft?.replacement &&
        sourceInfo.resource_ids.map((id) => (
          <div key={id} className={styles.configurationFields}>
            <SavedMcpConnection serverId={id} />
            <McpTools serverId={id} />
          </div>
        ))}
      {hidden && (
        <SettingsSection title={t("Configuration files")}>
          <SettingsDisclosure label={t("Replace file")}>
            <p>
              {t(
                "Tool selections are saved separately. Replacing the connection overwrites the whole file, including {{ids}}. Existing secrets and unknown fields cannot be recovered here.",
                { ids: sourceInfo!.resource_ids.join(", ") },
              )}
            </p>
            {writable && (
              <Button
                variant="outline"
                onClick={() => {
                  update({
                    content: "",
                    base: null,
                    digest: sourceInfo!.source_digest,
                    replacement: true,
                  });
                  setTab("yaml");
                }}
              >
                {t("Replace file")}
              </Button>
            )}
          </SettingsDisclosure>
        </SettingsSection>
      )}
      {canEdit && (
        <div
          className={styles.configurationForm}
          ref={configurationForm}
          onInput={(event) => updateInputState(event.target)}
          onChange={(event) => updateInputState(event.target)}
          onPaste={(event) => updateInputState(event.target)}
          onBlur={(event) => {
            if (
              event.target instanceof HTMLInputElement &&
              event.target.dataset.folderDraft !== undefined &&
              event.target.validity.valid
            )
              setFolderEdited(false);
          }}
        >
          {accountGroup && draftDocument ? (
            <>
              {structuredFields}
              <Link
                className={layout.hint}
                to={`/settings/source?path=${encodeURIComponent(path)}&view=yaml${isNew ? "&new=1" : ""}`}
              >
                {t("Edit YAML")}
              </Link>
            </>
          ) : embedded ? (
            structuredFields
          ) : structured ? (
            <ResourceEditorTabs
              markdown={kind === "subagent"}
              model={
                model
                  ? {
                      defaultsAvailable:
                        !!draftDocument && modelDefaultsAvailable,
                    }
                  : undefined
              }
              value={
                model
                  ? modelTab
                  : currentTab === "connection" || currentTab === "defaults"
                    ? "settings"
                    : currentTab
              }
              onValueChange={setTab}
              source={sourceEditor}
            >
              {model && !draftDocument ? (
                <TabsPanel value="connection">{recovery}</TabsPanel>
              ) : (
                structuredFields
              )}
            </ResourceEditorTabs>
          ) : (
            sourceEditor
          )}
        </div>
      )}
      {sourceInfo?.content_available &&
      !writable &&
      accountGroup &&
      draftDocument ? (
        <>
          <fieldset disabled>{structuredFields}</fieldset>
          <Link
            className={layout.hint}
            to={`/settings/source?path=${encodeURIComponent(path)}&view=yaml`}
          >
            {t("YAML")}
          </Link>
        </>
      ) : (
        sourceInfo?.content_available &&
        !writable && (
          <Panel>
            <CopyableValue value={path} label={t("Copy source path")} />
            <SourceEditor
              {...sourceAppearance}
              value={sourceInfo.content ?? ""}
              readOnly
            />
          </Panel>
        )
      )}
      {useHeaderActions && (showActions || feedback) ? (
        <SettingsHeaderActions active={showActions}>
          {showActions ? saveActions : feedback}
        </SettingsHeaderActions>
      ) : (
        feedback
      )}
      {actionsDocked && showActions && (
        <SettingsSaveDock>
          {!!documentError && (
            <div className={editorStyles.dockError}>
              <ErrorNotice error={documentError} />
            </div>
          )}
          {saveActions}
        </SettingsSaveDock>
      )}
      <ModalFrame
        open={deleting}
        onOpenChange={setDeleting}
        title={
          kind === "subscription_group"
            ? t("Delete group?")
            : kind === "project"
              ? t("Delete this project?")
              : t("Delete this configuration?")
        }
        description={
          kind === "project"
            ? t(
                "This deletes {{path}} and every resource defined in it. Existing chats are not deleted, but must be moved to a different project or made projectless before they can run again.",
                { path },
              )
            : t(
                "This deletes {{path}} and every resource defined in it. References must be removed first. Unsaved edits will be discarded.",
                { path },
              )
        }
        closeLabel={t("Close confirmation")}
        footer={
          <>
            <Button variant="outline" onClick={() => setDeleting(false)}>
              {t("Cancel")}
            </Button>
            <Button
              variant="destructive"
              loading={remove.isPending}
              onClick={() => remove.mutate()}
            >
              {t("Delete")}
            </Button>
          </>
        }
      >
        {deleting && savedKind === "subscription_group" && savedDocument && (
          <GroupModelLinks
            id={String(savedDocument.get("id"))}
            provider={String(savedDocument.get("provider"))}
          />
        )}
        <ErrorNotice error={remove.error} />
      </ModalFrame>
      <ModalFrame
        open={replacing !== null}
        onOpenChange={(open) => {
          if (!open && !reloading) setReplacing(null);
        }}
        title={isNew ? t("Discard draft?") : t("Discard this local draft?")}
        description={
          isNew
            ? t("Changes to {{path}} will be lost.", { path })
            : t("Reload the saved file? Your unsaved edits will be lost.")
        }
        closeLabel={t("Close confirmation")}
        footer={
          <>
            <Button
              variant="outline"
              disabled={reloading}
              onClick={() => setReplacing(null)}
            >
              {isNew ? t("Cancel") : t("Keep editing")}
            </Button>
            <Button
              variant={isNew ? "destructive" : "default"}
              loading={reloading}
              onClick={async () => {
                const reload = replacing === "reload";
                if (reload) setReloading(true);
                const discarded = await discard(reload);
                if (reload) setReloading(false);
                if (!discarded) return;
                if (replacing === "leave" && !isNew) navigate(back);
                setInvalidQuantity(false);
                setFolderEdited(false);
                setEditorRevision((value) => value + 1);
                if (draft?.replacement) setTab(null);
                setModelReady(false);
                setReplacing(null);
              }}
            >
              {isNew
                ? t("Discard draft")
                : replacing === "reload"
                  ? t("Reload saved")
                  : t("Discard")}
            </Button>
          </>
        }
      >
        {replacing === "reload" && <ErrorNotice error={source.error} />}
        <p>{path}</p>
      </ModalFrame>

      {projectId && (
        <SharePanel
          open={sharing}
          onClose={() => setSharing(false)}
          projectId={projectId}
        />
      )}
    </>
  );
  return embedded ? (
    <div
      className={`${styles.sourceDocument} ${section || mediaOnly ? styles.sourceSubsection : ""}`}
    >
      {title !== null && (
        <PageHeader
          level={2}
          title={displayTitle}
          description={
            section === "envd"
              ? t("Server-wide settings. Save and restart Harness UI to apply.")
              : section === "execution"
                ? t(
                    "Used by new chats unless the project sets its own defaults.",
                  )
                : undefined
          }
        />
      )}
      {contents}
    </div>
  ) : (
    <ResourceEditorShell
      back={back}
      confirmBack={
        accountGroup && localEdits ? () => setReplacing("leave") : undefined
      }
      backLabel={t(backLabel)}
      title={displayTitle}
      readOnly={!!sourceInfo && !writable}
      actions={!narrow && saveActions}
      menu={menu}
    >
      {contents}
    </ResourceEditorShell>
  );
}
