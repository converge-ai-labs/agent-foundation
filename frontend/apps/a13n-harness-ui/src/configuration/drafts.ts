import { createContext, useContext, useSyncExternalStore } from "react";

export type SourceDraft = {
  content: string;
  base: string | null;
  digest: string | null;
  replacement: boolean;
  // Only discrete edits made on a clean embedded root draft may publish themselves.
  autoSave?: boolean;
};

export type SourcePublishState = {
  pending: boolean;
  error: unknown;
  notice: string;
  rejectedDigest: string | null;
};

const emptyPublishState: SourcePublishState = {
  pending: false,
  error: null,
  notice: "",
  rejectedDigest: null,
};

export function mcpConnectionDraftKey(serverId: string) {
  return `mcp-connection:${serverId}`;
}

export function isDraftDirty(
  candidate: SourceDraft | null | undefined,
  isNew = false,
): candidate is SourceDraft {
  return (
    !!candidate &&
    (isNew || candidate.replacement || candidate.base !== null) &&
    candidate.content !== candidate.base
  );
}

export class DraftStore extends Map<string, SourceDraft> {
  private readonly listeners = new Set<() => void>();
  private readonly publishStates = new Map<string, SourcePublishState>();
  private version = 0;

  override set(key: string, value: SourceDraft): this {
    super.set(key, value);
    this.notify();
    return this;
  }

  override delete(key: string): boolean {
    const removed = super.delete(key);
    const removedPublish = this.publishStates?.delete(key) ?? false;
    if (removed || removedPublish) this.notify();
    return removed;
  }

  override clear(): void {
    if (!this.size && !this.publishStates?.size) return;
    super.clear();
    this.publishStates?.clear();
    this.notify();
  }

  getPublishState(path: string): SourcePublishState {
    return this.publishStates?.get(path) ?? emptyPublishState;
  }

  setPublishState(path: string, patch: Partial<SourcePublishState>): void {
    const prev = this.getPublishState(path);
    const next: SourcePublishState = {
      pending: patch.pending ?? prev.pending,
      error: "error" in patch ? patch.error : prev.error,
      notice: patch.notice ?? prev.notice,
      rejectedDigest:
        "rejectedDigest" in patch
          ? (patch.rejectedDigest ?? null)
          : prev.rejectedDigest,
    };
    if (
      next.pending === prev.pending &&
      next.error === prev.error &&
      next.notice === prev.notice &&
      next.rejectedDigest === prev.rejectedDigest
    )
      return;
    this.publishStates.set(path, next);
    this.notify();
  }

  clearPublishState(path: string): void {
    if (!this.publishStates?.delete(path)) return;
    this.notify();
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getVersion = (): number => this.version;

  private notify() {
    this.version = (this.version ?? 0) + 1;
    if (!this.listeners) return;
    for (const listener of this.listeners) listener();
  }
}

export function getSourcePublishState(
  drafts: Map<string, SourceDraft>,
  path: string,
): SourcePublishState | undefined {
  return drafts instanceof DraftStore
    ? drafts.getPublishState(path)
    : undefined;
}

export function setSourcePublishState(
  drafts: Map<string, SourceDraft>,
  path: string,
  patch: Partial<SourcePublishState>,
): void {
  if (drafts instanceof DraftStore) drafts.setPublishState(path, patch);
}

export function clearSourcePublishState(
  drafts: Map<string, SourceDraft>,
  path: string,
): void {
  if (drafts instanceof DraftStore) drafts.clearPublishState(path);
}

const noopSubscribe = () => () => {};
const zeroVersion = () => 0;

export function useDraftStoreVersion(): number {
  const drafts = useContext(DraftContext);
  const store = drafts instanceof DraftStore ? drafts : null;
  return useSyncExternalStore(
    store ? store.subscribe : noopSubscribe,
    store ? store.getVersion : zeroVersion,
    zeroVersion,
  );
}

export function hasAnyDirtyDrafts(drafts: Map<string, SourceDraft>): boolean {
  for (const draft of drafts.values()) {
    if (isDraftDirty(draft)) return true;
  }
  return false;
}

// Deliberately memory-only. Kept above the auth gate so reauthentication does not discard edits.
export const DraftContext = createContext<Map<string, SourceDraft>>(
  new DraftStore(),
);
