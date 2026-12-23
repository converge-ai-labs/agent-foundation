import { useEffect, useId, useState } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Globe } from "@phosphor-icons/react";
import {
  Button,
  Popover,
  PopoverPopup,
  PopoverTitle,
  PopoverTrigger,
} from "a13n-ui";
import { useTranslation } from "../i18n";
import { useDevices } from "../configuration/device-directory";
import { HOST_BROWSER } from "../configuration/environment-selection";
import { copyText } from "../platform";
import { ErrorNotice } from "../shell/ui";
import { result, type Schema } from "../transport/client";
import { useGuestAccess, useTransport } from "../transport/context";
import {
  browserTransition,
  browserRecovery,
  deviceBrowserIssue,
  remoteDebuggingUrl,
} from "./device-status";
import styles from "./device-browser-chip.module.css";

type Status = Schema<"DeviceBrowserStatus">;
type Command = {
  action:
    | NonNullable<Schema<"DeviceBrowserPrepare">["action"]>
    | Schema<"BrowserStopAction">;
  mode?: Schema<"BrowserMode">;
};

export function DeviceBrowserChip({
  threadId,
  bindings,
  active,
  noticeHost,
}: {
  threadId: string;
  active: boolean;
  bindings?: readonly string[] | null;
  noticeHost: HTMLDivElement | null;
}) {
  const guest = useGuestAccess();
  const { shareId } = useTransport();
  if (guest || shareId || !bindings?.some((key) => key !== HOST_BROWSER))
    return null;
  return (
    <OwnerDeviceBrowsers
      key={threadId}
      threadId={threadId}
      bindings={bindings}
      active={active}
      noticeHost={noticeHost}
    />
  );
}

function OwnerDeviceBrowsers({
  threadId,
  bindings,
  active,
  noticeHost,
}: {
  threadId: string;
  active: boolean;
  bindings: readonly string[];
  noticeHost: HTMLDivElement | null;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const triggerId = useId();
  const popupId = useId();
  const [open, setOpen] = useState(false);
  const queryKey = ["thread-device-browsers", threadId, bindings] as const;
  const browsers = useQuery({
    queryKey,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/device-browsers", {
          params: { path: { thread_id: threadId } },
          signal,
        }),
      ),
    refetchInterval: ({ state }) => {
      if (!state.error && state.data?.some(browserTransition)) return 2000;
      if (state.data?.every((item) => !item.online))
        return open ? 8000 : 30_000;
      return open || active ? 8000 : 30_000;
    },
  });
  const { refetch } = browsers;
  useEffect(() => {
    const refresh = () => void refetch({ cancelRefetch: false });
    window.addEventListener("focus", refresh);
    window.addEventListener("online", refresh);
    return () => {
      window.removeEventListener("focus", refresh);
      window.removeEventListener("online", refresh);
    };
  }, [refetch]);
  function changeOpen(next: boolean) {
    setOpen(next);
    if (next) void browsers.refetch({ cancelRefetch: false });
  }
  const selected = bindings.filter((key) => key !== HOST_BROWSER);
  const awaiting = selected.filter((key) =>
    browsers.data?.some(
      (status) =>
        status.device_id === key && status.phase === "awaiting_approval",
    ),
  );
  const approvalNeeded = awaiting.length > 0;
  const devices = useDevices(open || approvalNeeded);
  const deviceName = (id: string) =>
    devices.data?.find((device) => device.id === id)?.name ?? id;
  const connected = browsers.data?.some(({ phase }) => phase === "connected");
  const recovering = browsers.data?.some((item) => item.auto_reconnect);
  const recoveryLabel = browsers.data?.some(
    (item) => item.auto_reconnect && item.online,
  )
    ? t("Reconnecting…")
    : t("Waiting for device…");
  return (
    <Popover open={open} onOpenChange={changeOpen} triggerId={triggerId}>
      <PopoverTrigger
        id={triggerId}
        className={styles.trigger}
        aria-label={
          approvalNeeded
            ? t("Device Browser: approval needed")
            : t("Device Browser")
        }
        aria-description={
          approvalNeeded
            ? undefined
            : recovering
              ? recoveryLabel
              : connected
                ? t("Connected")
                : undefined
        }
        render={<Button type="button" size="sm" variant="outline" />}
      >
        <Globe aria-hidden />
        <span>{t("Device Browser")}</span>
        <i
          aria-hidden
          className={
            approvalNeeded
              ? styles.attention
              : recovering
                ? styles.recovering
                : connected
                  ? styles.connected
                  : styles.quiet
          }
        />
      </PopoverTrigger>
      {noticeHost &&
        approvalNeeded &&
        createPortal(
          <div className={styles.approvalNotice}>
            <i className={styles.attention} aria-hidden />
            <div role="status" className={styles.approvalMessages}>
              {awaiting.map((id) => (
                <p key={id}>
                  {t(
                    "Waiting for remote debugging approval on {{name}}. Click Allow in the browser on that device.",
                    { name: deviceName(id) },
                  )}
                </p>
              ))}
            </div>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-haspopup="dialog"
              aria-expanded={open}
              aria-controls={open ? popupId : undefined}
              onClick={() => changeOpen(true)}
            >
              {t("Details")}
            </Button>
          </div>,
          noticeHost,
        )}
      <PopoverPopup id={popupId} align="end" className={styles.popup}>
        <PopoverTitle className={styles.title}>
          {t("Device browsers")}
        </PopoverTitle>
        <div className={styles.list}>
          <ErrorNotice
            error={browsers.error}
            retry={() => void browsers.refetch()}
          />
          {browsers.isPending && (
            <p role="status" className={styles.meta}>
              {t("Loading…")}
            </p>
          )}
          {selected.map((key) => (
            <DeviceBrowserRow
              key={key}
              queryKey={queryKey}
              name={deviceName(key)}
              isDefault={bindings[0] === key}
              status={browsers.data?.find((item) => item.device_id === key)}
            />
          ))}
        </div>
      </PopoverPopup>
    </Popover>
  );
}

