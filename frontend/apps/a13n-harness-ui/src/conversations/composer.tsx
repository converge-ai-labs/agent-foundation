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
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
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
import { attachmentPath } from "./attachment-path";
import {
  attachmentSelections,
  attachmentToken,
  isReadyAttachment,
} from "./inline-attachments";
import { AttachmentImagePreview, RetainedImagePreview } from "./image-preview";
import {
  AttachmentPreviewSheet,
  attachmentTargetIdentity,
  type AttachmentPreviewTarget,
} from "./attachment-preview";
import { isRasterImageAttachment } from "./attachment-preview-policy";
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
import type { OrderedInputPart } from "./inline-attachments";

function beginInput(
  draft: ThreadDraft,
  action: "send" | "steer",
  attachments: Map<string, Schema<"ThreadAttachment">>,
  preset?: string,
  catalog?: Schema<"SkillCatalogView">,
  optimistic = true,
  excludedSlashNames?: ReadonlySet<string>,
): LocalInput {
  const text = preset ?? draft.doc.getText("text").toString();
  const parts: OrderedInputPart[] = [];
  let offset = 0;
  for (const selection of preset === undefined
    ? attachmentSelections(draft.doc)
    : []) {
    const start = selection.from;
    if (start > offset) parts.push(text.slice(offset, start));
    offset = selection.to;
    parts.push(
      isReadyAttachment(selection.id)
        ? { attachment_id: selection.id }
        : `[${draft.uploads.get(selection.key)?.file.name ?? "Attachment"}]`,
    );
  }
  if (offset < text.length) parts.push(text.slice(offset));
  const id = `input_${crypto.randomUUID().replaceAll("-", "")}`;
  const input: LocalInput = {
    id,
    action,
    parts: previewInput(
      id,
      withReplyAnnotations(
        parts,
        preset === undefined ? draft.annotations : [],
      ),
      attachments,
      catalog,
      excludedSlashNames,
    ),
    state: "preparing",
  };
  if (optimistic) {
    draft.localInputs = [
      ...draft.localInputs.filter((item) => item.state !== "rejected"),
      input,
    ];
    draft.notify();
  }
  return input;
}

export const ComposerDrafts = createContext(new Map<string, ThreadDraft>());
export function useDraft(threadId: string, historyOnly = false) {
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
    historyOnly ? draft.getHistorySnapshot : draft.getSnapshot,
  );
  useTrackUnsent(threadId, draft);
  return draft;
}

