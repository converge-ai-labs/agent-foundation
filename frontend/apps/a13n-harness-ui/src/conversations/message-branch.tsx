import {
  createContext,
  useContext,
  useCallback,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { Button } from "a13n-ui";
import { GitBranch, PencilSimple } from "@phosphor-icons/react";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { ComposerDrafts } from "./composer";
import { ThreadDraft } from "./draft";
import type { OrderedInputPart } from "./inline-attachments";
import { previewInput, type LocalInput } from "./local-input";
import {
  MessageEditEditor,
  type InlineEdit,
  type SubmitMessageEdit,
} from "./message-edit";
import { refreshThreadLists } from "./queries";
import {
  hasSkillTrigger,
  loadThreadSkills,
  skillReferences,
} from "./skill-references";

type EditLoad = { anchor: string; status: "loading" | "error" };

export type BranchActions = {
  active: boolean;
  pending: boolean;
  blocked: boolean;
  points?: Record<string, Schema<"BranchPoint">>;
  editSource?: string;
  create: (key: string) => Promise<void>;
  edit: SubmitMessageEdit;
  editor?: {
    draft: InlineEdit | null;
    setDraft: (draft: InlineEdit | null) => void;
    load: EditLoad | null;
    loadDraft: (
      anchor: string,
      read: () => Promise<InlineEdit | null>,
    ) => Promise<void>;
    cancelLoad: (anchor?: string) => void;
    register: (anchor: string) => () => void;
  };
};
export const MessageBranches = createContext<BranchActions | undefined>(
  undefined,
);

export function MessageBranchProvider({
  thread,
  continuation,
  active,
  receipt,
  runId,
  draft,
  blocked,
  enabled,
  acpCommands,
  onEditPending,
  onRewound,
  children,
}: {
  thread: string;
  continuation?: string | null;
  active: boolean;
  receipt?: string | null;
  runId?: string | null;
  enabled: boolean;
  blocked: boolean;
  draft: ThreadDraft;
  acpCommands?: Schema<"AcpCommand">[];
  onEditPending: (pending: boolean) => void;
  onRewound: (
    value: Schema<"MessageEditReceipt">,
    input: LocalInput,
    target: InlineEdit,
  ) => void;
  children: ReactNode;
}) {
  const transport = useTransport();
  const queries = useQueryClient();
  const navigate = useNavigate();
  const drafts = useContext(ComposerDrafts);
  const sending = useRef(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>();
  const [editDraft, setEditDraft] = useState<InlineEdit | null>(null);
  const editRequest = useRef<EditLoad | null>(null);
  const [editLoad, setEditLoad] = useState<EditLoad | null>(null);
  const cancelLoad = useCallback((anchor?: string) => {
    if (
      !editRequest.current ||
      (anchor && editRequest.current.anchor !== anchor)
    )
      return;
    editRequest.current = null;
    setEditLoad(null);
  }, []);
  const updateDraft = useCallback(
    (next: InlineEdit | null) => {
      cancelLoad();
      setEditDraft(next);
    },
    [cancelLoad],
  );
  const loadDraft = useCallback(
    async (anchor: string, read: () => Promise<InlineEdit | null>) => {
      const request: EditLoad = { anchor, status: "loading" };
      editRequest.current = request;
      setEditLoad(request);
      try {
        const next = await read();
        // The content query is shared with copy and preview. Cancel the edit
        // intent, not the shared read, when another action takes ownership.
        if (editRequest.current === request) updateDraft(next);
      } catch {
        if (editRequest.current === request) {
          const failed: EditLoad = { anchor, status: "error" };
          editRequest.current = failed;
          setEditLoad(failed);
        }
      }
    },
    [updateDraft],
  );
  const [editAnchor, setEditAnchor] = useState<string | null>(null);
  const register = useCallback((anchor: string) => {
    setEditAnchor(anchor);
    return () =>
      setEditAnchor((current) => (current === anchor ? null : current));
  }, []);
  const points = useQuery({
    queryKey: [
      "thread",
      thread,
      "branch-points",
      receipt ? `${receipt}:${runId ?? ""}` : continuation,
    ],
    enabled: enabled && (!!continuation || !!receipt),
    staleTime: Infinity,
    queryFn: ({ signal }) =>
      result(
        transport.client.GET("/api/threads/{thread_id}/branch-points", {
          params: { path: { thread_id: thread } },
          signal,
        }),
      ),
  });
  const create = useCallback(
    async (key: string) => {
      if (sending.current || !points.data) return;
      sending.current = true;
      setPending(true);
      setError(undefined);
      try {
        const copy = await result(
          transport.client.POST("/api/threads/{thread_id}/branch", {
            params: { path: { thread_id: thread } },
            body: {
              turn_key: key,
              expected_continuation_id: points.data.source,
              side: "after",
            },
          }),
        );
        const target = new ThreadDraft();
        drafts.set(copy.thread_id, target);
        void refreshThreadLists(queries);
        navigate(`/threads/${copy.thread_id}`);
      } catch (failure) {
        setError(failure);
      } finally {
        sending.current = false;
        setPending(false);
      }
    },
    [drafts, navigate, points.data, queries, thread, transport],
  );
  const edit = useCallback(
    async (
      target: InlineEdit,
      parts: OrderedInputPart[],
      attachments: Map<string, Schema<"ThreadAttachment">>,
    ) => {
      if (sending.current || blocked) return;
      sending.current = true;
      setPending(true);
      onEditPending(true);
      const id = `input_${crypto.randomUUID().replaceAll("-", "")}`;
      try {
        const excludedSlashNames = new Set(
          acpCommands?.map((item) => item.name),
        );
        const catalog = hasSkillTrigger(parts, excludedSlashNames)
          ? await loadThreadSkills(transport, thread)
          : undefined;
        const replacement = await result(
          transport.client.POST("/api/threads/{thread_id}/edit-message", {
            params: { path: { thread_id: thread } },
            body: {
              selection: target.selection,
              parts,
              source_id: id,
              skill_references: skillReferences(parts, catalog, {
                excludedSlashNames,
              }),
            },
          }),
        );
        onRewound(
          replacement,
          {
            id,
            action: "send",
            state: "accepted",
            parts: previewInput(
              id,
              parts,
              attachments,
              catalog,
              excludedSlashNames,
            ),
          },
          target,
        );
      } finally {
        sending.current = false;
        setPending(false);
        onEditPending(false);
      }
    },
    [acpCommands, blocked, onEditPending, onRewound, thread, transport],
  );
  const value = useMemo<BranchActions | undefined>(
    () =>
      enabled
        ? {
            active,
            blocked,
            pending,
            points: points.data?.points,
            editSource: points.data?.edit_source,
            create,
            edit,
            editor: {
              draft: editDraft,
              setDraft: updateDraft,
              load: editLoad,
              loadDraft,
              cancelLoad,
              register,
            },
          }
        : undefined,
    [
      enabled,
      active,
      blocked,
      pending,
      points.data,
      create,
      edit,
      editDraft,
      updateDraft,
      editLoad,
      loadDraft,
      cancelLoad,
      register,
    ],
  );
  return (
    <MessageBranches value={value}>
      {children}
      {editDraft && !editAnchor && (
        <MessageEditEditor
          draft={editDraft}
          setDraft={updateDraft}
          active={active}
          blocked
          pending={pending}
          submit={edit}
        />
      )}
      <ErrorNotice error={enabled && (error ?? points.error)} />
    </MessageBranches>
  );
}

export function MessageActionButton({
  kind,
  disabled,
  onClick,
}: {
  kind: "branch" | "edit";
  disabled: boolean;
  onClick: () => void;
}) {
  const { t } = useTranslation();
  const label = kind === "branch" ? t("Branch in new chat") : t("Edit message");
  if (disabled) return null;
  const Icon = kind === "branch" ? GitBranch : PencilSimple;
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon-sm"
      title={label}
      aria-label={label}
      onClick={onClick}
    >
      <Icon aria-hidden="true" />
    </Button>
  );
}