function DeviceBrowserRow({
  name,
  isDefault,
  status,
  queryKey,
}: {
  name: string;
  isDefault: boolean;
  status?: Status;
  queryKey: readonly ["thread-device-browsers", string, readonly string[]];
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const cache = useQueryClient();
  const [copied, setCopied] = useState("");
  const command = useMutation({
    mutationFn: ({ action, mode }: Command) => {
      const params = { path: { device_id: status!.device_id } };
      return action === "disconnect" || action === "stop"
        ? result(
            client.POST("/api/devices/{device_id}/browser/stop", {
              params,
              body: { action },
            }),
          )
        : result(
            client.POST("/api/devices/{device_id}/browser/prepare", {
              params,
              body: { action, mode },
            }),
          );
    },
    onSuccess: async (next) => {
      await cache.cancelQueries({ queryKey });
      cache.setQueryData<Status[]>(queryKey, (previous) =>
        previous?.map((item) =>
          item.device_id === next.device_id ? next : item,
        ),
      );
      void cache.invalidateQueries({ queryKey: ["thread-device-browsers"] });
    },
  });
  const phases: Record<Status["phase"], string> = {
    idle: t("Idle"),
    preparing: t("Preparing"),
    awaiting_approval: t("Awaiting approval"),
    launching: t("Launching"),
    prepared: t("Prepared"),
    opening: t("Opening"),
    connected: t("Connected"),
    stopping: t("Stopping"),
    stopped: t("Stopped"),
    disconnected: t("Disconnected"),
    failed: t("Failed"),
  };
  const phase = status?.phase;
  const recovering = status?.auto_reconnect;
  const progress = recovering
    ? status.online
      ? t("Reconnecting…")
      : t("Waiting for device…")
    : null;
  const issue = deviceBrowserIssue(status, t);
  const actionable =
    status?.online && status.browser_supported && status.policy !== "off";
  const terminal =
    phase === "failed" || phase === "disconnected" || phase === "stopped";
  const running =
    !!phase && phase !== "idle" && phase !== "stopping" && !terminal;
  const switchModes = (["attach", "managed"] as const).filter(
    (mode) =>
      mode !== status?.mode &&
      (status?.policy === "auto" || status?.policy === mode),
  );
  const canSwitch =
    actionable && phase !== "stopping" && switchModes.length > 0;
  const canStop =
    actionable &&
    status.mode === "managed" &&
    phase !== "stopping" &&
    phase !== "stopped";
  const fallback =
    status?.online &&
    status.policy === "auto" &&
    status.mode === "managed" &&
    (status.reason === "no_endpoint" || status.reason === "no_listener");
  const needsApproval = status?.online && phase === "awaiting_approval";
  const debuggingUnavailable =
    status?.online &&
    !fallback &&
    (status.reason === "no_endpoint" || status.reason === "no_listener");
  const debuggingUrl = remoteDebuggingUrl(status?.channel);
  const recovery =
    status && !issue && !debuggingUnavailable && !fallback
      ? browserRecovery(status, t)
      : null;
  return (
    <section className={styles.device} aria-label={name}>
      <div className={styles.identity}>
        <h3 title={name}>{name}</h3>
        {isDefault && <span className={styles.badge}>{t("Default")}</span>}
      </div>
      <p className={styles.meta} role="status">
        {status
          ? [
              status.reason === "transport_unsupported"
                ? null
                : status.online
                  ? t("Online")
                  : t("Offline"),
              issue?.label ?? progress ?? phases[status.phase],
              status.mode === "attach"
                ? t("Attach")
                : status.mode === "managed"
                  ? t("Managed")
                  : null,
              status.browser_name ?? status.channel,
            ]
              .filter(Boolean)
              .join(" · ")
          : t("Status unavailable")}
      </p>
      {recovery && <p className={styles.recovery}>{recovery}</p>}
      {recovering && (
        <div className={styles.actions}>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={command.isPending}
            onClick={() => command.mutate({ action: "disconnect" })}
          >
            {t("Cancel reconnect")}
          </Button>
        </div>
      )}
      {issue?.guidance && (
        <div className={styles.guidance}>
          <p>{issue.guidance}</p>
        </div>
      )}
      {!issue && (needsApproval || fallback || debuggingUnavailable) && (
        <div className={styles.guidance}>
          <p>
            {needsApproval
              ? t(
                  "Approve the remote debugging dialog in the browser on this Device.",
                )
              : fallback
                ? t(
                    "No browser with remote debugging enabled was found. The managed browser uses a separate profile and does not inherit your sign-ins.",
                  )
                : t(
                    "The browser is not accepting remote debugging on this Device.",
                  )}
          </p>
          {!needsApproval && (
            <>
              <p>
                {t(
                  "Enable remote debugging on this Device to attach to your existing browser.",
                )}
              </p>
              <div className={styles.copyRow}>
                <code>{debuggingUrl}</code>
                <Button
                  type="button"
                  size="icon-sm"
                  variant="ghost"
                  aria-label={t("Copy remote debugging address")}
                  onClick={() =>
                    void copyText(debuggingUrl).then(
                      () => setCopied(debuggingUrl),
                      () => setCopied(""),
                    )
                  }
                >
                  <Copy aria-hidden />
                </Button>
                {copied === debuggingUrl && (
                  <span role="status" className="sr-only">
                    {t("Copied")}
                  </span>
                )}
              </div>
            </>
          )}
        </div>
      )}
      {!recovering &&
        actionable &&
        (phase === "idle" || terminal || running || canStop || canSwitch) && (
          <>
            <div className={styles.actions}>
              {phase === "idle" && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={command.isPending}
                  onClick={() => command.mutate({ action: "prepare" })}
                >
                  {t("Prepare browser")}
                </Button>
              )}
              {terminal && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={command.isPending}
                  onClick={() =>
                    command.mutate({
                      action: status.resumable ? "reconnect" : "retry",
                    })
                  }
                >
                  {status.resumable ? t("Reconnect") : t("Retry")}
                </Button>
              )}
              {canSwitch &&
                switchModes.map((mode) => (
                  <Button
                    key={mode}
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={command.isPending}
                    onClick={() => command.mutate({ action: "switch", mode })}
                  >
                    {mode === "attach"
                      ? t("Switch to Attach")
                      : t("Switch to Managed")}
                  </Button>
                ))}
              {(running || status.resumable) && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={command.isPending}
                  onClick={() => command.mutate({ action: "disconnect" })}
                >
                  {t("Disconnect")}
                </Button>
              )}
              {canStop && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={command.isPending}
                  onClick={() => command.mutate({ action: "stop" })}
                >
                  {t("Stop browser")}
                </Button>
              )}
            </div>
            {(running || status.resumable || canStop || canSwitch) && (
              <p className={styles.meta}>
                {t(
                  "Switching modes, disconnecting, or stopping affects all chats sharing this Device browser.",
                )}
              </p>
            )}
          </>
        )}
      {command.isPending && (
        <p className={styles.meta} role="status">
          {t("Updating browser…")}
        </p>
      )}
      <ErrorNotice error={command.error} />
    </section>
  );
}
