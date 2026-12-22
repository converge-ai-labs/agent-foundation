import { Link } from "react-router";
import { ResourceMultiSelect } from "../configuration/selection";
import { useTranslation } from "../i18n";
import { UnavailableSettingsRow } from "../shell/settings";
import { useSelectors } from "../transport/context";
import type { Schema } from "../transport/client";

type Connections = Pick<
  Schema<"NewThreadDefaults">,
  "mcp_server_ids" | "harness_plugin_ids" | "environment_run_extension_ids"
>;

export function ConnectionFields({
  value,
  agentId,
  acp,
  disabled,
  creation,
  inherited,
  onChange,
}: {
  value: Connections;
  agentId?: string;
  acp: boolean;
  disabled?: boolean;
  creation?: boolean;
  inherited?: Connections;
  onChange: (patch: Connections) => void;
}) {
  const { t } = useTranslation();
  const selectors = useSelectors();
  const catalog = selectors.data;
  const agent = catalog?.agents.find((item) => item.agent_id === agentId);
  const rows = [
    {
      key: "mcp_server_ids",
      label: t("MCP servers"),
      options: catalog?.mcp_servers,
      to: "/settings/connections?tab=mcp",
    },
    {
      key: "harness_plugin_ids",
      label: t("Plugins"),
      options: catalog?.harness_plugins,
      to: "/settings/connections?tab=plugins",
    },
    {
      key: "environment_run_extension_ids",
      label: t("Run extensions"),
      options: catalog?.environment_run_extensions,
      to: "/settings/environments?tab=profiles",
    },
  ] as const;
  return rows.map(({ key, label, options, to }) =>
    acp && key === "harness_plugin_ids" ? (
      <UnavailableSettingsRow
        key={key}
        label={label}
        description={t(
          "Only native Harness agents use Harness plugins. Saved selections are kept.",
        )}
      />
    ) : (
      <ResourceMultiSelect
        key={key}
        label={label}
        value={value[key]}
        disabled={disabled}
        allowInherit={!!creation}
        inherited={
          inherited
            ? {
                state: "resolved",
                ids: inherited[key] ?? [],
                summary: "default",
              }
            : { state: "loading" }
        }
        options={(options ?? []).map((item) => ({
          value: item.resource_id,
          label: item.name,
          detail:
            key === "mcp_server_ids" && item.source_path ? (
              <Link
                to={`/settings/source?path=${encodeURIComponent(item.source_path)}`}
              >
                {item.selected_tool_count == null
                  ? t("All tools")
                  : t("{{count}} selected tools", {
                      count: item.selected_tool_count,
                    })}
                {agent?.tool_search_mcp_servers?.includes(item.resource_id) &&
                  t(" - On demand")}
              </Link>
            ) : undefined,
        }))}
        loading={selectors.isPending}
        configureTo={to}
        onChange={(ids) => onChange({ [key]: ids })}
      />
    ),
  );
}
