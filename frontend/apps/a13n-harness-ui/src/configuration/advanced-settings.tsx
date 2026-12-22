import { useTranslation } from "../i18n";
import {
  SettingsSection,
  SettingsRow,
  SettingsToggle,
  SettingsTextField,
  SettingsDisclosure,
  SettingsChoice,
} from "../shell/settings";
import { useAppRegistry } from "../app-plugins/registry";
import { ResourceMultiSelect } from "./selection";
import { ByteField, DurationInput, IntegerField } from "./quantity-input";
import { StringList } from "./option-fields";
import { readDocument, updateDocument } from "./documents";
import { ResourceChoice } from "./resource-choice";

type Props = { source: string; onChange: (next: string) => void };
type Choice = { value: string; label: string };
function useFields({ source, onChange }: Props) {
  const raw = readDocument(source)!.toJS();
  const set = (path: string[], v: unknown) =>
    onChange(updateDocument(source, path, v));
  return { raw, set };
}
export function shellCustomized(review: Record<string, unknown> = {}) {
  return !!(
    review.enable ||
    review.guardian_credits ||
    review.risk_threshold ||
    review.model ||
    review.on_flagged ||
    review.on_error
  );
}
export function ShellReviewFields({
  models,
  ...props
}: Props & { models: Choice[] }) {
  const { t } = useTranslation();
  const { raw, set } = useFields(props);
  const review = raw.security?.shell_review ?? {};
  const change = (key: string, v: unknown) =>
    set(["security", "shell_review", key], v);
  const inherit = { value: "", label: t("Default") };
  const actions = [
    inherit,
    { value: "approval_required", label: t("Require approval") },
    { value: "deny", label: t("Deny") },
  ];
  return (
    <SettingsDisclosure
      label={t("Shell review")}
      customized={shellCustomized(review)}
    >
      <SettingsToggle
        label={t("Instance shell review override")}
        checked={review.enable ?? false}
        onCheckedChange={(v) => change("enable", v)}
      />
      <SettingsToggle
        label={t("Guardian credits")}
        checked={review.guardian_credits ?? false}
        onCheckedChange={(v) => change("guardian_credits", v)}
      />
      <ResourceChoice
        label={t("Shell review model")}
        value={review.model ?? ""}
        options={[inherit, ...models]}
        onValueChange={(v) => change("model", v || undefined)}
      />
      <SettingsChoice
        label={t("Risk threshold")}
        value={review.risk_threshold ?? ""}
        options={[
          inherit,
          { value: "low", label: t("Low") },
          { value: "medium", label: t("Medium") },
          { value: "high", label: t("High") },
          { value: "extra_high", label: t("Extra high") },
        ]}
        onValueChange={(v) => change("risk_threshold", v || undefined)}
      />
      <SettingsChoice
        label={t("When flagged")}
        value={review.on_flagged ?? ""}
        options={actions}
        onValueChange={(v) => change("on_flagged", v || undefined)}
      />
      <SettingsChoice
        label={t("On review error")}
        value={review.on_error ?? ""}
        options={[...actions, { value: "allow", label: t("Allow") }]}
        onValueChange={(v) => change("on_error", v || undefined)}
      />
    </SettingsDisclosure>
  );
}
export function McpDefaults({
  servers,
  ...props
}: Props & { servers: Choice[] }) {
  const { t } = useTranslation();
  const { raw, set } = useFields(props);
  const mcp = raw.mcp ?? {};
  const apps = raw.webui?.mcp_apps ?? {};
  const sandbox = apps.sandbox ?? {};
  const overrides = mcp.protocol_overrides ?? {};
  const custom =
    !!mcp.host_owned_servers?.length ||
    Object.values(overrides).some((v) => v !== "auto") ||
    !!apps.enabled ||
    !!apps.servers?.length ||
    (sandbox.bind ?? "127.0.0.1") !== "127.0.0.1" ||
    !!sandbox.port ||
    !!sandbox.public_url;
  const appsPath = ["webui", "mcp_apps"];
  const sandboxSet = (key: string, v: unknown) =>
    set([...appsPath, "sandbox", key], v);
  return (
    <SettingsSection>
      <SettingsDisclosure label={t("Advanced")} customized={custom}>
        <ResourceMultiSelect
          label={t("Host-owned servers")}
          value={mcp.host_owned_servers ?? []}
          options={servers}
          allowInherit={false}
          configureTo="/settings/connections?tab=mcp"
          onChange={(v) => set(["mcp", "host_owned_servers"], v)}
        />
        {servers.length > 0 && (
          <SettingsSection title={t("Protocol overrides")}>
            {servers.map(({ value, label }) => (
              <SettingsChoice
                key={value}
                label={label}
                value={overrides[value] ?? "auto"}
                options={[
                  { value: "auto", label: t("Automatic") },
                  { value: "legacy", label: t("Legacy") },
                  { value: "2026-07-28", label: "2026-07-28" },
                ]}
                onValueChange={(v) =>
                  set(
                    ["mcp", "protocol_overrides", value],
                    v === "auto" ? undefined : v,
                  )
                }
              />
            ))}
          </SettingsSection>
        )}
        <SettingsSection
          title={t("MCP Apps")}
          description={t("Restart required")}
        >
          <SettingsToggle
            label={t("Enabled")}
            checked={apps.enabled ?? false}
            onCheckedChange={(v) => set([...appsPath, "enabled"], v)}
          />
          <ResourceMultiSelect
            label={t("App servers")}
            value={apps.servers ?? []}
            options={servers}
            allowInherit={false}
            configureTo="/settings/connections?tab=mcp"
            onChange={(v) => set([...appsPath, "servers"], v)}
          />
          <SettingsTextField
            label={t("Sandbox address")}
            value={sandbox.bind ?? "127.0.0.1"}
            onChange={(v) => sandboxSet("bind", v)}
          />
          <IntegerField
            label={t("Sandbox port")}
            value={sandbox.port ?? 0}
            min={0}
            max={65535}
            onChange={(v) => sandboxSet("port", v)}
          />
          <SettingsTextField
            label={t("Public URL")}
            value={sandbox.public_url ?? ""}
            onChange={(v) => sandboxSet("public_url", v || undefined)}
          />
        </SettingsSection>
      </SettingsDisclosure>
    </SettingsSection>
  );
}
export function AppDefaults(props: Props) {
  const { t } = useTranslation();
  const { inventory } = useAppRegistry();
  const { raw, set } = useFields(props);
  const plugins = raw.app_plugins ?? {};
  const ids = new Map<string, string>(
    Object.keys(plugins.apps ?? {}).map((id) => [id, id]),
  );
  for (const app of inventory?.apps ?? []) ids.set(app.app_id, app.name);
  return (
    <SettingsSection>
      <SettingsDisclosure
        label={t("Advanced")}
        customized={
          !!plugins.paths?.length ||
          [...ids.keys()].some((id) => plugins.apps?.[id]?.enabled === false)
        }
      >
        <SettingsSection
          title={t("App Plugins")}
          description={t("Restart required")}
        >
          <StringList
            label={t("Plugin directories")}
            values={plugins.paths}
            onChange={(v) => set(["app_plugins", "paths"], v)}
          />
          {[...ids].map(([id, name]) => (
            <SettingsToggle
              key={id}
              label={name}
              checked={plugins.apps?.[id]?.enabled ?? true}
              onCheckedChange={(v) =>
                set(["app_plugins", "apps", id, "enabled"], v)
              }
            />
          ))}
        </SettingsSection>
      </SettingsDisclosure>
    </SettingsSection>
  );
}
export function SystemDefaults(props: Props) {
  const { t } = useTranslation();
  const { raw, set } = useFields(props);
  const process = raw.process ?? {},
    store = process.object_store ?? {},
    display = raw.display ?? {};
  const change = (key: string, v: unknown) => set(["process", key], v);
  const storage = (key: string, v: unknown) =>
    set(["process", "object_store", key], v);
  const terminal = (key: string, v: unknown) => set(["display", key], v);
  const custom =
    (process.log_level ?? "INFO") !== "INFO" ||
    process.log_format === "json" ||
    process.update_check === false ||
    process.terminal_update_check === false ||
    process.pricing_auto_update === false ||
    (process.max_object_bytes ?? 268435456) !== 268435456 ||
    (process.subagent_detail_retention_days ?? 7) !== 7 ||
    (store.temporary_ttl_seconds ?? 86400) !== 86400 ||
    (store.max_temporary_objects ?? 32) !== 32 ||
    (store.max_temporary_bytes ?? 67108864) !== 67108864 ||
    !!raw.webui?.allowed_origins?.length;
  const cli =
    (display.theme ?? "auto") !== "auto" ||
    display.mode === "detailed" ||
    display.show_status === false ||
    (display.max_tool_result_lines ?? 5) !== 5 ||
    (display.max_tool_argument_chars ?? 8192) !== 8192;
  return (
    <SettingsSection>
      <SettingsDisclosure label={t("System & storage")} customized={custom}>
        <SettingsSection
          title={t("Process settings")}
          description={t("Restart required")}
        >
          <SettingsChoice
            label={t("Log level")}
            value={process.log_level ?? "INFO"}
            options={["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"].map(
              (value) => ({ value, label: value }),
            )}
            onValueChange={(v) => change("log_level", v)}
          />
          <SettingsChoice
            label={t("Log format")}
            value={process.log_format ?? "pretty"}
            options={[
              { value: "pretty", label: t("Readable") },
              { value: "json", label: "JSON" },
            ]}
            onValueChange={(v) => change("log_format", v)}
          />
          {[
            ["update_check", t("Check for updates")],
            ["terminal_update_check", t("Terminal update checks")],
            ["pricing_auto_update", t("Update pricing automatically")],
          ].map(([key, label]) => (
            <SettingsToggle
              key={key}
              label={label}
              checked={process[key] ?? true}
              onCheckedChange={(v) => change(key, v)}
            />
          ))}
          <StringList
            label={t("Allowed origins")}
            values={raw.webui?.allowed_origins}
            onChange={(v) => set(["webui", "allowed_origins"], v)}
          />
        </SettingsSection>
        <SettingsSection
          title={t("Storage")}
          description={t("Restart required")}
        >
          <ByteField
            label={t("Maximum object size")}
            value={process.max_object_bytes ?? 268435456}
            min={1024}
            max={1073741824}
            onChange={(v) => change("max_object_bytes", v)}
          />
          <SettingsToggle
            label={t("Keep subagent details forever")}
            checked={process.subagent_detail_retention_days === "never"}
            onCheckedChange={(v) =>
              change("subagent_detail_retention_days", v ? "never" : undefined)
            }
          />
          {process.subagent_detail_retention_days !== "never" && (
            <IntegerField
              label={t("Subagent retention")}
              suffix={t("Days")}
              value={process.subagent_detail_retention_days ?? 7}
              onChange={(v) => change("subagent_detail_retention_days", v)}
            />
          )}
          <SettingsRow label={t("Temporary object lifetime")}>
            <DurationInput
              label={t("Temporary object lifetime")}
              value={store.temporary_ttl_seconds ?? 86400}
              required
              validValuesOnly
              allowFloat
              min={0.001}
              units={["s", "min", "hr", "d"]}
              onValueChange={(v) => storage("temporary_ttl_seconds", v)}
            />
          </SettingsRow>
          <IntegerField
            label={t("Temporary object limit")}
            value={store.max_temporary_objects ?? 32}
            onChange={(v) => storage("max_temporary_objects", v)}
          />
          <ByteField
            label={t("Temporary storage limit")}
            value={store.max_temporary_bytes ?? 67108864}
            onChange={(v) => storage("max_temporary_bytes", v)}
          />
        </SettingsSection>
      </SettingsDisclosure>
      <SettingsDisclosure label={t("Terminal CLI")} customized={cli}>
        <SettingsChoice
          label={t("Theme")}
          value={display.theme ?? "auto"}
          options={[
            { value: "auto", label: t("Automatic") },
            { value: "light", label: t("Light") },
            { value: "dark", label: t("Dark") },
          ]}
          onValueChange={(v) => terminal("theme", v)}
        />
        <SettingsChoice
          label={t("Display mode")}
          value={display.mode ?? "concise"}
          options={[
            { value: "concise", label: t("Concise") },
            { value: "detailed", label: t("Detailed") },
          ]}
          onValueChange={(v) => terminal("mode", v)}
        />
        <SettingsToggle
          label={t("Show status")}
          checked={display.show_status ?? true}
          onCheckedChange={(v) => terminal("show_status", v)}
        />
        <IntegerField
          label={t("Tool result lines")}
          max={200}
          value={display.max_tool_result_lines ?? 5}
          onChange={(v) => terminal("max_tool_result_lines", v)}
        />
        <IntegerField
          label={t("Tool argument characters")}
          min={128}
          max={65536}
          value={display.max_tool_argument_chars ?? 8192}
          onChange={(v) => terminal("max_tool_argument_chars", v)}
        />
      </SettingsDisclosure>
    </SettingsSection>
  );
}
