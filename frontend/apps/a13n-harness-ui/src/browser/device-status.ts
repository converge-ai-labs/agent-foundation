import { useQuery } from "@tanstack/react-query";
import { result } from "../transport/client";
import { useTransport } from "../transport/context";

export const CHROME_DEBUGGING = "chrome://inspect/#remote-debugging";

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
