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

export function beginInput(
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
  prepare?: (
    captureInput: (scope?: "local") => void,
  ) => Promise<{ threadId?: string; skipSubmit?: boolean } | void>,
  captureAppContext?: () => Schema<"AppContextReference">[],
  retryParts?: OrderedInputPart[],
  acpCommands?: readonly Schema<"AcpCommand">[],
  projectId?: () => string | null | undefined,
  retainSubmittedParts = false,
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
      !(retainSubmittedParts || retryParts),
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
  let targetThreadId = threadId;
  let captured: ComposerCapture | DraftCapture | undefined;
  let parts: OrderedInputPart[];
  let references: Schema<"SkillReference">[] = [];
  let skillCatalog: Schema<"SkillCatalogView"> | undefined;
  let appContext: Schema<"AppContextReference">[] = [];
  let capturing = false;
  let loadingSkills = false;
  try {
    if (action === "send") appContext = captureAppContext?.() ?? [];
    transport.connectivity?.assertCanSubmit();
    if (prepare) {
      const prepared = await prepare((scope) => {
        capturing = true;
        captured = scope === "local" ? draft.captureLocal() : draft.capture();
        capturing = false;
      });
      if (prepared?.threadId) targetThreadId = prepared.threadId;
      if (prepared?.skipSubmit) {
        captured?.doc.destroy();
        captured?.optionsDoc.destroy();
        draft.localInputs = draft.localInputs.filter(
          (item) => item.id !== input.id,
        );
        draft.submission = { kind: "idle" };
        draft.notify();
        return false;
      }
    }
    signal?.throwIfAborted();
    capturing = true;
    captured ??= draft.capture();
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
  const snapshot = "snapshot" in captured ? captured.snapshot : undefined;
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
      const { mode } = captured.options;
      const headers = await browserSubmissionHeaders();
      signal?.throwIfAborted();
      transport.connectivity?.assertCanSubmit();
      if (!preset)
        promptSubmitted(transport, {
          threadId: targetThreadId,
          projectId: projectId?.() ?? undefined,
          sourceId: input.id,
        });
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
      // ACP can fail before publishing any prompt history. Keep the exact
      // accepted parts for an explicit retry of that receipt in this browser.
      ...(action === "send" && (retainSubmittedParts || retryParts)
        ? { retryParts: parts }
        : {}),
    };
  } catch (error) {
    // A definite application rejection differs from a lost response/proxy failure.
    if (error instanceof SubmissionOfflineError) {
      input.state = "rejected";
      draft.submission = { kind: "idle" };
    } else if (
      error instanceof ApiError &&
      error.status >= 400 &&
      error.status < 500 &&
      (!captured.localDocument ||
        (error.status !== 408 && !error.localFallback))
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
        message: captured.localDocument
          ? directOutcomeMessage
          : "Couldn't confirm delivery. Your message may already be sent and removed from the shared draft. Check the chat before sending again.",
      };
      if (captured.localDocument) {
        draft.holdUncertainLocalCapture(captured);
        captured = undefined;
      }
    }
  } finally {
    captured?.doc.destroy();
    captured?.optionsDoc.destroy();
    draft.notify();
  }
  return draft.submission.kind === "accepted";
}
