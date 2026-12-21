import { useQuery } from "@tanstack/react-query";
import { isMap, isSeq } from "yaml";
import { useTranslation } from "../i18n";
import { acpPresetBrand, ModelIcon } from "../shell/model-identity";
import {
  SettingsChoice,
  SettingsRow,
  SettingsSection,
  SettingsTextField,
} from "../shell/settings";
import { useSelectors, useTransport } from "../transport/context";
import { result } from "../transport/client";
import { readDocument, updateDocument } from "./documents";
import { EnvironmentsEditor, type EnvironmentSelection } from "./environments";
import { selectedLocalDirectory } from "./environment-selection";
import { CopyableValue } from "./resource-editor-shell";
import { ResourceChoice } from "./resource-choice";
import { acpProfileSummary } from "./acp-profile-summary";
import { useRootConfiguration } from "./root-configuration";
import { ResourceMultiSelect, type InheritedSelection } from "./selection";

function strings(value: unknown): string[] | undefined {
  return Array.isArray(value) && value.every((item) => typeof item === "string")
    ? value
    : undefined;
}

/** Keep existing root nodes (including their comments and extension keys). */
export function editProjectRoots(source: string, paths: string[]) {
  const document = readDocument(source)!;
  const sequence = document.get("roots", true);
  if (!isSeq(sequence))
    return updateDocument(
      source,
      ["roots"],
      paths.map((path) => ({ path })),
    );
  const resolved = document.toJS().roots;
  const old = sequence.items.map((node, index) => ({
    node,
    path: resolved[index]?.path,
  }));
  const used = new Set<number>();
  const matches = paths.map((path) => {
    const index = old.findIndex(
      (entry, index) => entry.path === path && !used.has(index),
    );
    if (index >= 0) used.add(index);
    return index;
  });
  // YAML stores the comment before the first sequence item on the sequence.
  // When that item moves, carry the comment with it like later item comments.
  const first = old[0]?.node;
  if (matches.indexOf(0) > 0 && sequence.commentBefore && isMap(first)) {
    first.commentBefore = [sequence.commentBefore, first.commentBefore]
      .filter(Boolean)
      .join("\n");
    sequence.commentBefore = undefined;
  }
  sequence.items = paths.map((path, index) => {
    const matching = matches[index];
    if (matching >= 0) return old[matching].node;
    const previous = old[index]?.node;
    if (paths.length === old.length && !used.has(index) && isMap(previous)) {
      previous.set("path", path);
      return previous;
    }
    return document.createNode({ path });
  });
  return document.toString();
}

