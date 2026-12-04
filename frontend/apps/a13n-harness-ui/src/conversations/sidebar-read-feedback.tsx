import { useQueryClient, type Query } from "@tanstack/react-query";
import { WarningCircleIcon } from "@phosphor-icons/react";
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
} from "react";
import { useTranslation } from "../i18n";
import { useConnectivity } from "../shell/connection";
import {
  ApiError,
  EmptyResponseError,
  NetworkError,
  isConnectionError,
  type RequestDiagnostic,
} from "../transport/client";
import styles from "./sidebar-read-feedback.module.css";

export const sidebarListMeta = { sidebarRead: "list" } as const;
export const sidebarLookupMeta = { sidebarRead: "lookup" } as const;

const noErrors: readonly unknown[] = [];
const noQueries: readonly Query[] = [];
const emptySnapshot = () => noQueries;

type SidebarQuery = {
  state: Pick<Query["state"], "status" | "fetchMeta" | "error">;
};

export function isSidebarPaginationFailure(query: SidebarQuery) {
  return (
    query.state.status === "error" && Boolean(query.state.fetchMeta?.fetchMore)
  );
}

// A background refresh would replace the unfinished cursor operation.
export const sidebarListFocusRefresh = (query: SidebarQuery) =>
  !isSidebarPaginationFailure(query) && !isConnectionError(query.state.error);

function isSidebarRefreshFailure(query: Query) {
  const { data, status, fetchStatus } = query.state;
  return (
    (query.meta?.sidebarRead === "lookup" ||
      (query.meta?.sidebarRead === "list" && data !== undefined)) &&
    status === "error" &&
    fetchStatus === "idle" &&
    !isSidebarPaginationFailure(query) &&
    query.isActive()
  );
}

type ExplicitRead = { error: unknown; retry: () => Promise<unknown> };

/** Visible navigation is the only enabled observer of tagged list and owner reads. */
export function useSidebarReadFailures(
  active: boolean,
  reads: ExplicitRead[] = [],
) {
  const cache = useQueryClient().getQueryCache();
  const { owns } = useConnectivity();
  const snapshot = useMemo(() => {
    let previous = noQueries;
    let errors = noErrors;
    return () => {
      const queries = cache.findAll({ predicate: isSidebarRefreshFailure });
      if (
        previous.length !== queries.length ||
        queries.some(
          (query, index) =>
            query !== previous[index] || query.state.error !== errors[index],
        )
      ) {
        previous = queries;
        errors = queries.map((query) => query.state.error);
      }
      return previous;
    };
  }, [cache]);
  const subscribe = useCallback(
    (onChange: () => void) =>
      active
        ? cache.subscribe(({ type }) => {
            if (
              type === "updated" ||
              type === "removed" ||
              type === "observerAdded" ||
              type === "observerRemoved" ||
              type === "observerOptionsUpdated"
            )
              onChange();
          })
        : () => {},
    [active, cache],
  );
  const queries = useSyncExternalStore(
    subscribe,
    active ? snapshot : emptySnapshot,
  );
  const explicit = () => reads.filter(({ error }) => error && !owns(error));
  return {
    errors: active
      ? [
          ...new Set([
            ...queries
              .map(({ state }) => state.error)
              .filter((error) => error && !owns(error)),
            ...explicit().map(({ error }) => error),
          ]),
        ]
      : noErrors,
    retry: async () => {
      if (!active) return;
      await Promise.allSettled([
        ...snapshot()
          .filter(({ state }) => !owns(state.error))
          .map((query) => query.fetch(undefined, { cancelRefetch: false })),
        ...explicit().map(({ retry }) => retry()),
      ]);
    },
  };
}

function diagnosticFor(error: unknown) {
  return error instanceof ApiError ||
    error instanceof NetworkError ||
    error instanceof EmptyResponseError
    ? error.diagnostic
    : undefined;
}

