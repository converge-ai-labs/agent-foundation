import {
  QueryClientContext,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { useContext, useId, useState, type ReactNode } from "react";
import { useTranslation } from "../i18n";
import { result, type Schema, type Transport } from "../transport/client";
import { TransportContext, useTransport } from "../transport/context";
import type { DisplayContentTarget } from "./display-projection";
import styles from "./conversation.module.css";

// A client belongs to a single authenticated transport (including each share).
const accessScopes = new WeakMap<Transport["client"], number>();
let nextScope = 0;

export function displayContentQuery(
  { client }: Transport,
  queries: QueryClient,
  { threadId, continuation, item, ordinal, field, ref }: DisplayContentTarget,
) {
  let scope = accessScopes.get(client);
  if (scope === undefined) {
    scope = ++nextScope;
    accessScopes.set(client, scope);
  }
  const fieldKey = [scope, item, ordinal, field, ref.id] as const;
  return {
    queryKey: [
      "thread",
      threadId,
      "display-content",
      continuation,
      ...fieldKey,
    ],
    staleTime: Infinity,
    retry: false,
    // The new window has already admitted this exact item, coordinate and ref.
    // Reuse successful immutable values only; errors and new reads use its source.
    initialData: () =>
      queries
        .getQueriesData<Schema<"DisplayValue">>({
          queryKey: ["thread", threadId, "display-content"],
          predicate: ({ queryKey, state }) =>
            state.status === "success" &&
            fieldKey.every((value, i) => queryKey[i + 4] === value),
        })
        .find(([, data]) => data?.id === ref.id && !data.truncated)?.[1],
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      result(
        client.GET(
          "/api/threads/{thread_id}/display/items/{item_id}/content/{field}",
          {
            params: {
              path: { thread_id: threadId, item_id: item, field },
              query: { continuation_id: continuation, ordinal, ref_id: ref.id },
            },
            signal,
          },
        ),
      ),
  };
}

export function useDisplayTextLoader() {
  const transport = useContext(TransportContext);
  const queries = useContext(QueryClientContext);
  return async (target: DisplayContentTarget) => {
    if (!transport || !queries) throw new Error("Display text is unavailable");
    const data = await queries.fetchQuery(
      displayContentQuery(transport, queries, target),
    );
    if (typeof data.value !== "string" || data.truncated)
      throw new Error("Incomplete display text");
    return data.value;
  };
}

export function SavedDisplayText({
  select = (value) => (typeof value === "string" ? value : undefined),
  ...props
}: {
  target: DisplayContentTarget;
  preview: string;
  autoLoad?: boolean;
  render: (text: string, complete: boolean) => ReactNode;
  select?: (value: unknown) => string | undefined;
}) {
  return <SavedDisplayContent {...props} select={select} />;
}

export function SavedDisplayContent<T>({
  target,
  preview,
  autoLoad,
  select,
  render,
}: {
  target: DisplayContentTarget;
  preview: T;
  autoLoad?: boolean;
  select: (value: unknown) => T | undefined;
  render: (value: T, complete: boolean) => ReactNode;
}) {
  const { t } = useTranslation();
  const transport = useTransport();
  const queries = useQueryClient();
  const [manual, setManual] = useState(false);
  const expanded = autoLoad ?? manual;
  const id = useId();
  const query = useQuery({
    ...displayContentQuery(transport, queries, target),
    enabled: expanded,
  });
  const full =
    query.data && !query.data.truncated ? select(query.data.value) : undefined;
  return (
    <div>
      <div id={id}>
        {render(
          expanded ? (full ?? preview) : preview,
          expanded && full !== undefined,
        )}
      </div>
      {autoLoad === undefined && (
        <button
          type="button"
          className={styles.executionToggle}
          aria-controls={id}
          aria-expanded={expanded}
          onClick={() => setManual(!manual)}
        >
          {expanded ? t("Show less") : t("Show full message")}
        </button>
      )}
      {expanded && query.isFetching && full === undefined && (
        <span role="status">{t("Loading message…")}</span>
      )}
      {expanded &&
        !query.isFetching &&
        (query.isError || (query.data && full === undefined)) && (
          <div role="status">
            {t("Could not load the full message.")}{" "}
            <button type="button" onClick={() => void query.refetch()}>
              {t("Try again")}
            </button>
          </div>
        )}
    </div>
  );
}
