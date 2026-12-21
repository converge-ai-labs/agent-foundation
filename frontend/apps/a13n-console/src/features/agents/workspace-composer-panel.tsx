import { Button, PopoverTitle } from "a13n-ui";
import {
  ArrowsOutSimpleIcon,
  ArrowsInSimpleIcon,
  LinkSimpleIcon,
  PlusIcon,
  SparkleIcon,
  XIcon,
} from "@phosphor-icons/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { useAuth, useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { commandHeaders, data, type Schema } from "../../shared/api";
import { ErrorNotice } from "../../shared/feedback";
import { useIdempotency } from "../../shared/idempotency";
import {
  CONSOLE_SESSION_LABELS,
  conversationKeys,
  conversationQueries,
  invalidateConversation,
  isActiveRun,
  runPath,
} from "../conversations/api";
import { Composer, RunOptions, useRunOptions } from "../conversations/composer";
import { withComposerReference } from "./composer-reference";
import { SessionAuthorsProvider } from "../conversations/message-authors";
import { RunFeedback } from "../conversations/transcript/pending-request";
import {
  SessionStreamProvider,
  useSessionStream,
} from "../conversations/session-stream";
import { AttachmentChip } from "../conversations/transcript/attachment";
import { HistoryTranscript } from "../conversations/transcript/history";
import { RunEntry } from "../conversations/transcript/run-entry";
import { useTranscriptScroll } from "../conversations/transcript/use-transcript-scroll";
import type { ComposerReference } from "./panel-context";
import styles from "./workspace-composer.module.css";

