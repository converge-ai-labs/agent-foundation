import { CaretRightIcon, WarningIcon, XIcon } from "@phosphor-icons/react";
import {
  Alert,
  AlertAction,
  AlertDescription,
  AlertTitle,
  BrandIcon,
  Button,
  Checkbox,
  Collapsible,
  CollapsiblePanel,
  CollapsibleTrigger,
  Label,
  Spinner,
  Tooltip,
  TooltipPopup,
  TooltipTrigger,
} from "a13n-ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ToolPrefixField } from "../connections/tool-prefix";
import { useClient } from "../../auth/context";
import { data, type Schema } from "../../shared/api";
import { ErrorNotice, Loading } from "../../shared/feedback";
import type { AgentConfig } from "./configuration";
import { connectionState } from "../connections/api";
import { useConnectionStateLabels } from "../connections/status";
import { MCPConnectionIcon } from "../connections/mcp-icon";
import { ToolPermissions, type PermissionChoice } from "./tool-permissions";
import { connectionReviewTarget, type ReviewTarget } from "./reviewer";
import { DIRECT_CONNECTION_TOOL_LIMIT } from "./tool-search";
import styles from "./agents.module.css";

type Connections = NonNullable<AgentConfig["connection_tools"]>;
type Selection = Connections[number];
type Connection = Schema["Connection"];
type CatalogTool = { name: string; description: string; unavailable?: boolean };

export function displayName(connection: Connection) {
  const suffix = ` · ${connection.status}`;
  return connection.name.endsWith(suffix)
    ? connection.name.slice(0, -suffix.length)
    : connection.name;
}

/** Where a connection's tools come from: its MCP endpoint or connector app. */
export function connectionEndpoint(connection: Connection) {
  return "url" in connection.config
    ? connection.config.url
    : connection.config.app;
}

export function ConnectionBrandIcon({
  connection,
}: {
  connection: Connection;
}) {
  return (
    <span className={styles.connectionBrandIcon} aria-hidden="true">
      {"app" in connection.config ? (
        <BrandIcon alias={connection.config.app} size={18} />
      ) : (
        <MCPConnectionIcon endpoint={connection.config.url} size={18} />
      )}
    </span>
  );
}

