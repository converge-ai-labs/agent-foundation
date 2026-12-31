import { useTranslation } from "react-i18next";
import { Plus } from "@phosphor-icons/react";
import { ResourceMultiSelect } from "./selection";
import { IntegerField, ByteField } from "./quantity-input";
import { Button, Checkbox } from "a13n-ui";
import {
  SettingsRow,
  SettingsSection,
  SettingsTextField,
  SettingsDisclosure,
  SettingsChoice,
  SettingsToggle,
} from "../shell/settings";
import { useRootConfiguration } from "./root-configuration";
import { useSelectors } from "../transport/context";
import { readDocument, updateDocument } from "./documents";
import styles from "./mcp-tools.module.css";

const HOST_DOMAINS = ["browser", "schedules"] as const;
type HostDomain = (typeof HOST_DOMAINS)[number];

type Group = {
  description: string;
  host?: HostDomain;
  mcp_servers?: string[];
  harness_plugins?: string[];
  capabilities?: string[];
};
type Search = {
  enabled?: boolean;
  groups?: Record<string, Group>;
  config?: {
    max_results?: number;
    max_search_bytes?: number;
    search_name?: string;
    call_name?: string;
    describe_name?: string;
    list_name?: string;
    groups_name?: string;
  };
};

function hasCatalogSources(group: Group) {
  return !!(
    group.mcp_servers?.length ||
    group.harness_plugins?.length ||
    group.capabilities?.length
  );
}

function hostSourceConflict(
  groups: Record<string, Group>,
  name: string,
  host: HostDomain,
) {
  if (hasCatalogSources(groups[name])) return { kind: "catalog" } as const;
  const owner = Object.keys(groups).find(
    (key) => key !== name && groups[key].host === host,
  );
  return owner ? ({ kind: "owner", owner } as const) : null;
}

export function selectHostDomain(
  groups: Record<string, Group>,
  name: string,
  host: HostDomain | undefined,
) {
  if (host && hostSourceConflict(groups, name, host)) return groups;
  const group = { ...groups[name] };
  if (host) group.host = host;
  else delete group.host;
  return { ...groups, [name]: group };
}

export function selectSearchServer(
  plan: Search,
  id: string,
  name: string,
  selected: boolean,
): Search {
  const groups = structuredClone(plan.groups ?? {});
  if (!selected) {
    for (const [key, group] of Object.entries(groups)) {
      if (!group.mcp_servers?.includes(id)) continue;
      group.mcp_servers = group.mcp_servers.filter((server) => server !== id);
      if (!hasCatalogSources(group) && !group.host) delete groups[key];
    }
  } else if (
    !Object.values(groups).some((group) => group.mcp_servers?.includes(id))
  ) {
    const slug = id.replace(/^mcp-/, "").replace(/[^a-zA-Z0-9-]/g, "-");
    const base = (/^[a-z]/i.test(slug) ? slug : `mcp-${slug}`).slice(0, 26);
    let key = base;
    let index = 1;
    while (groups[key] && (groups[key].host || hasCatalogSources(groups[key])))
      key = `${base}-${index++}`;
    groups[key] = {
      description:
        groups[key]?.description ??
        `Search and use ${name} tools.`.slice(0, 512),
      mcp_servers: [id],
    };
  }
  return { ...plan, groups };
}

export function ToolSearchFields({
  source,
  onChange,
}: {
  source: string;
  onChange: (source: string) => void;
}) {
  const { t } = useTranslation();
  const selectors = useSelectors();
  const root = useRootConfiguration();
  const raw = readDocument(source)?.toJS() ?? {};
  const plan: Search = raw.tool_search ?? {};
  const groups = plan.groups ?? {};
  const enabled = !!raw.tool_search && plan.enabled !== false;
  const servers = selectors.data?.mcp_servers ?? [];
  const defaults: string[] =
    raw.mcp_servers ?? root.configuration?.defaults?.mcp_servers ?? [];
  const set = (next: Search) =>
    onChange(updateDocument(source, ["tool_search"], next));
  return (
    <SettingsDisclosure
      label={t("Tool search")}
      customized={enabled || Object.keys(groups).length > 0}
    >
      <SettingsToggle
        label={t("Search tools on demand")}
        checked={enabled}
        description={t("Find grouped tools on demand.")}
        onCheckedChange={(checked) => {
          let next: Search = { ...plan, enabled: checked };
          if (checked && !raw.tool_search) {
            for (const server of servers.filter((item) =>
              defaults.includes(item.resource_id),
            ))
              next = selectSearchServer(
                next,
                server.resource_id,
                server.name,
                true,
              );
          }
          set(next);
        }}
      />
      {enabled && (
        <>
          {servers.map((server) => {
            const group = Object.entries(groups).find(([, group]) =>
              group.mcp_servers?.includes(server.resource_id),
            );
            return (
              <SettingsRow
                key={server.resource_id}
                label={server.name}
                controlId={`search-${server.resource_id}`}
                description={
                  !defaults.includes(server.resource_id)
                    ? t("Used when this server is connected.")
                    : undefined
                }
              >
                <Checkbox
                  id={`search-${server.resource_id}`}
                  checked={!!group}
                  onCheckedChange={(checked) =>
                    set(
                      selectSearchServer(
                        plan,
                        server.resource_id,
                        server.name,
                        !!checked,
                      ),
                    )
                  }
                />
              </SettingsRow>
            );
          })}
          {!servers.length && (
            <p className={styles.note}>
              {t("Add an MCP server in Connections to choose its tools here.")}
            </p>
          )}
        </>
      )}
    </SettingsDisclosure>
  );
}

