import { browserSubmissionHeaders } from "../shell/notification-browser";
import { AppContextPendingError } from "../mcp-apps/app-session";
import {
  attachmentSelections,
  isReadyAttachment,
  type OrderedInputPart,
} from "./inline-attachments";
import {
  ApiError,
  result,
  type Schema,
  type Transport,
} from "../transport/client";
import { SubmissionOfflineError } from "../transport/connectivity";
import {
  directOutcomeMessage,
  type ComposerCapture,
  type DraftCapture,
  type ThreadDraft,
} from "./draft";
import { withReplyAnnotations } from "./reply-quote";
import { promptSubmitted } from "../app-plugins/host-events";
import {
  hasSkillTrigger,
  loadSkillsWithRetry,
  skillReferences,
  isSkillCatalogPreparing,
  type LoadSkills,
} from "./skill-references";
import { previewInput, type LocalInput } from "./local-input";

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

export type SubmissionAttempt = Pick<AbortController, "abort" | "signal">;
export type SubmissionPreparation = {
  signal: AbortSignal;
  sourceId: string;
  captureInput: (scope?: "local") => void;
};

export type SubmissionSettlement = {
  kind: "success" | "conflict" | "unknown";
  threadId: string;
  receipt?: string;
};

export type SubmitDraftOptions = {
  receipt?: string;
  attachments?: Map<string, Schema<"ThreadAttachment">>;
  previewCatalog?: Schema<"SkillCatalogView">;
  loadSkills?: LoadSkills;
  preset?: string;
  prepare?: (attempt: SubmissionPreparation) => Promise<{
    threadId?: string;
    skipSubmit?: boolean;
  } | void>;
  captureAppContext?: () => Schema<"AppContextReference">[];
  retryParts?: OrderedInputPart[];
  acpCommands?: readonly Schema<"AcpCommand">[];
  projectId?: () => string | null | undefined;
  retainSubmittedParts?: boolean;
  preview?: "immediate" | "accepted" | "none";
  onStart?: (attempt: SubmissionAttempt) => (() => void) | void;
  onSettled?: (outcome: SubmissionSettlement) => void;
  onSubmitted?: (threadId?: string) => void | Promise<void>;
};

const activeAttempts = new WeakMap<ThreadDraft, SubmissionAttempt>();