export default function WorkspaceComposerPanel({
  agentId,
  initial,
  initialReference,
  wide,
  onToggleWidth,
  current,
  open,
  onClose,
  onNew,
}: {
  agentId: string;
  initial?: string;
  initialReference?: ComposerReference;
  wide: boolean;
  onToggleWidth: () => void;
  current?: ComposerReference;
  open: boolean;
  onClose: () => void;
  onNew: () => void;
}) {
  const { t } = useTranslation();
  const { workspace, basePath, can } = useWorkspace();
  const client = useClient(),
    cache = useQueryClient(),
    navigate = useNavigate();
  const [threadId, setThreadId] = useState("");
  const [sending, setSending] = useState(false);
  const [reference, setReference] = useState(initialReference);
  const sourceRun = reference?.value.run_id;
  const sourceThread = reference?.value.thread_id;
  const position = useQuery({
    ...conversationQueries(client, workspace.id).runs(
      typeof sourceThread === "string" ? sourceThread : "",
      { anchor: typeof sourceRun === "string" ? sourceRun : undefined },
    ),
    enabled:
      open && typeof sourceThread === "string" && typeof sourceRun === "string",
    select: (page) => page.items.find((item) => item.id === sourceRun)?.number,
  });
  const selectedReference =
    reference && position.data != null
      ? { ...reference, label: `Run #${position.data}` }
      : reference;
  const idempotency = useIdempotency();
  const userId = useAuth().data?.user.value.id;
  const scope = userId ? `${userId}:${workspace.id}:${agentId}` : undefined;
  const options = useRunOptions(scope && `a13n-composer-options:v2:${scope}`);
  useEffect(() => {
    if (!scope) return;
    // Discard full overrides saved by the earlier preview without importing them.
    try {
      localStorage.removeItem(`a13n-composer-options:v1:${scope}`);
    } catch {
      // Browser storage is optional.
    }
  }, [scope]);
  const footer = useRef<HTMLDivElement>(null);
  const threadQuery = useQuery({
    ...conversationQueries(client, workspace.id).thread(threadId),
    enabled: open && !!threadId,
  });
  const thread = threadQuery.data;
  const runId = thread?.current_run_id ?? thread?.last_run_id;
  const run = useQuery({
    ...conversationQueries(client, workspace.id).run(runId ?? ""),
    enabled: open && !!runId,
  });
  const waiting = run.data?.status === "waiting" ? run.data : null;
  const active = isActiveRun(run.data?.status) || !!thread?.current_run_id;
  const canStartRun =
    can("run") &&
    !active &&
    !waiting &&
    !thread?.archived_at &&
    (!threadId || !!run.data);
  const pending =
    thread && !thread.current_run_id && !thread.archived_at && can("run")
      ? waiting?.pending
      : null;
  const feedback =
    waiting && pending && (pending.approvals.length || pending.calls.length) ? (
      <RunFeedback
        key={waiting.id}
        run={waiting}
        pending={pending}
        accepted={resume}
      />
    ) : null;

  function resume(next: Schema["RunView"] | null) {
    if (!thread || !runId) return;
    const keys = conversationKeys(workspace.id);
    if (next) {
      cache.setQueryData<Schema["RunView"]>(keys.run(next.id), (previous) =>
        previous && previous.version > next.version ? previous : next,
      );
      cache.setQueryData<Schema["ThreadView"]>(
        keys.thread(thread.id),
        (previous) =>
          previous?.last_run_id === runId && !previous.current_run_id
            ? { ...previous, current_run_id: next.id }
            : previous,
      );
    }
    void invalidateConversation(cache, workspace.id, {
      threadId: thread.id,
      sessionId: thread.session_id,
      runId: next?.id ?? runId,
    });
  }
  function expand() {
    if (!thread) return;
    onClose();
    navigate(
      runId
        ? runPath(
            basePath,
            {
              session_id: thread.session_id,
              thread_id: thread.id,
              run_id: runId,
            },
            "chat",
          ) + "&follow=latest"
        : `${basePath}/sessions/${thread.session_id}/threads/${thread.id}?view=chat`,
    );
  }
  useEffect(() => {
    if (!open || !footer.current) return;
    const selector =
      footer.current.dataset.answering === "true"
        ? "form :is(input, textarea, button):not(:disabled)"
        : "textarea";
    footer.current.querySelector<HTMLElement>(selector)?.focus();
  }, [open]);
  async function submit(payload: Schema["MessagePayload"]) {
    setSending(true);
    try {
      const input = withComposerReference(payload, selectedReference);
      const api = client.workspace(workspace.id);
      const { agent_revision_id, options: runOptions } = options.build();
      const message = {
        agent_id: agentId,
        agent_revision_id,
        options: runOptions,
        input,
      };
      const session = {
        labels: CONSOLE_SESSION_LABELS,
        origin: { application: "a13n-console", name: "Console" },
      };
      const body = threadId
        ? { ...message, delivery: "next_run" as const }
        : { ...message, session };
      const header = commandHeaders(idempotency.forBody({ threadId, body }));
      const receipt = data(
        threadId
          ? await api.POST("/api/v1/threads/{thread_id}/inbox", {
              params: { path: { thread_id: threadId }, header },
              body,
            })
          : await api.POST("/api/v1/threads", { params: { header }, body }),
      );
      const keys = conversationKeys(workspace.id);
      cache.setQueryData(keys.thread(receipt.thread.id), receipt.thread);
      if (receipt.run)
        cache.setQueryData(keys.run(receipt.run.id), receipt.run);
      setThreadId(receipt.thread.id);
      idempotency.reset();
      options.reset(options.preferences);
      void invalidateConversation(cache, workspace.id, {
        sessionId: receipt.thread.session_id,
        threadId: receipt.thread.id,
        runId: receipt.run?.id,
      });
    } finally {
      setSending(false);
    }
  }
  return (
    <>
      <header className={styles.header}>
        <SparkleIcon weight="duotone" size={20} className={styles.mark} />
        <h2>{t("Composer")}</h2>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={t("New session")}
          disabled={sending}
          onClick={onNew}
        >
          <PlusIcon />
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={t(
            thread
              ? "Open conversation"
              : wide
                ? "Restore side panel"
                : "Expand Composer",
          )}
          className={!thread ? "max-lg:hidden" : undefined}
          disabled={sending}
          onClick={thread ? expand : onToggleWidth}
        >
          {wide && !thread ? <ArrowsInSimpleIcon /> : <ArrowsOutSimpleIcon />}
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={t("Close")}
          onClick={onClose}
        >
          <XIcon />
        </Button>
      </header>
      {thread ? (
        <div className={styles.stage} data-session-stage>
          {open && (
            <SessionStreamProvider
              key={thread.id}
              sessionId={thread.session_id}
            >
              <SessionAuthorsProvider sessionId={thread.session_id}>
                <PanelTranscript runId={runId} thread={thread} />
              </SessionAuthorsProvider>
            </SessionStreamProvider>
          )}
        </div>
      ) : (
        <div className={styles.empty}>
          <SparkleIcon size={28} weight="duotone" className={styles.mark} />
          <p>{t("Ask about this page or make a change in your workspace.")}</p>
        </div>
      )}
      <div className={styles.footer} ref={footer} data-answering={!!feedback}>
        <ErrorNotice error={threadQuery.error ?? run.error} />
        {feedback}
        {waiting && !feedback && (
          <Button className="mb-2" variant="outline" size="sm" onClick={expand}>
            {t("Continue in the full conversation")}
          </Button>
        )}
        <div hidden={!!feedback}>
          <Composer
            initial={
              initial
                ? { content: [{ type: "text", text: initial }] }
                : undefined
            }
            agentName="Composer"
            submit={submit}
            options={
              canStartRun && (
                <RunOptions
                  options={options}
                  agentId={agentId}
                  showAgent={false}
                  newThread={false}
                />
              )
            }
            submitDisabled={!canStartRun}
            reference={
              <div className={styles.references}>
                {selectedReference && (
                  <AttachmentChip
                    label={selectedReference.label}
                    previewLabel={t("Preview {{name}}", {
                      name: selectedReference.label,
                    })}
                    previewContent={
                      <>
                        <PopoverTitle className="text-sm">
                          {t("Reference sent with your message")}
                        </PopoverTitle>
                        <pre className="mt-2 max-h-[min(45dvh,20rem)] overflow-auto whitespace-pre-wrap text-xs leading-relaxed [overflow-wrap:anywhere]">
                          {JSON.stringify(selectedReference, null, 2)}
                        </pre>
                      </>
                    }
                    icon={<LinkSimpleIcon size={13} />}
                    actions={
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-xs"
                        aria-label={t("Remove reference")}
                        onClick={() => setReference(undefined)}
                      >
                        <XIcon />
                      </Button>
                    }
                  />
                )}
                {current &&
                  JSON.stringify(current.value) !==
                    JSON.stringify(reference?.value) && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="xs"
                      onClick={() => setReference(current)}
                    >
                      <LinkSimpleIcon />
                      {t("Reference current page")}
                    </Button>
                  )}
              </div>
            }
          />
        </div>
      </div>
    </>
  );
}

