import { useQuery } from "@tanstack/react-query";
import { useTransport } from "../transport/context";
import { result } from "../transport/client";
import { subscriptionPollInterval } from "./account-status";

export function useSubscriptions(enabled = true, poll = false) {
  const { client } = useTransport();
  return useQuery({
    queryKey: ["subscriptions"],
    enabled,
    queryFn: ({ signal }) =>
      result(client.GET("/api/subscriptions", { signal })),
    // This reads the shared cache; provider polling belongs to the Host.
    refetchInterval: !poll
      ? false
      : (query) => subscriptionPollInterval(query.state.data?.accounts),
  });
}
