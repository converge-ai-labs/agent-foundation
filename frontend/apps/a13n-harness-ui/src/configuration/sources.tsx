import { useTranslation } from "../i18n";
import { acpPresetBrand, ModelIdentity } from "../shell/model-identity";
import { useCallback, useContext, useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router";
import {
  Button,
  Menu,
  MenuTrigger,
  MenuPopup,
  MenuItem,
  ModalFrame,
} from "a13n-ui";
import { Plus, ArrowLeft, DotsThree, Trash } from "@phosphor-icons/react";
import { useSelectors, useSources, useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import {
  EmptyList,
  ErrorNotice,
  PageHeader,
  Panel,
  SearchField,
  TextField as ModalTextField,
} from "../shell/ui";
import { inlineLabel } from "../shell/text";
import { ConfirmAction } from "../shell/confirm-action";
import { SourceEditor } from "./editor";
import { McpTools } from "./mcp-tools";
import { AcpAuth, type AcpConnectionStatus } from "./acp-auth";
import { ResourceFields, type RootSettingsGroup } from "./fields";
import { reportQuantityValidity } from "./quantity-input";
import { BrowserConfigurationFields } from "./browser-runtime";
import {
  applyAgentCapabilityUpgrade,
  normalizeModelSourceForSave,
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
  SettingsSection,
  SettingsTextField as TextField,
} from "../shell/settings";

import { DraftContext, type SourceDraft } from "./drafts";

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
        const choice = resourceKinds.find((item) => item.value === kind)!;
        const id = `${choice.prefix}-${crypto.randomUUID().slice(0, 8)}`;
        const path = `${choice.directory}/${id}.${kind === "subagent" ? "md" : "yaml"}`;
        let content = template(kind, id);
        for (const [key, value] of Object.entries(initial))
          content = updateDocument(content, [key], value);
        drafts.set(path, {
          content,
          base: null,
          digest: null,
          replacement: true,
        });
        navigate(`/settings/source?path=${encodeURIComponent(path)}&new=1`);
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
                  (path.endsWith(".md") ? "subagent" : "")) as ResourceKind,
              )) &&
            `${path} ${draft.content}`
              .toLowerCase()
              .includes(search.toLowerCase()),
        )
        .map(([path, draft]) => (
          <Link
            key={path}
            className={styles.resourceRow}
            to={`/settings/source?path=${encodeURIComponent(path)}&new=1`}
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
  const sources = useSources();
  const selectors = useSelectors();
  const root = useRootConfiguration(kinds?.includes("agent"));
  const names = new Map([
    ...(selectors.data?.agents ?? []).map(
      (item) => [item.agent_id, item.name] as const,
    ),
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
    `${displayName(source)} ${source.relative_path} ${source.resource_ids.join(" ")}`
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
          error={sources.error || selectors.error}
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
                      const preset = selectors.data?.agents.find((agent) =>
                        source.resource_ids.includes(agent.agent_id),
                      )?.preset;
                      const brand = acpPresetBrand(preset);
                      return brand ? (
                        <ModelIdentity
                          name={t("ACP agent")}
                          modelIdentity={brand}
                        />
                      ) : (
                        t("ACP agent")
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
              {source.writable && !source.content_available && (
                <span className={styles.tag}>{t("Connection hidden")}</span>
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

function acceptedDraft(source: Schema<"ConfigurationSourceView">): SourceDraft {
  const raw = source.content ?? null;
  const text =
    source.upgraded_capabilities && raw
      ? applyAgentCapabilityUpgrade(raw, source.upgraded_capabilities)
      : (raw ?? "");
  return {
    content: text,
    base: raw === null ? null : text,
    digest: source.source_digest,
    replacement: false,
  };
}

export function SourcePage() {
  const [params] = useSearchParams();
  const path = params.get("path") ?? "";
  return (
    <SourceDocument key={path} path={path} isNew={params.get("new") === "1"} />
  );
}
export function SourceDocument({
  path,
  isNew = false,
  title,
  mediaOnly = false,
  embedded = false,
  group,
  section,
}: {
  path: string;
  isNew?: boolean;
  /** Null omits the heading when the containing section already supplies one. */
  title?: string | null;
  mediaOnly?: boolean;
  embedded?: boolean;
  group?: RootSettingsGroup;
  section?: "envd" | "execution" | "connections" | "browser";
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const drafts = useContext(DraftContext);
  const navigate = useNavigate();
  const [draft, setDraft] = useState<SourceDraft | null>(
    () => drafts.get(path) ?? null,
  );
  const [notice, setNotice] = useState("");
  const [modelReady, setModelReady] = useState(false);
  const configurationForm = useRef<HTMLDivElement>(null);
  const [deleting, setDeleting] = useState(false);
  const [replacing, setReplacing] = useState(false);
  const source = useQuery({
    queryKey: ["source", path],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
          signal,
        }),
      ),
    enabled: !!path && !isNew,
  });
  const selectors = useSelectors();
  const sourceInfo = source.data;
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
  const kind =
    readDocument(draft?.content ?? "")?.get("kind") ??
    sourceInfo?.resource_kind;
  const [back, backLabel] =
    kind === "agent" || kind === "acp_agent"
      ? ["/settings/agents", "Agents"]
      : kind === "model"
        ? ["/settings/models", "Models"]
        : kind === "device"
          ? ["/settings/environments?tab=devices", "Devices"]
          : kind === "environment_profile" ||
              kind === "environment_run_extension"
            ? ["/settings/environments?tab=profiles", "Environments"]
            : kind === "mcp_server" ||
                kind === "harness_plugin" ||
                kind === "web_provider"
              ? ["/settings/connections", "Connections"]
              : ["/settings/resources", "Configuration files"];
  // Hidden MCP connections have an empty placeholder with no editable base.
  // Only an explicit replacement turns that placeholder into a source draft.
  const dirty =
    !!draft &&
    (isNew || draft.replacement || draft.base !== null) &&
    draft.content !== draft.base;
  const sharedDraft = drafts.get(path);
  useEffect(() => {
    // Quick actions can publish this source while its clean editor stays mounted.
    if (!dirty && sharedDraft && sharedDraft !== draft) setDraft(sharedDraft);
  }, [dirty, sharedDraft, draft]);
  const external =
    !!source.data &&
    !!draft?.digest &&
    source.data.source_digest !== draft.digest;
  const writable = isNew || source.data?.writable;
  const update = (next: SourceDraft) => {
    drafts.set(path, next);
    setDraft(next);
    setNotice("");
  };
  useEffect(() => {
    if (source.data && !draft) {
      const next = acceptedDraft(source.data);
      drafts.set(path, next);
      setDraft(next);
    }
  }, [source.data, draft, drafts, path]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const validate = useMutation({
    mutationFn: (content: string) =>
      result(
        client.POST("/api/configuration/validate", {
          params: { query: { path } },
          body: { content },
        }),
      ),
    onSuccess: () => setNotice("Configuration valid - not saved"),
  });
  const save = useMutation({
    mutationFn: (content: string) =>
      result(
        client.PUT("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
          body: { content },
        }),
      ),
    onSuccess: (publication, submitted) => {
      const current = drafts.get(path)!;
      update({
        ...current,
        base: submitted,
        digest: publication.source_digest,
        replacement: false,
      });
      setNotice("Saved");
      const savingAcp = readDocument(submitted)?.get("kind") === "acp_agent";
      void queries.invalidateQueries({
        // The new ACP source revision refreshes auth first, then its Settings catalog.
        predicate: ({ queryKey: [kind, context] }) =>
          !savingAcp ||
          (kind !== "acp-auth" &&
            !(kind === "acp-agent-options" && context === "settings")),
      });
      if (isNew)
        navigate(`/settings/source?path=${encodeURIComponent(path)}`, {
          replace: true,
        });
    },
  });
  const remove = useMutation({
    mutationFn: () =>
      result(
        client.DELETE("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
        }),
      ),
    onSuccess: () => {
      drafts.delete(path);
      void queries.invalidateQueries();
      navigate(back);
    },
  });
  const canEdit =
    !!draft &&
    !!writable &&
    (source.data?.content_available || isNew || draft.replacement);
  const draftDocument = readDocument(draft?.content ?? "");
  const savedDocument = readDocument(source.data?.content ?? "");
  const acpAgentId =
    source.data?.resource_kind === "acp_agent"
      ? source.data.resource_ids[0]
      : undefined;
  const acpRevision = source.data?.source_digest ?? "";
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
    resourceKinds.find((item) => item.value === draftDocument?.get("kind"))
      ?.label ?? (path.endsWith(".md") ? "subagent" : "configuration"),
  );
  return (
    <div
      className={`${styles.sourceDocument} ${section || mediaOnly ? styles.sourceSubsection : ""}`}
    >
      {title !== null && (
        <div className={styles.sourceHeader}>
          {!embedded && (
            <Link className={styles.back} to={back}>
              <ArrowLeft />
              {t(backLabel)}
            </Link>
          )}
          <PageHeader
            level={mediaOnly || section ? 2 : 1}
            description={
              mediaOnly
                ? t("Used when your main model can't read this media.")
                : section === "envd"
                  ? t(
                      "Server-wide settings. Save and restart Harness UI to apply.",
                    )
                  : section === "execution"
                    ? t(
                        "Used by new chats unless the project sets its own defaults.",
                      )
                    : undefined
            }
            title={
              title ||
              (isNew
                ? t("Add {{resource}}", { resource: t(resourceLabel) })
                : String(
                    readDocument(draft?.content ?? "")?.get("name") ||
                      mcpName ||
                      path ||
                      "Configuration",
                  ))
            }
            actions={
              source.data?.writable &&
              source.data.resource_kind !== "root" && (
                <Menu>
                  <MenuTrigger
                    aria-label={t("More configuration actions")}
                    render={<Button variant="ghost" size="icon" />}
                  >
                    <DotsThree />
                  </MenuTrigger>
                  <MenuPopup align="end">
                    <MenuItem
                      variant="destructive"
                      onClick={() => setDeleting(true)}
                    >
                      <Trash />
                      {t("Delete")}
                    </MenuItem>
                  </MenuPopup>
                </Menu>
              )
            }
          />
        </div>
      )}
      <ErrorNotice error={source.error || remove.error} />
      {external && (
        <div className={styles.notice}>
          <p>
            {t(
              "This file changed elsewhere. Your edits are kept. Saving will replace the newer file.",
            )}
          </p>
          <Button variant="outline" onClick={() => setReplacing(true)}>
            {t("Reload saved")}
          </Button>
        </div>
      )}
      {!canEdit &&
        !(writable && source.data?.content_available) &&
        source.data?.resource_kind === "acp_agent" &&
        !dirty &&
        source.data.resource_ids.map((id) => (
          <AcpAuth
            key={`${id}:${acpRevision}`}
            agentId={id}
            revision={acpRevision}
          />
        ))}
      {source.data?.resource_kind === "mcp_server" &&
        !draft?.replacement &&
        source.data.resource_ids.map((id) => (
          <McpTools key={id} serverId={id} />
        ))}
      {source.data && !source.data.content_available && !draft?.replacement && (
        <details className={layout.groupDisclosure}>
          <summary>{t("Server connection")}</summary>
          <Panel title={t("Saved connection details are hidden")}>
            <p>
              {t(
                "Tool selections are saved separately. Replacing the connection overwrites the whole file, including {{ids}}. Existing secrets and unknown fields cannot be recovered here.",
                { ids: source.data.resource_ids.join(", ") },
              )}
            </p>
            {writable && (
              <Button
                variant="outline"
                onClick={() =>
                  update({
                    content: "",
                    base: null,
                    digest: source.data!.source_digest,
                    replacement: true,
                  })
                }
              >
                {t("Replace file")}
              </Button>
            )}
          </Panel>
        </details>
      )}
      {canEdit && (
        <div className={styles.configurationForm} ref={configurationForm}>
          {acpAgentId && !executableDirty && (
            <AcpAuth
              key={acpKey}
              agentId={acpAgentId}
              revision={acpRevision}
              onStatus={onAcpStatus}
            />
          )}
          {section === "browser" ? (
            <BrowserConfigurationFields
              source={draft!.content}
              savedSource={source.data?.content ?? ""}
              onChange={(content) => update({ ...draft!, content })}
            />
          ) : section === "envd" ? (
            <EnvdConfigurationFields
              source={draft!.content}
              onChange={(content) => update({ ...draft!, content })}
            />
          ) : section === "execution" ? (
            <ExecutionDefaultsFields
              source={draft!.content}
              onChange={(content) => update({ ...draft!, content })}
            />
          ) : mediaOnly ? (
            <MediaUnderstandingFields
              source={draft!.content}
              onChange={(content) => update({ ...draft!, content })}
            />
          ) : (
            <ResourceFields
              group={group}
              liveAvailable={
                group === "chats" &&
                readDocument(source.data?.content ?? "")?.getIn([
                  "live",
                  "enabled",
                ]) === true
              }
              onReady={setModelReady}
              acpOptionsSource={
                acpAgentId
                  ? {
                      agentId: acpAgentId,
                      revision: acpRevision,
                      content: source.data?.content ?? "",
                      executableDirty,
                      status:
                        acpStatus?.key === acpKey
                          ? acpStatus.status
                          : "checking",
                    }
                  : undefined
              }
              connectionsOnly={section === "connections"}
              source={draft!.content}
              onChange={(content) => update({ ...draft!, content })}
            />
          )}
          {!mediaOnly &&
            !(
              embedded &&
              !section &&
              source.data?.resource_kind === "root"
            ) && (
              <details
                className={styles.details}
                open={
                  (!readDocument(draft!.content) && draft!.replacement) ||
                  path.endsWith(".md")
                }
              >
                <summary>{t("Advanced configuration")}</summary>
                <div className={styles.sourceAdvanced}>
                  {readDocument(draft!.content)?.has("kind") && (
                    <TextField
                      label="ID"
                      value={String(
                        readDocument(draft!.content)?.get("id") ?? "",
                      )}
                      description={t("Changing this ID can break references.")}
                      onChange={(id) =>
                        update({
                          ...draft!,
                          content: updateDocument(draft!.content, ["id"], id),
                        })
                      }
                    />
                  )}
                  <section className={styles.sourceCode}>
                    <header>
                      <h3>{t("Configuration file")}</h3>
                      <p>{t("Use credential references for API keys.")}</p>
                    </header>
                    <SourceEditor
                      value={draft!.content}
                      onChange={(content) => update({ ...draft!, content })}
                    />
                  </section>
                  <Button
                    variant="outline"
                    loading={validate.isPending}
                    disabled={save.isPending}
                    onClick={() => {
                      if (reportQuantityValidity(configurationForm.current))
                        validate.mutate(draft!.content);
                    }}
                  >
                    {t("Check settings")}
                  </Button>
                </div>
              </details>
            )}
        </div>
      )}
      {!dirty && !isNew && !validate.error && !save.error && notice && (
        <p role="status">{t(notice)}</p>
      )}
      {canEdit && (isNew || dirty || validate.error || save.error) && (
        <footer
          className={styles.editorActions}
          aria-label={t("Configuration actions")}
        >
          {(validate.error || save.error) && (
            <div className={styles.editorError}>
              <ErrorNotice error={validate.error || save.error} />
            </div>
          )}
          <div className={styles.editorState}>
            {dirty && <span>{t("Unsaved changes")}</span>}
            {notice && <small role="status">{t(notice)}</small>}
          </div>
          <div className={styles.actions}>
            {isNew ? (
              <ConfirmAction
                key={path}
                trigger={
                  <Button variant="ghost" disabled={save.isPending}>
                    {t("Cancel")}
                  </Button>
                }
                title={t("Discard draft?")}
                description={t("Changes to {{path}} will be lost.", { path })}
                confirmLabel={t("Discard draft")}
                destructive
                onConfirm={() => {
                  drafts.delete(path);
                  navigate(back);
                }}
              />
            ) : (
              <Button
                variant="ghost"
                disabled={!dirty || save.isPending}
                onClick={() => setReplacing(true)}
              >
                {mediaOnly ? t("Discard") : t("Cancel")}
              </Button>
            )}
            <Button
              loading={save.isPending}
              disabled={!dirty || (kind === "model" && !modelReady)}
              onClick={() => {
                if (!reportQuantityValidity(configurationForm.current)) return;
                const current = draft!;
                const content =
                  kind === "model"
                    ? normalizeModelSourceForSave(current.content)
                    : current.content;
                if (content !== current.content)
                  update({ ...current, content });
                save.mutate(content);
              }}
            >
              {isNew ? t("Create") : t("Save")}
            </Button>
          </div>
        </footer>
      )}
      {source.data?.content_available && !writable && (
        <Panel>
          <SourceEditor value={source.data.content ?? ""} readOnly />
        </Panel>
      )}
      <ModalFrame
        open={deleting}
        onOpenChange={setDeleting}
        title={t("Delete this configuration?")}
        description={t(
          "This deletes {{path}} and every resource defined in it. References must be removed first. Unsaved edits will be discarded.",
          { path },
        )}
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
        <ErrorNotice error={remove.error} />
      </ModalFrame>
      <ModalFrame
        open={replacing}
        onOpenChange={setReplacing}
        title={t("Discard this local draft?")}
        description={t(
          "Reload the saved file? Your unsaved edits will be lost.",
        )}
        closeLabel={t("Close confirmation")}
        footer={
          <>
            <Button variant="outline" onClick={() => setReplacing(false)}>
              {t("Keep editing")}
            </Button>
            <Button
              onClick={() => {
                update(acceptedDraft(source.data!));
                setReplacing(false);
              }}
            >
              {t("Reload saved")}
            </Button>
          </>
        }
      >
        <p>{path}</p>
      </ModalFrame>
    </div>
  );
}
