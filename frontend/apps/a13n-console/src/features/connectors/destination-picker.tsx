import { useEffect, useState } from "react";
import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { Button, FormField, SearchPicker } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { data, ProtocolError } from "../../service-client";
import { ErrorNotice } from "../../shared/feedback";
import styles from "./events.module.css";

type Choice = {
  id: string;
  label: string;
  description: string;
  sessionId?: string;
};
type Kind = "session" | "thread";

/** Search stays separate from the selected ID; only a server result changes the target. */
function DestinationPicker({
  kind,
  value,
  onChange,
  sessionId,
  eventTarget = true,
  onResolved,
}: {
  kind: Kind;
  value: string;
  onChange: (choice: Choice) => void;
  sessionId?: string;
  eventTarget?: boolean;
  onResolved?: (choice: Choice) => void;
}) {
  const client = useClient(),
    { workspace } = useWorkspace(),
    { t, i18n } = useTranslation(),
    cache = useQueryClient();
  const [open, setOpen] = useState(false),
    [input, setInput] = useState(""),
    [search, setSearch] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setSearch(input.trim()), 300);
    return () => clearTimeout(timer);
  }, [input]);
  const exactId = (text: string) =>
    new RegExp(
      `^${kind === "session" ? "sess" : "thread"}_[0-9a-f]{20,32}$`,
    ).test(text);
  const key = [
    "event-destination",
    workspace.id,
    kind,
    eventTarget,
    i18n.resolvedLanguage,
  ];
  const selectedKey = [...key, "selected", value];
  const read = async (
    text: string,
    cursor: string | undefined,
    signal: AbortSignal,
    selected = false,
  ) => {
    const api = client.workspace(workspace.id);
    const query = {
      view: "compact" as const,
      event_target: eventTarget,
      limit: 20,
      cursor,
    };
    const page =
      kind === "session"
        ? data(
            await api.GET("/api/v1/sessions", {
              params: {
                query: {
                  ...query,
                  ...(selected || exactId(text)
                    ? { q: text }
                    : text
                      ? { title: text }
                      : {}),
                },
              },
              signal,
            }),
          )
        : data(
            await api.GET("/api/v1/threads", {
              params: {
                query: {
                  ...query,
                  q: text || undefined,
                  session_id:
                    selected || exactId(text)
                      ? undefined
                      : sessionId || undefined,
                },
              },
              signal,
            }),
          );
    const items = page.items.map((item): Choice => {
      if (!("view" in item) || item.view !== "compact")
        throw new ProtocolError("Expected compact destination choices.");
      const date = new Date(
        "updated_at" in item ? item.updated_at : item.created_at,
      ).toLocaleString(i18n.resolvedLanguage);
      return "title" in item
        ? {
            id: item.id,
            label: item.title || item.id,
            description: `${item.id} · ${date}`,
          }
        : {
            id: item.id,
            label: item.id,
            description: date,
            sessionId: item.session_id,
          };
    });
    return { items, next_cursor: page.next_cursor };
  };
  const selected = useQuery({
    queryKey: selectedKey,
    enabled: !!value,
    staleTime: 30_000,
    queryFn: async ({ signal }) =>
      (await read(value, undefined, signal, true)).items.find(
        (item) => item.id === value,
      ) ?? null,
  });
  useEffect(() => {
    if (selected.data) onResolved?.(selected.data);
  }, [selected.data, onResolved]);
  const searchable = kind === "session" || !!sessionId || exactId(search);
  const results = useInfiniteQuery({
    queryKey: [...key, "search", sessionId, search],
    enabled: open && searchable && input.trim() === search,
    staleTime: 30_000,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) => read(search, pageParam, signal),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
  const items =
    input.trim() === search && searchable
      ? (results.data?.pages.flatMap((page) => page.items) ?? [])
      : [];
  const options = [
    ...(value
      ? [
          selected.data ?? {
            id: value,
            label: value,
            description: t("Select an available destination."),
          },
        ]
      : []),
    ...items,
  ];
  const unique = [...new Map(options.map((item) => [item.id, item])).values()];
  const pending = input.trim() !== search || (searchable && results.isPending);
  return (
    <>
      <SearchPicker
        label={t(kind === "session" ? "Session ID" : "Thread ID")}
        placeholder={t(
          kind === "session"
            ? "Search sessions by title or ID…"
            : "Select a thread or paste its ID…",
        )}
        emptyMessage={t(
          !searchable
            ? "Choose a session or paste a complete Thread ID."
            : pending
              ? "Loading…"
              : "No matching destinations.",
        )}
        value={value}
        open={open}
        onOpenChange={setOpen}
        onSearchChange={setInput}
        groups={[
          {
            label: t(kind === "session" ? "Sessions" : "Threads"),
            options: unique.map((item) => ({
              value: item.id,
              label: item.label,
              description: item.description,
              disabled:
                item.id === value &&
                !selected.data &&
                !items.some((found) => found.id === item.id),
            })),
          },
        ]}
        onValueChange={(id) => {
          const choice = unique.find((item) => item.id === id)!;
          cache.setQueryData([...key, "selected", id], choice);
          onChange(choice);
        }}
        footer={
          results.error ? (
            <ErrorNotice
              error={results.error}
              retry={() => void results.refetch()}
            />
          ) : results.hasNextPage && !pending ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              loading={results.isFetchingNextPage}
              disabled={results.isFetchingNextPage}
              onClick={() => void results.fetchNextPage()}
            >
              {t("Load more")}
            </Button>
          ) : undefined
        }
      />
      <ErrorNotice
        error={selected.error}
        retry={() => void selected.refetch()}
      />
      {value && selected.isSuccess && !selected.data && (
        <p role="alert">
          {t("This destination is no longer available. Select another one.")}
        </p>
      )}
    </>
  );
}

export function EventSessionPicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (id: string) => void;
}) {
  return (
    <DestinationPicker
      kind="session"
      value={value}
      onChange={(choice) => onChange(choice.id)}
    />
  );
}

export function EventThreadPicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (id: string) => void;
}) {
  const { t } = useTranslation();
  const [sessionId, setSessionId] = useState("");
  return (
    <>
      <FormField
        data-field-layout="stacked"
        className={styles.destination}
        label={t("Session ID")}
        description={t(
          "Choose a session to browse its threads, or paste a Thread ID below.",
        )}
      >
        <DestinationPicker
          kind="session"
          eventTarget={false}
          value={sessionId}
          onChange={(choice) => {
            setSessionId(choice.id);
            onChange("");
          }}
        />
      </FormField>
      <FormField
        data-field-layout="stacked"
        className={styles.destination}
        label={t("Thread ID")}
        description={t(
          "Each event queues a message for a new run in this thread.",
        )}
      >
        <DestinationPicker
          kind="thread"
          value={value}
          sessionId={sessionId}
          onChange={(choice) => {
            setSessionId(choice.sessionId!);
            onChange(choice.id);
          }}
          onResolved={(choice) => {
            if (!sessionId) setSessionId(choice.sessionId!);
          }}
        />
      </FormField>
    </>
  );
}
