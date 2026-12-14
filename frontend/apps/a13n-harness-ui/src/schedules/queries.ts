import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";

export const schedulesKey = ["schedules"] as const;
export type Schedule = Schema<"ScheduleView">;
export type Occurrence = Schema<"OccurrenceView">;
export type Rule = Schedule["rule"];
export type ScheduleStatus = Schedule["status"];

export function useScheduleSummary(enabled = true) {
  const { client, shareId } = useTransport();
  return useQuery({
    enabled: enabled && !shareId,
    queryKey: [...schedulesKey, "summary"],
    queryFn: ({ signal }) =>
      result(client.GET("/api/schedules/summary", { signal })),
  });
}

export function useSchedules(
  filters: { status?: ScheduleStatus; thread_id?: string },
  enabled = true,
) {
  const { client, shareId } = useTransport();
  return useInfiniteQuery({
    enabled: enabled && !shareId,
    queryKey: [...schedulesKey, "list", filters],
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) =>
      result(
        client.GET("/api/schedules", {
          signal,
          params: { query: { ...filters, cursor: pageParam } },
        }),
      ),
    getNextPageParam: (page) => page.next_cursor,
  });
}

export function useSchedule(scheduleId: string) {
  const { client } = useTransport();
  return useQuery({
    queryKey: [...schedulesKey, "detail", scheduleId],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/schedules/{schedule_id}", {
          signal,
          params: { path: { schedule_id: scheduleId } },
        }),
      ),
  });
}

export function useOccurrences(scheduleId: string) {
  const { client } = useTransport();
  return useInfiniteQuery({
    queryKey: [...schedulesKey, "occurrences", scheduleId],
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) =>
      result(
        client.GET("/api/schedules/{schedule_id}/occurrences", {
          signal,
          params: {
            path: { schedule_id: scheduleId },
            query: { cursor: pageParam },
          },
        }),
      ),
    getNextPageParam: (page) => page.next_cursor,
  });
}

export function useOccurrence(scheduleId: string, occurrenceId: string) {
  const { client } = useTransport();
  return useQuery({
    queryKey: [...schedulesKey, "occurrence", scheduleId, occurrenceId],
    enabled: !!scheduleId && !!occurrenceId,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/schedules/{schedule_id}/occurrences/{occurrence_id}", {
          signal,
          params: {
            path: { schedule_id: scheduleId, occurrence_id: occurrenceId },
          },
        }),
      ),
  });
}

export function useRefreshSchedules() {
  const queries = useQueryClient();
  return () => queries.invalidateQueries({ queryKey: schedulesKey });
}

export function scheduleHref(id: string, occurrenceId?: string) {
  const schedule = `/schedules/${encodeURIComponent(id)}`;
  return occurrenceId
    ? `${schedule}/runs/${encodeURIComponent(occurrenceId)}`
    : schedule;
}
