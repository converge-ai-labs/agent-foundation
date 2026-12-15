import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, StatusPill } from "a13n-ui";
import { Link } from "react-router";
import { useTranslation } from "../i18n";
import { SettingsRow, SettingsSection } from "../shell/settings";
import { ErrorNotice } from "../shell/ui";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { envdDownloadLabel } from "./envd-download";
import { useEnvdStatus } from "./envd-fields";
import layout from "./runtime.module.css";

export function desktopReadiness(state: Schema<"EnvdStatus"> | undefined) {
  const checks = state?.readiness?.find(
    (entry) => entry.profile_id === "environment-desktop",
  );
  const available = state?.computer_use && state.computer_use_allowed !== false;
  const observe = available ? checks?.observe_ready : undefined;
  return {
    observe,
    input: available ? checks?.input_ready : undefined,
    targets: observe ? (state?.desktop_targets ?? []) : [],
  };
}

export function DesktopRuntimeReadiness({
  runtimeLink = true,
}: {
  runtimeLink?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const runtime = useEnvdStatus();
  const state = runtime.data;
  const { observe, input } = desktopReadiness(state);
  const check = useMutation({
    mutationFn: () =>
      result(client.POST("/api/envd/start", { body: { computer_use: true } })),
    onSettled: () =>
      void queries.invalidateQueries({ queryKey: ["envd-runtime"] }),
  });
  const settings = useMutation({
    mutationFn: (pane: "screen_recording" | "accessibility") =>
      result(client.POST("/api/envd/macos-settings", { body: { pane } })),
  });
  const busy =
    check.isPending ||
    !!state?.preparing ||
    (!!state && state.phase !== "idle");
  const progress =
    state?.phase === "downloading"
      ? envdDownloadLabel(state, t, i18n.resolvedLanguage)
      : state?.phase === "verifying"
        ? t("Verifying runtime…")
        : t("Checking desktop permissions…");
  return (
    <SettingsSection variant="grouped" title={t("Desktop readiness")}>
      <SettingsRow
        label={t("Local desktop")}
        description={
          state?.computer_use_allowed === false
            ? t("This server was started without desktop sharing.")
            : state && !state.computer_use
              ? t(
                  "Enable Desktop capability and save to prepare the host. No server restart is needed.",
                )
              : t("Check the desktop on the host running Harness UI.")
        }
      >
        <div className={layout.controls}>
          {runtimeLink &&
            state?.computer_use_allowed &&
            !state.computer_use && (
              <Link to="/settings/environments?tab=runtime">
                {t("Runtime settings")}
              </Link>
            )}
          <Button
            size="sm"
            variant="outline"
            disabled={
              !state?.computer_use ||
              state.computer_use_allowed === false ||
              busy
            }
            onClick={() => check.mutate()}
          >
            {busy
              ? t("Preparing…")
              : !state?.installed
                ? t("Download & prepare desktop")
                : observe || input
                  ? t("Re-check")
                  : t("Start & check permissions")}
          </Button>
        </div>
      </SettingsRow>
      {(
        [
          [
            "screen_recording",
            t("Screen Recording"),
            t("Required for Guide and Control."),
            observe,
          ],
          [
            "accessibility",
            t("Accessibility & Input"),
            t("Required for Control."),
            input,
          ],
        ] as const
      ).map(([pane, label, description, ready]) => (
        <SettingsRow key={pane} label={label} description={description}>
          <div className={layout.controls}>
            <StatusPill
              variant={
                ready ? "success" : ready === false ? "warning" : "neutral"
              }
            >
              {ready
                ? t("Ready")
                : ready === false
                  ? t("Not ready")
                  : t("Not checked")}
            </StatusPill>
            {state?.macos_settings && !ready && (
              <Button
                size="sm"
                variant="ghost"
                disabled={settings.isPending}
                onClick={() => settings.mutate(pane)}
              >
                {t("Open System Settings")}
              </Button>
            )}
          </div>
        </SettingsRow>
      ))}
      {busy && (
        <p className={layout.hint} role="status">
          {progress}
        </p>
      )}
      {check.data && !check.data.ready && !busy && (
        <p className={layout.hint} role="status">
          {[check.data.message, ...(check.data.instructions ?? [])].join(" ")}
        </p>
      )}
      <ErrorNotice
        error={check.error || settings.error || runtime.error}
        retry={runtime.error ? () => void runtime.refetch() : undefined}
      />
    </SettingsSection>
  );
}
