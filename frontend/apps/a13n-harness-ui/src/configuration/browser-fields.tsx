import { docsUrl } from "../shell/docs-url";
import { useTranslation } from "../i18n";
import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Button,
  Input,
  Tooltip,
  TooltipPopup,
  TooltipTrigger,
  validDisplaySize,
} from "a13n-ui";
import { ArrowClockwise, Plus, X } from "@phosphor-icons/react";
import {
  SettingsChoice as ChoiceField,
  SettingsSection,
  SettingsRow,
} from "../shell/settings";
import { useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import { ErrorNotice, TextField } from "../shell/ui";
import {
  BrowserRequirements,
  BrowserInstallInstructions,
} from "../browser/requirements";
import { MacCaptureSettings } from "../browser/macos-setup";
import { readDocument, updateDocument } from "./documents";
import styles from "../browser/setup.module.css";

const backendPath = ["browser", "backend"];
export const browserBackendLabels = {
  local: "Local browser",
  external_cdp: "External CDP",
  a13n_runtime: "a13n Browser runtime",
} as const;
type BackendKind = keyof typeof browserBackendLabels;
type CredentialSource =
  Schema<"EnvironmentVariableSource"> | Schema<"CredentialReferenceSource">;

export function BrowserFields({
  source,
  onChange,
  active = true,
}: {
  source: string;
  onChange: (source: string) => void;
  active?: boolean;
}) {
  const { t } = useTranslation();
  const document = readDocument(source);
  const kind = String(
    document?.getIn([...backendPath, "kind"]) ?? "local",
  ) as BackendKind;
  const mode =
    document?.getIn(["browser", "mode"]) === "disabled" ? "disabled" : "auto";
  function selectBackend(value: string) {
    if (!document || value === kind) return;
    document.setIn(backendPath, { kind: value });
    if (value !== "local") {
      for (const field of [
        "executable",
        "vnc_executable",
        "default_display_size",
      ])
        document.deleteIn(["browser", field]);
    }
    onChange(document.toString());
  }
  return (
    <SettingsSection
      title={t("Configuration")}
      description={t("Save and restart Harness UI to apply changes.")}
    >
      <ChoiceField
        label={t("Browser mode")}
        value={mode}
        onValueChange={(value) =>
          onChange(updateDocument(source, ["browser", "mode"], value))
        }
        options={[
          { value: "auto", label: t("Auto") },
          { value: "disabled", label: t("Disabled") },
        ]}
      />
      <ChoiceField
        label={t("Browser backend")}
        value={kind}
        onValueChange={selectBackend}
        options={Object.entries(browserBackendLabels).map(([value, label]) => ({
          value,
          label: t(label),
        }))}
      />
      {kind === "local" ? (
        <LocalBrowserFields
          source={source}
          onChange={onChange}
          active={active}
        />
      ) : (
        <RemoteBrowserFields
          key={kind}
          kind={kind}
          source={source}
          onChange={onChange}
          active={active && mode === "auto"}
        />
      )}
    </SettingsSection>
  );
}

function LocalBrowserFields({
  source,
  onChange,
  active = true,
}: {
  source: string;
  onChange: (source: string) => void;
  active?: boolean;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const scan = useQuery({
    queryKey: ["browser-executables"],
    queryFn: () => result(client.POST("/api/browser/scan")),
    enabled: active,
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  const document = readDocument(source);
  const text = (key: string) => String(document?.getIn(["browser", key]) ?? "");
  const set = (key: string, value: string) =>
    onChange(updateDocument(source, ["browser", key], value || null));
  const executable = text("executable") || null;
  const vncExecutable = text("vnc_executable") || null;
  const [selection, setSelection] = useState({
    executable,
    vnc_executable: vncExecutable,
  });
  useEffect(() => {
    const timer = setTimeout(
      () => setSelection({ executable, vnc_executable: vncExecutable }),
      350,
    );
    return () => clearTimeout(timer);
  }, [executable, vncExecutable]);
  const pending =
    selection.executable !== executable ||
    selection.vnc_executable !== vncExecutable;
  const preparation = useQuery({
    queryKey: ["browser-requirements", selection, scan.dataUpdatedAt],
    queryFn: ({ signal }) =>
      result(client.POST("/api/browser/check", { body: selection, signal })),
    enabled: active && !!scan.data && !scan.isFetching && !pending,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  const checking = pending || scan.isFetching || preparation.isFetching;
  const setup = !pending && !scan.isFetching ? preparation.data : undefined;
  const disabled = !scan.data || scan.isFetching;
  const notice = checking
    ? "Checking selected components…"
    : !setup
      ? "Scan installed programs to check browser requirements."
      : !setup.supported
        ? setup.message
        : !setup.ready
          ? "Required components are missing. Review the checks above before starting the browser."
          : null;

  const mac = scan.data?.platform === "macos";
  const requirements = setup?.requirements ?? [
    { name: "Browser", installed: false, detail: "", required: true },
    {
      name: mac ? "Window preview" : "VNC server",
      installed: false,
      detail: "",
      required: !mac,
    },
  ];
  return (
    <>
      {active && setup?.supported !== false && (
        <SettingsRow label={t("Local requirements")}>
          <Tooltip>
            <TooltipTrigger
              render={
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label={scan.isFetching ? t("Scanning…") : t("Scan")}
                  disabled={scan.isFetching}
                  onClick={() => void scan.refetch()}
                />
              }
            >
              <ArrowClockwise />
            </TooltipTrigger>
            <TooltipPopup>{t("Scan")}</TooltipPopup>
          </Tooltip>
        </SettingsRow>
      )}
      {!mac && <StartupDisplaySize source={source} onChange={onChange} />}
      {active && (
        <div className={styles.configuration}>
          {setup?.supported === false ? (
            <p className="text-xs text-muted-foreground" role="status">
              {t(setup.message ?? "")}
            </p>
          ) : (
            <>
              <ErrorNotice error={scan.error} />
              <ErrorNotice error={pending ? null : preparation.error} />
              <BrowserRequirements
                requirements={requirements}
                status={
                  checking ? "Checking…" : !setup ? "Not checked" : undefined
                }
                controls={{
                  "Window preview": mac ? <MacCaptureSettings /> : undefined,
                  Browser: (
                    <ExecutableField
                      label={t("Browser executable")}
                      value={text("executable")}
                      candidates={(scan.data?.browsers ?? []).map((item) => ({
                        value: item.path,
                        label: `${item.name} — ${item.path}`,
                      }))}
                      disabled={disabled}
                      onChange={(value) => set("executable", value)}
                    />
                  ),
                  "VNC server": (
                    <ExecutableField
                      label={t("VNC executable")}
                      value={text("vnc_executable")}
                      candidates={(scan.data?.vncs ?? []).map((item) => ({
                        value: item.path,
                        label: `${item.kind === "x11vnc" ? "x11vnc" : item.kind === "wayvnc" ? "WayVNC" : "TigerVNC Xvnc"} — ${item.path}`,
                      }))}
                      disabled={disabled}
                      onChange={(value) => set("vnc_executable", value)}
                    />
                  ),
                }}
              />
              {notice && (
                <p className="text-xs text-muted-foreground" role="status">
                  {t(notice)}
                </p>
              )}
              {setup?.vnc && setup.vnc.kind === "x11vnc" && (
                <p className="text-xs text-muted-foreground">
                  {t(
                    "This VNC adapter uses a fixed desktop size. Page viewport resizing stays within it.",
                  )}
                </p>
              )}
              <p className="text-xs text-muted-foreground">
                <a
                  href={docsUrl(
                    "a13n-harness-ui/host-browser#first-time-setup",
                  )}
                  target="_blank"
                  rel="noreferrer"
                  className="underline underline-offset-4"
                >
                  {t("Browser setup guide")}
                </a>
              </p>
              <BrowserInstallInstructions steps={setup?.steps ?? []} />
            </>
          )}
        </div>
      )}
    </>
  );
}

function mapping(value: unknown): value is Record<string, unknown> {
  return value != null && typeof value === "object" && !Array.isArray(value);
}

function credentialSource(value: unknown): value is CredentialSource {
  if (!mapping(value) || Object.keys(value).length !== 1) return false;
  return (
    typeof value.env === "string" || typeof value.credential_ref === "string"
  );
}

function remoteDraft(
  raw: unknown,
  kind: Exclude<BackendKind, "local">,
):
  | Schema<"ExternalCdpBrowserBackend">
  | Schema<"A13nRuntimeBrowserBackend">
  | undefined {
  if (!mapping(raw) || raw.kind !== kind) return undefined;
  if (kind === "external_cdp") {
    const endpoint = raw.endpoint ?? "";
    if (!(typeof endpoint === "string" || credentialSource(endpoint)))
      return undefined;
    const headers: Array<[string, CredentialSource]> = [];
    if (raw.headers !== undefined) {
      if (!mapping(raw.headers)) return undefined;
      for (const [name, value] of Object.entries(raw.headers)) {
        if (!credentialSource(value)) return undefined;
        headers.push([name, value]);
      }
    }
    return { kind, endpoint, headers: Object.fromEntries(headers) };
  }
  const base_url = raw.base_url ?? "";
  if (typeof base_url !== "string") return undefined;
  const authentication = raw.authentication;
  if (authentication === undefined)
    return { kind, base_url, authentication: { kind: "api_key", env: "" } };
  if (!mapping(authentication) || authentication.kind !== "api_key")
    return undefined;
  const { kind: _, ...fields } = authentication;
  // The server's authentication model serializes an unused source as null.
  const source = Object.fromEntries(
    Object.entries(fields).filter(([, value]) => value != null),
  );
  if (!credentialSource(source)) return undefined;
  return { kind, base_url, authentication: { kind: "api_key", ...source } };
}

function sourceName(source: CredentialSource) {
  return "env" in source ? source.env : source.credential_ref;
}

function credentialReady(source: CredentialSource): boolean {
  const name = sourceName(source) ?? "";
  return "env" in source
    ? /^[a-zA-Z_][a-zA-Z_0-9]*$/.test(name)
    : !!name.trim();
}

function CredentialFields({
  value,
  onChange,
  label,
}: {
  value: CredentialSource;
  onChange: (source: CredentialSource) => void;
  label: string;
}) {
  const { t } = useTranslation();
  const env = "env" in value;
  return (
    <>
      <ChoiceField
        label={label}
        value={env ? "env" : "key"}
        options={[
          { value: "env", label: t("Environment variable") },
          { value: "key", label: t("Stored credential") },
        ]}
        onValueChange={(kind) =>
          onChange(kind === "env" ? { env: "" } : { credential_ref: "" })
        }
      />
      <TextField
        label={t(env ? "Environment variable name" : "Credential reference")}
        value={sourceName(value) ?? ""}
        onChange={(name) =>
          onChange(env ? { env: name } : { credential_ref: name })
        }
      />
    </>
  );
}

function publicDestination(value: string, runtime: boolean): string | null {
  try {
    const url = new URL(value);
    const allowed = runtime
      ? ["http:", "https:"]
      : ["http:", "https:", "ws:", "wss:"];
    if (
      !allowed.includes(url.protocol) ||
      !url.hostname ||
      url.username ||
      url.password ||
      value.includes("#") ||
      value.includes("?")
    )
      return null;
    return url.origin + (url.pathname === "/" ? "" : url.pathname);
  } catch {
    return null;
  }
}

function RemoteBrowserFields({
  source,
  onChange,
  active,
  kind,
}: {
  source: string;
  onChange: (source: string) => void;
  active: boolean;
  kind: Exclude<BackendKind, "local">;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const document = readDocument(source);
  const value = remoteDraft(document?.toJS()?.browser?.backend, kind);
  const update = (key: string, field: unknown) =>
    onChange(updateDocument(source, [...backendPath, key], field));
  const cdp = value?.kind === "external_cdp" ? value : undefined;
  const runtime = value?.kind === "a13n_runtime" ? value : undefined;
  const endpoint = cdp?.endpoint ?? "";
  const plain = typeof endpoint === "string";
  const authentication: CredentialSource =
    runtime?.authentication?.credential_ref != null
      ? { credential_ref: runtime.authentication.credential_ref }
      : { env: runtime?.authentication?.env ?? "" };
  const headers = cdp?.headers ?? {};
  const [headerName, setHeaderName] = useState("");
  const [checked, setChecked] = useState("");
  const name = headerName.trim();
  const validName =
    /^[!#$%&'*+.^_`|~0-9a-zA-Z-]+$/.test(name) &&
    !Object.keys(headers).some(
      (key) => key.toLowerCase() === name.toLowerCase(),
    );
  const check = useMutation({
    mutationFn: (backend: NonNullable<typeof value>) =>
      result(
        client.POST("/api/browser/check", {
          body: { mode: "auto", backend },
        }),
      ),
  });
  const validUrl =
    kind === "a13n_runtime"
      ? publicDestination(runtime?.base_url ?? "", true)
      : plain
        ? publicDestination(endpoint, false)
        : null;
  const ready =
    value &&
    (kind === "a13n_runtime"
      ? !!validUrl && credentialReady(authentication)
      : (plain ? !!validUrl : credentialReady(endpoint)) &&
        Object.values(headers).every(credentialReady));
  const describeSource = (credential: CredentialSource) =>
    "env" in credential
      ? t("Environment variable: {{name}}", { name: credential.env || "—" })
      : t("Stored credential: {{name}}", {
          name: credential.credential_ref || "—",
        });
  const visible = checked === JSON.stringify(value);
  if (!value) {
    return (
      <p className="text-sm text-muted-foreground" role="status">
        {t(
          "Fix the browser backend in the YAML source before checking the connection. Use credential references for headers and tokens.",
        )}
      </p>
    );
  }
  return (
    <>
      {kind === "a13n_runtime" ? (
        <div className={styles.configuration}>
          <TextField
            label={t("Runtime base URL")}
            value={runtime?.base_url ?? ""}
            onChange={(text) => update("base_url", text)}
          />
          <CredentialFields
            label={t("Runtime token source")}
            value={authentication}
            onChange={(selected) =>
              update("authentication", { kind: "api_key", ...selected })
            }
          />
        </div>
      ) : (
        <div className={styles.configuration}>
          <ChoiceField
            label={t("Endpoint source")}
            value={plain ? "url" : "reference"}
            options={[
              { value: "url", label: t("URL") },
              { value: "reference", label: t("Credential source") },
            ]}
            onValueChange={(next) =>
              update("endpoint", next === "url" ? "" : { env: "" })
            }
          />
          {plain ? (
            <TextField
              label={t("CDP endpoint")}
              value={endpoint}
              description={t(
                "HTTP(S) discovery URL or a browser-level WS(S) endpoint. Use a credential source for secret URLs.",
              )}
              onChange={(text) => update("endpoint", text)}
            />
          ) : (
            <CredentialFields
              label={t("Endpoint credential source")}
              value={endpoint}
              onChange={(selected) => update("endpoint", selected)}
            />
          )}
          {Object.entries(headers).map(([name, selected]) => (
            <div key={name} className="flex flex-col gap-2">
              <div className="flex items-center justify-between gap-2">
                <strong className="min-w-0 break-all text-sm font-medium">
                  {name}
                </strong>
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label={t("Remove header {{name}}", { name })}
                  onClick={() => {
                    const remaining = { ...headers };
                    delete remaining[name];
                    update("headers", remaining);
                  }}
                >
                  <X />
                </Button>
              </div>
              <CredentialFields
                label={t("Header credential source")}
                value={selected}
                onChange={(credential) =>
                  update("headers", { ...headers, [name]: credential })
                }
              />
            </div>
          ))}
          <div className="flex items-end gap-2">
            <div className="min-w-0 flex-1">
              <TextField
                label={t("Header name")}
                value={headerName}
                onChange={setHeaderName}
              />
            </div>
            <Button
              size="sm"
              variant="outline"
              disabled={!validName}
              onClick={() => {
                update("headers", { ...headers, [name]: { env: "" } });
                setHeaderName("");
              }}
            >
              <Plus />
              {t("Add header")}
            </Button>
          </div>
        </div>
      )}
      <SettingsRow
        label={t("Connection check")}
        description={
          <span className="break-all">
            {t("Destination")}:{" "}
            {validUrl ??
              (!plain && kind === "external_cdp"
                ? describeSource(endpoint)
                : "—")}
            {kind === "a13n_runtime" && (
              <>
                <br />
                {t("Runtime token source")}: {describeSource(authentication)}
              </>
            )}
            {Object.entries(headers).map(([name, credential]) => (
              <span key={name}>
                <br />
                {name}: {describeSource(credential)}
              </span>
            ))}
          </span>
        }
      >
        <Button
          size="sm"
          variant="outline"
          disabled={!active || !ready || check.isPending}
          onClick={() => {
            if (!value) return;
            setChecked(JSON.stringify(value));
            check.mutate(value);
          }}
        >
          {t(check.isPending ? "Checking…" : "Check")}
        </Button>
      </SettingsRow>
      {visible && check.data && (
        <p className="text-xs text-muted-foreground" role="status">
          {t(check.data.message ?? "")}
        </p>
      )}
      {visible && <ErrorNotice error={check.error} />}
    </>
  );
}

function ExecutableField({
  label,
  value,
  candidates,
  disabled,
  onChange,
}: {
  label: string;
  value: string;
  candidates: { value: string; label: string }[];
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation();
  const [custom, setCustom] = useState(false);
  const other =
    custom || (!!value && !candidates.some((item) => item.value === value));
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <ChoiceField
        label={label}
        value={other ? "other" : value || "automatic"}
        disabled={disabled}
        hideLabel
        options={[
          { value: "automatic", label: t("Automatic") },
          ...candidates,
          { value: "other", label: t("Other") },
        ]}
        onValueChange={(next) => {
          setCustom(next === "other");
          if (next !== "other") onChange(next === "automatic" ? "" : next);
        }}
      />
      {other && (
        <TextField
          label={t("{{label}} path", { label })}
          value={value}
          disabled={disabled}
          onChange={onChange}
          description={t(
            "Absolute path on this Host. Invalid paths are reported without falling back to another program.",
          )}
        />
      )}
    </div>
  );
}

function StartupDisplaySize({
  source,
  onChange,
}: {
  source: string;
  onChange: (source: string) => void;
}) {
  const { t } = useTranslation();
  const size = readDocument(source)?.getIn(
    ["browser", "default_display_size"],
    true,
  );
  const width = size
    ? readDocument(source)?.getIn(["browser", "default_display_size", "width"])
    : undefined;
  const height = size
    ? readDocument(source)?.getIn(["browser", "default_display_size", "height"])
    : undefined;
  const [draft, setDraft] = useState({
    width: String(width ?? ""),
    height: String(height ?? ""),
  });
  useEffect(
    () =>
      setDraft({ width: String(width ?? ""), height: String(height ?? "") }),
    [width, height],
  );
  const save = (value: { width: number; height: number } | null) =>
    onChange(
      updateDocument(source, ["browser", "default_display_size"], value),
    );
  const update = (field: "width" | "height", value: string) => {
    const nextDraft = { ...draft, [field]: value };
    setDraft(nextDraft);
    if (nextDraft.width === "" && nextDraft.height === "") {
      if (size != null) save(null);
      return;
    }
    const parsed = {
      width: Number(nextDraft.width),
      height: Number(nextDraft.height),
    };
    if (
      nextDraft.width !== "" &&
      nextDraft.height !== "" &&
      validDisplaySize("desktop", parsed)
    ) {
      save(parsed);
    }
  };
  return (
    <SettingsRow
      label={t("Startup display size")}
      description={t(
        "Sets the initial Linux virtual desktop size. Save and restart to apply.",
      )}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <div className="relative w-22">
          <span
            aria-hidden="true"
            className="pointer-events-none absolute start-2.5 top-1/2 z-10 -translate-y-1/2 text-[11px] font-medium text-muted-foreground"
          >
            W
          </span>
          <Input
            size="sm"
            type="number"
            aria-label={t("Width")}
            min={320}
            max={3840}
            step={2}
            value={draft.width}
            placeholder="1366"
            className="[&_input]:ps-6.5 [&_input]:pe-2 [&_input]:text-xs [&_input]:tabular-nums"
            onChange={(event) => update("width", event.target.value)}
          />
        </div>
        <span
          aria-hidden="true"
          className="select-none text-xs text-muted-foreground"
        >
          ×
        </span>
        <div className="relative w-22">
          <span
            aria-hidden="true"
            className="pointer-events-none absolute start-2.5 top-1/2 z-10 -translate-y-1/2 text-[11px] font-medium text-muted-foreground"
          >
            H
          </span>
          <Input
            size="sm"
            type="number"
            aria-label={t("Height")}
            min={320}
            max={2160}
            step={2}
            value={draft.height}
            placeholder="1024"
            className="[&_input]:ps-6.5 [&_input]:pe-2 [&_input]:text-xs [&_input]:tabular-nums"
            onChange={(event) => update("height", event.target.value)}
          />
        </div>
        <span className="text-xs text-muted-foreground">px</span>
        {size != null && (
          <Button size="sm" variant="ghost" onClick={() => save(null)}>
            {t("Reset to default")}
          </Button>
        )}
      </div>
    </SettingsRow>
  );
}
