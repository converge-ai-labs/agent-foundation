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
import { result } from "../transport/client";
import { useTransport } from "../transport/context";
import type { ThreadDraft } from "./draft";
import { UnsentStore } from "./unsent-store";

const UnsentStoreContext = createContext<UnsentStore | undefined>(undefined);
export const useUnsentStore = () => useContext(UnsentStoreContext);
const noSubscribe = () => () => {};
export function useHasUnsent(id: string) {
  const store = useUnsentStore();
  return useSyncExternalStore(
    store?.subscribe ?? noSubscribe,
    () => !!store?.input(id),
  );
}

export function useTrackUnsent(threadId: string, draft: ThreadDraft) {
  const store = useContext(UnsentStoreContext);
  useEffect(() => {
    store?.track(threadId, draft);
  }, [store, threadId, draft]);
}

export function UnsentProvider({ children }: { children: ReactNode }) {
  const transport = useTransport();
  const store = useMemo(() => new UnsentStore(), [transport]);
  useEffect(() => () => store.dispose(), [store]);
  const shared = useQuery({
    queryKey: ["unsent-drafts"],
    queryFn: ({ signal }) =>
      result(transport.client.GET("/api/drafts", { signal })),
  });
  useLayoutEffect(
    () => store.setShared(shared.data ?? []),
    [store, shared.data],
  );
  return <UnsentStoreContext value={store}>{children}</UnsentStoreContext>;
}