export function ProjectFields({
  source,
  onChange,
}: {
  source: string;
  onChange: (source: string) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const selectors = useSelectors();
  const root = useRootConfiguration();
  const document = readDocument(source)!;
  const raw = document.toJS();
  const defaults = raw.defaults ?? {};
  const global = root.configuration?.defaults;
  const agentId = defaults.agent || global?.agent;
  const catalog = selectors.data;
  const agent = catalog?.agents.find((agent) => agent.agent_id === agentId);
  const agentSource = useQuery({
    queryKey: ["source", agent?.source_path],
    enabled: !!agent?.source_path,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: agent!.source_path } },
          signal,
        }),
      ),
  });
  const savedAgent = readDocument(agentSource.data?.content ?? "");
  const inherited = (
    field: "mcp_servers" | "harness_plugins" | "environment_run_extensions",
  ): InheritedSelection => {
    if (field !== "environment_run_extensions") {
      if (!agentId && root.loading) return { state: "loading" };
      if (agentId && selectors.isPending) return { state: "loading" };
      if (agentId && !agent) return { state: "unavailable" };
      if (agent && (field === "mcp_servers" || agent.kind !== "acp_agent")) {
        if (!agent.source_path) return { state: "unavailable" };
        if (agentSource.isPending) return { state: "loading" };
        if (!savedAgent || savedAgent.get("id") !== agentId)
          return { state: "unavailable" };
        const ids = strings(savedAgent.toJS()[field]);
        if (ids) return { state: "resolved", ids, agent: agent.name };
      }
    }
    if (root.loading) return { state: "loading" };
    return root.configuration
      ? { state: "resolved", ids: strings(global?.[field]) ?? [] }
      : { state: "unavailable" };
  };
  const globalAgent = catalog?.agents.find(
    (agent) => agent.agent_id === global?.agent,
  );
  const inheritedProfile = root.configuration
    ? (global?.environment_profile ?? "environment-native")
    : undefined;
  const rawBindings = defaults.environment_bindings;
  const bindings: NonNullable<EnvironmentSelection["environment_bindings"]> =
    Array.isArray(rawBindings) ? rawBindings : [];
  const rawRoots = raw.roots ?? [];
  const roots =
    Array.isArray(rawRoots) &&
    rawRoots.every((root) => root && typeof root.path === "string")
      ? rawRoots.map(({ path }) => String(path))
      : null;
  const defaultEnvironment = defaults.default_environment || null;
  const set = (field: string, value: unknown) =>
    onChange(updateDocument(source, ["defaults", field], value));
  const setEnvironment = (patch: EnvironmentSelection) => {
    let next = source;
    if (patch.local_roots != null)
      next = editProjectRoots(next, patch.local_roots);
    if ("environment_profile_id" in patch)
      next = updateDocument(
        next,
        ["defaults", "environment_profile"],
        patch.environment_profile_id || undefined,
      );
    if (
      patch.environment_bindings !== undefined &&
      !(patch.environment_bindings === bindings && rawBindings == null)
    )
      next = updateDocument(
        next,
        ["defaults", "environment_bindings"],
        patch.environment_bindings,
      );
    if (patch.default_environment !== undefined)
      next = updateDocument(
        next,
        ["defaults", "default_environment"],
        patch.default_environment || undefined,
      );
    if (patch.browser_bindings !== undefined)
      next = updateDocument(
        next,
        ["defaults", "browser_bindings"],
        patch.browser_bindings ?? undefined,
      );
    onChange(next);
  };
  return (
    <>
      <SettingsSection title={t("General")}>
        <SettingsTextField
          label={t("Name")}
          value={String(raw.name ?? "")}
          onChange={(value) =>
            onChange(updateDocument(source, ["name"], value))
          }
        />
        <SettingsRow label={t("Project ID")}>
          <CopyableValue
            value={String(raw.id ?? "")}
            label={t("Copy project ID")}
          />
        </SettingsRow>
      </SettingsSection>
      <SettingsSection variant="plain" title={t("Environments")}>
        {roots ? (
          <EnvironmentsEditor
            value={{
              local_roots: roots,
              environment_profile_id: defaults.environment_profile || null,
              environment_bindings: bindings,
              default_environment: defaultEnvironment,
              browser_bindings: strings(defaults.browser_bindings),
            }}
            profiles={catalog?.environments}
            inheritedProfile={inheritedProfile}
            inheritLabel={
              root.loading
                ? t("Loading defaults…")
                : !inheritedProfile
                  ? t("Defaults unavailable")
                  : undefined
            }
            allowUnsetDefault
            requireWorkspace
            checkLocalReadiness
            defaultDirectoryActions={
              bindings.length ? (
                <p>
                  {t(
                    "Apply Project defaults replaces the chat’s remote environments with these bindings.",
                  )}
                </p>
              ) : (
                <SettingsChoice
                  label={t(
                    "Remote environments when applying Project defaults",
                  )}
                  description={t(
                    "Applies to Defaults only. Environments only always replaces remote environments.",
                  )}
                  value={rawBindings == null ? "keep" : "remove"}
                  options={[
                    {
                      value: "keep",
                      label: t("Keep existing remote environments"),
                    },
                    {
                      value: "remove",
                      label: t("Remove remote environments (local only)"),
                    },
                  ]}
                  onValueChange={(mode) => {
                    let next = updateDocument(
                      source,
                      ["defaults", "environment_bindings"],
                      mode === "keep" ? undefined : [],
                    );
                    if (
                      mode === "keep" &&
                      defaultEnvironment &&
                      selectedLocalDirectory(
                        roots,
                        defaultEnvironment,
                        bindings.map((item) => item.alias),
                      ) === undefined &&
                      defaultEnvironment !== "thread-files"
                    )
                      next = updateDocument(
                        next,
                        ["defaults", "default_environment"],
                        undefined,
                      );
                    onChange(next);
                  }}
                />
              )
            }
            onChange={setEnvironment}
          />
        ) : (
          <p>{t("Fix the directory list in YAML first.")}</p>
        )}
      </SettingsSection>
      <SettingsSection
        title={t("Chat defaults")}
        description={t(
          "Used by new chats. Existing chats keep their settings.",
        )}
      >
        <ResourceChoice
          row
          label={t("Default agent")}
          value={defaults.agent ?? ""}
          loading={selectors.isPending}
          onValueChange={(value) => set("agent", value || undefined)}
          options={[
            {
              value: "",
              label: globalAgent
                ? t("Use default ({{name}})", { name: globalAgent.name })
                : root.loading || selectors.isPending
                  ? t("Loading defaults…")
                  : t("Defaults unavailable"),
              metadata: acpProfileSummary(globalAgent),
            },
            ...(catalog?.agents ?? []).map((item) => {
              const brand =
                item.kind === "acp_agent"
                  ? acpPresetBrand(item.preset)
                  : undefined;
              const model = catalog?.models?.find(
                (model) => model.model_id === item.model_id,
              );
              return {
                value: item.agent_id,
                label: item.name,
                metadata: acpProfileSummary(item),
                icon: brand ? (
                  <ModelIcon modelIdentity={brand} />
                ) : model ? (
                  <ModelIcon model={model} />
                ) : undefined,
              };
            }),
          ]}
        />
        {(
          [
            ["mcp_servers", t("MCP servers"), "/settings/connections?tab=mcp"],
            [
              "harness_plugins",
              t("Plugins"),
              "/settings/connections?tab=plugins",
            ],
            [
              "environment_run_extensions",
              t("Run extensions"),
              "/settings/environments?tab=profiles",
            ],
          ] as const
        ).map(([field, label, configureTo]) => (
          <ResourceMultiSelect
            key={field}
            label={label}
            value={strings(defaults[field])}
            inherited={inherited(field)}
            onChange={(value) => set(field, value)}
            configureTo={configureTo}
            loading={selectors.isPending}
            options={(catalog?.[field] ?? []).map((resource) => ({
              value: resource.resource_id,
              label: resource.name,
            }))}
          />
        ))}
      </SettingsSection>
    </>
  );
}
