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

export function deviceBrowserHostUpdate(
  status: Schema<"DeviceBrowserStatus"> | undefined,
  t: TFunction,
) {
  if (!status?.online || status.reason !== "envd_client_upgrade_required")
    return null;
  return {
    label: t("Host client update required"),
    guidance: t(
      "Update a13n-envd-client on the Harness Host to enable Device browser control.",
    ),
  };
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