export function waitForSynchronization(
  draft: ThreadDraft,
  signal: AbortSignal,
) {
  signal.throwIfAborted();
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
      if (draft.synchronized) finish();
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

export async function submitDraft(
  draft: ThreadDraft,
  transport: Transport,
  threadId: string,
  action: "send" | "steer",
  receipt?: string,
  localInput?: LocalInput,
  attachments = new Map<string, Schema<"ThreadAttachment">>(),
  loadSkills?: LoadSkills,
  signal?: AbortSignal,
  preset?: string,
  prepare?: () => Promise<void>,
  captureAppContext?: () => Schema<"AppContextReference">[],
  retryParts?: OrderedInputPart[],
  externalAgent = false,
  acpCommands?: readonly Schema<"AcpCommand">[],
  routeForModel?: (id?: string | null) => string | undefined,
  projectId?: () => string | null | undefined,
) {
  if (
    draft.submission.kind === "pending" ||
    draft.submission.kind === "unknown"
  )
    return;
  const excludedSlashNames = acpCommands?.length
    ? new Set(acpCommands.map((command) => command.name))
    : undefined;
  const annotations =
    preset === undefined && !retryParts ? draft.annotations : [];
  // Own the shared submission state before any asynchronous preparation so
  // Retry and ordinary Send/Steer cannot race while synchronization or skills load.
  draft.submission = { kind: "pending", action };
  const input =
    localInput ??
    beginInput(
      draft,
      action,
      attachments,
      preset ?? (retryParts ? "" : undefined),
      undefined,
      true,
      excludedSlashNames,
    );
  if (retryParts)
    input.parts = previewInput(
      input.id,
      retryParts,
      attachments,
      undefined,
      excludedSlashNames,
    );
  draft.notify();
  let captured: DraftCapture | undefined;
  let parts: OrderedInputPart[];
  let references: Schema<"SkillReference">[] = [];
  let skillCatalog: Schema<"SkillCatalogView"> | undefined;
  let appContext: Schema<"AppContextReference">[] = [];
  let capturing = false;
  let loadingSkills = false;
  try {
    if (action === "send") appContext = captureAppContext?.() ?? [];
    transport.connectivity?.assertCanSubmit();
    if (prepare) await prepare();
    signal?.throwIfAborted();
    capturing = true;
    captured = draft.capture();
    capturing = false;
    parts =
      retryParts ??
      (preset === undefined
        ? captured.parts
        : [
            captured.parts.length ? `${preset}\n\n` : preset,
            ...captured.parts,
          ]);
    if (
      !transport.shareId &&
      loadSkills &&
      hasSkillTrigger(parts, excludedSlashNames)
    ) {
      loadingSkills = true;
      skillCatalog = await loadSkillsWithRetry(loadSkills, {
        signal,
        retryDelaysMs: [150, 300, 500],
      });
      loadingSkills = false;
      references = skillReferences(parts, skillCatalog, { excludedSlashNames });
    }
    parts = withReplyAnnotations(parts, annotations);
    signal?.throwIfAborted();
    transport.connectivity?.assertCanSubmit();
  } catch (error) {
    input.state = "rejected";
    const skillsPreparing = isSkillCatalogPreparing(error);
    draft.submission =
      error instanceof SubmissionOfflineError
        ? { kind: "idle" }
        : {
            kind: "rejected",
            ...(loadingSkills ? { skillCatalog: true } : {}),
            message: skillsPreparing
              ? "Skills are still preparing. Try again in a moment."
              : error instanceof Error
                ? error.message
                : "Cannot capture input.",
            raw:
              error instanceof Error &&
              !skillsPreparing &&
              !capturing &&
              !(error instanceof AppContextPendingError),
          };
    captured?.doc.destroy();
    captured?.optionsDoc.destroy();
    draft.notify();
    return;
  }
  input.parts = previewInput(
    input.id,
    parts,
    attachments,
    skillCatalog,
    excludedSlashNames,
  );
  input.state = "pending";
  draft.submission = { kind: "pending", action, sourceId: input.id };
  draft.notify();
  let localRejection = false;
  try {
    let acceptedReceipt: string;
    if (action === "send") {
      const { environment, mode } = captured.options;
      const model = externalAgent ? undefined : captured.options.model;
      const { thinking, fast, reasoning_mode } = model ?? {};
      const selectedModel = model?.model_id;
      const controls = modelControlRequest(
        { thinking, fast, reasoning_mode },
        routeForModel?.(selectedModel),
      );
      const headers = await browserSubmissionHeaders();
      signal?.throwIfAborted();
      transport.connectivity?.assertCanSubmit();
      if (!preset)
        promptSubmitted(transport, {
          threadId,
          projectId: projectId?.() ?? undefined,
          sourceId: input.id,
        });
      const accepted = await result(
        transport.client.POST("/api/threads/{thread_id}/submit", {
          headers,
          params: { path: { thread_id: threadId } },
          body: {
            parts,
            draft: captured.snapshot,
            ...(!transport.shareId ? { mode } : {}),
            source_id: input.id,
            ...(references.length ? { skill_references: references } : {}),
            ...(appContext.length ? { app_context: appContext } : {}),
            ...(selectedModel ? { model_id: selectedModel } : {}),
            ...(environment ? { environment } : {}),
            ...controls,
          },
        }),
      );
      if (!accepted.receipt_id || accepted.thread_id !== threadId)
        throw new Error("Submission acknowledgement was incomplete.");
      acceptedReceipt = accepted.receipt_id;
    } else {
      if (!receipt) {
        localRejection = true;
        throw new ApiError(
          "The current operation is unavailable. Refresh its status.",
          409,
        );
      }
      transport.connectivity?.assertCanSubmit();
      const accepted = await result(
        transport.client.POST("/api/operations/{receipt_id}/steer", {
          params: { path: { receipt_id: receipt } },
          body: {
            parts,
            draft: captured.snapshot,
            source_id: input.id,
            ...(references.length ? { skill_references: references } : {}),
          },
        }),
      );
      if (accepted.receipt_id !== receipt)
        throw new Error(
          "Instruction acknowledgement did not match this operation.",
        );
      if (!accepted.accepted) {
        localRejection = true;
        throw new ApiError(
          "The run didn't accept your message. Your input is still saved here.",
          409,
        );
      }
      acceptedReceipt = receipt;
    }
    input.state = "accepted";
    if (captured && !retryParts) draft.clear(captured, action === "send");
    if (annotations.length)
      draft.setAnnotations(
        draft.annotations.filter((note) => !annotations.includes(note)),
      );
    draft.submission = {
      kind: "accepted",
      action,
      receipt: acceptedReceipt,
    };
  } catch (error) {
    // A definite application rejection differs from a lost response/proxy failure.
    if (error instanceof SubmissionOfflineError) {
      input.state = "rejected";
      draft.submission = { kind: "idle" };
    } else if (
      error instanceof ApiError &&
      error.status >= 400 &&
      error.status < 500
    ) {
      input.state = "rejected";
      draft.submission = {
        kind: "rejected",
        message: error.message,
        raw: !localRejection,
      };
    } else {
      input.state = "unknown";
      draft.submission = {
        kind: "unknown",
        action,
        receipt,
        sourceId: input.id,
        message:
          "Couldn't confirm delivery. Your message may already be sent and removed from the shared draft. Check the chat before sending again.",
      };
    }
  } finally {
    captured?.doc.destroy();
    captured?.optionsDoc.destroy();
    draft.notify();
  }
  return draft.submission.kind === "accepted";
}

export function submitContinuation(
  draft: ThreadDraft,
  transport: Transport,
  threadId: string,
  prepare?: () => Promise<void>,
  captureAppContext?: () => Schema<"AppContextReference">[],
  retryParts?: OrderedInputPart[],
  routeForModel?: (id?: string | null) => string | undefined,
) {
  return submitDraft(
    draft,
    transport,
    threadId,
    "send",
    undefined,
    undefined,
    undefined,
    () => loadThreadSkills(transport, threadId, draft.environment),
    undefined,
    "Continue completing the previous task.",
    async () => {
      if (prepare) await prepare();
      if (!draft.synchronized)
        await waitForSynchronization(draft, new AbortController().signal);
    },
    captureAppContext,
    retryParts,
    undefined,
    undefined,
    routeForModel,
  );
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
    <section className={styles.composer} aria-label={t("Message composer")}>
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

export function Composer({
  referenceAdded = 0,
  autoFocus = false,
  local = false,
  externalAgent = false,
  worktreeAvailable = false,
  acpCommands,
  skillDefaults,
  skillCoordinator,
  prepareThread,
  queuedInput,
  coordinator,
  owner,
  onPreparing,
  onSubmitted,
  onReviewOutcome,
  controls,
  leadingControls,
  routeForModel,
  renderHeader,
  threadId,
  activity,
  runBlock,
  editingMessage = false,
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
  externalAgent?: boolean;
  worktreeAvailable?: boolean;
  acpCommands?: Schema<"AcpCommand">[];
  skillDefaults?: Schema<"NewThreadDefaults">;
  skillCoordinator?: { id: string; configurationVersion?: number };
  prepareThread?: (coordinator: boolean) => Promise<void>;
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
  onSubmitted?: () => void | Promise<void>;
  onReviewOutcome?: () => void;
  controls?: () => ReactNode;
  leadingControls?: ReactNode;
  routeForModel?: (id?: string | null) => string | undefined;
  renderHeader?: (identity: ReactNode) => ReactNode;
}) {
  const canRun = !runBlock;
  const { t } = useTranslation();
  const sendShortcut = useComposerSendShortcut();
  const openSideQuestion = useContext(OpenSideQuestion);
  const sidePending = useRef(false);
  const draft = useDraft(threadId);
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
  const [contextCleared, setContextCleared] = useState(false);
  const preparation = useRef<AbortController | null>(null);
  const composing = useRef(false);
  const composerBusy = useRef(false);
  composerBusy.current = preparing || editingMessage || !!queuedInput?.pending;
  const pageVisible = usePageVisible();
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
    local,
    externalAgent,
    skillDefaults,
    skillCoordinator,
    draft.environment,
    activity.receipt_id,
    coordinatorActive || previewCoordinator,
  ]);
  const loadSkills: LoadSkills = () =>
    queries.fetchQuery({
      queryKey: ["thread", threadId, "skills", skillContext],
      queryFn: ({ signal }) =>
        local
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
                body: {
                  ...skillDefaults,
                  ...draft.environment,
                },
                signal,
              }),
            )
          : loadThreadSkills(
              transport,
              threadId,
              draft.environment,
              signal,
              previewCoordinator,
            ),
      staleTime: 10000,
    });
  const [syncDelayed, setSyncDelayed] = useState(false);
  const synchronized = draft.synchronized;
  const showSyncStatus =
    !local &&
    !synchronized &&
    !draft.replacement &&
    !suppressConnectionNotice &&
    !disconnected &&
    !draft.error &&
    !error &&
    syncDelayed;
  useEffect(() => {
    setSyncDelayed(false);
    if (synchronized || local || !pageVisible) return;
    const timer = setTimeout(() => setSyncDelayed(true), 700);
    return () => clearTimeout(timer);
  }, [synchronized, draft.status, local, pageVisible]);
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
        result(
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
  const sideIntent =
    !transport.shareId && !queuedInput && sideCommand(sideText) !== undefined;
  const stopAction =
    !sideIntent &&
    !transport.shareId &&
    busy &&
    (!hasInput || cancellation.retryable);
  const canSend =
    canSubmit &&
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
    if (composing.current || editor.current?.composing) return;
    const doc = draft.doc;
    const text = doc.getText("text");
    const source = text.toString();
    const question =
      !transport.shareId && !queuedInput ? sideCommand(source) : undefined;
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
    const controller = new AbortController();
    preparation.current = controller;
    restoreEditorFocus.current =
      !!editor.current?.hasFocus ||
      document.activeElement === sendButton.current;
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
      coordinatorRequested &&
      !coordinatorActive &&
      !prepareThread;
    const metadata = attachmentMetadata();
    const excludedSlashNames = acpCommands?.length
      ? new Set(acpCommands.map((command) => command.name))
      : undefined;
    const localInput = beginInput(
      draft,
      action,
      metadata,
      undefined,
      queries.getQueryData<Schema<"SkillCatalogView">>([
        "thread",
        threadId,
        "skills",
        skillContext,
      ]),
      !externalAgent,
      excludedSlashNames,
    );
    try {
      setPreparing(true);
      setContextCleared(false);
      onPreparing?.(true);
      setError("");
      const submitted = await submitDraft(
        draft,
        transport,
        threadId,
        action,
        activity.receipt_id ?? undefined,
        localInput,
        metadata,
        loadSkills,
        controller.signal,
        undefined,
        prepareThread || promote || !draft.synchronized
          ? async () => {
              if (prepareThread) {
                transport.connectivity?.assertCanSubmit();
                await prepareThread(coordinatorRequested);
                controller.signal.throwIfAborted();
                await Promise.all(
                  attachmentSelections(draft.doc).flatMap(({ key }) => {
                    const item = draft.uploads.get(key);
                    return item?.status === "staged"
                      ? [uploadOne(key, item.file)]
                      : [];
                  }),
                );
              }
              // Explicit Send/Steer waits for the complete shared snapshot while
              // retaining ownership against other submission entry points.
              if (!draft.synchronized)
                await waitForSynchronization(draft, controller.signal);
              controller.signal.throwIfAborted();
              for (const [id, attachment] of attachmentMetadata())
                metadata.set(id, attachment);
              if (promote) {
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
            }
          : undefined,
        () => appContexts?.capture(threadId) ?? [],
        undefined,
        externalAgent,
        acpCommands,
        routeForModel,
        () =>
          queries.getQueryData<Schema<"ThreadDetail">>([
            "thread",
            threadId,
            "detail",
          ])?.thread.configuration?.project_id ?? skillDefaults?.project_id,
      );
      reconcile();
      if (submitted && !controller.signal.aborted) await onSubmitted?.();
    } catch (failure) {
      // A failed follow-up observation cannot undo an admission receipt.
      if (localInput.state === "preparing") {
        localInput.state = "rejected";
        draft.notify();
      }
      if (
        !controller.signal.aborted &&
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
    } finally {
      preparation.current = null;
      setPreparing(false);
      onPreparing?.(false);
    }
  };
  const sendInput = () => void submit(busy ? "steer" : "send");

  async function uploadOne(key: string, file: File) {
    const doc = draft.doc;
    const incarnation = draft.draftId;
    draft.uploads.set(key, { file, status: "pending" });
    doc.getMap("attachments").set(key, "pending");
    try {
      const response = await transport.fetch(
        `/api/threads/${encodeURIComponent(threadId)}/attachments?name=${encodeURIComponent(file.name)}`,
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
    result(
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
    if (files.length) void insertComposerParts(files.map(filePart), from, to);
    if (upload.current) upload.current.value = "";
  }

  function pasteComposer(payload: ComposerClipboard, from: number, to: number) {
    void insertComposerParts(payload, from, to);
  }

  const editorLocked = () =>
    !!preparation.current ||
    inputLocked.current ||
    draft.submission.kind === "pending" ||
    draft.submission.kind === "unknown" ||
    !!draft.replacement;

  async function insertComposerParts(
    input: InsertPart[] | ComposerClipboard,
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
    const clipboard = !Array.isArray(input);
    const active = () =>
      !signal.aborted &&
      editor.current === view &&
      draft.doc === doc &&
      !editorLocked() &&
      (incarnation === undefined || draft.draftId === incarnation);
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
        t(
          "The selection changed before the attachments were ready. Paste again where you want them.",
        ),
      );
    try {
      const replacing = expand(from, to);
      const remaining = () =>
        attachmentSelections(draft.doc).filter(
          (item) => item.to <= replacing.from || item.from >= replacing.to,
        );
      const count = Array.isArray(input)
        ? input.length
        : input.parts.filter((part) => part.kind === "attachment").length;
      if (remaining().length + count > maxComposerAttachments)
        throw new Error(t("Select up to eight attachments."));

      let parts: InsertPart[];
      if (Array.isArray(input)) parts = input;
      else {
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
      let insert = "";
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
      draft.undo.stopCapturing();
      doc.transact(() => {
        for (const [key, id] of entries) registry.set(key, id);
        for (const { key, file } of pending)
          draft.uploads.set(key, {
            file,
            status: local && !queuedInput ? "staged" : "pending",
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
      if (!local || queuedInput)
        void Promise.all(pending.map(({ key, file }) => uploadOne(key, file)));
    } catch (failure) {
      if (
        !signal.aborted &&
        editor.current === view &&
        draft.doc === doc &&
        !editorLocked()
      )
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
  function showAttachment(id: string, attachment?: Schema<"ThreadAttachment">) {
    setError("");
    if (attachment && isRasterImageAttachment(attachment.media_type)) {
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
  const goalDisabled = !canRun || busy || preparing || pending || unknown;
  const setGoalMode = (enabled: boolean) => {
    draft.mode = enabled ? "goal" : "normal";
    draft.notify();
  };
  const coordinatorDisabled =
    draft.coordinatorUncertain ||
    !!coordinator?.locked ||
    busy ||
    preparing ||
    pending ||
    unknown ||
    (!coordinatorRequested && (!canRun || !coordinator?.available));
  const setCoordinatorMode = (enabled: boolean) => {
    draft.coordinator = enabled;
    draft.notify();
  };
  const canChooseCoordinator = !owner && !coordinatorActive && coordinator;
  const identity =
    owner || coordinatorActive ? (
      <ComposerIdentity
        owner={owner}
        coordinatorActive={coordinatorActive}
        disabled={owner?.locked || preparing || pending || unknown}
      />
    ) : null;
  return (
    <section
      className={styles.composer}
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
              onClick={() => draft.joinReplacement(true)}
            >
              {t("Keep my input")}
            </Button>
            <ConfirmAction
              key={draft.replacement.draft_id}
              trigger={
                <Button variant="ghost">{t("Discard and rejoin")}</Button>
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
        {showActiveBlock && (
          <div role="alert" className={styles.composerBlock}>
            <div className={styles.composerBlockText}>
              <p>{activeBlock.message}</p>
              {activeBlock.detail && (
                <small className={styles.composerBlockDetail}>
                  {activeBlock.detail}
                </small>
              )}
            </div>
            {(activeBlock.action || activeBlock.secondaryAction) && (
              <div className={styles.composerBlockActions}>
                {activeBlock.action &&
                  renderBlockAction(activeBlock.action, "outline")}
                {activeBlock.secondaryAction &&
                  renderBlockAction(activeBlock.secondaryAction, "ghost")}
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
                    onConfirm={() => {
                      draft.submission = { kind: "idle" };
                      draft.notify();
                    }}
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
          data-submitting={preparing || pending || undefined}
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
            aria-label={t("Attach files")}
            title={t("Attach files - you can also paste or drop files")}
            loading={uploading}
            disabled={preparing || pending || queuedInput?.locked}
            onClick={() => upload.current?.click()}
          >
            <Plus />
          </Button>
          <div
            inert={preparing || pending || queuedInput?.locked}
            className={styles.composerEditor}
          >
            <AnnotationChip />
            <ComposerEditor
              sideAllowed={
                !!openSideQuestion &&
                !transport.shareId &&
                !queuedInput &&
                !prepareThread
              }
              autoFocus={autoFocus}
              local={local}
              skillContext={skillContext}
              acpCommands={acpCommands}
              submitting={preparing || pending}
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
                  if (isRasterImageAttachment(file.type)) {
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
              {showSyncStatus && draft.status === "Connected" && (
                <span
                  role="status"
                  aria-label={t("Syncing edits…")}
                  title={t("Syncing edits…")}
                >
                  <CircleNotch
                    className={styles.threadRunning}
                    aria-hidden="true"
                  />
                </span>
              )}
            </span>
            {!transport.shareId && !queuedInput && (
              <TaskOptions
                triggerRef={taskOptionsTrigger}
                coordinatorEnabled={coordinatorRequested}
                goal={
                  <Switch
                    aria-label={t("Goal")}
                    title={t(
                      "Keep working until the goal is done or the follow-up limit is reached.",
                    )}
                    checked={draft.mode === "goal"}
                    disabled={goalDisabled}
                    onCheckedChange={setGoalMode}
                  />
                }
                worktree={
                  worktreeAvailable && (
                    <Switch
                      aria-label={t("Worktree")}
                      checked={draft.mode === "worktree"}
                      disabled={goalDisabled}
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
                context={
                  !local && (
                    <ClearContext
                      threadId={threadId}
                      continuationId={continuationId}
                      disabled={
                        !canClearContext ||
                        busy ||
                        preparing ||
                        pending ||
                        unknown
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
                disabled={preparing || pending || unknown || editingMessage}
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
            {!transport.shareId &&
              canChooseCoordinator &&
              coordinatorRequested && (
                <Button
                  variant="ghost"
                  size="sm"
                  className={styles.composerMode}
                  aria-pressed={true}
                  aria-label={t("Turn off agent coordination")}
                  title={t("Turn off agent coordination")}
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
            {!transport.shareId && draft.mode === "goal" && (
              <Button
                variant="ghost"
                size="sm"
                className={styles.composerMode}
                aria-pressed={true}
                aria-label={t("Turn off keep working")}
                title={t("Turn off keep working")}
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
            {!transport.shareId && draft.mode === "worktree" && (
              <Button
                variant="ghost"
                size="sm"
                className={styles.composerMode}
                aria-pressed={true}
                aria-label={t("Turn off worktree mode")}
                title={t("Turn off worktree mode")}
                disabled={goalDisabled}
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
                disabled={preparing || pending || queuedInput?.locked}
                onActive={setDictating}
                readFocusNames={() =>
                  selections.slice(0, 8).flatMap(({ key }, index) => {
                    const name =
                      attachments[index].data?.name ??
                      draft.uploads.get(key)?.file.name;
                    return name ? [name] : [];
                  })
                }
                readDraft={() => {
                  const view = editor.current;
                  if (!view) return;
                  const { doc, selection } = view.state;
                  const { from, to } = selection.main;
                  return {
                    before: doc.sliceString(0, from),
                    selected: doc.sliceString(from, to),
                    after: doc.sliceString(to),
                  };
                }}
                insert={(text, restoreFocus) => {
                  const view = editor.current;
                  if (!view) return;
                  view.dispatch(view.state.replaceSelection(text));
                  if (restoreFocus) requestAnimationFrame(() => view.focus());
                }}
              />
            )}
          </div>
          {(preparing || pending) && (
            <p className={styles.composerSubmitting} role="status">
              {t("Sending…")}
            </p>
          )}
          <Tooltip disabled={stopAction || sendDisabled}>
            <TooltipTrigger
              render={
                <Button
                  ref={sendButton}
                  size="icon"
                  disabled={sendDisabled}
                  loading={stopAction ? stopping : pending || preparing}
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
              if (meta && isRasterImageAttachment(meta.media_type)) continue;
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
                isRasterImageAttachment(upload.file.type)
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