export function ToolGroups({
  source,
  onChange,
  capabilities,
}: {
  source: string;
  onChange: (source: string) => void;
  capabilities: { value: string; label: string }[];
}) {
  const { t } = useTranslation();
  const selectors = useSelectors();
  const plan: Search = readDocument(source)!.toJS().tool_search ?? {
    enabled: false,
  };
  const groups = plan.groups ?? {};
  const config = plan.config ?? {};
  const hostLabels = { browser: t("Browser"), schedules: t("Schedules") };
  const set = (patch: Partial<Search>) =>
    onChange(updateDocument(source, ["tool_search"], { ...plan, ...patch }));
  const entries = Object.entries(groups);
  const choices = {
    mcp_servers: (selectors.data?.mcp_servers ?? []).map((item) => ({
      value: item.resource_id,
      label: item.name,
    })),
    harness_plugins: (selectors.data?.harness_plugins ?? []).map((item) => ({
      value: item.resource_id,
      label: item.name,
    })),
    capabilities,
  };
  const names = [
    ["search_name", t("Search tool"), "discover_tools"],
    ["call_name", t("Call tool"), "call_tool"],
    ["describe_name", t("Describe tool"), "describe_tool"],
    ["list_name", t("List tools"), "list_tools"],
    ["groups_name", t("List groups"), "list_tool_groups"],
  ] as const;
  const custom =
    (config.max_results ?? 10) !== 10 ||
    (config.max_search_bytes ?? 32768) !== 32768 ||
    names.some(([key, , fallback]) => (config[key] ?? fallback) !== fallback);
  return (
    <SettingsDisclosure
      label={t("Tool groups")}
      customized={!!entries.length || custom}
    >
      {entries.map(([name, group], i) => {
        const change = (patch: Partial<Group>) =>
          set({ groups: { ...groups, [name]: { ...group, ...patch } } });
        return (
          <SettingsSection
            key={i}
            title={
              <span className={styles.groupHeading}>
                <span>{name || t("New group")}</span>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t("Remove {{name}}", {
                    name: name || t("New group"),
                  })}
                  onClick={() =>
                    set({
                      groups: Object.fromEntries(
                        entries.filter(([key]) => name !== key),
                      ),
                    })
                  }
                >
                  {t("Remove")}
                </Button>
              </span>
            }
          >
            <SettingsTextField
              label={t("Name")}
              value={name}
              onChange={(next) => {
                if (!Object.hasOwn(groups, next))
                  set({
                    groups: Object.fromEntries(entries.with(i, [next, group])),
                  });
              }}
            />
            <SettingsTextField
              label={t("Description")}
              value={group.description}
              onChange={(description) => change({ description })}
            />
            <SettingsChoice
              label={t("Host tools")}
              description={t(
                "One Host domain per group. Available on eligible Runs.",
              )}
              value={group.host ?? "none"}
              options={[
                { value: "none", label: t("None") },
                ...HOST_DOMAINS.map((host) => {
                  const conflict = hostSourceConflict(groups, name, host);
                  return {
                    value: host,
                    label: hostLabels[host],
                    disabled: !!conflict,
                    hint:
                      conflict?.kind === "owner"
                        ? t("Already in {{name}}", { name: conflict.owner })
                        : conflict?.kind === "catalog"
                          ? t("Remove other sources first.")
                          : undefined,
                  };
                }),
              ]}
              onValueChange={(value) =>
                set({
                  groups: selectHostDomain(
                    groups,
                    name,
                    HOST_DOMAINS.find((host) => host === value),
                  ),
                })
              }
            />
            {(
              [
                [
                  "mcp_servers",
                  t("MCP servers"),
                  "/settings/connections?tab=mcp",
                ],
                [
                  "harness_plugins",
                  t("Plugins"),
                  "/settings/connections?tab=plugins",
                ],
                ["capabilities", t("Capabilities"), "/settings/agents"],
              ] as const
            ).map(([key, label, to]) => (
              <ResourceMultiSelect
                key={key}
                label={label}
                value={group[key] ?? []}
                options={choices[key].filter(
                  (option) =>
                    !entries.some(
                      ([other, g]) =>
                        other !== name && g[key]?.includes(option.value),
                    ),
                )}
                allowInherit={false}
                disabled={!!group.host}
                configureTo={to}
                onChange={(v) => change({ [key]: v })}
              />
            ))}
          </SettingsSection>
        );
      })}
      <div className={styles.groupFooter}>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => {
            let i = 1;
            while (Object.hasOwn(groups, `group-${i}`)) i++;
            set({ groups: { ...groups, [`group-${i}`]: { description: "" } } });
          }}
        >
          <Plus />
          {t("Add group")}
        </Button>
      </div>
      <SettingsDisclosure label={t("Search options")} customized={custom}>
        <IntegerField
          label={t("Maximum results")}
          min={1}
          max={100}
          value={config.max_results ?? 10}
          onChange={(v) => set({ config: { ...config, max_results: v } })}
        />
        <ByteField
          label={t("Search result size")}
          min={1024}
          max={32768}
          value={config.max_search_bytes ?? 32768}
          onChange={(v) => set({ config: { ...config, max_search_bytes: v } })}
        />
        {names.map(([key, label, fallback]) => (
          <SettingsTextField
            key={key}
            label={label}
            value={config[key] ?? ""}
            placeholder={fallback}
            onChange={(v) => {
              const next = { ...config };
              if (v) next[key] = v;
              else delete next[key];
              set({ config: next });
            }}
          />
        ))}
      </SettingsDisclosure>
    </SettingsDisclosure>
  );
}
