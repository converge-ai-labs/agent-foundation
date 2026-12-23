import { useQuery } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";

export function remoteDebuggingUrl(
  channel: Schema<"DeviceBrowserStatus">["channel"],
) {
  return channel === "edge"
    ? "edge://inspect/#remote-debugging"
    : "chrome://inspect/#remote-debugging";
}

export type DeviceBrowserIssue = {
  label: string;
  guidance?: string;
  channel?: Schema<"DeviceBrowserStatus">["channel"];
};

export function deviceBrowserIssue(
  status: Schema<"DeviceBrowserStatus"> | undefined,
  t: TFunction,
): DeviceBrowserIssue | null {
  if (status?.reason === "transport_unsupported")
    return {
      label: t("HTTP devices don’t support browser control"),
      guidance: t("Use Connect device to pair over WebSocket."),
    };
  if (!status?.online) return null;
  if (status.reason === "envd_client_upgrade_required")
    return {
      label: t("Host client update required"),
      guidance: t(
        "Update a13n-envd-client on the Harness Host to enable Device browser control.",
      ),
    };
  if (!status.browser_supported || status.policy === "off")
    return {
      label: t("Browser control is off on this Device"),
      channel: status.channel,
    };
  return null;
}

type Status = Schema<"DeviceBrowserStatus">;

export function browserTransition(status: Status) {
  return (
    status.online &&
    (status.auto_reconnect ||
      [
        "preparing",
        "awaiting_approval",
        "launching",
        "opening",
        "stopping",
      ].includes(status.phase))
  );
}

export function browserRecovery(status: Status, t: TFunction) {
  if (status.disconnect_pending)
    return t(
      "Disconnect pending. A managed browser may still be running on the device.",
    );
  if (status.auto_reconnect)
    return status.online
      ? t("Resuming the approved session without another browser prompt.")
      : t("We’ll reconnect automatically when the device is back online.");
  if (
    !status.online ||
    !["failed", "disconnected", "stopped"].includes(status.phase)
  )
    return null;
  let cause: string | null;
  switch (status.reason) {
    case "local_closed":
      cause = t("The browser closed on the device.");
      break;
    case "carrier_lost":
      cause = t("The device went offline.");
      break;
    case "timeout":
    case "launch_timeout":
      cause = t("The browser connection timed out.");
      break;
    case "approval_rejected":
      cause = t("Remote debugging was declined.");
      break;
    case "approval_timeout":
      cause = t("The remote debugging request expired.");
      break;
    case "unauthorized":
    case "device_changed":
      cause = t("Device access changed. Check the device connection.");
      break;
    case "protocol_error":
    case "invalid_utf8":
    case "message_too_large":
      cause = t("The browser sent an invalid or oversized message.");
      break;
    case "tunnel_failed":
    case "tunnel_closed":
      cause = t("The browser connection was interrupted.");
      break;
    case "stop_failed":
      cause = t("The device could not confirm that the browser stopped.");
      break;
    default:
      cause = status.reason ?? null;
  }
  const hint = status.resumable
    ? t("Reconnect to the approved session without another browser prompt.")
    : status.mode !== "managed" && status.policy !== "managed"
      ? t("Retrying may prompt you to approve remote debugging again.")
      : null;
  return [cause, hint].filter(Boolean).join(" ");
}

export function useDeviceBrowserStatus(
  deviceId: string,
  { enabled = true, poll = false } = {},
) {
  const { client } = useTransport();
  return useQuery({
    queryKey: ["device-browser", deviceId],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/devices/{device_id}/browser", {
          params: { path: { device_id: deviceId } },
          signal,
        }),
      ),
    enabled: enabled && !!deviceId,
    retry: false,
    refetchInterval: poll ? 2000 : false,
  });
}
