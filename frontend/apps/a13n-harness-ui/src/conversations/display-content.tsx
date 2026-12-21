import { QueryClientContext, useQuery } from "@tanstack/react-query";
import { useContext, useId, useState, type ReactNode } from "react";
import { useTranslation } from "../i18n";
import { result, type Transport } from "../transport/client";
import { TransportContext, useTransport } from "../transport/context";
import type { DisplayContentTarget } from "./display-projection";
import styles from "./conversation.module.css";

export function displayContentQuery(
  client: Transport["client"],
  { threadId, continuation, item, ordinal, field, ref }: DisplayContentTarget,
) {
  return {
    queryKey: [
      "thread",
      threadId,
      "display-content",
      continuation,
      item,
      ordinal,
      field,
      ref.id,
    ],
    staleTime: Infinity,
    retry: false,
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
      displayContentQuery(transport.client, target),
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
  render: (text: string) => ReactNode;
  select?: (value: unknown) => string | undefined;
}) {
  return <SavedDisplayContent {...props} select={select} />;
}

export function SavedDisplayContent<T>({
  target,
  preview,
  select,
  render,
}: {
  target: DisplayContentTarget;
  preview: T;
  select: (value: unknown) => T | undefined;
  render: (value: T) => ReactNode;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const [expanded, setExpanded] = useState(false);
  const id = useId();
  const query = useQuery({
    ...displayContentQuery(client, target),
    enabled: expanded,
  });
  const full =
    query.data && !query.data.truncated ? select(query.data.value) : undefined;
  return (
    <div>
      <div id={id}>{render(expanded ? (full ?? preview) : preview)}</div>
      <button
        type="button"
        className={styles.executionToggle}
        aria-controls={id}
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        {expanded ? t("Show less") : t("Show full message")}
      </button>
      {expanded && query.isFetching && (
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
