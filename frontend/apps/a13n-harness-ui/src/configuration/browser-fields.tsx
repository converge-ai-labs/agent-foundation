import { useTranslation } from "../i18n";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Button,
  Input,
  Tooltip,
  TooltipPopup,
  TooltipTrigger,
  validDisplaySize,
} from "a13n-ui";
import { ArrowClockwise } from "@phosphor-icons/react";
import {
  SettingsChoice as ChoiceField,
  SettingsSection,
  SettingsRow,
} from "../shell/settings";
import { useTransport } from "../transport/context";
import { result } from "../transport/client";
import { ErrorNotice, TextField } from "../shell/ui";
import {
  BrowserRequirements,
  BrowserInstallInstructions,
} from "../browser/requirements";
import { MacCaptureSettings } from "../browser/macos-setup";
import { readDocument, updateDocument } from "./documents";
import styles from "../browser/setup.module.css";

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
      import.meta.env.MODE === "test" ? 5 : 350,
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
    <SettingsSection
      title={
        <span className="flex items-center justify-between gap-4">
          <span>{t("Configuration")}</span>
          {active && setup?.supported !== false && (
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
          )}
        </span>
      }
      description={t("Save and restart Harness UI to apply changes.")}
    >
      <ChoiceField
        label={t("Browser mode")}
        value={text("mode") || "auto"}
        onValueChange={(value) => set("mode", value)}
        options={[
          {
            value: "auto",
            label: t("Auto"),
          },
          {
            value: "disabled",
            label: t("Disabled"),
          },
        ]}
      />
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
                  href="https://a13n.dev/docs/a13n-harness-ui/webui#first-time-setup"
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
    </SettingsSection>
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
