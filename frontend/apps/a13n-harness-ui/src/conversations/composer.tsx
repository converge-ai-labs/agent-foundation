import { refreshSubmission } from "./refresh";
import { OpenSideQuestion, sideCommand } from "./side";
import { AppComposerActions } from "../app-plugins/composer-actions";
import {
  pageVisible as isPageVisible,
  usePageVisible,
} from "../page-lifecycle";
import { Link } from "react-router";
import { browserSubmissionHeaders } from "../shell/notification-browser";
import { useInputPrediction } from "./input-prediction";
import { Dictation } from "./dictation";
import type { DictationTarget } from "./dictation-context";
import { useTranslation } from "../i18n";
import { errorMessage } from "../i18n/error-message";
import { composerMessage, stopMessage } from "./composer-messages";
import {
  useContext,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
  type Ref,
} from "react";
import { modelControlRequest } from "./model-controls";
import { useAppContextSelection } from "../mcp-apps/context-selection";
import { AppContextPendingError } from "../mcp-apps/app-session";
import { useMutation, useQueries, useQueryClient } from "@tanstack/react-query";
import { Button, Switch, Tooltip, TooltipPopup, TooltipTrigger } from "a13n-ui";
import {
  Plus,
  ArrowUp,
  Stop,
  X,
  Target,
  GitBranch,
  CircleNotch,
} from "@phosphor-icons/react";
import type { EditorView } from "@codemirror/view";
import * as Y from "yjs";
import {
  getClipboardFile,
  maxComposerAttachmentBytes,
  maxComposerAttachments,
  maxComposerFileBytes,
  type ComposerClipboard,
} from "./composer-clipboard";
import {
  attachmentCollectionPath,
  attachmentPath,
  isNewDraftId,
} from "./attachment-path";
import {
  localComposerCommands,
  localCommandPrefix,
  type LocalCommandName,
} from "./composer-commands";
import {
  attachmentSelections,
  attachmentToken,
  inlinePattern,
  isReadyAttachment,
  type OrderedInputPart,
} from "./inline-attachments";
import { AttachmentImagePreview, RetainedImagePreview } from "./image-preview";
import {
  AttachmentPreviewSheet,
  attachmentTargetIdentity,
  type AttachmentPreviewTarget,
} from "./attachment-preview";
import { isInlineImageAttachment } from "./attachment-preview-policy";
import { TransportContext, useTransport } from "../transport/context";
import {
  ApiError,
  result,
  type Schema,
  type Transport,
} from "../transport/client";
import type { Profile } from "../shell/presence";
import { useConnectivity } from "../shell/connection";
import { SubmissionOfflineError } from "../transport/connectivity";
import { ConfirmAction } from "../shell/confirm-action";
import { ThreadDraft, values, type DraftCapture } from "./draft";
import { AnnotationChip } from "./annotation-chip";
import { withReplyAnnotations } from "./reply-quote";
import { useComposerSendShortcut } from "./send-shortcut";
import {
  ComposerEditor,
  insertComposerText,
  isComposerEditorForDoc,
  replaceComposerText,
} from "./composer-editor";
import { CoordinatorIcon } from "./coordinator-icon";
import { useCoordinatorMutation } from "./coordinator-settings";
import { promptSubmitted } from "../app-plugins/host-events";
import { ClearContext } from "./clear-context";
import { TaskOptions } from "./task-options";
import { useStopOperation } from "./stop-operation";
import {
  hasSkillTrigger,
  loadSkillsWithRetry,
  loadThreadSkills,
  skillReferences,
  isSkillCatalogPreparing,
  type LoadSkills,
} from "./skill-references";
import styles from "./conversation.module.css";
import { useTrackUnsent } from "./unsent";
import { previewInput, type LocalInput } from "./local-input";
import {
  submitDraft,
  type SubmissionAttempt,
  type SubmissionPreparation,
  type SubmitDraftOptions,
} from "./submit-draft";
import { ComposerDrafts } from "./composer-drafts";
export { ComposerDrafts, submitDraft };
export function useDraft(
  threadId: string,
  view: "all" | "history" | "composer" = "all",
) {
  const drafts = useContext(ComposerDrafts);
  const shareId = useContext(TransportContext)?.shareId;
  let draft = drafts.get(threadId);
  if (!draft) {
    draft = new ThreadDraft();
    drafts.set(threadId, draft);
  }
  draft.bindAnnotations(threadId, shareId);
  useSyncExternalStore<unknown>(
    draft.subscribe,
    view === "history"
      ? draft.getHistorySnapshot
      : view === "composer"
        ? draft.getComposerSnapshot
        : draft.getSnapshot,
  );
  useTrackUnsent(threadId, draft, !isNewDraftId(threadId));
  return draft;
}

function SyncStatus({ draft }: { draft: ThreadDraft }) {
  const { t } = useTranslation();
  const visible = usePageVisible();
  const synchronized = useSyncExternalStore(
    draft.subscribe,
    () => draft.synchronized,
  );
  const [delayed, setDelayed] = useState(false);
  useEffect(() => {
    setDelayed(false);
    if (synchronized || !visible) return;
    const timer = setTimeout(() => setDelayed(true), 700);
    return () => clearTimeout(timer);
  }, [synchronized, visible]);
  if (!delayed || synchronized || !visible) return null;
  return (
    <span
      role="status"
      aria-label={t("Syncing edits…")}
      title={t("Syncing edits…")}
    >
      <CircleNotch className={styles.threadRunning} aria-hidden="true" />
    </span>
  );
}

export function waitForSynchronization(
  draft: ThreadDraft,
  signal: AbortSignal,
  preThread = false,
) {
  signal.throwIfAborted();
  if (preThread && draft.convertedThreadId)
    return Promise.reject(new Error("This draft has already been sent."));
  if (draft.synchronized) return Promise.resolve();
  return new Promise<void>((resolve, reject) => {
    const finish = (error?: Error) => {
      clearTimeout(timer);
      unsubscribe();
      signal.removeEventListener("abort", abort);
      if (error) reject(error);
      else resolve();
    };
    const abort = () =>
      finish(new Error("Cancelled. Your input is still saved here."));
    const unsubscribe = draft.subscribe(() => {
      if (preThread && draft.convertedThreadId)
        finish(new Error("This draft has already been sent."));
      else if (draft.synchronized) finish();
      else if (draft.error || draft.replacement)
        finish(
          new Error(
            draft.error ||
              "The shared draft changed. Review your input before sending.",
          ),
        );
    });
    const timer = setTimeout(
      () =>
        finish(
          new Error(
            "Couldn't sync. Your input is saved here. Send again when connected.",
          ),
        ),
      15000,
    );
    signal.addEventListener("abort", abort, { once: true });
  });
}

export function submitContinuation(
  draft: ThreadDraft,
  transport: Transport,
  threadId: string,
  {
    prepare,
    captureAppContext,
  }: Pick<SubmitDraftOptions, "prepare" | "captureAppContext"> = {},
) {
  return submitDraft(draft, transport, threadId, "send", {
    loadSkills: () => loadThreadSkills(transport, threadId),
    preset: "Continue completing the previous task.",
    prepare: async (attempt) => {
      await prepare?.(attempt);
      if (!draft.synchronized)
        await waitForSynchronization(draft, attempt.signal);
    },
    captureAppContext,
  });
}

export type ComposerOwner = {
  title: string;
  to?: string;
  onRemove?: () => void;
  locked?: boolean;
};

function ComposerIdentity({
  owner,
  coordinatorActive = false,
  disabled = false,
}: {
  owner?: ComposerOwner;
  coordinatorActive?: boolean;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  if (owner) {
    const label = t("Managed by {{name}}", { name: owner.title });
    const text = t("Managed by - {{name}}", { name: owner.title });
    if (owner.to && !owner.onRemove)
      return (
        <Link
          to={owner.to}
          className={styles.workerIdentity}
          aria-label={label}
          title={label}
        >
          <CoordinatorIcon size={16} />
          <span>{text}</span>
        </Link>
      );
    return (
      <span className={styles.workerIdentity} title={label}>
        <CoordinatorIcon size={16} />
        <span>{text}</span>
        {owner.onRemove && (
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t("Remove Coordinator assignment")}
            title={t("Create an independent chat instead")}
            disabled={disabled}
            onClick={owner.onRemove}
          >
            <X aria-hidden />
          </Button>
        )}
      </span>
    );
  }
  if (coordinatorActive)
    return (
      <span
        className={styles.coordinatorIdentity}
        title={t("This chat is a coordinator. This can't be undone.")}
      >
        <CoordinatorIcon size={16} /> <span>{t("Coordinator")}</span>
      </span>
    );
  return null;
}

