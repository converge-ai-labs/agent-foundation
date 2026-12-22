import { useContext, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { useTransport } from "../transport/context";
import { ApiError, result, type Schema } from "../transport/client";
import {
  clearSourcePublishState,
  DraftContext,
  getSourcePublishState,
  isDraftDirty,
  mcpConnectionDraftKey,
  setSourcePublishState,
  useDraftStoreVersion,
  type SourceDraft,
} from "./drafts";
import {
  applyAgentCapabilityUpgrade,
  normalizeModelSourceForSave,
  readDocument,
} from "./documents";

export function isSourceConflictError(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    (error.code === "configuration_source_conflict" || error.status === 409)
  );
}

export function acceptedDraft(
  source: Schema<"ConfigurationSourceView">,
): SourceDraft {
  const raw = source.content ?? null;
  const text =
    source.upgraded_capabilities && raw
      ? applyAgentCapabilityUpgrade(raw, source.upgraded_capabilities)
      : (raw ?? "");
  return {
    content: text,
    base: raw === null ? null : text,
    digest: source.source_digest,
    replacement: false,
  };
}

export function useSourceDocument(
  path: string,
  isNew: boolean,
  backFor: (kind: string) => string,
  localEdits: boolean,
  embedded: boolean,
) {
  const { client } = useTransport();
  const queries = useQueryClient();
  const drafts = useContext(DraftContext);
  const storeVersion = useDraftStoreVersion();
  const navigate = useNavigate();
  const [draft, setDraft] = useState<SourceDraft | null>(
    () => drafts.get(path) ?? null,
  );
  const [localNotice, setLocalNotice] = useState("");
  const [localRejectedDigest, setLocalRejectedDigest] = useState<string | null>(
    null,
  );
  const sharedPublish = getSourcePublishState(drafts, path);
  const setNotice = (nextNotice: string) => {
    setLocalNotice(nextNotice);
    setSourcePublishState(drafts, path, { notice: nextNotice });
  };
  const source = useQuery({
    queryKey: ["source", path],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
          signal,
        }),
      ),
    enabled: !!path && !isNew,
  });
  const isDirty = (
    candidate: SourceDraft | null | undefined,
  ): candidate is SourceDraft => isDraftDirty(candidate, isNew);
  const dirty = isDirty(draft);
  const sharedDraft = drafts.get(path);
  useEffect(() => {
    if (sharedDraft && sharedDraft !== draft) setDraft(sharedDraft);
  }, [sharedDraft, draft, storeVersion]);
  const external =
    !!source.data &&
    (source.data.content_available || !!draft?.replacement) &&
    !!draft?.digest &&
    source.data.source_digest !== draft.digest;
  const kind = String(
    readDocument(draft?.content ?? "")?.get("kind") ??
      source.data?.resource_kind ??
      "",
  );
  const back = backFor(kind);
  const writable = isNew || source.data?.writable;
  const update = (next: SourceDraft, discrete = false) => {
    const current = drafts.get(path);
    // A root file is published as a whole. Never sweep an existing manual draft
    // (including YAML edited on another page) into a switch or picker update.
    next = {
      ...next,
      autoSave: discrete && (!isDirty(current) || !!current.autoSave),
    };
    drafts.set(path, next);
    setDraft(next);
    setNotice("");
  };
  useEffect(() => {
    if (source.data && !draft) {
      const next = acceptedDraft(source.data);
      drafts.set(path, next);
      setDraft(next);
    }
  }, [source.data, draft, drafts, path]);
  useEffect(() => {
    if (!dirty && !localEdits) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty, localEdits]);
  const validate = useMutation({
    mutationFn: (content: string) =>
      result(
        client.POST("/api/configuration/validate", {
          params: { query: { path } },
          body: { content },
        }),
      ),
    onSuccess: () => setNotice("Configuration valid - not saved"),
  });
  function clearFileDrafts() {
    drafts.delete(path);
    if (source.data?.resource_kind === "mcp_server") {
      // Replacement can remove or rename any of the original wrapper entries.
      for (const id of source.data.resource_ids) {
        drafts.delete(mcpConnectionDraftKey(id));
      }
    }
  }
  const acceptPublication = async (
    publication: Schema<"ConfigurationPublication">,
    submitted: string,
  ) => {
    const key = ["source", path];
    const digest = publication.source_digest;
    await queries.cancelQueries({ queryKey: key, exact: true });
    queries.setQueryData<Schema<"ConfigurationSourceView">>(key, (previous) =>
      previous && digest
        ? {
            ...previous,
            source_digest: digest,
            generation_digest:
              publication.generation_digest ?? previous.generation_digest,
            ...(previous.content_available
              ? { content: submitted, upgraded_capabilities: undefined }
              : {}),
          }
        : previous,
    );
    const current = drafts.get(path);
    if (path.startsWith("mcp/")) {
      clearFileDrafts();
      setDraft(null);
    } else if (current) {
      const next: SourceDraft = {
        ...current,
        base: submitted,
        autoSave: !!current.autoSave && current.content !== submitted,
        digest: publication.source_digest,
        replacement: false,
      };
      drafts.set(path, next);
      setDraft(next);
    }
    const savingAcp = readDocument(submitted)?.get("kind") === "acp_agent";
    void queries.invalidateQueries({
      // The new ACP source revision refreshes auth first, then its Settings catalog.
      predicate: ({ queryKey: [kind, context] }) =>
        !savingAcp ||
        (kind !== "acp-auth" &&
          !(kind === "acp-agent-options" && context === "settings")),
    });
  };
  const save = useMutation({
    mutationFn: async ({
      content,
      expectedDigest,
    }: {
      content: string;
      expectedDigest: string | null;
    }) => {
      // The mutation outlives its editor. Keep one pending publication until all
      // queued choices have used the preceding PUT's accepted revision.
      try {
        for (;;) {
          const publication = await result(
            client.PUT("/api/configuration/sources/{relative_path}", {
              params: { path: { relative_path: path } },
              body: expectedDigest
                ? { content, expected_source_digest: expectedDigest }
                : { content },
            }),
          );
          await acceptPublication(publication, content);
          const queued = drafts.get(path);
          if (!queued?.autoSave || !queued.digest || !isDraftDirty(queued))
            return;
          content = queued.content;
          expectedDigest = queued.digest;
        }
      } catch (error) {
        const conflict = isSourceConflictError(error);
        const conflictDigest = conflict ? expectedDigest : null;
        setLocalNotice("");
        setLocalRejectedDigest(conflictDigest);
        setSourcePublishState(drafts, path, {
          pending: false,
          error,
          notice: "",
          rejectedDigest: conflictDigest,
        });
        if (conflict) {
          void queries.invalidateQueries({
            queryKey: ["source", path],
            exact: true,
          });
        }
        throw error;
      }
    },
    onSuccess: () => {
      setLocalNotice("Saved");
      setLocalRejectedDigest(null);
      setSourcePublishState(drafts, path, {
        pending: false,
        error: null,
        notice: "Saved",
        rejectedDigest: null,
      });
      if (isNew)
        navigate(`/settings/source?path=${encodeURIComponent(path)}`, {
          replace: true,
        });
    },
  });
  const remove = useMutation({
    mutationFn: () =>
      result(
        client.DELETE("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
        }),
      ),
    onSuccess: () => {
      clearFileDrafts();
      void queries.invalidateQueries();
      navigate(back);
    },
  });
  const canEdit =
    !!draft &&
    !!writable &&
    (source.data?.content_available || isNew || draft.replacement);
  const saving = sharedPublish?.pending ?? save.isPending;
  const saveError = sharedPublish ? sharedPublish.error : save.error;
  const notice = sharedPublish ? sharedPublish.notice : localNotice;
  const rejectedDigest = sharedPublish
    ? sharedPublish.rejectedDigest
    : localRejectedDigest;
  const pending = saving || validate.isPending || remove.isPending;
  const conflict = external || isSourceConflictError(saveError);
  const latestDigest = source.data?.source_digest ?? null;
  const overwriteDigest =
    !isNew &&
    conflict &&
    !source.isFetching &&
    latestDigest &&
    latestDigest !== draft?.digest &&
    latestDigest !== rejectedDigest
      ? latestDigest
      : null;
  const submit = (
    ready: boolean,
    checkFields: () => boolean,
    options?: { overwrite?: boolean },
  ) => {
    if (!canEdit || pending || !checkFields() || !ready) return;
    if (options?.overwrite && !overwriteDigest) return;
    const current = drafts.get(path);
    if (!isDirty(current)) return;
    const content =
      !path.endsWith(".md") &&
      readDocument(current.content)?.get("kind") === "model"
        ? normalizeModelSourceForSave(current.content)
        : current.content;
    if (content !== current.content) update({ ...current, content });
    const expectedDigest = options?.overwrite
      ? overwriteDigest
      : !isNew && current.digest
        ? current.digest
        : null;
    setLocalNotice("");
    setSourcePublishState(drafts, path, {
      pending: true,
      error: null,
      notice: "",
    });
    save.mutate({ content, expectedDigest });
  };
  const autoSaving =
    embedded &&
    source.data?.resource_kind === "root" &&
    !!draft?.autoSave &&
    !!draft.digest &&
    !isNew &&
    canEdit &&
    !localEdits &&
    !conflict &&
    !saveError &&
    !validate.error;
  useEffect(() => {
    if (
      !autoSaving ||
      !dirty ||
      pending ||
      drafts.get(path) !== draft ||
      getSourcePublishState(drafts, path)?.pending
    )
      return;
    submit(true, () => true);
  }, [autoSaving, dirty, pending, draft, drafts, path]);
  useEffect(() => {
    if (notice !== "Saved") return;
    const timer = window.setTimeout(() => setNotice(""), 2000);
    return () => window.clearTimeout(timer);
  }, [notice, path]);
  const discard = async (reload: boolean) => {
    const saved = reload ? await source.refetch() : null;
    if (saved?.isError) return false;
    validate.reset();
    save.reset();
    setLocalNotice("");
    setLocalRejectedDigest(null);
    clearSourcePublishState(drafts, path);
    if (isNew) {
      drafts.delete(path);
      navigate(back);
    } else {
      const confirmed =
        saved?.data ??
        queries.getQueryData<Schema<"ConfigurationSourceView">>([
          "source",
          path,
        ]);
      if (!confirmed) return false;
      update(acceptedDraft(confirmed));
    }
    return true;
  };
  return {
    draft,
    source,
    canEdit,
    writable,
    dirty,
    external,
    conflict,
    overwriteDigest,
    notice,
    saving,
    autoSaving,
    saveError,
    update,
    validate,
    save,
    submit,
    discard,
    remove,
    pending,
  };
}
