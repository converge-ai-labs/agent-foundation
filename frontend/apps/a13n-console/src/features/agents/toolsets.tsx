import {
  Button,
  DisclosureSection,
  Collapsible,
  CollapsiblePanel,
  CollapsibleTrigger,
  Label,
  Checkbox,
} from "a13n-ui";
import {
  ArticleIcon,
  CaretRightIcon,
  DownloadSimpleIcon,
  GlobeSimpleIcon,
  MagnifyingGlassIcon,
} from "@phosphor-icons/react";
import { useQuery } from "@tanstack/react-query";
import {
  useEffect,
  useState,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
} from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ApiError } from "../../service-client";
import { allPages, data, type Schema } from "../../shared/api";
import { ErrorNotice } from "../../shared/feedback";
import { Section } from "../../shared/page";
import { webProviderApi } from "../web/api";
import type { ReviewTarget } from "./reviewer";
import type { AgentConfig } from "./configuration";
import {
  defaultWebBackend,
  restrictedDomains,
  selectedPermission,
  toolEnabled,
  webBackends,
  webValidationTarget,
  withWebBackends,
} from "./toolset-state";
import { ToolPermissions } from "./tool-permissions";
import { WebToolSettings, WebLocalSettings } from "./web-tool-settings";
import styles from "./agents.module.css";

type Toolsets = NonNullable<AgentConfig["toolsets"]>;
type Definition = Schema["ToolsetDefinition"];

/** The built-in and platform toolsets this deployment offers. */
export function useToolsetCatalog(connectionIds: string[] = []) {
  const selected = [...connectionIds].sort();
  const client = useClient();
  const { workspace } = useWorkspace();
  return useQuery({
    queryKey: ["toolset-catalog", workspace.id, selected],
    queryFn: ({ signal }) =>
      client
        .workspace(workspace.id)
        .GET("/api/v1/toolsets", {
          signal,
          params: { query: { connection_ids: selected } },
        })
        .then(data),
  });
}

