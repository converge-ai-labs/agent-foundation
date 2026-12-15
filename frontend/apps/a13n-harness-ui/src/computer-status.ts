import { useQuery } from "@tanstack/react-query";
import { result } from "./transport/client";
import { useTransport } from "./transport/context";

export const COMPUTER_THREAD_ID = "thread_computer";

export function useComputerStatus(live = false) {
  const { client, shareId } = useTransport();
  return useQuery({
    queryKey: ["computer"],
    enabled: !shareId,
    refetchInterval: live ? 5000 : false,
    queryFn: ({ signal }) => result(client.GET("/api/computer", { signal })),
  });
}
