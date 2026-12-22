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