export async function submitDraft(
  draft: ThreadDraft,
  transport: Transport,
  threadId: string,
  action: "send" | "steer",
  {
    receipt,
    attachments = new Map(),
    previewCatalog,
    loadSkills,
    preset,
    prepare,
    captureAppContext,
    retryParts,
    acpCommands,
    projectId,
    retainSubmittedParts,
    preview = "immediate",
    onStart,
    onSettled,
    onSubmitted,
  }: SubmitDraftOptions = {},
) {
  if (
    activeAttempts.has(draft) ||
    draft.submission.kind === "pending" ||
    draft.submission.kind === "unknown"
  )
    return;

  const controller = new AbortController();
  const { signal } = controller;
  const excludedSlashNames = acpCommands?.length
    ? new Set(acpCommands.map((command) => command.name))
    : undefined;
  const annotations =
    preset === undefined && !retryParts ? draft.annotations : [];
  let input: LocalInput | undefined;
  let captured: ComposerCapture | DraftCapture | undefined;
  let handoff: Awaited<ReturnType<NonNullable<SubmitDraftOptions["prepare"]>>> =
    undefined;
  let capturing = false;
  let loadingSkills = false;
  let dispatched = false;
  let localRejection = false;
  let release: ReturnType<NonNullable<SubmitDraftOptions["onStart"]>> =
    undefined;
  let accepted = false;
  let settlement: SubmissionSettlement | undefined;

  const destroyCapture = () => {
    captured?.doc.destroy();
    captured?.optionsDoc.destroy();
    captured = undefined;
  };
  const captureInput = (scope?: "local") => {
    capturing = true;
    destroyCapture();
    captured = scope === "local" ? draft.captureLocal() : draft.capture();
    capturing = false;
  };

  // Reserve the pending slot before synchronization, context capture or skill lookup.
  activeAttempts.set(draft, controller);
  draft.submission = { kind: "pending", action };
  try {
    try {
      release = onStart?.(controller);
      signal.throwIfAborted();
      input = beginInput(
        draft,
        action,
        attachments,
        preset ?? (retryParts ? "" : undefined),
        previewCatalog,
        preview === "immediate" && !retryParts,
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
      const appContext = action === "send" ? (captureAppContext?.() ?? []) : [];
      transport.connectivity?.assertCanSubmit();
      if (prepare)
        handoff = await prepare({ signal, sourceId: input.id, captureInput });
      const targetThreadId = handoff?.threadId ?? threadId;
      if (handoff?.skipSubmit) {
        draft.localInputs = draft.localInputs.filter(
          (item) => item.id !== input!.id,
        );
        draft.submission = { kind: "idle" };
      } else {
        signal.throwIfAborted();
        if (!captured) captureInput();
        // Keep the attempt's snapshot even if the source is edited during preparation.
        const capture = captured!;
        let parts =
          retryParts ??
          (preset === undefined
            ? capture.parts
            : [
                capture.parts.length ? `${preset}\n\n` : preset,
                ...capture.parts,
              ]);
        let references: Schema<"SkillReference">[] = [];
        let skillCatalog: Schema<"SkillCatalogView"> | undefined;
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
          references = skillReferences(parts, skillCatalog, {
            excludedSlashNames,
          });
        }
        parts = withReplyAnnotations(parts, annotations);
        signal.throwIfAborted();
        transport.connectivity?.assertCanSubmit();
        const snapshot = "snapshot" in capture ? capture.snapshot : undefined;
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
        let acceptedReceipt: string;
        if (action === "send") {
          const { mode } = capture.options;
          const headers = await browserSubmissionHeaders();
          signal.throwIfAborted();
          transport.connectivity?.assertCanSubmit();
          if (!preset)
            promptSubmitted(transport, {
              threadId: targetThreadId,
              projectId: projectId?.() ?? undefined,
              sourceId: input.id,
            });
          dispatched = true;
          const accepted = await result(
            transport.client.POST("/api/threads/{thread_id}/submit", {
              headers,
              params: { path: { thread_id: targetThreadId } },
              body: {
                parts,
                ...(snapshot && !retryParts ? { draft: snapshot } : {}),
                ...(!transport.shareId ? { mode } : {}),
                source_id: input.id,
                ...(references.length ? { skill_references: references } : {}),
                ...(appContext.length ? { app_context: appContext } : {}),
              },
            }),
          );
          if (!accepted.receipt_id || accepted.thread_id !== targetThreadId)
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
          dispatched = true;
          const accepted = await result(
            transport.client.POST("/api/operations/{receipt_id}/steer", {
              params: { path: { receipt_id: receipt } },
              body: {
                parts,
                draft: snapshot,
                source_id: input.id,
                ...(references.length ? { skill_references: references } : {}),
              },
            }),
          );
          if (accepted.receipt_id !== receipt)
            throw new Error(
              "Instruction acknowledgement did not match this operation.",
            );
          if (accepted.delivery === "unknown")
            throw new Error("Could not confirm instruction delivery.");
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
        if (
          action === "steer" &&
          preview === "accepted" &&
          draft.observedSteer !== input.id
        ) {
          input.steerReceipt = acceptedReceipt;
          draft.localInputs = [...draft.localInputs, input];
        }
        if (!retryParts) draft.clear(capture, action === "send");
        if (annotations.length)
          draft.setAnnotations(
            draft.annotations.filter((note) => !annotations.includes(note)),
          );
        draft.submission = {
          kind: "accepted",
          action,
          receipt: acceptedReceipt,
          // ACP can fail before publishing any prompt history. Keep the exact
          // accepted parts for an explicit retry of that receipt in this browser.
          ...(action === "send" && (retainSubmittedParts || retryParts)
            ? { retryParts: parts }
            : {}),
        };
        accepted = true;
        settlement = {
          kind: "success",
          threadId: targetThreadId,
          receipt: acceptedReceipt,
        };
      }
    } catch (error) {
      const targetThread = handoff?.threadId ?? threadId;
      if (
        error instanceof ApiError &&
        error.status === 409 &&
        (dispatched || localRejection)
      )
        settlement = { kind: "conflict", threadId: targetThread, receipt };
      if (input) input.state = "rejected";
      if (error instanceof SubmissionOfflineError) {
        draft.submission = { kind: "idle" };
      } else if (
        !dispatched ||
        localRejection ||
        (error instanceof ApiError &&
          error.status >= 400 &&
          error.status < 500 &&
          (!captured?.localDocument ||
            (error.status !== 408 && !error.localFallback)))
      ) {
        const skillsPreparing = isSkillCatalogPreparing(error);
        draft.submission = {
          kind: "rejected",
          ...(loadingSkills ? { skillCatalog: true } : {}),
          message: skillsPreparing
            ? "Skills are still preparing. Try again in a moment."
            : error instanceof Error
              ? error.message
              : "Cannot capture input.",
          raw:
            error instanceof Error &&
            !localRejection &&
            !skillsPreparing &&
            !capturing &&
            !(error instanceof AppContextPendingError),
        };
      } else {
        // A lost acknowledgement is not permission to resend the input.
        settlement = { kind: "unknown", threadId: targetThread, receipt };
        input!.state = "unknown";
        draft.submission = {
          kind: "unknown",
          action,
          receipt,
          sourceId: input!.id,
          message: captured?.localDocument
            ? directOutcomeMessage
            : "Couldn't confirm delivery. Your message may already be sent and removed from the shared draft. Check the chat before sending again.",
        };
        if (captured?.localDocument) {
          draft.holdUncertainLocalCapture(captured);
          captured = undefined;
        }
      }
    }
    if (input && draft.observedSteer === input.id) {
      draft.observedSteer = undefined;
      draft.confirmSubmission(new Set([input.id]));
    }
    draft.notify();
    if (settlement) onSettled?.(settlement);
    if (
      !signal.aborted &&
      (accepted || handoff?.threadId || handoff?.skipSubmit)
    )
      await onSubmitted?.(handoff?.threadId);
    return accepted;
  } finally {
    destroyCapture();
    if (activeAttempts.get(draft) === controller) {
      activeAttempts.delete(draft);
      release?.();
    }
  }
}
