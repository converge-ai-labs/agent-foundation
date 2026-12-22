import { docsUrl } from "../shell/docs-url";
import { useContext, useRef } from "react";
import {
  useIsMutating,
  useQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import {
  DraftContext,
  mcpConnectionDraftKey,
  useDraftStoreVersion,
} from "./drafts";
import { isSourceConflictError } from "./use-source-document";
import { Button, Input, Switch } from "a13n-ui";
import { useTranslation } from "../i18n";
import { useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import {
  SettingsSection,
  SettingsChoice,
  SettingsDisclosure,
  SettingsRow,
  SettingsToggle,
  SettingsTextField,
} from "../shell/settings";
import { DurationInput } from "./quantity-input";
import { MappingFields, StringList } from "./option-fields";
import { McpAuthorityField } from "./mcp-authority";
import styles from "./option-fields.module.css";

type Connection = Omit<Schema<"McpConnectionUpdate">, "expected_source_digest">;
type Value =
  Schema<"McpEnvReference"> | Schema<"McpKeepSaved"> | Schema<"McpReplacement">;
type SourceValue = string | { env: string };
function entries(
  values: Record<
    string,
    Schema<"McpEnvReference"> | Schema<"McpSavedValue"> | SourceValue
  > = {},
): Record<string, Value> {
  return Object.fromEntries(
    Object.entries(values ?? {}).map(([key, value]) => [
      key,
      typeof value === "string"
        ? { kind: "value", value }
        : value &&
            typeof value === "object" &&
            "kind" in value &&
            value.kind === "saved"
          ? { kind: "keep_saved" }
          : {
              kind: "env",
              env:
                value && typeof value === "object" && "env" in value
                  ? value.env
                  : "",
            },
    ]),
  );
}
function sourceValues(values: Record<string, Value> = {}) {
  return Object.fromEntries(
    Object.entries(values).map(([key, v]) => [
      key,
      v.kind === "env"
        ? { env: v.env }
        : v.kind === "value"
          ? v.value
          : undefined,
    ]),
  );
}
export function NewMcpConnection({
  raw,
  set,
}: {
  raw: Connection;
  set: (path: string[], value: unknown) => void;
}) {
  const tr =
    raw.transport && typeof raw.transport === "object"
      ? raw.transport
      : { command: "", kind: "stdio" as const };
  const transport: Connection["transport"] =
    "url" in tr
      ? {
          ...tr,
          kind: "http",
          headers: entries(tr.headers as Record<string, SourceValue>),
        }
      : {
          ...tr,
          kind: "stdio",
          command: tr.command ?? "",
          arguments: Array.isArray(tr.arguments) ? tr.arguments : [],
          environment: entries(tr.environment as Record<string, SourceValue>),
        };
  return (
    <ConnectionFields
      value={{ ...raw, transport }}
      onChange={(patch) => {
        if (patch.transport) {
          const { kind, ...fields } = patch.transport;
          set(
            ["transport"],
            "url" in fields
              ? { ...fields, headers: sourceValues(fields.headers) }
              : { ...fields, environment: sourceValues(fields.environment) },
          );
        } else {
          const [key, value] = Object.entries(patch)[0];
          set([key], value);
        }
      }}
    />
  );
}
function editConnection(
  view: Schema<"McpConnection">,
): Schema<"McpConnectionUpdate"> {
  const { source_digest, writable, name_editable, transport, ...policy } = view;
  return {
    ...policy,
    expected_source_digest: source_digest,
    transport:
      transport.kind === "http"
        ? { ...transport, headers: entries(transport.headers) }
        : { ...transport, environment: entries(transport.environment) },
  };
}
export function SavedMcpConnection({ serverId }: { serverId: string }) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const cache = useQueryClient();
  const drafts = useContext(DraftContext);
  useDraftStoreVersion();
  const key = mcpConnectionDraftKey(serverId);
  const stored = drafts.get(key);
  const draft = stored
    ? (JSON.parse(stored.content) as Schema<"McpConnectionUpdate">)
    : undefined;
  const mutationKey = ["mcp-connection", serverId];
  const saving = useIsMutating({ mutationKey }) > 0;
  const container = useRef<HTMLFieldSetElement>(null);
  const params = { path: { server_id: serverId } };
  const connection = useQuery({
    queryKey: mutationKey,
    refetchOnMount: stored ? "always" : true,
    queryFn: ({ signal }) =>
      result(client.GET("/api/mcp/{server_id}/connection", { params, signal })),
  });
  const save = useMutation({
    mutationKey,
    gcTime: 0,
    mutationFn: () =>
      result(
        client.PUT("/api/mcp/{server_id}/connection", { params, body: draft! }),
      ),
    onError: (error) => {
      if (isSourceConflictError(error))
        void cache.invalidateQueries({ queryKey: mutationKey });
    },
    onSuccess: async () => {
      if (drafts.get(key) === stored) drafts.delete(key);
      cache.removeQueries({ queryKey: ["mcp-discovery", serverId] });
      await Promise.all(
        ["mcp-connection", "mcp-tools", "sources", "source", "selectors"].map(
          (key) => cache.invalidateQueries({ queryKey: [key] }),
        ),
      );
    },
  });
  const current = draft ?? (connection.data && editConnection(connection.data));
  const conflict =
    !!draft &&
    !!connection.data &&
    draft.expected_source_digest !== connection.data.source_digest;
  function edit(change: Partial<Connection>) {
    if (!current) return;
    const content = JSON.stringify({ ...current, ...change });
    const base = stored?.base ?? JSON.stringify(current);
    if (content === base) drafts.delete(key);
    else
      drafts.set(key, {
        content,
        base,
        digest: current.expected_source_digest,
        replacement: false,
      });
  }
  function submit() {
    if (!draft || saving || conflict || !connection.data?.writable) return;
    const invalid =
      container.current?.querySelector<HTMLInputElement>("input:invalid");
    if (invalid) {
      invalid.reportValidity();
      return;
    }
    save.mutate();
  }
  return (
    <div>
      <ErrorNotice errors={[connection.error, save.error]} />
      {conflict && (
        <p role="alert">
          {t(
            "Saved settings changed. Your draft is preserved; reload before saving.",
          )}
        </p>
      )}
      {current && (
        <fieldset
          ref={container}
          disabled={saving || !connection.data?.writable}
          onKeyDown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === "s") {
              e.preventDefault();
              e.stopPropagation();
              submit();
            }
          }}
        >
          <ConnectionFields
            value={current}
            nameEditable={connection.data?.name_editable}
            onChange={edit}
          />
          {draft && (
            <div className={styles.actions}>
              <Button
                variant="ghost"
                onClick={() => {
                  drafts.delete(key);
                  save.reset();
                  void connection.refetch();
                }}
              >
                {conflict ? t("Reload saved settings") : t("Discard")}
              </Button>
              <Button loading={saving} disabled={conflict} onClick={submit}>
                {t("Save connection")}
              </Button>
            </div>
          )}
        </fieldset>
      )}
    </div>
  );
}
function ConnectionFields({
  value,
  onChange,
  nameEditable = true,
}: {
  value: Connection;
  onChange: (patch: Partial<Connection>) => void;
  nameEditable?: boolean;
}) {
  const { t } = useTranslation();
  const tr = value.transport;
  const http = tr.kind === "http";
  const prefix = value.tool_prefix ?? true;
  const advanced =
    value.expose_roots != null ||
    value.on_error === "raise" ||
    (value.authority ?? "operator") !== "operator" ||
    prefix !== true ||
    !!Object.keys(value.object_ref_tools ?? {}).length ||
    (http && tr.init_timeout_seconds != null);
  return (
    <SettingsSection title={t("Server connection")}>
      <SettingsTextField
        label={t("Name")}
        disabled={!nameEditable}
        value={value.name}
        onChange={(name) => onChange({ name })}
      />
      <SettingsChoice
        label={t("Transport")}
        value={tr.kind}
        options={[
          { value: "stdio", label: t("Local command") },
          { value: "http", label: t("Remote HTTP") },
        ]}
        onValueChange={(kind) =>
          onChange({
            transport:
              kind === "http"
                ? { kind, url: "https://" }
                : { kind: "stdio", command: "" },
          })
        }
      />
      {http ? (
        <>
          <SettingsTextField
            label={t("Server URL")}
            value={tr.url}
            onChange={(url) => onChange({ transport: { ...tr, url } })}
          />
          <SettingsToggle
            label={t("OAuth")}
            checked={!!tr.oauth}
            onCheckedChange={(enabled) =>
              onChange({
                transport: {
                  ...tr,
                  oauth: enabled ? { registration: "dcr" } : undefined,
                },
              })
            }
          />
          {tr.oauth && (
            <SettingsTextField
              label={t("OAuth scope")}
              value={tr.oauth.scope ?? ""}
              onChange={(scope) =>
                onChange({
                  transport: {
                    ...tr,
                    oauth: { registration: "dcr", scope: scope || undefined },
                  },
                })
              }
            />
          )}
        </>
      ) : (
        <>
          <SettingsTextField
            label={t("Command")}
            value={tr.command}
            onChange={(command) => onChange({ transport: { ...tr, command } })}
          />
          <StringList
            allowEmpty
            label={t("Arguments")}
            values={tr.arguments}
            onChange={(args) =>
              onChange({ transport: { ...tr, arguments: args } })
            }
          />
        </>
      )}
      <MappingFields<Value>
        label={http ? t("Headers") : t("Environment variables")}
        values={http ? tr.headers : tr.environment}
        initial={{ kind: "env", env: "" }}
        locked={(v) => v.kind === "keep_saved"}
        onChange={(values) =>
          onChange({
            transport: http
              ? { ...tr, headers: values }
              : { ...tr, environment: values },
          })
        }
        render={(v, set, key) => (
          <>
            <SettingsChoice
              label={t("Value source")}
              hideLabel
              value={v.kind === "env" ? "env" : "value"}
              options={[
                { value: "env", label: t("Environment variable") },
                { value: "value", label: t("Saved value") },
              ]}
              onValueChange={(kind) =>
                set(
                  kind === "env"
                    ? { kind, env: "" }
                    : { kind: "value", value: "" },
                )
              }
            />
            {v.kind === "keep_saved" ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => set({ kind: "value", value: "" })}
              >
                {t("Replace")}
              </Button>
            ) : (
              <Input
                data-option
                required={v.kind === "env"}
                aria-label={key || t("Value")}
                type={v.kind === "value" ? "password" : "text"}
                autoComplete="off"
                value={v.kind === "env" ? v.env : v.value}
                placeholder={v.kind === "env" ? t("Environment variable") : ""}
                onChange={(e) =>
                  set(
                    v.kind === "env"
                      ? { ...v, env: e.target.value }
                      : { ...v, value: e.target.value },
                  )
                }
              />
            )}
          </>
        )}
      />
      <SettingsDisclosure label={t("Advanced")} customized={advanced}>
        <McpAuthorityField
          value={value.authority}
          onChange={(authority) => onChange({ authority })}
        />
        <SettingsChoice
          label={t("Expose workspace roots")}
          value={String(value.expose_roots ?? "default")}
          options={[
            { value: "default", label: t("Default") },
            { value: "true", label: t("Enabled") },
            { value: "false", label: t("Disabled") },
          ]}
          onValueChange={(choice) =>
            onChange({
              expose_roots:
                choice === "default" ? undefined : choice === "true",
            })
          }
        />
        <SettingsChoice
          label={t("On connection error")}
          value={value.on_error ?? "skip"}
          options={[
            { value: "skip", label: t("Skip") },
            { value: "raise", label: t("Raise") },
          ]}
          onValueChange={(choice) =>
            onChange({ on_error: choice === "raise" ? "raise" : "skip" })
          }
        />
        {http && (
          <SettingsRow label={t("Init timeout")}>
            <DurationInput
              label={t("Init timeout")}
              placeholder={t("Default")}
              units={["ms", "s", "min"]}
              allowFloat
              min={0.001}
              validValuesOnly
              value={tr.init_timeout_seconds ?? undefined}
              onValueChange={(timeout) =>
                onChange({
                  transport: { ...tr, init_timeout_seconds: timeout },
                })
              }
            />
          </SettingsRow>
        )}
        <SettingsChoice
          label={t("Tool prefix")}
          value={prefix === true ? "auto" : prefix === false ? "raw" : "custom"}
          options={[
            { value: "auto", label: t("Automatic") },
            { value: "custom", label: t("Custom prefix") },
            { value: "raw", label: t("None (raw names)") },
          ]}
          onValueChange={(mode) =>
            onChange({
              tool_prefix: mode === "auto" ? true : mode === "raw" ? false : "",
            })
          }
        />
        {typeof prefix === "string" && (
          <SettingsRow label={t("Custom prefix")}>
            <Input
              data-option
              required
              maxLength={20}
              pattern="[a-z][a-z0-9]*(?:(?:_|-)[a-z0-9]+)*"
              aria-label={t("Custom prefix")}
              value={prefix}
              onChange={(e) => onChange({ tool_prefix: e.target.value })}
            />
          </SettingsRow>
        )}
        <MappingFields
          label={t("Object reference tools")}
          values={value.object_ref_tools}
          initial={true}
          onChange={(object_ref_tools) => onChange({ object_ref_tools })}
          render={(enabled, set, key) => (
            <Switch
              aria-label={key || t("Enabled")}
              checked={enabled}
              onCheckedChange={set}
            />
          )}
        />
        <SettingsRow label={t("MCP server")}>
          <a
            href={docsUrl("a13n-harness-ui/mcp")}
            target="_blank"
            rel="noreferrer"
          >
            {t("Setup guide")}
          </a>
        </SettingsRow>
      </SettingsDisclosure>
    </SettingsSection>
  );
}
