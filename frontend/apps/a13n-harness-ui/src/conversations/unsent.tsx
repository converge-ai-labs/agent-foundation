import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useLayoutEffect,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { useMatch } from "react-router";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import type { ThreadDraft } from "./draft";
import { UnsentStore, unsentInputs } from "./unsent-store";
import { BOT_THREAD_ID } from "../bot-identity";
import { useThreadOwners } from "./queries";

const UnsentStoreContext = createContext<UnsentStore | undefined>(undefined);
export const useUnsentStore = () => useContext(UnsentStoreContext);
const noSubscribe = () => () => {};

function useActiveDraftId() {
  const thread = useMatch("/threads/:threadId");
  const draft = useMatch("/drafts/:draftId");
  const bot = useMatch("/bot");
  return (
    thread?.params.threadId ??
    draft?.params.draftId ??
    (bot ? BOT_THREAD_ID : undefined)
  );
}

export function useHasUnsent(id: string) {
  const store = useUnsentStore();
  const activeId = useActiveDraftId();
  const visible = id !== activeId ? store : undefined;
  return useSyncExternalStore(
    visible?.subscribe ?? noSubscribe,
    () => !!visible?.input(id),
  );
}

export function useTrackUnsent(
  threadId: string,
  draft: ThreadDraft,
  enabled = true,
) {
  const store = useContext(UnsentStoreContext);
  useEffect(() => {
    if (enabled) store?.track(threadId, draft);
  }, [store, threadId, draft, enabled]);
}

function useSharedDraftIndex() {
  const transport = useTransport();
  return useQuery({
    queryKey: ["unsent-drafts"],
    enabled: !transport.shareId,
    queryFn: ({ signal }) =>
      result(transport.client.GET("/api/drafts", { signal })),
  });
}

export function useExistingUnsentDrafts() {
  const store = useUnsentStore();
  const shared = useSharedDraftIndex();
  const saved = shared.data ?? EMPTY_SHARED;
  const local = useSyncExternalStore(
    store?.subscribe ?? noSubscribe,
    () => store?.getSnapshot() ?? EMPTY_LOCAL,
  );
  const all = useMemo(() => unsentInputs(saved, local), [saved, local]);
  const ids = [...all.keys()].filter((id) => id !== BOT_THREAD_ID);
  const threads = useThreadOwners(ids, true);
  const byId = useMemo(
    () =>
      new Map(
        threads.data
          ?.filter((thread) => !thread.hidden)
          .map((thread) => [thread.thread_id, thread]),
      ),
    [threads.data],
  );
  const inputs = new Map(
    [...all].filter(([id]) => id === BOT_THREAD_ID || byId.has(id)),
  );
  return {
    inputs,
    byId,
    isPending: shared.isPending || (ids.length > 0 && threads.isPending),
    error: shared.error ?? threads.error,
    refetch: () => {
      void shared.refetch();
      if (ids.length) void threads.refetch();
    },
  };
}

const EMPTY_LOCAL = new Map();

export function useNewDrafts(enabled = true) {
  const transport = useTransport();
  return useQuery({
    queryKey: ["new-drafts"],
    enabled: enabled && !transport.shareId,
    queryFn: ({ signal }) =>
      result(transport.client.GET("/api/new-drafts", { signal })),
  });
}

export function useDraftCounts() {
  const activeId = useActiveDraftId();
  const existing = useExistingUnsentDrafts();
  const newDrafts = useNewDrafts();
  const newCount =
    newDrafts.data?.filter((draft) => draft.draft_id !== activeId).length ?? 0;
  const existingCount =
    existing.inputs.size -
    Number(activeId !== undefined && existing.inputs.has(activeId));
  return { otherCount: newCount + existingCount };
}

export function UnsentProvider({ children }: { children: ReactNode }) {
  const transport = useTransport();
  const store = useMemo(() => new UnsentStore(), [transport]);
  useEffect(() => () => store.dispose(), [store]);
  const shared = useSharedDraftIndex();
  const sharedRows = shared.data ?? EMPTY_SHARED;
  useLayoutEffect(() => store.setShared(sharedRows), [store, sharedRows]);
  return <UnsentStoreContext value={store}>{children}</UnsentStoreContext>;
}

const EMPTY_SHARED: readonly Schema<"DraftSummary">[] = [];
