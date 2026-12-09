import { useTranslation } from "../i18n";
import { SettingsRow, SettingsSection } from "../shell/settings";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, ModalFrame, Skeleton, StatusPill } from "a13n-ui";
import { useSources, useTransport } from "../transport/context";
import { result } from "../transport/client";
import { ErrorNotice, PageHeader } from "../shell/ui";
import { EnvironmentMonitor } from "../native/environment-monitor";
import { SourceDocument } from "./sources";
import { useEnvdStatus } from "./envd-fields";
import { envdDownloadLabel } from "./envd-download";
import styles from "../shell/workbench.module.css";
import layout from "./runtime.module.css";

export function RuntimePage({ embedded = false }: { embedded?: boolean }) {
  const { t } = useTranslation();
  const sources = useSources();
  const root = sources.data?.sources.find(
    (item) => item.resource_kind === "root",
  );
  return (
    <div className={layout.page}>
      {!embedded && <PageHeader title={t("Local runtime")} />}
      <EnvdRuntime />
      {sources.isPending ? (
        <Skeleton className="h-64 w-full" />
      ) : (
        root && (
          <SourceDocument
            key={root.relative_path}
            path={root.relative_path}
            title={t("Configuration")}
            embedded
            section="envd"
          />
        )
      )}
      <ErrorNotice error={sources.error} />
      <RuntimeDetails />
    </div>
  );
}

type Action = "execution" | "desktop" | "restart" | "reinstall" | "stop";
type Confirmation = "restart" | "reinstall" | "stop";
class RuntimePreparationError extends Error {
  constructor(
    readonly kind: "cancelled" | "sandbox",
    readonly detail = "",
  ) {
    super(
      kind === "cancelled"
        ? "Preparation cancelled. Check again to continue."
        : `Runtime ready. Sandbox: ${detail}`,
    );
  }
}
const confirmationLabels = {
  restart: "Restart envd",
  reinstall: "Reinstall & restart envd",
  stop: "Stop all runtimes",
};