function useDiagnosticReason() {
  const { t } = useTranslation();
  return (category: RequestDiagnostic["category"]) => {
    switch (category) {
      case "fetch":
        return t("Network request failed");
      case "response_body":
        return t("Response was interrupted");
      case "empty_response":
        return t("Server returned an empty response.");
      case "http":
        return t("HTTP request failed");
    }
  };
}

const warned = new WeakSet<Error>();

export function SidebarReadNotice({
  message,
  errors = noErrors,
  retry,
  pending = false,
  active = true,
}: {
  message: string;
  errors?: readonly unknown[];
  retry?: () => Promise<unknown>;
  pending?: boolean;
  active?: boolean;
}) {
  const { t } = useTranslation();
  const { owns } = useConnectivity();
  const diagnosticReason = useDiagnosticReason();
  const current = active
    ? errors.filter((error) => error && !owns(error))
    : noErrors;
  const [retrying, setRetrying] = useState<readonly unknown[]>();
  const setNotice = useCallback((node: HTMLDivElement | null) => {
    if (node)
      return () => {
        if (node.contains(document.activeElement))
          node.closest<HTMLElement>("[data-sidebar-read-scope]")?.focus();
      };
  }, []);
  const displayed =
    active && !retrying?.some(owns) ? (retrying ?? current) : current;
  useEffect(() => {
    for (const error of current) {
      if (error instanceof Error && !warned.has(error)) {
        warned.add(error);
        console.warn(
          "Sidebar read failed",
          diagnosticFor(error) ?? { category: "unknown" },
        );
      }
    }
  }, [current]);
  const diagnostics = [
    ...new Map(
      displayed.flatMap((error) => {
        const diagnostic = diagnosticFor(error);
        return diagnostic
          ? [[JSON.stringify(diagnostic), diagnostic] as const]
          : [];
      }),
    ).entries(),
  ];
  if (!displayed.length) return null;
  return (
    <div ref={setNotice} className={styles.notice}>
      <WarningCircleIcon aria-hidden="true" />
      <span role="status">{message}</span>
      <div className={styles.actions}>
        {retry && (
          <button
            type="button"
            className={styles.action}
            aria-disabled={!!retrying || pending}
            onClick={() => {
              if (retrying || pending) return;
              setRetrying(current);
              void retry().finally(() => setRetrying(undefined));
            }}
          >
            {t("Retry")}
          </button>
        )}
        {diagnostics.length > 0 && (
          <details className={styles.details}>
            <summary className={styles.action}>{t("Details")}</summary>
            <ul>
              {diagnostics.map(
                ([key, { method, route, status, category, ...rest }]) => (
                  <li key={key}>
                    <span className={styles.diagnostic}>
                      <code>
                        {[
                          method,
                          status,
                          "code" in rest ? rest.code : undefined,
                        ]
                          .filter(Boolean)
                          .join(" ")}
                      </code>
                      {route && <code>{route}</code>}
                    </span>
                    <span>{diagnosticReason(category)}</span>
                  </li>
                ),
              )}
            </ul>
          </details>
        )}
      </div>
    </div>
  );
}

type SidebarList = {
  data: unknown;
  error: unknown;
  isFetching: boolean;
  isFetchNextPageError: boolean;
  refetch: (options: { cancelRefetch: boolean }) => Promise<unknown>;
};

export function SidebarListNotice({
  list,
  initialMessage,
  active = true,
}: {
  list: SidebarList;
  initialMessage: string;
  active?: boolean;
}) {
  const { t } = useTranslation();
  const { owns } = useConnectivity();
  const pagination = list.isFetchNextPageError;
  return (
    <SidebarReadNotice
      active={active}
      message={pagination ? t("Couldn't load more items.") : initialMessage}
      errors={
        !list.isFetching &&
        (list.data === undefined || pagination) &&
        !owns(list.error)
          ? [list.error]
          : noErrors
      }
      retry={
        pagination ? undefined : () => list.refetch({ cancelRefetch: false })
      }
      pending={list.isFetching}
    />
  );
}
