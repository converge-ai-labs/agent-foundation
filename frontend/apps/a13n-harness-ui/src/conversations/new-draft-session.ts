import {
  createContext,
  useContext,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as Y from "yjs";
import {
  ApiError,
  result,
  type Schema,
  type Transport,
} from "../transport/client";
import { useSetup, useTransport } from "../transport/context";
import type { ThreadDraft } from "./draft";
import { encode } from "./draft";
import { useConnectivity } from "../shell/connection";
import {
  clearOfflineDraft,
  clearLegacyDraftStorage,
  directSubmissionReview,
  offlineDrafts,
  readLegacyDraftSlot,
  readOfflineDraft,
  restoreDirectSubmission,
  saveOfflineDraft,
  type NewDraftStore,
  type OfflineDraftSnapshot,
} from "./new-draft";
import { ComposerDrafts, NewConversationDrafts } from "./composer-drafts";
import { attachmentSelections } from "./inline-attachments";

const MATERIALIZE_DELAY_MS = 1500;

export type DraftSettings = {
  defaults: Schema<"NewThreadDefaults">;
  coordinator?: boolean;
  coordinatorThreadId?: string;
  acpOptions?: Schema<"AcpOptionSelection">;
};

type Detail = Schema<"NewDraftDetail">;

export const newDraftDetailKey = (draftId: string) =>
  ["new-draft", draftId] as const;

export function useNewDraftDetail(draftId?: string, enabled = true) {
  const transport = useTransport();
  return useQuery({
    queryKey: newDraftDetailKey(draftId ?? ""),
    enabled: enabled && !!draftId && !transport.shareId,
    retry: false,
    queryFn: ({ signal }) =>
      result(
        transport.client.GET("/api/new-drafts/{draft_id}", {
          params: { path: { draft_id: draftId! } },
          signal,
        }),
      ),
  });
}

export function useDiscardNewDraft() {
  const transport = useTransport();
  const queries = useQueryClient();
  const composers = useContext(ComposerDrafts);
  const store = useContext(NewConversationDrafts);
  const scope = useSetup().data?.draft_scope ?? undefined;
  return useMutation({
    mutationFn: (draftId: string) =>
      transport.client.DELETE("/api/new-drafts/{draft_id}", {
        params: { path: { draft_id: draftId } },
      }),
    onSuccess: (_data, draftId) => {
      composers.delete(draftId);
      store.unregister(draftId);
      clearOfflineDraft(scope, draftId);
      queries.setQueryData<Schema<"NewDraftSummary">[]>(
        ["new-drafts"],
        (current) => current?.filter((item) => item.draft_id !== draftId),
      );
      queries.removeQueries({ queryKey: newDraftDetailKey(draftId) });
      void queries.invalidateQueries({ queryKey: ["new-drafts"] });
    },
  });
}

type CreatedDraft = {
  detail: Detail;
  createdNow: boolean;
  sent: OfflineDraftSnapshot;
};
const creations = new WeakMap<Transport, Map<string, Promise<CreatedDraft>>>();

function createDraft(transport: Transport, snapshot: OfflineDraftSnapshot) {
  let pending = creations.get(transport);
  if (!pending) creations.set(transport, (pending = new Map()));
  const { draftId, updateBase64, optionsUpdateBase64 } = snapshot;
  const existing = pending.get(draftId);
  if (existing) return existing;
  const request = transport.client
    .POST("/api/new-drafts", {
      body: {
        draft_id: draftId,
        ...settingsBody(snapshot, false),
        update_base64: updateBase64,
        options_update_base64: optionsUpdateBase64,
      },
    })
    .then(async (reply) => ({
      detail: await result(Promise.resolve(reply)),
      createdNow: reply.response.status === 201,
      sent: snapshot,
    }));
  pending.set(draftId, request);
  const clear = () => {
    pending.delete(draftId);
  };
  void request.then(clear, clear);
  return request;
}

function clearAcknowledgedSnapshot(
  scope: string | undefined,
  snapshot: OfflineDraftSnapshot,
) {
  // A 201 covers precisely the sent snapshot. Keep later text/settings edits
  // until the editor synchronizes them instead of trusting an older response.
  if (
    JSON.stringify(readOfflineDraft(scope, snapshot.draftId)) ===
    JSON.stringify(snapshot)
  )
    clearOfflineDraft(scope, snapshot.draftId);
}

export function useDirectSubmissionRecovery(
  threadId: string,
  composer: ThreadDraft,
) {
  const transport = useTransport();
  const scope = useSetup().data?.draft_scope;
  useLayoutEffect(() => {
    if (!scope || transport.shareId || !/^thread_[a-f0-9]{32}$/.test(threadId))
      return;
    const draftId = `draft_${threadId.slice("thread_".length)}`;
    const saved = readOfflineDraft(scope, draftId);
    if (!saved?.directReview) return;
    try {
      restoreDirectSubmission(composer, saved);
    } catch {
      // Keep the saved data if it cannot be restored into this composer.
      return;
    }
    return composer.subscribe(() => {
      const directReview = directSubmissionReview(composer);
      if (!directReview) {
        clearOfflineDraft(scope, draftId);
        return;
      }
      saveOfflineDraft(scope, {
        ...saved,
        directReview,
        updateBase64: encode(Y.encodeStateAsUpdate(composer.doc)),
        optionsUpdateBase64: encode(Y.encodeStateAsUpdate(composer.optionsDoc)),
      });
    });
  }, [composer, scope, threadId, transport]);
}

export function useRecoverOfflineDrafts() {
  const transport = useTransport();
  const queries = useQueryClient();
  const store = useContext(NewConversationDrafts);
  const { canSubmit, recoveryEpoch } = useConnectivity();
  const scope = useSetup().data?.draft_scope;
  useEffect(() => {
    if (!canSubmit || transport.shareId || !scope) return;
    for (const snapshot of offlineDrafts(scope)) {
      const { draftId } = snapshot;
      if (
        snapshot.materialized ||
        snapshot.createAttempt === "thread" ||
        store.isEditing(draftId)
      )
        continue;
      const attempt = { ...snapshot, createAttempt: "draft" as const };
      saveOfflineDraft(scope, attempt);
      void createDraft(transport, attempt)
        .then(({ createdNow, sent }) => {
          if (createdNow && !store.isEditing(draftId))
            clearAcknowledgedSnapshot(scope, sent);
          void queries.invalidateQueries({ queryKey: ["new-drafts"] });
        })
        .catch(() => {
          // Retain the tab's copy for the next verified recovery or editor open.
        });
    }
  }, [canSubmit, recoveryEpoch, transport, queries, store, scope]);
}

export const LegacyDraftRecovery = createContext<{
  threadId: string;
  dismiss: () => void;
} | null>(null);

export function useImportLegacyDraft() {
  const transport = useTransport();
  const queries = useQueryClient();
  const { canSubmit, recoveryEpoch } = useConnectivity();
  const importing = useRef(false);
  const [notice, setNotice] = useState<{ threadId: string; raw: string }>();
  useEffect(() => {
    if (!canSubmit || transport.shareId || importing.current) return;
    const legacy = readLegacyDraftSlot();
    if (!legacy) return;
    if (legacy.kind === "empty_or_invalid") {
      clearLegacyDraftStorage(legacy.raw);
      return;
    }
    importing.current = true;
    const reconcile = async () => {
      if (legacy.kind === "needs_reconcile") {
        try {
          await result(
            transport.client.GET("/api/threads/{thread_id}", {
              params: { path: { thread_id: legacy.threadId } },
            }),
          );
          setNotice({ raw: legacy.raw, threadId: legacy.threadId });
          return;
        } catch (failure) {
          // The owner Thread-detail endpoint historically uses 400 for this code.
          if (
            !(failure instanceof ApiError) ||
            failure.code !== "thread_missing" ||
            ![400, 404].includes(failure.status)
          )
            throw failure;
        }
      }
      if (legacy.draft) {
        await result(
          transport.client.POST("/api/new-drafts", {
            body: {
              draft_id: legacy.draft.draftId,
              ...settingsBody(legacy.draft, false),
              update_base64: legacy.draft.updateBase64,
              options_update_base64: legacy.draft.optionsUpdateBase64,
            },
          }),
        );
        void queries.invalidateQueries({ queryKey: ["new-drafts"] });
      }
      clearLegacyDraftStorage(legacy.raw);
      setNotice(undefined);
    };
    void reconcile()
      .catch(() => {
        // Preserve unresolved input until a verified lookup or import succeeds.
      })
      .finally(() => {
        importing.current = false;
      });
  }, [canSubmit, recoveryEpoch, transport, queries]);
  return notice
    ? {
        threadId: notice.threadId,
        dismiss: () => {
          clearLegacyDraftStorage(notice.raw);
          setNotice(undefined);
        },
      }
    : null;
}

function settingsFrom(detail: Detail): DraftSettings {
  return {
    defaults: detail.defaults ?? {},
    coordinator: !!detail.coordinator,
    coordinatorThreadId: detail.coordinator_thread_id ?? undefined,
    acpOptions: detail.acp_options ?? undefined,
  };
}

export function settingsBody(
  settings: DraftSettings,
  coordinatorDefault: boolean,
) {
  return {
    defaults: settings.defaults,
    coordinator:
      !settings.coordinatorThreadId &&
      (settings.coordinator ?? coordinatorDefault),
    coordinator_thread_id: settings.coordinatorThreadId ?? null,
    acp_options: settings.acpOptions ?? null,
  };
}

export function useNewDraftSession({
  draftId,
  composer,
  store,
  entryKey,
  opened,
  initial,
  offline,
  scope,
  coordinatorDefault,
  onMaterialized,
}: {
  draftId: string;
  composer: ThreadDraft;
  store: NewDraftStore;
  entryKey: string;
  opened: boolean;
  initial: DraftSettings;
  offline: OfflineDraftSnapshot | null;
  scope?: string;
  coordinatorDefault: boolean;
  onMaterialized: () => void;
}) {
  const transport = useTransport();
  const queries = useQueryClient();
  const { canSubmit, recoveryEpoch } = useConnectivity();
  const [materialized, setMaterialized] = useState(opened);
  const [settings, setSettings] = useState(initial);
  const [error, setError] = useState<unknown>(null);
  const current = useRef(initial);
  const baseline = useRef<{ version: number; settings: DraftSettings }>(
    undefined,
  );
  const creation = useRef<Promise<Detail>>(undefined);
  const createAttempt = useRef(
    offline?.createAttempt ?? (offline?.materialized ? "draft" : undefined),
  );
  const [directSendReserved, setDirectSendReserved] = useState(
    createAttempt.current === "thread",
  );
  const materializeTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const configWrite = useRef<Promise<number>>(undefined);
  const mounted = useRef(false);
  const handedOff = useRef(false);
  const savedOffline = useRef(!!offline);
  const configDirty = useRef(!!offline?.configDirty);
  const awaitingFirstSync = useRef(!opened || savedOffline.current);
  useLayoutEffect(() => {
    mounted.current = true;
    createAttempt.current ??= readOfflineDraft(scope, draftId)?.createAttempt;
    const detach = store.attach(draftId);
    return () => {
      mounted.current = false;
      detach();
    };
  }, [scope, store, draftId]);

  const detail = useNewDraftDetail(draftId, materialized);
  const params = { path: { draft_id: draftId } };

  function replaceSettings(next: DraftSettings) {
    current.current = next;
    if (mounted.current) setSettings(next);
  }

  function snapshot(): OfflineDraftSnapshot {
    return {
      defaults: current.current.defaults,
      coordinatorThreadId: current.current.coordinatorThreadId,
      acpOptions: current.current.acpOptions,
      coordinator: settingsBody(current.current, coordinatorDefault)
        .coordinator,
      draftId,
      updateBase64: encode(Y.encodeStateAsUpdate(composer.doc)),
      optionsUpdateBase64: encode(Y.encodeStateAsUpdate(composer.optionsDoc)),
      materialized,
      createAttempt: createAttempt.current,
      directReview: directSubmissionReview(composer),
      configDirty: configDirty.current,
      configVersion: baseline.current?.version ?? offline?.configVersion,
    };
  }

  function updateOffline() {
    if (handedOff.current) return;
    if (awaitingFirstSync.current && composer.synchronized)
      awaitingFirstSync.current = false;
    if (
      composer.localCaptureUnderReview ||
      (awaitingFirstSync.current && composer.hasUnsentInput) ||
      (materialized && configDirty.current)
    ) {
      savedOffline.current = saveOfflineDraft(scope, snapshot(), entryKey);
    } else if (savedOffline.current || !awaitingFirstSync.current) {
      clearOfflineDraft(scope, draftId);
      savedOffline.current = false;
    }
    store.register({
      draftId,
      composer,
      materialized,
      savedOffline: savedOffline.current,
    });
  }

  function adopt(remote: Detail) {
    configDirty.current = false;
    const next = settingsFrom(remote);
    baseline.current = { version: remote.config_version, settings: next };
    replaceSettings(next);
  }

  function publish(remote: Detail) {
    queries.setQueryData<Detail>(newDraftDetailKey(draftId), (previous) =>
      previous &&
      (previous.converted_thread_id ||
        previous.config_version > remote.config_version)
        ? previous
        : remote,
    );
    void queries.invalidateQueries({ queryKey: ["new-drafts"] });
  }

  function cancelMaterialization() {
    clearTimeout(materializeTimer.current);
    materializeTimer.current = undefined;
  }

  function startDirectSend(capture: () => void) {
    if (
      materialized ||
      createAttempt.current !== undefined ||
      creations.get(transport)?.has(draftId)
    )
      return false;
    capture();
    cancelMaterialization();
    createAttempt.current = "thread";
    setDirectSendReserved(true);
    setError(null);
    updateOffline();
    return true;
  }

  function releaseDirectSend() {
    createAttempt.current = undefined;
    if (mounted.current) setDirectSendReserved(false);
    updateOffline();
  }

  function ensureMaterialized() {
    cancelMaterialization();
    if (createAttempt.current === "thread")
      return Promise.reject(
        new Error(
          "Check the previous chat before sending its recovered draft.",
        ),
      );
    if (materialized) {
      if (detail.data) return Promise.resolve(detail.data);
      return detail.refetch({ throwOnError: true }).then(({ data }) => {
        if (!data) throw new Error("Draft settings have not loaded.");
        return data;
      });
    }
    if (creation.current) return creation.current;
    createAttempt.current = "draft";
    updateOffline();
    const sent = current.current;
    const local = snapshot();
    const request = createDraft(transport, local)
      .then(({ detail: remote, createdNow, sent: sentSnapshot }) => {
        // The request also covers settings selected before the first edit. Keep
        // any choices changed while it was in flight for the next versioned save.
        const usedLocalSettings =
          JSON.stringify(settingsBody(sentSnapshot, false)) ===
          JSON.stringify(settingsBody(sent, coordinatorDefault));
        if (
          current.current === sent &&
          (createdNow ? usedLocalSettings : !configDirty.current)
        ) {
          adopt(remote);
        } else {
          configDirty.current = true;
          baseline.current = {
            version: createdNow
              ? remote.config_version
              : (offline?.configVersion ?? remote.config_version),
            settings: settingsFrom(remote),
          };
        }
        publish(remote);
        if (mounted.current) {
          setMaterialized(true);
          setError(null);
          onMaterialized();
        } else if (createdNow && !store.isEditing(draftId)) {
          clearAcknowledgedSnapshot(scope, sentSnapshot);
        }
        return remote;
      })
      .catch((failure: unknown) => {
        if (mounted.current) setError(failure);
        throw failure;
      });
    creation.current = request;
    void request.catch(() => {
      creation.current = undefined;
    });
    return request;
  }

  async function reconcileConflict(failure: unknown) {
    if (
      !(failure instanceof ApiError) ||
      !["draft_config_conflict", "draft_already_promoted"].includes(
        failure.code ?? "",
      )
    )
      return;
    const refreshed = await detail.refetch();
    if (refreshed.data && !refreshed.error) adopt(refreshed.data);
    if (mounted.current && failure.code === "draft_config_conflict")
      setError(failure);
  }

  function saveSettings() {
    if (configWrite.current) return configWrite.current;
    const persist = async () => {
      try {
        while (
          baseline.current &&
          baseline.current.settings !== current.current
        ) {
          const sent = current.current;
          const remote = await result(
            transport.client.PATCH("/api/new-drafts/{draft_id}", {
              params,
              body: {
                expected_version: baseline.current.version,
                ...settingsBody(sent, coordinatorDefault),
              },
            }),
          );
          if (current.current === sent) adopt(remote);
          else
            baseline.current = {
              version: remote.config_version,
              settings: sent,
            };
          publish(remote);
        }
        if (baseline.current) return baseline.current.version;
        throw new Error("Draft settings have not loaded.");
      } catch (failure) {
        await reconcileConflict(failure);
        if (mounted.current) setError(failure);
        throw failure;
      }
    };
    const request = persist();
    configWrite.current = request;
    void request
      .finally(() => {
        configWrite.current = undefined;
      })
      .catch(() => {});
    return request;
  }

  function changeSettings(patch: Partial<DraftSettings>) {
    configDirty.current = true;
    replaceSettings({ ...current.current, ...patch });
    updateOffline();
    setError(null);
  }

  const hasStagedFiles = () =>
    attachmentSelections(composer.doc).some(
      ({ key }) => composer.uploads.get(key)?.status === "staged",
    );
  function flushLocalDraft() {
    if (
      !handedOff.current &&
      !materialized &&
      canSubmit &&
      composer.hasUnsentInput &&
      createAttempt.current !== "thread"
    )
      void ensureMaterialized().catch(() => {});
  }
  const flush = useEffectEvent(flushLocalDraft);
  const flushStagedFiles = useEffectEvent(() => {
    // Once creation has started, the composer uploads the staged files when
    // its room opens. A failed request retries on connectivity recovery.
    if (createAttempt.current === undefined && hasStagedFiles())
      flushLocalDraft();
  });

  const nonempty = composer.hasUnsentInput;
  useEffect(() => {
    updateOffline();
    const stop = composer.subscribe(() => {
      updateOffline();
      if (!composer.hasUnsentInput) cancelMaterialization();
      else flushStagedFiles();
    });
    return () => {
      stop();
      if (!composer.hasUnsentInput) store.unregister(draftId);
    };
    // Settings and navigation entry are part of the snapshot.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    draftId,
    composer,
    store,
    materialized,
    settings,
    coordinatorDefault,
    entryKey,
    scope,
  ]);

  useEffect(() => {
    const remote = detail.data;
    if (!remote) return;
    if (!baseline.current && configDirty.current) {
      baseline.current = {
        version: offline?.configVersion ?? remote.config_version,
        settings: settingsFrom(remote),
      };
    } else if (
      !baseline.current ||
      (remote.config_version > baseline.current.version && !configDirty.current)
    )
      adopt(remote);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail.data]);

  const flushOrSchedule = useEffectEvent(() => {
    if (hasStagedFiles()) flushLocalDraft();
    else materializeTimer.current = setTimeout(flush, MATERIALIZE_DELAY_MS);
  });
  useEffect(() => {
    if (!materialized && nonempty && canSubmit && !directSendReserved)
      flushOrSchedule();
    return cancelMaterialization;
  }, [materialized, nonempty, canSubmit, recoveryEpoch, directSendReserved]);

  useEffect(() => {
    const onHidden = () => {
      if (document.visibilityState === "hidden") flush();
    };
    const onBlur = () => flush();
    document.addEventListener("visibilitychange", onHidden);
    window.addEventListener("blur", onBlur);
    return () => {
      document.removeEventListener("visibilitychange", onHidden);
      window.removeEventListener("blur", onBlur);
      // Check after layout cleanup, and let a StrictMode reattach supersede it.
      queueMicrotask(() => {
        if (!mounted.current) flush();
      });
    };
  }, []);

  useEffect(() => {
    if (
      canSubmit &&
      materialized &&
      !detail.data?.converted_thread_id &&
      baseline.current &&
      baseline.current.settings !== current.current
    )
      void saveSettings().catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    materialized,
    settings,
    canSubmit,
    recoveryEpoch,
    detail.data?.converted_thread_id,
    detail.data?.config_version,
  ]);

  return {
    detail,
    loaded: !!baseline.current || !!detail.data,
    settings,
    changeSettings,
    materialized,
    ensureMaterialized,
    directSendReserved,
    startDirectSend,
    releaseDirectSend,
    finishHandoff: () => {
      // The old route can render again before navigation commits. It no
      // longer owns the snapshot, including a pending direct Send review.
      handedOff.current = true;
      cancelMaterialization();
    },
    reconcileConflict,
    saveSettings,
    error,
    retry: () => {
      setError(null);
      if (!materialized) void ensureMaterialized().catch(() => {});
      else void saveSettings().catch(() => {});
    },
  };
}