export function ReadOnlyComposer({
  notice,
  feedback,
  owner,
  coordinatorActive = false,
  controls,
  renderHeader,
}: {
  notice: string;
  feedback?: ReactNode;
  owner?: ComposerOwner;
  coordinatorActive?: boolean;
  controls?: ReactNode;
  renderHeader?: (identity: ReactNode) => ReactNode;
}) {
  const { t } = useTranslation();
  const identity =
    owner || coordinatorActive ? (
      <ComposerIdentity owner={owner} coordinatorActive={coordinatorActive} />
    ) : null;
  return (
    <section
      className={styles.composer}
      data-harness-region="composer"
      aria-label={t("Message composer")}
    >
      <div className={styles.composerFeedback}>{feedback}</div>
      <div className={styles.composerBody}>
        {renderHeader
          ? renderHeader(identity)
          : identity && <div className={styles.composerHeader}>{identity}</div>}
        <div className={styles.composerInput} data-readonly="true">
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className={styles.attachButton}
            aria-label={t("Attach files")}
            disabled
          >
            <Plus />
          </Button>
          <p className={styles.readOnlyInput}>{notice}</p>
          <div className={styles.composerActions}>
            <div className={styles.composerChoices}>{controls}</div>
          </div>
          <Button
            type="button"
            size="icon"
            className={styles.sendButton}
            aria-label={t("Send")}
            disabled
          >
            <ArrowUp />
          </Button>
        </div>
      </div>
    </section>
  );
}

export type ComposerBlockAction = {
  label: string;
  onClick?: () => void;
  to?: string;
  loading?: boolean;
};

export type ComposerBlock = {
  kind: "loading" | "action_required" | "error";
  message: string;
  detail?: string;
  action?: ComposerBlockAction;
  secondaryAction?: ComposerBlockAction;
  showWhenEmpty?: boolean;
  coveredByFeedback?: boolean;
};

type PromptRecovery = {
  parts: OrderedInputPart[];
  append: boolean;
  stillCurrent: () => boolean;
};
export type RestorePendingPrompt = (recovery: PromptRecovery) => Promise<void>;