export function EnvdRuntime() {
  const { t, i18n } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const runtime = useEnvdStatus();
  const state = runtime.data;
  const firstRunning = state?.instances?.find((instance) => instance.running);
  const updateAvailable =
    state?.source === "managed" &&
    !!state.required_version &&
    state.required_version !== "0.0.0" &&
    !state.installed &&
    !!state.cached_versions?.length;
  const [notice, setNotice] = useState("");
  const [checkingSandbox, setCheckingSandbox] = useState(false);
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const action = useMutation({
    mutationFn: async (mode: Action) => {
      setNotice("");
      const pending = new AbortController();
      controller.current = pending;
      try {
        if (mode === "stop") {
          await client.POST("/api/envd/stop", { body: { confirm: true } });
          return "Runtimes stopped.";
        }
        const readiness =
          mode === "restart" || mode === "reinstall"
            ? await result(
                client.POST(
                  mode === "restart"
                    ? "/api/envd/restart"
                    : "/api/envd/reinstall",
                  { body: { confirm: true }, signal: pending.signal },
                ),
              )
            : await result(
                client.POST("/api/envd/start", {
                  body: { computer_use: mode === "desktop" },
                  signal: pending.signal,
                }),
              );
        pending.signal.throwIfAborted();
        if (!readiness.ready)
          throw new Error(
            [readiness.message, ...(readiness.instructions ?? [])].join(" "),
          );
        if (mode === "desktop") return "Computer Use ready.";
        setCheckingSandbox(true);
        const sandbox = await result(
          client.POST("/api/environments/preflight", {
            body: { profile_id: "environment-sandbox" },
            signal: pending.signal,
          }),
        );
        pending.signal.throwIfAborted();
        if (!sandbox.ready)
          throw new RuntimePreparationError("sandbox", sandbox.message);
        return "Runtime and Sandbox ready.";
      } catch (error) {
        if (pending.signal.aborted)
          throw new RuntimePreparationError("cancelled");
        throw error;
      } finally {
        setCheckingSandbox(false);
        controller.current = null;
      }
    },
    onSuccess: setNotice,
    onSettled: () => {
      void queries.invalidateQueries({ queryKey: ["envd-runtime"] });
    },
  });
  const busy =
    action.isPending ||
    !!state?.preparing ||
    (!!state && state.phase !== "idle");
  const blocked = !state || busy || state.restart_required;
  const displayedError = runtime.error || action.error || state?.error;
  const errorMessage =
    displayedError instanceof RuntimePreparationError
      ? displayedError.kind === "cancelled"
        ? t("Preparation cancelled. Check again to continue.")
        : t("Runtime ready. Sandbox: {{message}}", {
            message: displayedError.detail,
          })
      : undefined;
  const progress = checkingSandbox
    ? t("Checking Sandbox isolation…")
    : state?.phase === "downloading"
      ? envdDownloadLabel(state, t, i18n.resolvedLanguage)
      : state?.phase === "verifying"
        ? t("Verifying runtime…")
        : action.variables === "stop"
          ? t("Stopping runtimes…")
          : t("Preparing runtime and checking readiness…");
  return (
    <>
      <div className={layout.statusBlock}>
        <SettingsSection
          variant="grouped"
          title={t("Local runtime")}
          description={state?.host ?? t("Loading host…")}
        >
          <SettingsRow
            className={layout.runtimeRow}
            label="envd"
            description={
              state?.source === "custom"
                ? t("Custom executable - managed on this host")
                : t("Managed by Harness UI - {{version}}", {
                    version: state?.required_version ?? t("loading version…"),
                  })
            }
          >
            <div className={layout.controls}>
              <StatusPill
                variant={state?.running_devices ? "success" : "neutral"}
              >
                {!state
                  ? t("Loading…")
                  : state.running_devices
                    ? t("{{count}} running", { count: state.running_devices })
                    : state.installed
                      ? t("Installed - stopped")
                      : updateAvailable
                        ? t("Update required")
                        : t("Not installed")}
              </StatusPill>

              <Button
                size="sm"
                variant="outline"
                disabled={blocked}
                onClick={() => action.mutate("execution")}
              >
                {action.isPending && action.variables === "execution"
                  ? t("Preparing…")
                  : state?.running_devices
                    ? t("Check")
                    : state?.installed
                      ? t("Start")
                      : updateAvailable
                        ? t("Update & start")
                        : t("Install & start")}
              </Button>
              {!!state?.running_devices && (
                <EnvironmentMonitor
                  initialTargetId={
                    firstRunning ? `local-${firstRunning.device_id}` : undefined
                  }
                />
              )}
              {!!state?.instances?.length && (
                <>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={blocked}
                    onClick={() => setConfirmation("restart")}
                  >
                    {t("Restart")}
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => setConfirmation("stop")}
                  >
                    {t("Stop")}
                  </Button>
                </>
              )}
              {action.isPending && action.variables !== "stop" && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => controller.current?.abort()}
                >
                  {t("Cancel preparation")}
                </Button>
              )}
            </div>
          </SettingsRow>
        </SettingsSection>
        {!state?.installed && state && (
          <p className={layout.hint}>
            {updateAvailable
              ? t("Update envd to {{version}} for this Harness UI version.", {
                  version: state.required_version,
                })
              : t(
                  "Install envd to check Full Control and Sandbox automatically.",
                )}
          </p>
        )}
        {busy && (
          <p role="status" className={layout.hint}>
            {progress}
            {action.variables === "desktop" &&
              t(
                "Approve the permission prompt on this computer. This may take two minutes.",
              )}
          </p>
        )}
        {notice && (
          <p role="status" className={layout.hint}>
            {t(notice)}
          </p>
        )}
        <ErrorNotice
          error={displayedError}
          message={errorMessage}
          retry={() => void runtime.refetch()}
        />
        {state?.restart_required && (
          <div role="status" className={styles.notice}>
            <strong>
              {t("Restart Harness UI to apply saved configuration")}
            </strong>
            <p>
              {t(
                "Restart the server with the same launch command to load these settings.",
              )}
            </p>
          </div>
        )}
      </div>
      <SettingsSection
        variant="grouped"
        title={t("Capabilities")}
        description={t("Full Control and Sandbox are checked together.")}
      >
        <SettingsRow
          label={t("Full Control")}
          description={t(
            "File and command access. Checked when the runtime starts.",
          )}
        >
          {readiness("environment-envd")}
        </SettingsRow>
        <SettingsRow
          label={t("Sandbox")}
          description={t(
            "Checked automatically, including each project's workspace.",
          )}
        >
          {readiness("environment-sandbox")}
        </SettingsRow>
        <SettingsRow
          label={t("Computer Use")}
          description={
            state?.computer_use
              ? t(
                  "Screen observation and input require permission on this host.",
                )
              : t(
                  "Turn on Desktop capability below, save, and restart Harness UI.",
                )
          }
        >
          {state?.computer_use ? (
            <div className={layout.controls}>
              {readiness("environment-desktop")}
              <Button
                size="sm"
                variant="outline"
                disabled={blocked}
                onClick={() => action.mutate("desktop")}
              >
                {t("Check permissions")}
              </Button>
            </div>
          ) : (
            <StatusPill>{t("Disabled")}</StatusPill>
          )}
        </SettingsRow>
      </SettingsSection>
      <SettingsSection
        variant="grouped"
        title={t("Version & updates")}
        description={t(
          "The envd version selected by this Harness UI installation.",
        )}
      >
        <SettingsRow
          label={t("Required version")}
          description={
            state?.source === "custom"
              ? t(
                  "Update the executable on this server, then restart the runtime.",
                )
              : state?.installed
                ? t("Reinstall this version and restart envd.")
                : t("Downloaded when you install or update envd.")
          }
        >
          <div className={layout.controls}>
            <span>{state?.required_version ?? t("Unavailable")}</span>
            {state?.source === "managed" &&
              state.installed &&
              state.required_version &&
              state.required_version !== "0.0.0" && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={blocked}
                  onClick={() => setConfirmation("reinstall")}
                >
                  {t("Reinstall…")}
                </Button>
              )}
          </div>
        </SettingsRow>
        {!!state?.cached_versions?.length && (
          <SettingsRow label={t("Cached versions")}>
            <span>{state.cached_versions.join(", ")}</span>
          </SettingsRow>
        )}
      </SettingsSection>
      <ModalFrame
        open={confirmation !== null}
        onOpenChange={(open) => {
          if (!open) setConfirmation(null);
        }}
        title={
          confirmation === "stop"
            ? t("Stop all local envd runtimes?")
            : confirmation === "reinstall"
              ? t("Reinstall the compatible envd release?")
              : t("Restart local envd?")
        }
        description={
          confirmation === "stop"
            ? t(
                "Interrupts local envd commands in all chats. Workspace files are kept.",
              )
            : t(
                "Closes local envd sessions in all chats, then checks Full Control and Sandbox. Files are kept.",
              )
        }
        closeLabel={t("Close confirmation")}
        footer={
          <>
            <Button variant="outline" onClick={() => setConfirmation(null)}>
              {t("Cancel")}
            </Button>
            <Button
              variant="destructive"
              onClick={() => {
                if (confirmation) action.mutate(confirmation);
                setConfirmation(null);
              }}
            >
              {confirmation
                ? t(confirmationLabels[confirmation])
                : t("Confirm")}
            </Button>
          </>
        }
      >
        {confirmation === "reinstall" && (
          <p>
            {t(
              "Downloads release {{version}}. If download or verification fails, runtimes remain stopped and the previous executable is kept.",
              { version: state?.required_version },
            )}
          </p>
        )}
      </ModalFrame>
    </>
  );
  function readiness(profile: string) {
    const checked = state?.readiness?.find(
      (item) => item.profile_id === profile,
    );
    return (
      <StatusPill
        variant={checked ? (checked.ready ? "success" : "warning") : "neutral"}
      >
        {checked
          ? checked.ready
            ? t("Checked")
            : t("Not ready")
          : t("Not checked")}
      </StatusPill>
    );
  }
}

