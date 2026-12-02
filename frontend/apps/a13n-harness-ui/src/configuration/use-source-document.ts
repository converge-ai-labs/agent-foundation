import { useContext, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import { DraftContext, type SourceDraft } from "./drafts";
import {
  applyAgentCapabilityUpgrade,
  normalizeModelSourceForSave,
  readDocument,
} from "./documents";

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
) {
  const { client } = useTransport();
  const queries = useQueryClient();
  const drafts = useContext(DraftContext);
  const navigate = useNavigate();
  const [draft, setDraft] = useState<SourceDraft | null>(
    () => drafts.get(path) ?? null,
  );
  const [notice, setNotice] = useState("");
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
  // Hidden MCP connections have an empty placeholder with no editable base.
  // Only an explicit replacement turns that placeholder into a source draft.
  const isDirty = (
    candidate: SourceDraft | null | undefined,
  ): candidate is SourceDraft =>
    !!candidate &&
    (isNew || candidate.replacement || candidate.base !== null) &&
    candidate.content !== candidate.base;
  const dirty = isDirty(draft);
  const sharedDraft = drafts.get(path);
  useEffect(() => {
    // Quick actions can publish this source while its clean editor stays mounted.
    if (!dirty && sharedDraft && sharedDraft !== draft) setDraft(sharedDraft);
  }, [dirty, sharedDraft, draft]);
  const external =
    !!source.data &&
    !!draft?.digest &&
    source.data.source_digest !== draft.digest;
  const kind = String(
    readDocument(draft?.content ?? "")?.get("kind") ??
      source.data?.resource_kind ??
      "",
  );
  const back = backFor(kind);
  const writable = isNew || source.data?.writable;
  const update = (next: SourceDraft) => {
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
  const save = useMutation({
    mutationFn: (content: string) =>
      result(
        client.PUT("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
          body: { content },
        }),
      ),
    onSuccess: async (publication, submitted) => {
      const key = ["source", path];
      const digest = publication.source_digest;
      await queries.cancelQueries({ queryKey: key, exact: true });
      queries.setQueryData<Schema<"ConfigurationSourceView">>(
        key,
        (previous) =>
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
      const current = drafts.get(path)!;
      update({
        ...current,
        base: submitted,
        digest: publication.source_digest,
        replacement: false,
      });
      setNotice("Saved");
      const savingAcp = readDocument(submitted)?.get("kind") === "acp_agent";
      void queries.invalidateQueries({
        // The new ACP source revision refreshes auth first, then its Settings catalog.
        predicate: ({ queryKey: [kind, context] }) =>
          !savingAcp ||
          (kind !== "acp-auth" &&
            !(kind === "acp-agent-options" && context === "settings")),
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
      drafts.delete(path);
      void queries.invalidateQueries();
      navigate(back);
    },
  });
  const canEdit =
    !!draft &&
    !!writable &&
    (source.data?.content_available || isNew || draft.replacement);
  const pending = save.isPending || validate.isPending || remove.isPending;
  const submit = (ready: boolean, checkFields: () => boolean) => {
    if (!canEdit || pending || !checkFields() || !ready) return;
    const draft = drafts.get(path);
    if (!isDirty(draft)) return;
    const content =
      readDocument(draft.content)?.get("kind") === "model"
        ? normalizeModelSourceForSave(draft.content)
        : draft.content;
    if (content !== draft.content) update({ ...draft, content });
    save.mutate(content);
  };
  const discard = async (reload: boolean) => {
    const saved = reload ? await source.refetch() : null;
    if (saved?.isError) return false;
    validate.reset();
    save.reset();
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
    notice,
    update,
    validate,
    save,
    submit,
    discard,
    remove,
    pending,
  };
}