export function Composer({
  referenceAdded = 0,
  autoFocus = false,
  local = false,
  textOnly = false,
  preThread = local,
  externalAgent = false,
  worktreeAvailable = false,
  waitingGoal = false,
  activeGoal = false,
  cancellingGoal = false,
  onCancelGoal,
  onInspectGoal,
  acpCommands,
  skillDefaults,
  skillCoordinator,
  materializeDraft,
  prepareDirectThread,
  prepareThread,
  queuedInput,
  coordinator,
  onCoordinatorChange,
  owner,
  onPreparing,
  onSubmitted,
  onReviewOutcome,
  controls,
  leadingControls,
  connections,
  secondaryAction,
  renderHeader,
  threadId,
  activity,
  runBlock,
  editingMessage = false,
  restorePendingRef,
  dictation,
  canClearContext = false,
  continuationId,
  predictionEnabled = false,
  feedback,
  feedbackError,
  suppressConnectionNotice = false,
  profile,
  unauthorized,
  reconcile,
}: {
  threadId: string;
  activity: Schema<"RootActivityView">;
  runBlock?: ComposerBlock | null;
  editingMessage?: boolean;
  restorePendingRef?: Ref<RestorePendingPrompt | undefined>;
  dictation?: DictationTarget;
  canClearContext?: boolean;
  continuationId?: string | null;
  predictionEnabled?: boolean;
  feedback?: ReactNode;
  feedbackError?: unknown;
  suppressConnectionNotice?: boolean;
  profile: Profile;
  unauthorized: () => void;
  reconcile: () => void;
  referenceAdded?: number;
  autoFocus?: boolean;
  local?: boolean;
  textOnly?: boolean;
  preThread?: boolean;
  externalAgent?: boolean;
  worktreeAvailable?: boolean;
  waitingGoal?: boolean;
  activeGoal?: boolean;
  cancellingGoal?: boolean;
  onCancelGoal?: () => void;
  onInspectGoal?: () => void;
  acpCommands?: Schema<"AcpCommand">[];
  skillDefaults?: Schema<"NewThreadDefaults">;
  skillCoordinator?: { id: string; configurationVersion?: number };
  materializeDraft?: () => Promise<void>;
  prepareDirectThread?: (
    options: Pick<SubmissionPreparation, "signal" | "captureInput"> & {
      coordinator: boolean;
      hasAttachments: boolean;
    },
  ) => Promise<{ threadId: string; skipSubmit: boolean }> | undefined;
  prepareThread?: (
    options: Pick<SubmissionPreparation, "signal" | "sourceId"> & {
      coordinator: boolean;
    },
  ) => Promise<{ threadId: string; skipSubmit: boolean }>;
  onCoordinatorChange?: (enabled: boolean) => void;
  queuedInput?: { pending: boolean; locked: boolean; submit: () => void };
  coordinator?: {
    active: boolean;
    available: boolean;
    unavailableReason?: "no_project" | "pending_requests";
    locked?: boolean;
    defaultEnabled?: boolean;
  };
  owner?: ComposerOwner;
  onPreparing?: (preparing: boolean) => void;
  onSubmitted?: (threadId?: string) => void | Promise<void>;
  onReviewOutcome?: () => void;
  controls?: () => ReactNode;
  leadingControls?: ReactNode;
  connections?: ReactNode;
  secondaryAction?: ReactNode;
  renderHeader?: (identity: ReactNode) => ReactNode;
}) {
  const canRun = !runBlock;
  const { t } = useTranslation();
  const sendShortcut = useComposerSendShortcut();
  const openSideQuestion = useContext(OpenSideQuestion);
  const sidePending = useRef(false);
  const draft = useDraft(threadId, "composer");
  const localRef = useRef(local);
  localRef.current = local;
  const [dictating, setDictating] = useState(false);
  const {
    canSubmit,
    canSubmitNow,
    recoveryEpoch,
    owns,
    notice: connectionNotice,
  } = useConnectivity();
  const disconnected = !canSubmit;
  const appContexts = useAppContextSelection();
  const promotion = useCoordinatorMutation({ thread_id: threadId });
  const [preparing, setPreparing] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [slashClear, setSlashClear] = useState<string>();
  const commandIntent = useRef<{ owner: string | null; peer: string | null }>({
    owner: null,
    peer: null,
  });
  const [contextCleared, setContextCleared] = useState(false);
  const preparation = useRef<SubmissionAttempt | null>(null);
  const pendingUploads = useRef(new Map<string, Promise<void>>());
  const composing = useRef(false);
  const composerBusy = useRef(false);
  composerBusy.current = preparing || editingMessage || !!queuedInput?.pending;
  useEffect(() => () => preparation.current?.abort(), [threadId]);
  useEffect(() => {
    if (disconnected) preparation.current?.abort(new SubmissionOfflineError());
  }, [disconnected]);
  const transport = useTransport();
  const queries = useQueryClient();
  const coordinatorStatus = useMutation({
    mutationFn: () =>
      result(
        transport.client.GET("/api/threads/{thread_id}", {
          params: { path: { thread_id: threadId } },
        }),
      ),
    onSuccess: (detail) => {
      queries.setQueryData(["thread", threadId, "detail"], detail);
      draft.coordinatorUncertain = false;
      draft.notify();
    },
    retry: false,
  });
  const checkCoordinator = coordinatorStatus.mutate;
  const coordinatorUncertain = draft.coordinatorUncertain;
  useEffect(() => {
    if (canSubmit && coordinatorUncertain && !preparing) checkCoordinator();
  }, [
    canSubmit,
    coordinatorUncertain,
    preparing,
    recoveryEpoch,
    checkCoordinator,
  ]);
  const coordinatorActive =
    coordinator?.active ||
    promotion.data?.role === "coordinator" ||
    coordinatorStatus.data?.thread.role === "coordinator";
  const coordinatorRequested =
    draft.coordinator ?? coordinator?.defaultEnabled ?? false;
  const taskOptionsTrigger = useRef<HTMLButtonElement>(null);
  const coordinatorBlocked =
    draft.coordinatorUncertain ||
    (!owner &&
      coordinatorRequested &&
      !coordinatorActive &&
      !coordinator?.available);
  const connection = useRef<ReturnType<ThreadDraft["connect"]> | null>(null);
  const editorPresence = useRef<{
    draft: ThreadDraft;
    value: Schema<"DraftPresence">;
  } | null>(null);
  const upload = useRef<HTMLInputElement>(null);
  const editor = useRef<EditorView | null>(null);
  const appEditor = useRef<
    (
      source: ThreadDraft,
      doc: ThreadDraft["doc"],
      access: typeof transport,
    ) => EditorView | null
  >(() => null);

  const importing = useRef<AbortController | null>(null);
  const inputLocked = useRef(false);
  inputLocked.current =
    editingMessage || !!queuedInput?.locked || !!queuedInput?.pending;
  useEffect(
    () => () => importing.current?.abort(),
    [threadId, draft.doc, transport],
  );
  const sendButton = useRef<HTMLButtonElement>(null);
  const restoreEditorFocus = useRef(false);
  useEffect(() => {
    if (preparing || !restoreEditorFocus.current) return;
    restoreEditorFocus.current = false;
    // Inert preparation can blur the editor. Restore only our own focus, never
    // steal it from another field or a page the user opened while waiting.
    if (
      document.activeElement === document.body ||
      document.activeElement === sendButton.current
    )
      editor.current?.focus();
  }, [preparing]);
  useEffect(() => {
    if (!referenceAdded) return;
    const frame = requestAnimationFrame(() => {
      const view = editor.current;
      if (!view) return;
      view.dispatch({
        selection: { anchor: view.state.doc.length },
        scrollIntoView: true,
      });
      view.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [referenceAdded]);
  const [skillLoadError, setSkillLoadError] = useState<string | null>(null);
  const skillNotice =
    skillLoadError === null
      ? null
      : skillLoadError
        ? t("Could not load skills: {{message}}", { message: skillLoadError })
        : t("Could not load skills. Type $ again to retry.");
  const selections = attachmentSelections(draft.doc);
  const [notice, setNotice] = useState<
    | { message: string; values?: Record<string, string>; raw?: boolean }
    | { attachmentKey: string; failure: unknown }
  >({ message: "" });
  let error = "";
  if ("message" in notice) {
    error = notice.raw
      ? notice.message
      : composerMessage(notice.message, t, notice.values);
  } else if (
    selections.some(
      ({ key, id }) => key === notice.attachmentKey && id === "failed",
    )
  ) {
    error =
      notice.failure instanceof Error
        ? errorMessage(notice.failure, t)
        : t("Upload failed. Retry or remove the attachment.");
  }
  const setError = (
    message: string,
    values?: Record<string, string>,
    raw = false,
  ) => setNotice({ message, values, raw });
  const previewCoordinator =
    !coordinatorActive &&
    !owner &&
    coordinatorRequested &&
    !!coordinator?.available;
  const skillContext = JSON.stringify([
    threadId,
    preThread,
    externalAgent,
    skillDefaults,
    skillCoordinator,
    activity.receipt_id,
    coordinatorActive || previewCoordinator,
  ]);
  const loadSkills: LoadSkills = () =>
    queries.fetchQuery({
      queryKey: ["thread", threadId, "skills", skillContext],
      queryFn: ({ signal }) =>
        preThread
          ? result(
              transport.client.POST("/api/threads/skills-preview", {
                ...(skillCoordinator
                  ? {
                      params: {
                        query: { coordinator_thread_id: skillCoordinator.id },
                      },
                    }
                  : previewCoordinator
                    ? { params: { query: { coordinator: true } } }
                    : {}),
                body: skillDefaults ?? {},
                signal,
              }),
            )
          : loadThreadSkills(
              transport,
              threadId,
              undefined,
              signal,
              previewCoordinator,
            ),
      staleTime: 10000,
    });
  const [imagePreview, setImagePreview] = useState<
    | { kind: "retained"; attachment: Schema<"ThreadAttachment"> }
    | { kind: "local"; file: File }
    | null
  >(null);
  const [drawerPreview, setDrawerPreview] =
    useState<AttachmentPreviewTarget | null>(null);
  const uploading = selections.some(
    ({ key, id }) =>
      id === "pending" && draft.uploads.get(key)?.status !== "staged",
  );
  const attachments = useQueries({
    queries: selections.map(({ id }) => ({
      enabled: (!local || !!queuedInput) && isReadyAttachment(id),
      queryKey: ["thread", threadId, "attachment", id],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        isNewDraftId(threadId)
          ? result(
              transport.client.GET(
                "/api/new-drafts/{draft_id}/attachments/{attachment_id}/metadata",
                {
                  params: { path: { draft_id: threadId, attachment_id: id! } },
                  signal,
                },
              ),
            )
          : result(
              transport.client.GET(
                "/api/threads/{thread_id}/attachments/{attachment_id}/metadata",
                {
                  params: { path: { thread_id: threadId, attachment_id: id! } },
                  signal,
                },
              ),
            ),
      staleTime: Infinity,
    })),
  });
  useEffect(() => {
    if (local) return;
    for (const { key } of attachmentSelections(draft.doc)) {
      const item = draft.uploads.get(key);
      if (item?.status === "staged") void uploadOne(key, item.file);
    }
  }, [local, draft, threadId]);
  useEffect(() => {
    if (local) return;
    const current = draft.connect(
      transport,
      threadId,
      unauthorized,
      () => !!preparation.current || composing.current || composerBusy.current,
    );
    connection.current = current;
    if (editorPresence.current?.draft === draft)
      current.presence(editorPresence.current.value);
    return () => {
      current.close();
      connection.current = null;
    };
  }, [draft, transport, threadId, unauthorized, local]);
  useEffect(() => {
    if (!isPageVisible()) draft.notify();
  }, [draft, preparing, editingMessage, queuedInput?.pending]);
  const busy = activity.state !== "inactive";
  const pending =
    editingMessage ||
    draft.submission.kind === "pending" ||
    !!queuedInput?.pending;
  const submitting = preparing || pending;
  const unknown = draft.submission.kind === "unknown";
  const input = values(draft.doc);
  const missing = selections.some(({ key, id }, index) =>
    prepareThread && draft.uploads.get(key)?.status === "staged"
      ? false
      : !isReadyAttachment(id) || !attachments[index].data,
  );
  const hasInput = !!(
    input.prompt.trim() ||
    selections.length ||
    draft.annotations.length
  );
  const valid = hasInput && !missing;
  const cancellation = useStopOperation(threadId, draft, activity, reconcile);
  const { stopping, canStop } = cancellation;
  const stopNotice = cancellation.request
    ? stopMessage(cancellation.request, t)
    : undefined;
  const stop = () => {
    if (!canStop || !canSubmitNow()) return;
    // A shared draft can become empty during preparation. Abort unsubmitted
    // preparation without pretending to undo any request already admitted.
    preparation.current?.abort(
      new Error(
        "Stopped preparing the message. Your input is still saved here.",
      ),
    );
    return cancellation.stop();
  };
  const stopLabel = cancellation.retryable
    ? t("Retry Stop")
    : stopping
      ? t("Stopping")
      : t("Stop");
  const ready =
    local ||
    (draft.status === "Connected" && !draft.replacement && !draft.error);
  const { prediction, setComposing } = useInputPrediction(
    draft,
    continuationId,
    predictionEnabled &&
      canRun &&
      ready &&
      !local &&
      !busy &&
      !disconnected &&
      !preparing &&
      !clearing &&
      !pending &&
      !unknown &&
      !dictating,
  );
  const canSteer =
    canSubmit &&
    !queuedInput?.locked &&
    !cancellation.request &&
    busy &&
    ready &&
    !preparing &&
    !clearing &&
    !pending &&
    !unknown &&
    valid &&
    !!activity.available_actions?.includes("steer");
  const sideText = draft.doc.getText("text").toString();
  const sideAvailable =
    !!openSideQuestion &&
    !preThread &&
    !prepareThread &&
    !transport.shareId &&
    !queuedInput;
  const sideIntent =
    sideAvailable &&
    commandIntent.current.peer !== "btw" &&
    sideCommand(sideText) !== undefined;
  const stopAction =
    !sideIntent &&
    !transport.shareId &&
    busy &&
    (!hasInput || cancellation.retryable);
  const stagedModeConflict = waitingGoal && draft.mode !== "normal";
  const canSend =
    canSubmit &&
    !cancellingGoal &&
    !stagedModeConflict &&
    canRun &&
    !queuedInput?.locked &&
    !coordinatorBlocked &&
    !busy &&
    ready &&
    !preparing &&
    !clearing &&
    !pending &&
    !unknown &&
    valid;
  const sendDisabled =
    disconnected ||
    cancellingGoal ||
    stagedModeConflict ||
    (sideIntent
      ? preparing || pending || unknown
      : stopAction
        ? !canStop
        : busy
          ? !canSteer
          : !canSend);
  const sendHint = disconnected
    ? t("Waiting for the connection…")
    : sideIntent
      ? t("Ask a side question")
      : t(
          busy
            ? "Steer current operation - {{shortcut}}"
            : "Send message - {{shortcut}}",
          { shortcut: sendShortcut.label },
        );
  const activeBlock: ComposerBlock | null =
    !preparing &&
    !pending &&
    !unknown &&
    !cancellation.request &&
    !draft.error &&
    !draft.replacement
      ? missing
        ? {
            kind: uploading ? "loading" : "action_required",
            message: uploading
              ? t("Waiting for attachments…")
              : t("Resolve unavailable attachments before sending."),
            showWhenEmpty: false,
          }
        : clearing
          ? {
              kind: "loading",
              message: t("Clearing context…"),
            }
          : !ready
            ? {
                kind: "loading",
                message:
                  disconnected ||
                  draft.status === "Server restarted" ||
                  (draft.status === "Disconnected" &&
                    draft.draftId !== undefined)
                    ? t("Waiting for the shared draft to reconnect…")
                    : t("Waiting for the shared draft connection…"),
              }
            : !busy && runBlock
              ? runBlock
              : !busy && !draft.coordinatorUncertain && coordinatorBlocked
                ? {
                    kind: "action_required",
                    message:
                      coordinator?.unavailableReason === "no_project"
                        ? t("Choose a project to coordinate agents.")
                        : coordinator?.unavailableReason === "pending_requests"
                          ? t(
                              "Answer pending requests before coordinating agents.",
                            )
                          : t(
                              "Choose a project and an idle chat to coordinate agents.",
                            ),
                    showWhenEmpty: false,
                  }
                : busy && !canSteer && !queuedInput?.locked
                  ? {
                      kind: "loading",
                      message:
                        activity.state === "preparing"
                          ? t("Starting operation…")
                          : externalAgent
                            ? t("Waiting for the current response to finish…")
                            : t(
                                "This operation cannot accept another message yet.",
                              ),
                    }
                  : null
      : null;
  const showActiveBlock =
    !!activeBlock &&
    activeBlock.kind !== "loading" &&
    !activeBlock.coveredByFeedback &&
    (hasInput || activeBlock.showWhenEmpty !== false) &&
    !error &&
    draft.submission.kind !== "rejected";
  const canClearDraftMode = () =>
    (local || draft.status === "Connected") &&
    !preparing &&
    !preparation.current &&
    draft.submission.kind !== "pending" &&
    draft.submission.kind !== "unknown" &&
    !cancellation.request &&
    !draft.error &&
    !draft.replacement &&
    !cancellingGoal;
  const visibleBlock: ComposerBlock | null = stagedModeConflict
    ? {
        kind: "action_required",
        message:
          draft.mode === "goal"
            ? t("Goal staged for next send")
            : t("Worktree staged for next send"),
        detail: t("Clear the draft mode or end the waiting Goal to send."),
        action: canClearDraftMode()
          ? {
              label: t("Clear draft mode"),
              onClick: () => {
                if (!canClearDraftMode()) return;
                draft.mode = "normal";
                draft.notify();
              },
            }
          : undefined,
      }
    : showActiveBlock
      ? activeBlock
      : null;
  const renderBlockAction = (
    action: ComposerBlockAction,
    variant: "outline" | "ghost",
  ) =>
    action.to ? (
      <Button variant={variant} size="sm" render={<Link to={action.to} />}>
        {action.label}
      </Button>
    ) : (
      <Button
        type="button"
        variant={variant}
        size="sm"
        loading={action.loading}
        onClick={action.onClick}
      >
        {action.label}
      </Button>
    );
  const submit = async (action: "send" | "steer") => {
    if (composing.current || editor.current?.composing || cancellingGoal)
      return;
    const doc = draft.doc;
    const text = doc.getText("text");
    let source = text.toString();
    const prefix = localCommandPrefix(source);
    const local =
      prefix &&
      commandIntent.current.peer !== prefix.name &&
      commandIntent.current.owner === prefix.name
        ? localCommands.find((item) => item.name === prefix.name)
        : undefined;
    const question =
      sideAvailable && commandIntent.current.peer !== "btw"
        ? sideCommand(source)
        : undefined;
    let stageCoordinator = coordinatorRequested;
    if (
      prefix &&
      local &&
      local.name !== "btw" &&
      (local.name !== "clear" || !source.slice(prefix.end).trim())
    ) {
      if (local.unavailable) {
        setError(local.unavailable);
        return;
      }
      if (
        !applyLocalCommand(local.name, prefix.end, editor.current ?? undefined)
      )
        return;
      if (local.name === "clear" || (local.name === "goal" && onInspectGoal))
        return;
      if (local.name === "coordinate") stageCoordinator = true;
      source = text.toString();
    }
    if (
      action === "send" &&
      !transport.shareId &&
      draft.mode === "goal" &&
      !source.replace(inlinePattern, "").trim()
    ) {
      setError(t("Enter a Goal objective before sending."));
      return;
    }
    if (waitingGoal && draft.mode !== "normal") return;
    if (question !== undefined) {
      if (
        sidePending.current ||
        preparation.current ||
        !canSubmitNow() ||
        dictating ||
        pending ||
        unknown
      )
        return;
      if (!openSideQuestion || prepareThread) {
        setError(t("Open an ordinary chat before asking a side question."));
        return;
      }
      if (attachmentSelections(doc).length || draft.annotations.length) {
        setError(t("Side questions accept text only."));
        return;
      }
      sidePending.current = true;
      setError("");
      try {
        await openSideQuestion(threadId, question, !!question);
        if (draft.doc === doc && text.toString() === source)
          text.delete(0, text.length);
      } catch (cause) {
        setError(
          cause instanceof Error
            ? cause.message
            : t("Could not open a side conversation."),
        );
      } finally {
        sidePending.current = false;
      }
      return;
    }
    if (
      !canSubmitNow() ||
      dictating ||
      (action === "send" ? !canSend : !canSteer)
    )
      return;
    importing.current?.abort();
    if (queuedInput) {
      queuedInput.submit();
      return;
    }
    if (
      preparation.current ||
      draft.submission.kind === "pending" ||
      draft.submission.kind === "unknown"
    )
      return;
    const attachmentMetadata = () =>
      new Map(
        attachmentSelections(draft.doc).flatMap(({ id }) => {
          const item = queries.getQueryData<Schema<"ThreadAttachment">>([
            "thread",
            threadId,
            "attachment",
            id,
          ]);
          return item && id ? [[id, item] as const] : [];
        }),
      );
    const promote =
      action === "send" &&
      !owner &&
      stageCoordinator &&
      !coordinatorActive &&
      !prepareThread;
    const metadata = attachmentMetadata();
    let attempt: SubmissionAttempt | undefined;
    try {
      await submitDraft(draft, transport, threadId, action, {
        receipt: activity.receipt_id ?? undefined,
        attachments: metadata,
        previewCatalog: queries.getQueryData<Schema<"SkillCatalogView">>([
          "thread",
          threadId,
          "skills",
          skillContext,
        ]),
        loadSkills,
        prepare:
          prepareThread || promote || !draft.synchronized
            ? async ({ captureInput, sourceId, signal }) => {
                let handoff:
                  | Awaited<ReturnType<NonNullable<typeof prepareThread>>>
                  | undefined;
                if (prepareThread) {
                  transport.connectivity?.assertCanSubmit();
                  const direct =
                    action === "send"
                      ? prepareDirectThread?.({
                          coordinator: stageCoordinator,
                          signal,
                          captureInput,
                          hasAttachments:
                            attachmentSelections(draft.doc).length > 0,
                        })
                      : undefined;
                  if (direct) return direct;
                  await materializeDraft?.();
                  signal.throwIfAborted();
                  await Promise.all(
                    attachmentSelections(draft.doc).flatMap(({ key }) => {
                      const value = draft.uploads.get(key);
                      const upload = pendingUploads.current.get(key);
                      if (upload) return [upload];
                      return value?.status === "staged"
                        ? [uploadOne(key, value.file)]
                        : [];
                    }),
                  );
                  await waitForSynchronization(draft, signal, true);
                  captureInput();
                  handoff = await prepareThread({
                    coordinator: stageCoordinator,
                    sourceId,
                    signal,
                  });
                } else if (!draft.synchronized) {
                  await waitForSynchronization(draft, signal);
                }
                signal.throwIfAborted();
                for (const [id, attachment] of attachmentMetadata())
                  metadata.set(id, attachment);
                if (promote) {
                  // Validate the synchronized snapshot before the permanent role write.
                  captureInput();
                  // The role write is separate from admission. A lost response is
                  // not a rejection, and turning off local intent cannot undo it.
                  draft.coordinatorUncertain = true;
                  draft.notify();
                  try {
                    transport.connectivity?.assertCanSubmit();
                    await promotion.mutateAsync(undefined);
                    draft.coordinatorUncertain = false;
                    draft.notify();
                  } catch (error) {
                    if (
                      error instanceof SubmissionOfflineError ||
                      (error instanceof ApiError &&
                        error.status >= 400 &&
                        error.status < 500)
                    ) {
                      draft.coordinatorUncertain = false;
                      draft.notify();
                    }
                    throw error;
                  }
                }
                return handoff;
              }
            : undefined,
        captureAppContext: () => appContexts?.capture(threadId) ?? [],
        acpCommands,
        projectId: () =>
          queries.getQueryData<Schema<"ThreadDetail">>([
            "thread",
            threadId,
            "detail",
          ])?.thread.configuration?.project_id ?? skillDefaults?.project_id,
        preview: externalAgent ? "accepted" : "immediate",
        onStart: (current) => {
          attempt = current;
          preparation.current = current;
          restoreEditorFocus.current =
            !!editor.current?.hasFocus ||
            document.activeElement === sendButton.current;
          setPreparing(true);
          setContextCleared(false);
          onPreparing?.(true);
          setError("");
          return () => {
            if (preparation.current !== current) return;
            preparation.current = null;
            setPreparing(false);
            onPreparing?.(false);
          };
        },
        onSettled: (outcome) => refreshSubmission(queries, outcome),
        onSubmitted,
      });
    } catch (failure) {
      // A failed follow-up observation cannot undo an admission receipt.
      if (
        !attempt?.signal.aborted &&
        !(failure instanceof SubmissionOfflineError) &&
        !owns(failure)
      )
        setError(
          failure instanceof Error
            ? failure.message
            : "Couldn't prepare the chat. Your input is still saved here.",
          undefined,
          failure instanceof Error,
        );
    }
  };
  const sendInput = () => void submit(busy ? "steer" : "send");

  function uploadOne(key: string, file: File) {
    const previous = pendingUploads.current.get(key);
    if (previous) return previous;
    const pending = uploadAttachment(key, file).finally(() =>
      pendingUploads.current.delete(key),
    );
    pendingUploads.current.set(key, pending);
    return pending;
  }

  async function uploadAttachment(key: string, file: File) {
    const doc = draft.doc;
    const incarnation = draft.draftId;
    draft.uploads.set(key, { file, status: "pending" });
    doc.getMap("attachments").set(key, "pending");
    try {
      const response = await transport.fetch(
        `${attachmentCollectionPath(threadId)}?name=${encodeURIComponent(file.name)}`,
        {
          method: "POST",
          headers: { "Content-Type": file.type || "application/octet-stream" },
          body: file,
        },
      );
      const attachment = (await response.json()) as Schema<"ThreadAttachment">;
      queries.setQueryData(
        ["thread", threadId, "attachment", attachment.attachment_id],
        attachment,
      );
      if (
        draft.doc !== doc ||
        (incarnation !== undefined && draft.draftId !== incarnation) ||
        draft.replacement
      )
        return;
      // Keep the registry even if the token was deleted: native undo can restore it.
      doc.getMap("attachments").set(key, attachment.attachment_id);
      draft.uploads.delete(key);
    } catch (failure) {
      if (
        draft.doc !== doc ||
        (incarnation !== undefined && draft.draftId !== incarnation)
      )
        return;
      draft.uploads.set(key, { file, status: "failed" });
      doc.getMap("attachments").set(key, "failed");
      setNotice({ attachmentKey: key, failure });
    }
  }
  type InsertPart =
    | string
    | { key: string; size: number }
    | { id: string; size: number }
    | { size: number; name: string; file: () => Promise<File> | File };
  function filePart(file: File): InsertPart {
    return { size: file.size, name: file.name, file: () => file };
  }
  const attachmentMetadata = (
    source: string,
    id: string,
    signal: AbortSignal,
  ) =>
    isNewDraftId(source)
      ? result(
          transport.client.GET(
            "/api/new-drafts/{draft_id}/attachments/{attachment_id}/metadata",
            {
              params: { path: { draft_id: source, attachment_id: id } },
              signal,
            },
          ),
        )
      : result(
          transport.client.GET(
            "/api/threads/{thread_id}/attachments/{attachment_id}/metadata",
            {
              params: { path: { thread_id: source, attachment_id: id } },
              signal,
            },
          ),
        );
  const cachedMetadata = (id: string) =>
    queries.getQueryData<Schema<"ThreadAttachment">>([
      "thread",
      threadId,
      "attachment",
      id,
    ]);

  function uploadFiles(
    files: File[],
    from = editor.current?.state.selection.main.from ??
      draft.doc.getText("text").length,
    to = editor.current?.state.selection.main.to ?? from,
  ) {
    if (!textOnly && files.length)
      void insertComposerParts(files.map(filePart), from, to);
    if (upload.current) upload.current.value = "";
  }

  function pasteComposer(payload: ComposerClipboard, from: number, to: number) {
    void insertComposerParts(
      textOnly
        ? payload.parts.flatMap((part) =>
            part.kind === "text" ? [part.text] : [],
          )
        : payload,
      from,
      to,
    );
  }

  const editorLocked = () =>
    !!preparation.current ||
    inputLocked.current ||
    draft.submission.kind === "pending" ||
    draft.submission.kind === "unknown" ||
    !!draft.replacement;

  async function insertComposerParts(
    input: InsertPart[] | ComposerClipboard | { recovery: PromptRecovery },
    from: number,
    to: number,
  ) {
    if (editorLocked() || composing.current) return;
    setError("");
    importing.current?.abort();
    const controller = new AbortController();
    importing.current = controller;
    const signal = transport.signal
      ? AbortSignal.any([controller.signal, transport.signal])
      : controller.signal;
    const doc = draft.doc;
    const incarnation = draft.draftId;
    const view = editor.current;
    const text = doc.getText("text");
    const registry = doc.getMap<string>("attachments");
    const recovery = "recovery" in input ? input.recovery : undefined;
    const clipboard = !Array.isArray(input) && !("recovery" in input);
    const active = () =>
      !signal.aborted &&
      editor.current === view &&
      draft.doc === doc &&
      !editorLocked() &&
      draft.draftId === incarnation &&
      (!recovery || recovery.stillCurrent());
    const expand = (start: number, end: number) => {
      for (const item of attachmentSelections(draft.doc)) {
        if (item.from < start && start < item.to)
          start = start === end ? item.to : item.from;
        if (item.from < end && end < item.to) end = item.to;
      }
      return { from: start, to: end };
    };
    // Preserve the selected text (and caret intent) while authenticated source
    // reads are in flight, without holding stale absolute offsets across CRDT edits.
    const anchors = {
      start: Y.createRelativePositionFromTypeIndex(text, from),
      end: Y.createRelativePositionFromTypeIndex(
        text,
        to,
        from === to ? 0 : -1,
      ),
      value: text.toString().slice(from, to),
    };
    const position = () => {
      if (!active()) return;
      if (recovery) {
        if (!recovery.append && (text.length || draft.annotations.length))
          return;
        return { from: text.length, to: text.length };
      }
      const start = Y.createAbsolutePositionFromRelativePosition(
        anchors.start,
        doc,
      );
      const end = Y.createAbsolutePositionFromRelativePosition(
        anchors.end,
        doc,
      );
      const selection = view?.state.selection.main;
      if (
        !start ||
        !end ||
        start.index > end.index ||
        text.toString().slice(start.index, end.index) !== anchors.value ||
        (clipboard &&
          selection &&
          (selection.from !== start.index || selection.to !== end.index))
      )
        return;
      return expand(start.index, end.index);
    };
    const unavailable = () =>
      new Error(
        t(
          "Couldn't paste all attachments. Copy the selection again or paste as plain text.",
        ),
      );
    const metadata = new Map<string, Promise<Schema<"ThreadAttachment">>>();
    const resolvedMetadata = new Map<string, Schema<"ThreadAttachment">>();
    const readMetadata = (source: string, id: string) => {
      const record = `${source}/${id}`;
      const pending =
        metadata.get(record) ??
        attachmentMetadata(source, id, signal)
          .then((value) => {
            resolvedMetadata.set(record, value);
            return value;
          })
          .catch((failure: unknown) => {
            throw clipboard ? unavailable() : failure;
          });
      metadata.set(record, pending);
      return pending;
    };
    const sizeOfTarget = (key: string, id: string | undefined) => {
      const upload = draft.uploads.get(key);
      if (upload) return upload.file.size;
      if (!isReadyAttachment(id)) return 0;
      return (
        cachedMetadata(id)?.size ??
        resolvedMetadata.get(`${threadId}/${id}`)?.size ??
        readMetadata(threadId, id).then((item) => item.size)
      );
    };
    const moved = () =>
      new Error(
        recovery
          ? t("The draft changed before the message could be restored.")
          : t(
              "The selection changed before the attachments were ready. Paste again where you want them.",
            ),
      );
    try {
      const replacing = position();
      if (!replacing) throw moved();
      const remaining = () =>
        attachmentSelections(draft.doc).filter(
          (item) => item.to <= replacing.from || item.from >= replacing.to,
        );
      const count = Array.isArray(input)
        ? input.filter((part) => typeof part !== "string").length
        : "recovery" in input
          ? input.recovery.parts.filter((part) => typeof part !== "string")
              .length
          : input.parts.filter((part) => part.kind === "attachment").length;
      if (remaining().length + count > maxComposerAttachments)
        throw new Error(t("Select up to eight attachments."));

      let parts: InsertPart[];
      if (Array.isArray(input)) parts = input;
      else if ("recovery" in input) {
        parts = await Promise.all(
          input.recovery.parts.map(async (part): Promise<InsertPart> => {
            if (typeof part === "string") return part.replaceAll("\ufffc", "");
            const id = part.attachment_id;
            const item =
              cachedMetadata(id) ?? (await readMetadata(threadId, id));
            return { id, size: item.size };
          }),
        );
      } else {
        const sameThread = input.thread === threadId;
        const sameDraft =
          sameThread &&
          input.draft === (incarnation ?? doc.guid) &&
          input.parts.every(
            (part) => part.kind === "text" || registry.has(part.key),
          );
        const reads = new Map<string, Promise<File>>();
        parts = await Promise.all(
          input.parts.map(async (part): Promise<InsertPart> => {
            if (part.kind === "text") return part.text.replaceAll("\ufffc", "");
            const { key, source } = part;
            if (
              sameDraft &&
              (isReadyAttachment(registry.get(key)) || draft.uploads.has(key))
            )
              return { key, size: await sizeOfTarget(key, registry.get(key)) };
            if (source.kind === "local") {
              const file = getClipboardFile(transport, input.ticket, key);
              if (file) return filePart(file);
            }
            if (source.kind !== "ready") throw unavailable();
            const id = source.id;
            const item =
              (sameThread ? cachedMetadata(id) : undefined) ??
              (await readMetadata(input.thread, id));
            if (sameThread) return { id, size: item.size };
            return {
              name: item.name,
              size: item.size,
              file: () => {
                let pending = reads.get(id);
                if (!pending) {
                  pending = transport
                    .fetch(attachmentPath(input.thread, id), { signal })
                    .then((response) => response.blob())
                    .then((blob) => {
                      if (blob.size !== item.size) throw unavailable();
                      return new File([blob], item.name, {
                        type: item.media_type,
                      });
                    })
                    .catch(() => {
                      throw unavailable();
                    });
                  reads.set(id, pending);
                }
                return pending;
              },
            };
          }),
        );
      }
      for (const part of parts) {
        if (typeof part !== "string" && part.size > maxComposerFileBytes)
          throw new Error(
            "name" in part
              ? t("{{name}} exceeds 10 MiB.", { name: part.name })
              : t("An attachment exceeds 10 MiB."),
          );
      }
      const incoming = parts.reduce(
        (sum, part) => sum + (typeof part === "string" ? 0 : part.size),
        0,
      );
      const validateTarget = (range: { from: number; to: number }) => {
        const kept = attachmentSelections(draft.doc).filter(
          (item) => item.to <= range.from || item.from >= range.to,
        );
        if (kept.length + count > maxComposerAttachments)
          throw new Error(t("Select up to eight attachments."));
        return kept.map(({ key, id }) => sizeOfTarget(key, id));
      };
      const assertSize = (sizes: number[]) => {
        if (
          incoming + sizes.reduce((total, size) => total + size, 0) >
          maxComposerAttachmentBytes
        )
          throw new Error(t("Selected attachments exceed 20 MiB."));
      };
      const range = position();
      if (!range) throw moved();
      const retained = validateTarget(range);
      assertSize(
        retained.every((value) => typeof value === "number")
          ? retained
          : await Promise.all(retained),
      );
      const resolvePart = (part: InsertPart) => {
        if (typeof part === "string" || "key" in part || "id" in part)
          return part;
        const file = part.file();
        return file instanceof File
          ? { file }
          : file.then((ready) => ({ file: ready }));
      };
      const resolved = parts.map(resolvePart);
      const ready = resolved.every((part) => !(part instanceof Promise))
        ? resolved
        : await Promise.all(resolved);
      const current = position();
      if (!current) throw moved();
      const sizes = validateTarget(current);
      // Newly inserted peers may have changed the destination while bytes loaded.
      // Don't start another await after the last position/selection check.
      if (!sizes.every((value) => typeof value === "number")) {
        void Promise.allSettled(sizes);
        throw moved();
      }
      assertSize(sizes);

      const pending: { key: string; file: File }[] = [];
      const entries: [string, string][] = [];
      let insert =
        recovery?.append && current.from > 0
          ? text.toString().endsWith("\n")
            ? "\n"
            : "\n\n"
          : "";
      for (const part of ready) {
        if (typeof part === "string") insert += part;
        else if ("key" in part) {
          if (!registry.has(part.key)) throw unavailable();
          insert += attachmentToken(part.key);
        } else {
          const key = `inline-${crypto.randomUUID()}`;
          entries.push([key, "id" in part ? part.id : "pending"]);
          if ("file" in part) pending.push({ key, file: part.file });
          insert += attachmentToken(key);
        }
      }
      const stageLocally = localRef.current && !queuedInput;
      draft.undo.stopCapturing();
      doc.transact(() => {
        for (const [key, id] of entries) registry.set(key, id);
        for (const { key, file } of pending)
          draft.uploads.set(key, {
            file,
            status: stageLocally ? "staged" : "pending",
          });
        if (current.to > current.from)
          text.delete(current.from, current.to - current.from);
        text.insert(current.from, insert);
      });
      draft.undo.stopCapturing();
      view?.dispatch({
        selection: { anchor: current.from + insert.length },
        scrollIntoView: !clipboard || view.hasFocus,
      });
      if (!clipboard) view?.focus();
      if (!stageLocally)
        void Promise.all(pending.map(({ key, file }) => uploadOne(key, file)));
    } catch (failure) {
      if (active())
        setError(
          failure instanceof Error ? failure.message : unavailable().message,
          undefined,
          true,
        );
    } finally {
      controller.abort();
      if (importing.current === controller) importing.current = null;
    }
  }
  useImperativeHandle(restorePendingRef, () => async (recovery) => {
    if (!editor.current || textOnly || !recovery.stillCurrent()) return;
    const end = draft.doc.getText("text").length;
    await insertComposerParts({ recovery }, end, end);
  });
  function showAttachment(id: string, attachment?: Schema<"ThreadAttachment">) {
    setError("");
    if (attachment && isInlineImageAttachment(attachment.media_type)) {
      setDrawerPreview(null);
      setImagePreview({ kind: "retained", attachment });
      return;
    }
    setImagePreview(null);
    setDrawerPreview({
      kind: "retained",
      threadId,
      attachmentId: id,
      name: attachment?.name ?? id,
      mediaType: attachment?.media_type,
      size: attachment?.size,
      source: attachment?.source,
      snapshotNotice: true,
    });
  }
  const appDoc = draft.doc;
  appEditor.current = (source, doc, access) => {
    if (
      source !== draft ||
      doc !== draft.doc ||
      access !== transport ||
      transport.shareId ||
      editorLocked() ||
      queuedInput ||
      !editor.current ||
      !isComposerEditorForDoc(editor.current, doc) ||
      editor.current.state.readOnly
    )
      return null;
    return editor.current;
  };
  const currentAppEditor = () => appEditor.current(draft, appDoc, transport);
  const modeDisabled =
    !canRun || busy || submitting || unknown || cancellingGoal;
  const goalDisabled =
    modeDisabled || activeGoal || (waitingGoal && !onCancelGoal);
  const goalChecked = waitingGoal || activeGoal || draft.mode === "goal";
  const goalHint = activeGoal
    ? t("Use Stop to end the active run.")
    : waitingGoal
      ? t("End Goal")
      : undefined;
  const setGoalMode = (enabled: boolean) => {
    if (goalDisabled) return;
    if (waitingGoal) {
      if (!enabled) onCancelGoal?.();
      return;
    }
    draft.mode = enabled ? "goal" : "normal";
    draft.notify();
  };
  const coordinatorDisabled =
    draft.coordinatorUncertain ||
    !!coordinator?.locked ||
    cancellingGoal ||
    busy ||
    submitting ||
    unknown ||
    (!coordinatorRequested && (!canRun || !coordinator?.available));
  const setCoordinatorMode = (enabled: boolean) => {
    if (onCoordinatorChange) onCoordinatorChange(enabled);
    else {
      draft.coordinator = enabled;
      draft.notify();
    }
  };
  const canChooseCoordinator = !owner && !coordinatorActive && coordinator;
  const modeUnavailable = t("Chat options are unavailable right now.");
  const localCommands =
    transport.shareId || queuedInput
      ? []
      : localComposerCommands(
          {
            goal:
              !!onInspectGoal ||
              (!(activeGoal || waitingGoal) &&
                (!modeDisabled || modeUnavailable)),
            worktree: waitingGoal
              ? t("End the waiting Goal before choosing Worktree.")
              : !worktreeAvailable
                ? t("Worktree mode is unavailable for this chat.")
                : !modeDisabled || modeUnavailable,
            coordinate: canChooseCoordinator
              ? !coordinatorDisabled || modeUnavailable
              : false,
            clear: preThread
              ? false
              : (!!canClearContext &&
                  !!continuationId &&
                  !busy &&
                  !submitting &&
                  !unknown &&
                  !disconnected) ||
                t("This chat cannot clear context right now."),
            btw: sideAvailable,
          },
          !!onInspectGoal,
        );
  const applyLocalCommand = (
    name: LocalCommandName,
    end: number,
    view?: EditorView,
  ) => {
    const command = localCommands.find((item) => item.name === name);
    if (!command || composing.current || view?.compositionStarted) return false;
    if (command.unavailable) {
      setError(command.unavailable);
      return false;
    }
    if (name === "btw") {
      view?.dispatch({
        changes: { from: 0, to: end, insert: "/btw " },
        selection: { anchor: 5 },
        userEvent: "input.complete",
      });
      return true;
    }
    if (view && isComposerEditorForDoc(view, draft.doc)) {
      view.dispatch({
        changes: { from: 0, to: end },
        userEvent: "input.complete",
      });
    } else {
      draft.doc.getText("text").delete(0, end);
    }
    if (name === "goal" && onInspectGoal) onInspectGoal();
    else if (name === "clear") setSlashClear(continuationId ?? undefined);
    else if (name === "coordinate") setCoordinatorMode(true);
    else {
      draft.mode = name;
      draft.notify();
    }
    return true;
  };
  const identity =
    owner || coordinatorActive ? (
      <ComposerIdentity
        owner={owner}
        coordinatorActive={coordinatorActive}
        disabled={owner?.locked || submitting || unknown}
      />
    ) : null;
  return (
    <section
      className={styles.composer}
      data-harness-region="composer"
      data-main-composer=""
      aria-label={busy ? t("Next message") : t("Message composer")}
    >
      <div className={styles.composerFeedback}>
        {feedback}
        {contextCleared && (
          <p role="status" className={styles.composerConnection}>
            {t(
              "Context cleared. Your next message starts fresh; chat history and your draft are kept.",
            )}
          </p>
        )}
        {draft.replacement && (
          <div role="alert" className={styles.warning}>
            <p>
              {t(
                "The shared draft changed. Keep your input or discard it to rejoin. Neither option sends a message.",
              )}
            </p>
            <Button
              variant="outline"
              disabled={dictating}
              onClick={() => draft.joinReplacement(true)}
            >
              {t("Keep my input")}
            </Button>
            <ConfirmAction
              key={draft.replacement.draft_id}
              trigger={
                <Button variant="ghost" disabled={dictating}>
                  {t("Discard and rejoin")}
                </Button>
              }
              title={t("Discard old input?")}
              description={t(
                "Discard this tab's old input and join the new shared draft?",
              )}
              confirmLabel={t("Discard and rejoin")}
              destructive
              onConfirm={() => draft.joinReplacement(false)}
            />
          </div>
        )}
        {(connectionNotice === "offline" ||
          connectionNotice === "reconnecting") && (
          <p role="status" className={styles.composerStatus}>
            {t("You can keep editing. Chat actions resume when connected.")}
          </p>
        )}
        {draft.coordinatorUncertain && !disconnected && (
          <div className={styles.warning} role="alert">
            <p>
              {t(
                "Coordination may already be on. Check its status before sending. Your input is saved here.",
              )}
            </p>
            <Button
              variant="outline"
              loading={coordinatorStatus.isPending}
              onClick={() => coordinatorStatus.mutate()}
            >
              {t("Check status")}
            </Button>
          </div>
        )}
        {visibleBlock && (
          <div role="alert" className={styles.composerBlock}>
            <div className={styles.composerBlockText}>
              <p>{visibleBlock.message}</p>
              {visibleBlock.detail && (
                <small className={styles.composerBlockDetail}>
                  {visibleBlock.detail}
                </small>
              )}
            </div>
            {(visibleBlock.action || visibleBlock.secondaryAction) && (
              <div className={styles.composerBlockActions}>
                {visibleBlock.action &&
                  renderBlockAction(visibleBlock.action, "outline")}
                {visibleBlock.secondaryAction &&
                  renderBlockAction(visibleBlock.secondaryAction, "ghost")}
              </div>
            )}
          </div>
        )}
        {cancellation.request && (
          <div className={styles.composerStatus}>
            <p
              role={
                cancellation.observationFailed ||
                ["uncertain", "rejected"].includes(cancellation.request.phase)
                  ? "alert"
                  : "status"
              }
            >
              {stopNotice}
              {cancellation.observationFailed && (
                <>
                  {" "}
                  {t(
                    "Current status is unavailable; stopping is not yet confirmed.",
                  )}
                </>
              )}
            </p>
            {!disconnected && (
              <Button variant="ghost" size="sm" onClick={cancellation.refresh}>
                {t("Check stop status")}
              </Button>
            )}
          </div>
        )}
        {(error ||
          skillNotice ||
          (draft.error &&
            draft.error !==
              (feedbackError instanceof Error
                ? feedbackError.message
                : feedbackError))) &&
          draft.submission.kind !== "rejected" &&
          !unknown && (
            <p role="alert" className={styles.warning}>
              {error ||
                skillNotice ||
                (draft.errorRaw
                  ? draft.error
                  : composerMessage(draft.error, t))}
            </p>
          )}
        {(draft.submission.kind === "rejected" || unknown) && (
          <div role="alert" className={styles.warning}>
            <p>
              {"message" in draft.submission &&
                (draft.submission.kind === "rejected" && draft.submission.raw
                  ? draft.submission.message
                  : composerMessage(draft.submission.message, t))}
            </p>
            {unknown &&
              "receipt" in draft.submission &&
              draft.submission.receipt && (
                <details>
                  <summary>{t("Message details")}</summary>
                  <small>
                    {t("Operation: {{receipt}}", {
                      receipt: draft.submission.receipt,
                    })}
                  </small>
                </details>
              )}
            {unknown && !disconnected && (
              <>
                <Button
                  variant="outline"
                  onClick={onReviewOutcome ?? reconcile}
                >
                  {onReviewOutcome ? t("Review message") : t("Refresh chat")}
                </Button>
                {!onReviewOutcome && (
                  <ConfirmAction
                    trigger={
                      <Button variant="ghost">{t("Allow new message")}</Button>
                    }
                    title={t("Enable a new submission?")}
                    description={t(
                      "Your message may already be sent. Check the chat before allowing another message.",
                    )}
                    confirmLabel={t("Enable submission")}
                    onConfirm={() => draft.allowNewSubmission()}
                  />
                )}
              </>
            )}
          </div>
        )}
      </div>
      <div className={styles.composerBody}>
        {renderHeader
          ? renderHeader(identity)
          : identity && <div className={styles.composerHeader}>{identity}</div>}
        <div
          className={styles.composerInput}
          data-dictating={dictating || undefined}
          data-submitting={
            submitting
              ? externalAgent || editingMessage
                ? "muted"
                : "collapsed"
              : undefined
          }
        >
          <input
            ref={upload}
            type="file"
            multiple
            hidden
            onChange={(event) =>
              void uploadFiles(Array.from(event.target.files ?? []))
            }
          />
          <Button
            variant="ghost"
            size="icon-sm"
            className={styles.attachButton}
            hidden={textOnly}
            aria-label={t("Attach files")}
            title={t("Attach files - you can also paste or drop files")}
            loading={uploading}
            disabled={submitting || queuedInput?.locked}
            onClick={() => upload.current?.click()}
          >
            <Plus />
          </Button>
          {slashClear && (
            <ClearContext
              threadId={threadId}
              continuationId={continuationId}
              initialTarget={slashClear}
              onClose={() => setSlashClear(undefined)}
              disabled={!canClearContext || busy || submitting || unknown}
              onPendingChange={setClearing}
              onCleared={() => setContextCleared(true)}
              reconcile={reconcile}
            />
          )}
          <div
            inert={submitting || queuedInput?.locked}
            className={styles.composerEditor}
          >
            <AnnotationChip />
            <ComposerEditor
              localCommands={localCommands}
              commandIntent={commandIntent}
              onLocalCommand={(name, view, end) =>
                applyLocalCommand(name, end, view)
              }
              autoFocus={autoFocus}
              local={local}
              skillContext={skillContext}
              acpCommands={acpCommands}
              submitting={submitting}
              disconnected={disconnected}
              loadSkills={
                transport.shareId || queuedInput ? undefined : loadSkills
              }
              onSkillLoadError={(message) => {
                setSkillLoadError(message);
                if (
                  message === null &&
                  draft.submission.kind === "rejected" &&
                  draft.submission.skillCatalog
                ) {
                  draft.submission = { kind: "idle" };
                  draft.notify();
                }
              }}
              draft={draft}
              profile={profile}
              presence={(value) => {
                editorPresence.current = { draft, value };
                connection.current?.presence(value);
              }}
              submit={sendInput}
              editor={editor}
              prediction={prediction}
              onComposition={(active) => {
                composing.current = active;
                if (active) importing.current?.abort();
                setComposing(active);
                if (!active && !isPageVisible())
                  queueMicrotask(() => draft.notify());
              }}
              attachments={{
                transport,
                threadId,
                metadata: new Map(
                  attachments.flatMap((item) =>
                    item.data
                      ? [[item.data.attachment_id, item.data] as const]
                      : [],
                  ),
                ),
                preview: (id, attachment) => showAttachment(id, attachment),
                previewLocal: (file) => {
                  if (isInlineImageAttachment(file.type)) {
                    setDrawerPreview(null);
                    setImagePreview({
                      kind: "local",
                      file,
                    });
                  } else {
                    setImagePreview(null);
                    setDrawerPreview({ kind: "local", file });
                  }
                },
                upload: uploadFiles,
                paste: pasteComposer,
                clipboardError: (message) => setError(message, undefined, true),
                retry: (key) => {
                  const item = draft.uploads.get(key);
                  if (
                    (!local || queuedInput) &&
                    (item?.status === "failed" || item?.status === "staged")
                  )
                    void uploadOne(key, item.file);
                  else if (!item)
                    setError(
                      "This upload is unavailable in this tab. Remove it and attach the file again.",
                    );
                },
              }}
            />
          </div>
          <div className={styles.composerActions}>
            <span className={styles.composerSync}>
              {!local &&
                draft.status === "Connected" &&
                !draft.replacement &&
                !suppressConnectionNotice &&
                !disconnected &&
                !draft.error &&
                !error && <SyncStatus draft={draft} />}
            </span>
            {!transport.shareId && !queuedInput && (
              <TaskOptions
                triggerRef={taskOptionsTrigger}
                coordinatorEnabled={coordinatorRequested}
                goalHint={goalHint}
                waitingGoal={waitingGoal}
                goal={
                  <Switch
                    aria-label={t("Goal")}
                    title={
                      goalHint ??
                      t(
                        "Keep working until the goal is done or the follow-up limit is reached.",
                      )
                    }
                    checked={goalChecked}
                    disabled={goalDisabled}
                    onCheckedChange={setGoalMode}
                  />
                }
                worktree={
                  worktreeAvailable && (
                    <Switch
                      aria-label={t("Worktree")}
                      checked={draft.mode === "worktree"}
                      disabled={modeDisabled || waitingGoal}
                      onCheckedChange={(enabled) => {
                        draft.mode = enabled ? "worktree" : "normal";
                      }}
                    />
                  )
                }
                coordinator={
                  canChooseCoordinator ? (
                    <Switch
                      aria-label={t("Coordinate agents")}
                      title={
                        canChooseCoordinator.available
                          ? t(
                              "Plan and delegate work to agents. Stays on after your first message.",
                            )
                          : t(
                              "Choose a project, finish active work and answer pending requests first.",
                            )
                      }
                      checked={coordinatorRequested}
                      disabled={coordinatorDisabled}
                      onCheckedChange={setCoordinatorMode}
                    />
                  ) : undefined
                }
                environment={leadingControls}
                connections={connections}
                context={
                  !local && (
                    <ClearContext
                      threadId={threadId}
                      continuationId={continuationId}
                      disabled={
                        !canClearContext || busy || submitting || unknown
                      }
                      onPendingChange={setClearing}
                      onCleared={() => setContextCleared(true)}
                      reconcile={reconcile}
                    />
                  )
                }
              />
            )}
            {!transport.shareId && !queuedInput && (
              <AppComposerActions
                disabled={submitting || unknown}
                composer={{
                  getText: () => currentAppEditor()?.state.doc.toString() ?? "",
                  replaceText: (text) => {
                    const view = currentAppEditor();
                    if (view) replaceComposerText(view, text);
                  },
                  insertText: (text, options) => {
                    const view = currentAppEditor();
                    if (view) insertComposerText(view, text, options);
                  },
                }}
              />
            )}
            {!transport.shareId && !queuedInput && secondaryAction}
            {!transport.shareId &&
              canChooseCoordinator &&
              coordinatorRequested && (
                <Button
                  variant="ghost"
                  size="sm"
                  className={styles.composerMode}
                  aria-pressed={true}
                  aria-label={t("Turn off agent coordination")}
                  title={t("Agent coordination stays on after sending.")}
                  disabled={coordinatorDisabled}
                  onClick={() => {
                    setCoordinatorMode(false);
                    taskOptionsTrigger.current?.focus();
                  }}
                >
                  <CoordinatorIcon size={14} />
                  <span>{t("Coordinator")}</span>
                </Button>
              )}
            {!transport.shareId && goalChecked && (
              <Button
                variant="ghost"
                size="sm"
                className={styles.composerMode}
                aria-pressed={true}
                aria-label={goalHint ?? t("Turn off keep working")}
                title={goalHint ?? t("Goal staged for next send")}
                disabled={goalDisabled}
                onClick={() => {
                  setGoalMode(false);
                  taskOptionsTrigger.current?.focus();
                }}
              >
                <Target aria-hidden weight="fill" />
                <span>{t("Goal")}</span>
              </Button>
            )}
            {!transport.shareId &&
              !waitingGoal &&
              draft.mode === "worktree" && (
                <Button
                  variant="ghost"
                  size="sm"
                  className={styles.composerMode}
                  aria-pressed={true}
                  aria-label={t("Turn off worktree mode")}
                  title={t("Worktree staged for next send")}
                  disabled={modeDisabled}
                  onClick={() => {
                    draft.mode = "normal";
                    taskOptionsTrigger.current?.focus();
                  }}
                >
                  <GitBranch aria-hidden />
                  <span>{t("Worktree")}</span>
                </Button>
              )}
            <div className={styles.composerChoices}>{controls?.()}</div>
            {dictation && !transport.shareId && (
              <Dictation
                key={threadId}
                target={dictation}
                disabled={submitting || queuedInput?.locked}
                onActive={setDictating}
                readFocusNames={() =>
                  selections.slice(0, 8).flatMap(({ key }, index) => {
                    const name =
                      attachments[index].data?.name ??
                      draft.uploads.get(key)?.file.name;
                    return name ? [name] : [];
                  })
                }
                captureDraft={() => {
                  const view = editor.current;
                  const doc = draft.doc;
                  if (!view || !isComposerEditorForDoc(view, doc)) return;
                  const { doc: content, selection } = view.state;
                  const { from, to } = selection.main;
                  const selected = content.sliceString(from, to);
                  const text = doc.getText("text");
                  // Keep the captured range anchored through shared draft edits.
                  const start = Y.createRelativePositionFromTypeIndex(
                    text,
                    from,
                  );
                  const end =
                    from === to
                      ? start
                      : Y.createRelativePositionFromTypeIndex(text, to, -1);
                  const current = () =>
                    editor.current === view && draft.doc === doc;
                  return {
                    draft: {
                      before: content.sliceString(0, from),
                      selected,
                      after: content.sliceString(to),
                    },
                    insert: (transcript, restoreFocus) => {
                      if (!current()) return;
                      const left = Y.createAbsolutePositionFromRelativePosition(
                        start,
                        doc,
                      );
                      const right =
                        Y.createAbsolutePositionFromRelativePosition(end, doc);
                      if (!left || !right) return;
                      const { state } = view;
                      const from = left.index;
                      // Keep any edits made by a collaborator within the captured range.
                      const to =
                        right.index >= from &&
                        state.doc.sliceString(from, right.index) === selected
                          ? right.index
                          : from;
                      const insert = state.toText(transcript);
                      view.dispatch({
                        changes: { from, to, insert },
                        selection: { anchor: from + insert.length },
                        scrollIntoView: restoreFocus,
                        userEvent: "input",
                      });
                      if (restoreFocus)
                        requestAnimationFrame(() => {
                          if (
                            current() &&
                            document.activeElement === document.body
                          )
                            view.focus();
                        });
                    },
                  };
                }}
              />
            )}
          </div>
          <Tooltip disabled={stopAction || sendDisabled}>
            <TooltipTrigger
              render={
                <Button
                  ref={sendButton}
                  size="icon"
                  disabled={sendDisabled}
                  loading={stopAction ? stopping : submitting}
                />
              }
              className={styles.sendButton}
              aria-label={
                stopAction
                  ? stopLabel
                  : pending
                    ? t("Submitting")
                    : preparing
                      ? t("Preparing")
                      : sideIntent
                        ? t("Ask a side question")
                        : busy
                          ? t("Steer")
                          : t("Send")
              }
              title={
                disconnected
                  ? sendHint
                  : stopAction
                    ? (stopNotice ?? t("Stop this operation"))
                    : activeBlock?.message
              }
              onClick={() => (stopAction ? void stop() : sendInput())}
            >
              {stopAction ? <Stop weight="fill" /> : <ArrowUp />}
            </TooltipTrigger>
            <TooltipPopup>{sendHint}</TooltipPopup>
          </Tooltip>
        </div>
      </div>
      {imagePreview?.kind === "retained" && (
        <RetainedImagePreview
          threadId={threadId}
          attachment={imagePreview.attachment}
          close={() => setImagePreview(null)}
        />
      )}
      {imagePreview?.kind === "local" && (
        <AttachmentImagePreview
          blob={imagePreview.file}
          name={imagePreview.file.name}
          mediaType={imagePreview.file.type}
          close={() => setImagePreview(null)}
        />
      )}
      <AttachmentPreviewSheet
        target={drawerPreview}
        items={(() => {
          const seen = new Set<string>();
          const items: AttachmentPreviewTarget[] = [];
          const metadataById = new Map(
            attachments.flatMap((item) =>
              item.data ? [[item.data.attachment_id, item.data] as const] : [],
            ),
          );
          for (const { key, id } of selections) {
            if (isReadyAttachment(id)) {
              const meta = metadataById.get(id);
              if (meta && isInlineImageAttachment(meta.media_type)) continue;
              const entry: AttachmentPreviewTarget = {
                kind: "retained",
                threadId,
                attachmentId: id,
                name: meta?.name ?? id,
                mediaType: meta?.media_type,
                size: meta?.size,
                source: meta?.source,
                snapshotNotice: true,
              };
              const identity = attachmentTargetIdentity(entry);
              if (seen.has(identity)) continue;
              seen.add(identity);
              items.push(entry);
            } else {
              const upload = draft.uploads.get(key);
              if (
                !upload ||
                upload.status === "failed" ||
                isInlineImageAttachment(upload.file.type)
              )
                continue;
              const entry: AttachmentPreviewTarget = {
                kind: "local",
                file: upload.file,
              };
              const identity = attachmentTargetIdentity(entry);
              if (seen.has(identity)) continue;
              seen.add(identity);
              items.push(entry);
            }
          }
          return items;
        })()}
        onSelect={setDrawerPreview}
        onClose={() => setDrawerPreview(null)}
      />
    </section>
  );
}