function PanelTranscript({
  runId,
  thread,
}: {
  runId?: string | null;
  thread: Schema["ThreadView"];
}) {
  const content = useRef<HTMLDivElement>(null);
  const scroll = useTranscriptScroll(content);
  const stream = useSessionStream();
  const { t } = useTranslation();
  // Keep turns seen during this conversation on screen as each successor arrives.
  const [turns, setTurns] = useState<string[]>([]);
  const visible = runId && !turns.includes(runId) ? [...turns, runId] : turns;
  if (turns !== visible) setTurns(visible);
  return (
    <div className={styles.turns} ref={content}>
      <ErrorNotice error={stream?.error} retry={stream?.reconnect} />
      {visible[0] && (
        <HistoryTranscript
          runId={visible[0]}
          thread={thread}
          level="chat"
          preservePosition={scroll.preservePosition}
          jumpToDock={scroll.jumpToLatest}
        />
      )}
      {visible.map((id) => (
        <RunEntry
          key={id}
          runId={id}
          thread={thread}
          level="chat"
          preservePosition={scroll.preservePosition}
          jumpToDock={scroll.jumpToLatest}
        />
      ))}
      {scroll.showJump && (
        <Button size="sm" variant="ghost" onClick={scroll.jumpToLatest}>
          {t("Jump to latest")}
        </Button>
      )}
    </div>
  );
}