export function ConnectionGroup({
  connection,
  selection,
  readOnly,
  onChange,
  onRemove,
  onReview,
  onRequireReviewer,
  discovery,
  onEnableDiscovery,
}: {
  discovery?: "proxy" | "native";
  onEnableDiscovery?: () => void;
  onReview?: (target?: ReviewTarget) => void;
  onRequireReviewer?: () => void;
  connection?: Connection;
  selection: Selection;
  readOnly: boolean;
  onChange: (change: (selection: Selection) => Selection) => void;
  onRemove: () => void;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const stateLabels = useConnectionStateLabels();
  const [expanded, setExpanded] = useState(false);
  const [limit, setLimit] = useState(40);
  const catalog = useQuery({
    queryKey: ["connection-tool-catalog", connection?.id, connection?.version],
    enabled: !!connection,
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: async ({ signal }): Promise<CatalogTool[]> => {
      if (!connection) return [];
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
  });
  const discovered = catalog.data ?? [];
  const known = new Set(discovered.map((tool) => tool.name));
  const retained = (selection.tools ?? Object.keys(selection.permissions ?? {}))
    .filter((name) => !known.has(name))
    .map((name) => ({ name, description: "", unavailable: true }));
  const tools = [...discovered, ...retained];
  const selectedCount =
    selection.tools == null
      ? tools.length
      : tools.filter((tool) => selection.tools?.includes(tool.name)).length;
  const count = catalog.data
    ? t("{{count}} of {{total}} on", {
        count: selectedCount,
        total: tools.length,
      })
    : selection.tools == null
      ? t("All tools")
      : t("{{count}} selected", { count: selection.tools.length });
  function toggleTool(name: string, checked: boolean) {
    onChange((current) => {
      const selected =
        current.tools == null ? tools.map((tool) => tool.name) : current.tools;
      const next = checked
        ? [...new Set([...selected, name])]
        : selected.filter((tool) => tool !== name);
      const allDiscovered =
        !!catalog.data && discovered.every((tool) => next.includes(tool.name));
      const allSelected = allDiscovered && next.length === discovered.length;
      return {
        ...current,
        tools: allSelected ? null : next,
        permissions:
          allSelected || !current.permissions
            ? current.permissions
            : Object.fromEntries(
                Object.entries(current.permissions ?? {}).filter(([tool]) =>
                  next.includes(tool),
                ),
              ),
      };
    });
  }
  function setPermission(name: string, permission: PermissionChoice) {
    if (permission === "review") onRequireReviewer?.();
    onChange((current) => {
      const permissions = { ...current.permissions };
      if (
        permission ===
        (current.permission === "inherit" || !current.permission
          ? "allow"
          : current.permission)
      )
        delete permissions[name];
      else permissions[name] = permission;
      return { ...current, permissions };
    });
  }
  const state = connection && connectionState(connection);
  const editingDisabled = readOnly || state !== "ready";
  const name = connection ? displayName(connection) : selection.connection_id;
  // A connection that cannot serve tools says why where others name their endpoint.
  const detail = !connection
    ? t("Unavailable")
    : state === "ready"
      ? connectionEndpoint(connection)
      : stateLabels[connectionState(connection)];
  const directLimitExceeded =
    !discovery && selectedCount > DIRECT_CONNECTION_TOOL_LIMIT;
  return (
    <section className={styles.toolsetGroup}>
      <Collapsible open={expanded} onOpenChange={setExpanded}>
        <div className={styles.toolsetGroupHeader}>
          <CollapsibleTrigger
            render={
              <button type="button" className={styles.toolsetGroupTrigger} />
            }
          >
            <span className={styles.connectionName} title={name}>
              {connection && <ConnectionBrandIcon connection={connection} />}
              <span className={styles.toolsetGroupName}>{name}</span>
            </span>
            <span className={styles.toolsetGroupDescription} title={detail}>
              {detail}
            </span>
            {catalog.isPending && connection ? (
              <Spinner size={14} aria-label={t("Loading…")} />
            ) : (
              <span className={styles.toolsetGroupCount}>{count}</span>
            )}
            <CaretRightIcon
              size={16}
              className={
                expanded ? styles.toolsetCaretOpen : styles.toolsetCaret
              }
              aria-hidden="true"
            />
          </CollapsibleTrigger>
          {!readOnly && (
            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    className={styles.connectionRemove}
                    aria-label={t("Remove {{name}}", { name })}
                    onClick={onRemove}
                  />
                }
              >
                <XIcon size={16} aria-hidden="true" />
              </TooltipTrigger>
              <TooltipPopup>{t("Remove connection")}</TooltipPopup>
            </Tooltip>
          )}
        </div>
        {directLimitExceeded && (
          <div className={styles.connectionLimitNotice}>
            <Alert variant="warning">
              <WarningIcon aria-hidden="true" />
              <AlertTitle>
                {t("More than {{limit}} tools selected", {
                  limit: DIRECT_CONNECTION_TOOL_LIMIT,
                })}
              </AlertTitle>
              <AlertDescription>
                {t(
                  "Direct exposure supports up to {{limit}} tools per connection. Enable tool discovery on this agent or select fewer tools.",
                  { limit: DIRECT_CONNECTION_TOOL_LIMIT },
                )}
              </AlertDescription>
              {!readOnly && onEnableDiscovery && (
                <AlertAction>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={onEnableDiscovery}
                  >
                    {t("Enable tool discovery")}
                  </Button>
                </AlertAction>
              )}
            </Alert>
          </div>
        )}
        <CollapsiblePanel>
          <div className={styles.toolsetGroupBody}>
            <div className={styles.connectionOptions}>
              <ToolPrefixField
                inherit
                inheritedPrefix={
                  selection.tool_prefix_explicit === false &&
                  typeof selection.tool_prefix === "string"
                    ? selection.tool_prefix
                    : typeof connection?.config.tool_prefix === "string"
                      ? connection.config.tool_prefix
                      : undefined
                }
                value={
                  typeof selection.tool_prefix === "string" &&
                  selection.tool_prefix_explicit === false
                    ? true
                    : (selection.tool_prefix ?? false)
                }
                disabled={editingDisabled}
                onChange={(value) =>
                  onChange((current) => ({
                    ...current,
                    tool_prefix: value,
                    tool_prefix_explicit:
                      typeof value === "string" ? true : undefined,
                  }))
                }
              />
              {discovery && (
                <p>
                  {discovery === "native"
                    ? t("This connection uses native tool discovery.")
                    : t("This connection uses grouped proxy search.")}
                </p>
              )}
              <div className={styles.connectionOption}>
                <span>
                  <strong>{t("Default tool permission")}</strong>
                  <small>
                    {t(
                      "Applies to tools without an individual permission, including newly discovered tools.",
                    )}
                  </small>
                </span>
                <ToolPermissions
                  name={t("Default tool permission")}
                  label={t("Default tool permission")}
                  value={selection.permission}
                  readOnly={editingDisabled}
                  onChange={(permission) => {
                    onChange((current) => ({ ...current, permission }));
                    if (permission === "review") onRequireReviewer?.();
                  }}
                />
              </div>
              {selection.permission === "review" && (
                <p className={styles.toolsetToolHint}>
                  {t(
                    "Tools without an individual permission use automatic review.",
                  )}
                  {onReview && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => onReview()}
                    >
                      {t("Configure review")}
                    </Button>
                  )}
                </p>
              )}
            </div>
            {catalog.isPending && connection && (
              <div className={styles.connectionCatalogStatus}>
                <Loading variant="list" rows={3} />
              </div>
            )}
            {catalog.error && (
              <div className={styles.connectionCatalogStatus}>
                <ErrorNotice error={catalog.error} />
              </div>
            )}
            {!connection && (
              <p className={styles.connectionCatalogStatus}>
                {t(
                  "This Connection is unavailable. Saved tool selections are retained.",
                )}
              </p>
            )}
            {tools.slice(0, limit).map((tool) => {
              const checked =
                selection.tools == null || selection.tools.includes(tool.name);
              const permission =
                selection.permissions?.[tool.name] ??
                selection.permission ??
                "inherit";
              return (
                <div className={styles.toolsetTool} key={tool.name}>
                  <div className={styles.toolsetToolMain}>
                    <Label className={styles.toolsetToolName}>
                      <Checkbox
                        disabled={editingDisabled}
                        checked={checked}
                        onCheckedChange={(value) =>
                          toggleTool(tool.name, value === true)
                        }
                      />
                      <span title={tool.name}>{tool.name}</span>
                    </Label>
                    <span className={styles.toolsetToolDescription}>
                      {tool.unavailable
                        ? t("Not in the current tool catalog")
                        : tool.description}
                    </span>
                    <div className={styles.toolsetToolActions}>
                      <ToolPermissions
                        name={tool.name}
                        value={permission}
                        readOnly={editingDisabled}
                        onChange={(value) => setPermission(tool.name, value)}
                      />
                    </div>
                  </div>
                  {permission === "review" && (
                    <p className={styles.toolsetToolHint}>
                      {t("This tool uses automatic review.")}
                      {onReview && connection && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() =>
                            onReview(
                              connectionReviewTarget(connection, tool.name),
                            )
                          }
                        >
                          {t("Tool review rule")}
                        </Button>
                      )}
                    </p>
                  )}
                </div>
              );
            })}
            {tools.length > limit && (
              <div className={styles.connectionCatalogStatus}>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setLimit((value) => value + 40)}
                >
                  {t("Show more tools")}
                </Button>
              </div>
            )}
            {catalog.data && !tools.length && (
              <p className={styles.connectionCatalogStatus}>
                {t("No tools found")}
              </p>
            )}
          </div>
        </CollapsiblePanel>
      </Collapsible>
    </section>
  );
}