function RuntimeDetails() {
  const { t } = useTranslation();
  const { data: state } = useEnvdStatus();
  return (
    <details className={styles.details}>
      <summary>{t("Installation details")}</summary>
      <dl className={layout.metadata}>
        <dt>{t("Verified managed release")}</dt>
        <dd>{state?.verified_version ?? t("Not verified")}</dd>
        <dt>{t("Active executable")}</dt>
        <dd>{state?.executable ?? t("Not installed")}</dd>
      </dl>
      {state?.instances?.map((instance) => (
        <div key={instance.device_id} className={styles.resourceRow}>
          <div className="min-w-0">
            <strong>
              {instance.sandbox ? t("Sandbox") : t("Full Control")}
              {instance.computer_use ? ` - ${t("Computer Use")}` : ""}
            </strong>
            <small className="break-all">{instance.device_id}</small>
            {instance.roots.map((root) => (
              <small className="break-all" key={root}>
                {root}
              </small>
            ))}
          </div>
          <div className={layout.controls}>
            <StatusPill variant={instance.running ? "success" : "neutral"}>
              {instance.running ? t("Running") : t("Not running")}
            </StatusPill>
            {instance.running && (
              <EnvironmentMonitor
                initialTargetId={`local-${instance.device_id}`}
              />
            )}
          </div>
        </div>
      ))}
    </details>
  );
}