export function AgentToolsets({
  value,
  onChange,
  config,
  agentId,
  readOnly = false,
  mark,
  onReview,
  onRequireReviewer,
}: {
  onReview?: (target: ReviewTarget) => void;
  onRequireReviewer?: () => void;
  value: Toolsets;
  onChange: Dispatch<SetStateAction<Toolsets>>;
  /** The whole configuration a save would publish, once the draft builds. */
  config?: AgentConfig;
  /** The agent the configuration would become a version of; none while creating. */
  agentId?: string;
  readOnly?: boolean;
  /** Says how a read-only view's value differs, beside the title. */
  mark?: ReactNode;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace, basePath } = useWorkspace();
  const [selected, setSelected] = useState<Definition["key"] | null>(null);
  const [openWebTools, setOpenWebTools] = useState<Record<string, boolean>>({});
  const catalog = useToolsetCatalog();
  const webProviders = useQuery({
    queryKey: ["web-providers", workspace.id, "choices"],
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        webProviderApi(client, workspace.id).providers(signal, cursor),
      ),
  });
  const webProviderTypes = useQuery({
    queryKey: ["web-provider-types"],
    queryFn: ({ signal }) =>
      client.http
        .GET("/api/v1/provider-types/{kind}", {
          params: { path: { kind: "web" } },
          signal,
        })
        .then(data),
  });
  const providers = webProviders.data ?? [];
  const providerTypes = webProviderTypes.data?.items ?? [];
  // The draft rebuilds its configuration on every render; the text identifies it.
  const configText =
    !readOnly && catalog.data && config?.model
      ? JSON.stringify(config)
      : undefined;
  const [candidateText, setCandidateText] = useState<string>();
  useEffect(() => {
    if (!configText) return;
    const timer = window.setTimeout(() => setCandidateText(configText), 350);
    return () => window.clearTimeout(timer);
  }, [configText]);
  // Drop the old query as soon as the draft changes, including during debounce.
  const currentText = configText === candidateText ? configText : undefined;
  const validation = useQuery({
    queryKey: ["agent-config-validation", workspace.id, agentId, currentText],
    enabled: currentText !== undefined,
    retry: false,
    queryFn: async ({ signal }) => {
      await client.workspace(workspace.id).POST("/api/v1/agents/validate", {
        body: {
          config: JSON.parse(currentText!) as AgentConfig,
          agent_id: agentId,
        },
        signal,
      });
      return null;
    },
  });
  const validationError = currentText ? validation.error : null;
  // A refusal names the field it concerns; any other failure is a request error.
  const refusal =
    validationError instanceof ApiError &&
    validationError.code === "invalid_argument"
      ? validationError
      : undefined;
  const refusedField =
    typeof refusal?.details.field === "string" ? refusal.details.field : "";
  const webTarget = webValidationTarget(refusedField);
  const webError =
    webTarget && refusal
      ? typeof refusal.details.reason === "string"
        ? refusal.details.reason
        : refusal.message
      : undefined;
  const providerError = webProviders.error ?? webProviderTypes.error;
  const providersPending = webProviders.isPending || webProviderTypes.isPending;
  const backendName = (id: string) =>
    id === "native"
      ? t("Native")
      : (providers.find((item) => item.id === id)?.name ?? id);
  function primaryBackend(tool: Definition["tools"][number]) {
    const selection = value.web?.tools?.[tool.key];
    const backends = webBackends(selection?.config);
    return backends[0] === "native" &&
      (restrictedDomains(selection?.config) ||
        selectedPermission(tool, selection) !== "allow")
      ? backends[1]
      : backends[0];
  }
  function updateGroup(group: Definition, enabled: boolean) {
    onChange((previous) => ({
      ...previous,
      [group.key]: {
        ...previous[group.key],
        enabled,
        tools: Object.fromEntries(
          group.tools.map((tool) => {
            const selection = previous[group.key]?.tools?.[tool.key];
            const backends = webBackends(selection?.config);
            const backend =
              enabled && !backends.length
                ? defaultWebBackend(tool, selection, providers, providerTypes)
                : undefined;
            return [
              tool.key,
              {
                permission: tool.default_permission,
                ...selection,
                enabled:
                  enabled &&
                  (!tool.resource_selector || !!backend || backends.length > 0),
                ...(backend && {
                  config: withWebBackends(selection?.config, [backend]),
                }),
              },
            ];
          }),
        ),
      },
    }));
  }
  function updateTool(
    group: string,
    tool: string,
    patch: Partial<Schema["ToolSelection"]>,
  ) {
    onChange((previous) => ({
      ...previous,
      [group]: {
        ...previous[group],
        tools: {
          ...previous[group]?.tools,
          [tool]: {
            permission:
              catalog.data?.items
                .find((item) => item.key === group)
                ?.tools.find((item) => item.key === tool)?.default_permission ??
              "inherit",
            ...previous[group]?.tools?.[tool],
            ...patch,
          },
        },
      },
    }));
  }
  const renderGroup = (group: Definition) => {
    const groupLabel = t(group.display_name);
    const enabled = value[group.key]?.enabled ?? group.default_enabled;
    const expanded = selected === group.key;
    const activeCount = group.tools.filter((tool) =>
      toolEnabled(enabled, tool, value[group.key]?.tools?.[tool.key]),
    ).length;
    const isWeb = group.key === "web";
    const groupSummary =
      isWeb && !expanded
        ? group.tools
            .flatMap((tool) => {
              const primary = tool.resource_selector && primaryBackend(tool);
              return primary &&
                toolEnabled(enabled, tool, value.web?.tools?.[tool.key])
                ? [`${t(tool.display_name)}: ${backendName(primary)}`]
                : [];
            })
            .join(" · ")
        : "";
    return (
      <section className={styles.toolsetGroup} key={group.key}>
        <Collapsible
          open={expanded}
          onOpenChange={(open) => setSelected(open ? group.key : null)}
        >
          <div className={styles.toolsetGroupHeader}>
            <Label className={styles.toolsetGroupSwitch}>
              <Checkbox
                disabled={readOnly}
                checked={enabled}
                onCheckedChange={(checked) =>
                  updateGroup(group, checked === true)
                }
              />
              <span className="sr-only">
                {t("Enable {{group}} tools", {
                  group: groupLabel,
                })}
              </span>
            </Label>
            <CollapsibleTrigger
              render={
                <button type="button" className={styles.toolsetGroupTrigger} />
              }
            >
              <span className={styles.toolsetGroupName}>{groupLabel}</span>
              <span
                className={`${styles.toolsetGroupDescription} ${groupSummary ? styles.webGroupSummary : ""}`}
                title={
                  groupSummary ||
                  (group.description ? t(group.description) : undefined)
                }
              >
                {groupSummary || (group.description && t(group.description))}
              </span>
              <span className={styles.toolsetGroupCount}>
                {enabled
                  ? t("{{count}} of {{total}} on", {
                      count: activeCount,
                      total: group.tools.length,
                    })
                  : t("Off")}
              </span>
              <CaretRightIcon
                size={16}
                className={
                  expanded ? styles.toolsetCaretOpen : styles.toolsetCaret
                }
                aria-hidden="true"
              />
            </CollapsibleTrigger>
          </div>
          {isWeb && !expanded && webError && (
            <p role="alert" className={styles.toolsetGroupError}>
              {t(
                group.tools.find((tool) => tool.key === webTarget?.tool)
                  ?.display_name ?? "Web",
              )}
              : {webError}
            </p>
          )}
          <CollapsiblePanel>
            <div className={styles.toolsetGroupBody}>
              {group.tools.map((tool) => {
                const selection = value[group.key]?.tools?.[tool.key];
                const permission = selectedPermission(tool, selection);
                const active = toolEnabled(enabled, tool, selection);
                const backend = defaultWebBackend(
                  tool,
                  selection,
                  providers,
                  providerTypes,
                );
                const backends = webBackends(selection?.config);
                const needsBackend =
                  !!tool.resource_selector && !active && !backend;
                const providerHint = needsBackend
                  ? t(
                      providerError
                        ? "Could not load Web Providers."
                        : "Add an eligible Host backend to enable this tool.",
                    )
                  : undefined;
                const open = openWebTools[tool.key] ?? false;
                const primary = tool.resource_selector && primaryBackend(tool);
                const description = tool.resource_selector
                  ? open
                    ? undefined
                    : primary
                      ? backendName(primary)
                      : active
                        ? t("No backend configured")
                        : t("Off")
                  : t(tool.description || tool.display_name);
                const operationError =
                  webTarget?.tool === tool.key ? webError : undefined;
                const backendIndex = webTarget?.backend;
                const backendError =
                  operationError &&
                  tool.resource_selector &&
                  backendIndex !== undefined &&
                  backends[backendIndex]
                    ? { backend: backendIndex, message: operationError }
                    : undefined;
                return (
                  <div
                    className={`${styles.toolsetTool} ${group.key === "web" ? styles.toolsetToolWeb : ""}`}
                    key={tool.key}
                  >
                    <Collapsible
                      open={isWeb ? open : undefined}
                      onOpenChange={
                        isWeb
                          ? (next) =>
                              setOpenWebTools((current) => ({
                                ...current,
                                [tool.key]: next,
                              }))
                          : undefined
                      }
                    >
                      <div className={styles.toolsetToolMain}>
                        <Label
                          className={styles.toolsetToolName}
                          title={providerHint}
                        >
                          <Checkbox
                            aria-describedby={
                              providerHint
                                ? `web-provider-${tool.key}-hint`
                                : undefined
                            }
                            disabled={readOnly || !enabled || needsBackend}
                            checked={active}
                            onCheckedChange={(checked) =>
                              updateTool(group.key, tool.key, {
                                enabled: checked === true,
                                ...(tool.resource_selector &&
                                  (checked !== true ||
                                    (!backends.length && backend)) && {
                                    config: withWebBackends(
                                      selection?.config,
                                      checked === true && backend
                                        ? [backend]
                                        : [],
                                    ),
                                  }),
                              })
                            }
                          />
                          <span
                            className="inline-flex items-center gap-1.5"
                            title={tool.model_name}
                          >
                            {group.key === "web" &&
                              (tool.key === "search" ? (
                                <MagnifyingGlassIcon
                                  size={14}
                                  className="shrink-0 text-muted-foreground"
                                  aria-hidden="true"
                                />
                              ) : tool.key === "scrape" ? (
                                <ArticleIcon
                                  size={14}
                                  className="shrink-0 text-muted-foreground"
                                  aria-hidden="true"
                                />
                              ) : tool.key === "fetch" ? (
                                <GlobeSimpleIcon
                                  size={14}
                                  className="shrink-0 text-muted-foreground"
                                  aria-hidden="true"
                                />
                              ) : tool.key === "download" ? (
                                <DownloadSimpleIcon
                                  size={14}
                                  className="shrink-0 text-muted-foreground"
                                  aria-hidden="true"
                                />
                              ) : null)}
                            <span>{tool.model_name}</span>
                          </span>
                        </Label>
                        <span
                          className={styles.toolsetToolDescription}
                          title={description}
                        >
                          {description}
                        </span>
                        <div className={styles.toolsetToolActions}>
                          {group.key === "web" && (
                            <CollapsibleTrigger
                              render={
                                <button
                                  type="button"
                                  className={styles.webConfigTrigger}
                                  aria-label={t("Configure {{tool}}", {
                                    tool: tool.model_name,
                                  })}
                                />
                              }
                            >
                              {t("Configure")}
                              <CaretRightIcon size={14} aria-hidden="true" />
                            </CollapsibleTrigger>
                          )}
                          <ToolPermissions
                            name={tool.model_name}
                            value={permission}
                            supported={tool.supported_permissions}
                            readOnly={readOnly}
                            onChange={(permission) => {
                              updateTool(group.key, tool.key, { permission });
                              if (permission === "review")
                                onRequireReviewer?.();
                            }}
                          />
                        </div>
                      </div>
                      {providerHint && (
                        <p
                          id={`web-provider-${tool.key}-hint`}
                          className={styles.toolsetToolHint}
                        >
                          {providerHint}
                        </p>
                      )}
                      {operationError && (!backendError || !open) && (
                        <p role="alert" className={styles.toolsetToolError}>
                          {operationError}
                        </p>
                      )}
                      {permission === "review" && (
                        <p className={styles.toolsetToolHint}>
                          {t("This tool uses automatic review.")}
                          {onReview && (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() =>
                                onReview({
                                  selector: tool.execution_id,
                                  label: tool.model_name,
                                })
                              }
                            >
                              {t("Tool review rule")}
                            </Button>
                          )}
                        </p>
                      )}
                      {group.key === "web" && (
                        <CollapsiblePanel>
                          <div className={styles.webConfigGrid}>
                            {tool.resource_selector ? (
                              <WebToolSettings
                                operation={tool.resource_selector.operation}
                                providers={providers}
                                types={providerTypes}
                                providerError={providerError}
                                providersPending={providersPending}
                                retryProviders={() => {
                                  if (webProviders.error)
                                    void webProviders.refetch();
                                  if (webProviderTypes.error)
                                    void webProviderTypes.refetch();
                                }}
                                config={selection?.config ?? {}}
                                nativeAllowed={permission === "allow"}
                                validation={backendError}
                                readOnly={readOnly}
                                onChange={(config) =>
                                  updateTool(group.key, tool.key, {
                                    config,
                                  })
                                }
                              />
                            ) : (
                              <WebLocalSettings
                                tool={tool.key as "fetch" | "download"}
                                config={selection?.config ?? {}}
                                readOnly={readOnly}
                                onChange={(config) =>
                                  updateTool(group.key, tool.key, {
                                    config,
                                  })
                                }
                              />
                            )}
                          </div>
                        </CollapsiblePanel>
                      )}
                    </Collapsible>
                  </div>
                );
              })}
            </div>
          </CollapsiblePanel>
        </Collapsible>
      </section>
    );
  };
  const groups = catalog.data?.items ?? [];
  const platform = groups.filter((group) => group.platform);
  return (
    <Section
      title={t("Tools")}
      description={t(
        "Choose the tools this agent can use and set access for each action.",
      )}
      actions={mark}
    >
      <div className={styles.toolsetCard}>
        {groups.filter((group) => !group.platform).map(renderGroup)}
      </div>
      {platform.length > 0 && (
        <DisclosureSection
          className={`${styles.outlinedDisclosure} ${styles.platformTools}`}
          title={t("Platform tools")}
          defaultOpen={false}
        >
          <div className={styles.toolsetCard}>{platform.map(renderGroup)}</div>
        </DisclosureSection>
      )}
      <ErrorNotice error={catalog.error} />
      {validationError && !refusal && <ErrorNotice error={validationError} />}
      {refusal && !webError && (
        <p role="alert" className="text-sm text-destructive">
          {refusal.message}
          {/^(model|reviewer|media_understanding)\b/.test(refusedField) && (
            <>
              {" "}
              ·{" "}
              <a href={`${basePath}/models`} className="underline">
                {t("Manage models")}
              </a>
            </>
          )}
        </p>
      )}
    </Section>
  );
}
