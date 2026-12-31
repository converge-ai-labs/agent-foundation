import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import scrollbarCss from "a13n-ui/scrollbars.css?inline";
import attachmentCss from "./inline-attachment.module.css?inline";
import removeCss from "./chip-remove.module.css?inline";
import skillCss from "./skill-chip.module.css?inline";
import predictionCss from "./composer-prediction.module.css?inline";
import { X } from "@phosphor-icons/react";
import { Button } from "a13n-ui";
import { useComposerSendShortcut } from "./send-shortcut";
import { useAppearance } from "../appearance/react";
import { useTranslation } from "../i18n";
import {
  drawSelection,
  EditorView,
  keymap,
  placeholder,
  tooltips,
} from "@codemirror/view";
import {
  Compartment,
  Prec,
  type StateEffect,
  type Transaction,
} from "@codemirror/state";
import {
  autocompletion,
  completionKeymap,
  acceptCompletion,
  closeCompletion,
  currentCompletions,
  pickedCompletion,
  insertCompletionText,
  startCompletion,
  type CompletionContext,
  type CompletionResult,
  type CompletionSource,
} from "@codemirror/autocomplete";
import {
  localCommandPrefix,
  type LocalCommand,
  type LocalCommandName,
} from "./composer-commands";
import {
  skillCompletion,
  skillSourceLabel,
  type SkillOption,
  type LoadSkills,
} from "./skill-references";
import skillStyles from "./skill-chip.module.css";
import predictionStyles from "./composer-prediction.module.css";
import { emptyForPrediction } from "./input-prediction";
import { composerSkills, refreshSkills } from "./composer-skills";
import { composerCaretLabels } from "./composer-caret-labels";
import { composerWordKeymap } from "./composer-word-motion";
import { defaultKeymap, insertNewline } from "@codemirror/commands";
import { yCollab, yUndoManagerKeymap } from "y-codemirror.next";
import { Awareness } from "y-protocols/awareness";
import * as Y from "yjs";
import { decode, encode, type ThreadDraft } from "./draft";
import type { Schema } from "../transport/client";
import type { Profile } from "../shell/presence";
import {
  composerAttachments,
  refreshAttachments,
  type ComposerAttachmentView,
} from "./composer-attachments";

// Keep editor mutations out of the document's relational selector invalidation
// scope. Retain the document editor where native shadow selection is unavailable.
const isolateEditor =
  typeof ShadowRoot !== "undefined" &&
  "getSelection" in ShadowRoot.prototype &&
  "adoptedStyleSheets" in ShadowRoot.prototype;
let editorSheet: CSSStyleSheet | undefined;
function editorRoot(node: HTMLElement) {
  if (!editorSheet) {
    editorSheet = new CSSStyleSheet();
    editorSheet.replaceSync(`
      *, *::before, *::after { box-sizing: border-box; }
      button { color: inherit; font: inherit; border: 0; background: none; margin: 0; }
      ::selection { background: color-mix(in srgb, var(--a13n-signal) 22%, transparent); }
      ${scrollbarCss} ${attachmentCss} ${removeCss} ${skillCss} ${predictionCss}
    `);
  }
  const root =
    node.shadowRoot ??
    node.attachShadow({ mode: "open", delegatesFocus: true });
  root.adoptedStyleSheets = [editorSheet];
  return root;
}

// CodeMirror retains each distinct theme in the document even after an editor unmounts.
const composerTheme = EditorView.theme({
  "&": {
    backgroundColor: "transparent",
    color: "var(--a13n-text)",
    fontSize: "var(--composer-font-size, 16px)",
    minHeight: "var(--composer-content-height, 28px)",
  },
  "@media (max-width: 640px) and (pointer: coarse)": {
    "&": { fontSize: "max(16px, var(--composer-font-size, 16px))" },
  },
  ".cm-content": {
    fontFamily: "inherit",
    minHeight: "var(--composer-content-height, 28px)",
    padding:
      "var(--composer-text-block-inset, 4px) var(--composer-text-inset, 8px)",
    lineHeight: "var(--composer-line-height, 1.5)",
  },
  ".cm-line": { padding: "0" },
  ".cm-scroller": {
    maxHeight:
      "max(48px, min(280px, calc(var(--visible-height, 100dvh) * 0.35), calc(var(--visible-height, 100dvh) - 300px)))",
    overflow: "auto",
    fontFamily: "inherit",
  },
  ".cm-placeholder": { color: "var(--harness-placeholder)" },
  // CodeMirror sets aria-placeholder for the ordinary hint, not the prediction.
  "[aria-placeholder] .cm-placeholder": {
    contain: "inline-size",
    width: "100%",
    overflow: "hidden",
    textOverflow: "ellipsis",
    verticalAlign: "top",
    whiteSpace: "nowrap",
  },
  ".cm-cursor": { borderLeftColor: "var(--a13n-text)" },
  ".cm-selectionBackground, &.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground":
    {
      backgroundColor:
        "color-mix(in srgb, var(--a13n-signal) 22%, transparent)",
    },
  "&.cm-focused": { outline: "none" },
  ".cm-ySelectionCaret": {
    borderLeftWidth: "2px",
    borderRightWidth: "1px",
    pointerEvents: "none",
  },
  ".cm-ySelectionCaretDot": { display: "none" },
});

function typedSkillTrigger(tr: Transaction) {
  if (!tr.isUserEvent("input.type")) return false;
  let triggered = false;
  tr.changes.iterChanges((_from, _to, _newFrom, _newTo, inserted) => {
    if (/[$/]/.test(inserted.toString())) triggered = true;
  });
  return triggered;
}

function composerPlaceholder(prediction: string | undefined, hint: string) {
  return prediction
    ? placeholder((view) => {
        const ghost = view.dom.ownerDocument.createElement("span");
        ghost.className = predictionStyles.ghost;
        ghost.textContent = prediction;
        return ghost;
      })
    : placeholder(hint);
}

function acpCommandPrefix(text: string) {
  return /^\/[\p{L}\p{N}_-]*$/u.test(text);
}

export function acpCommandCompletion(
  commands: () => readonly Schema<"AcpCommand">[],
  onPick?: (name: string) => void,
): CompletionSource {
  const complete = (context: CompletionContext): CompletionResult | null => {
    const prefix = context.state.sliceDoc(0, context.pos);
    if (!acpCommandPrefix(prefix)) return null;
    return {
      from: 0,
      to:
        context.pos +
        (context.state.sliceDoc(context.pos, context.pos + 1) === " " ? 1 : 0),
      filter: false,
      options: commands()
        .filter(({ name }) =>
          `/${name}`.toLowerCase().startsWith(prefix.toLowerCase()),
        )
        .map(
          ({ name, description, hint }) =>
            ({
              label: `/${name}`,
              detail:
                (description || hint || "").replace(/\s+/g, " ").trim() ||
                undefined,
              info: description && hint ? hint : undefined,
              apply: (view, _option, from, to) => {
                view.dispatch(
                  insertCompletionText(view.state, `/${name} `, from, to),
                );
                onPick?.(name.toLowerCase());
              },
              source: "acp-command",
              boost: 1,
            }) satisfies SkillOption,
        ),
      update: (_result, _from, _to, next) => complete(next),
    };
  };
  return complete;
}

// CodeMirror owns each option's DOM. Draw the small neutral command glyphs
// there instead of creating React roots for transient completion rows.
const commandGlyphs: Record<LocalCommandName | "agent", string> = {
  goal: "M8 2a6 6 0 1 0 6 6 M8 5a3 3 0 1 0 3 3 M8 8l5-5m-3 0h3v3",
  worktree:
    "M5 5.5v5m0-1c0-3 6-1 6-4 M5 2.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3ZM11 2.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3ZM5 10.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3Z",
  coordinate: "M6 2.5h4v4H6z M2 10h4v4H2zm8 0h4v4h-4z M8 6.5V8m-4 2V8h8v2",
  clear: "M3 7a5.5 5.5 0 1 1 2.4 5.9 M3 3v4h4",
  btw: "M3 11.5 2 14l3.2-1.3A6 6 0 1 0 3 11.5ZM5 8h.1m2.9 0h.1m2.9 0h.1",
  agent: "m3 5 3 3-3 3m5 0h5",
};

function commandPickerIcon(option: {
  label: string;
  source?: SkillOption["source"];
}) {
  const source = option.source;
  const key =
    source === "acp-command"
      ? "agent"
      : source === "Mode" || source === "Action"
        ? (option.label.slice(1) as LocalCommandName)
        : undefined;
  if (!key) return null;
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  icon.setAttribute("class", skillStyles.commandIcon);
  icon.setAttribute("aria-hidden", "true");
  icon.setAttribute("viewBox", "0 0 16 16");
  const path = document.createElementNS(namespace, "path");
  path.setAttribute("d", commandGlyphs[key]);
  icon.append(path);
  return icon;
}

function localCommandCompletion(
  commands: () => readonly LocalCommand[],
  apply: (name: LocalCommandName, view: EditorView, end: number) => void,
): CompletionSource {
  const complete = (context: CompletionContext): CompletionResult | null => {
    const prefix = context.state.sliceDoc(0, context.pos).toLowerCase();
    if (!acpCommandPrefix(prefix) || context.view?.compositionStarted)
      return null;
    const end =
      context.pos +
      (context.state.sliceDoc(context.pos, context.pos + 1) === " " ? 1 : 0);
    return {
      from: 0,
      to: end,
      filter: false,
      options: commands()
        .filter(({ name }) => `/${name}`.startsWith(prefix))
        .map(
          (command) =>
            ({
              label: `/${command.name}`,
              detail: command.unavailable ?? command.detail,
              source: command.kind,
              boost: `/${command.name}` === prefix ? 60 : 20,
              apply: (view, _option, _from, to) =>
                apply(command.name, view, to),
            }) satisfies SkillOption,
        ),
      update: (_result, _from, _to, next) => complete(next),
    };
  };
  return complete;
}

const editorDocs = new WeakMap<EditorView, ThreadDraft["doc"]>();

export function isComposerEditorForDoc(
  view: EditorView,
  doc: ThreadDraft["doc"],
) {
  return editorDocs.get(view) === doc;
}

/** Keep App insertions in the same CodeMirror/Yjs edit and undo path as typing. */
export function insertComposerText(
  view: EditorView,
  text: string,
  { at = "selection" }: { at?: "selection" | "end" } = {},
) {
  if (!text || view.state.readOnly || view.composing) return;
  if (at === "selection")
    view.dispatch(view.state.replaceSelection(text), { userEvent: "input" });
  else {
    const end = view.state.doc.length;
    const insert = view.state.toText(text);
    view.dispatch({
      changes: { from: end, insert },
      selection: { anchor: end + insert.length },
      userEvent: "input",
    });
  }
  view.focus();
}

export function replaceComposerText(view: EditorView, text: string) {
  if (view.state.readOnly || view.composing) return;
  const insert = view.state.toText(text);
  view.dispatch({
    changes: { from: 0, to: view.state.doc.length, insert },
    selection: { anchor: insert.length },
    userEvent: "input",
  });
  view.focus();
}

export function ComposerEditor({
  draft,
  profile,
  presence,
  submit,
  attachments,
  editor,
  autoFocus = false,
  local = false,
  loadSkills,
  skillContext,
  submitting = false,
  disconnected = false,
  onSkillLoadError,
  acpCommands,
  localCommands = [],
  commandIntent,
  onLocalCommand,
  prediction,
  onComposition,
}: {
  draft: ThreadDraft;
  profile: Profile;
  presence: (value: Schema<"DraftPresence">) => void;
  submit: () => void;
  attachments?: ComposerAttachmentView;
  editor?: { current: EditorView | null };
  autoFocus?: boolean;
  local?: boolean;
  loadSkills?: LoadSkills;
  skillContext?: string;
  submitting?: boolean;
  disconnected?: boolean;
  onSkillLoadError?: (message: string | null) => void;
  acpCommands?: readonly Schema<"AcpCommand">[];
  localCommands?: readonly LocalCommand[];
  commandIntent?: { current: { owner: string | null; peer: string | null } };
  onLocalCommand?: (
    name: LocalCommandName,
    view: EditorView,
    end: number,
  ) => void;
  prediction?: { text: string; dismiss: () => void };
  onComposition?: (composing: boolean) => void;
}) {
  const { t } = useTranslation();
  const translate = useRef(t);
  translate.current = t;
  const [root, setRoot] = useState<ShadowRoot | null>(null);
  const attach = useCallback((node: HTMLDivElement | null) => {
    if (node) setRoot(editorRoot(node));
  }, []);
  const pickerHost = useRef<HTMLDivElement>(null);
  const host = useRef<HTMLDivElement>(null);
  const attributes = useRef(new Compartment());
  const placeholderSlot = useRef(new Compartment());
  const predictionRef = useRef(prediction);
  predictionRef.current = prediction;
  const compositionRef = useRef(onComposition);
  compositionRef.current = onComposition;
  const acceptRef = useRef<(view: EditorView) => boolean>(undefined);
  acceptRef.current = (view) => {
    const text = predictionRef.current?.text;
    if (
      !text ||
      view.compositionStarted ||
      view.dom.classList.contains(predictionStyles.composing) ||
      view.state.doc.length ||
      !emptyForPrediction(draft) ||
      currentCompletions(view.state).length
    )
      return false;
    draft.undo.stopCapturing();
    view.dispatch({
      changes: { from: 0, insert: text },
      selection: { anchor: text.length },
      userEvent: "input.complete",
    });
    draft.undo.stopCapturing();
    return true;
  };
  const skills = useRef(new Compartment());
  const load = useRef(loadSkills);
  const skillLoading = useRef({ submitting, onSkillLoadError });
  skillLoading.current = { submitting, onSkillLoadError };
  const commands = useRef<readonly Schema<"AcpCommand">[]>([]);
  commands.current = acpCommands ?? [];
  const localRef = useRef(localCommands);
  localRef.current = localCommands.map((command) => ({
    ...command,
    detail: command.unavailable ?? t(command.detail),
  }));
  const actionRef = useRef(onLocalCommand);
  actionRef.current = onLocalCommand;
  const intent = useRef(commandIntent);
  intent.current = commandIntent;
  const externalCommands = !!commands.current.length || !!localCommands.length;
  load.current = loadSkills;
  const currentView = useRef<EditorView | null>(null);
  const refreshEditor = useRef(() => {});
  const shortcut = useComposerSendShortcut();
  const shortcutRef = useRef({ ...shortcut, disconnected });
  shortcutRef.current = { ...shortcut, disconnected };
  const shortcutHint = disconnected
    ? t("You can keep editing. Chat actions resume when connected.")
    : shortcut.plainEnterSends
      ? t("Enter to send, Shift+Enter for a new line.")
      : t("{{shortcut}} to send, Enter for a new line.", {
          shortcut: shortcut.label,
        });
  const draftDescription = local
    ? t(
        "Private until you send. Drafts stay in this browser when storage is available. Files upload on Send; reattach them after a reload if needed.",
      )
    : t("Shared draft. Lost if the server restarts.");
  const description = `${draftDescription} ${shortcutHint}`;
  const predictionDescription = prediction
    ? t(
        "Suggested follow-up: {{text}} Press Tab to fill or Escape to dismiss.",
        {
          text: prediction.text,
        },
      )
    : undefined;
  const contentAttributes = useMemo(
    () => [
      EditorView.contentAttributes.compute(["doc"], (state) => ({
        "aria-label": local ? t("Message") : t("Shared prompt"),
        "data-composer-editor": "",
        "aria-multiline": "true",
        "aria-keyshortcuts": disconnected ? "" : shortcut.ariaKeyShortcuts,
        enterkeyhint:
          !disconnected && shortcut.plainEnterSends ? "send" : "enter",
        "aria-description":
          !state.doc.length && predictionDescription
            ? `${predictionDescription} ${description}`
            : description,
        role: "textbox",
      })),
    ],
    [
      description,
      disconnected,
      local,
      predictionDescription,
      shortcut.ariaKeyShortcuts,
      shortcut.plainEnterSends,
      t,
    ],
  );
  const currentAttributes = useRef(contentAttributes);
  currentAttributes.current = contentAttributes;
  const send = useRef(submit);
  const report = useRef(presence);
  const person = useRef(profile);
  const attachmentContext = useRef(attachments);
  attachmentContext.current = attachments;
  send.current = submit;
  report.current = presence;
  person.current = profile;
  const { appearance } = useAppearance();
  const doc = draft.doc;
  useEffect(() => {
    if (!host.current) return;
    const awareness = new Awareness(doc);
    let active = false;
    let disposed = false;
    let idle: ReturnType<typeof setTimeout> | undefined;
    const publish = (_change?: unknown, origin?: unknown) => {
      if (origin === "server") return;
      const cursor =
        active && document.hasFocus() && document.visibilityState === "visible"
          ? awareness.getLocalState()?.cursor
          : null;
      report.current({
        name: person.current.display_name,
        color: person.current.color,
        anchor: cursor?.anchor
          ? encode(Y.encodeRelativePosition(cursor.anchor))
          : null,
        head: cursor?.head
          ? encode(Y.encodeRelativePosition(cursor.head))
          : null,
      });
    };
    const clearCursor = () => {
      clearTimeout(idle);
      if (active) {
        active = false;
        publish();
      }
    };
    const activate = () => {
      clearTimeout(idle);
      idle = setTimeout(clearCursor, 30000);
      if (!active) {
        active = true;
        // Publish the binding's cursor without dispatching an editor update:
        // CodeMirror may not have read the IME's pending DOM edits yet.
        publish();
      }
    };
    awareness.on("update", publish);
    let shownPresence = "";
    const syncPresence = () => {
      const remote = Object.entries(draft.participants).filter(
        ([id]) => id !== draft.participantId,
      );
      const signature = JSON.stringify(remote);
      if (signature === shownPresence) return;
      shownPresence = signature;
      // These local display keys are not Yjs client IDs or App participant IDs.
      const states = awareness.getStates();
      const removed = [...states.keys()].filter((id) => id !== doc.clientID);
      removed.forEach((id) => states.delete(id));
      const added: number[] = [];
      let key = -1;
      for (const [, participant] of remote) {
        let cursor = null;
        try {
          if (participant.anchor && participant.head)
            cursor = {
              anchor: Y.decodeRelativePosition(decode(participant.anchor)),
              head: Y.decodeRelativePosition(decode(participant.head)),
            };
        } catch {
          /* An opaque position may not belong to this document. */
        }
        states.set(key, {
          user: {
            name: participant.name || "Anonymous",
            color: participant.color,
          },
          cursor,
        });
        added.push(key--);
      }
      awareness.emit("change", [{ added, updated: [], removed }, "server"]);
    };
    const placeholderInputs = () =>
      [
        predictionRef.current?.text,
        translate.current("Ask anything, or describe a task…"),
      ] as const;
    let shownAttachments = draft.getAttachmentSnapshot();
    let shownContext = attachmentContext.current;
    let shownTranslation = translate.current;
    let shownAttributes = currentAttributes.current;
    let [shownPrediction, shownHint] = placeholderInputs();
    // CodeMirror discards DOM input it has not read yet when another
    // transaction is dispatched, and iOS reads composition edits a frame late.
    // Refreshes from outside the editor wait until it has read the composition.
    let composingActive = false;
    let settling = false;
    let stale = false;
    let frame = 0;
    const refresh = () => {
      stale = true;
      if (disposed || settling || view.compositionStarted) return;
      stale = false;
      const effects: StateEffect<unknown>[] = [];
      const context = attachmentContext.current;
      const inputs = draft.getAttachmentSnapshot();
      if (
        inputs !== shownAttachments ||
        shownTranslation !== translate.current ||
        context?.threadId !== shownContext?.threadId ||
        context?.transport !== shownContext?.transport ||
        context?.metadata.size !== shownContext?.metadata.size ||
        (context !== shownContext &&
          context &&
          [...context.metadata].some(
            ([id, value]) => shownContext?.metadata.get(id) !== value,
          ))
      ) {
        shownAttachments = inputs;
        shownContext = context;
        shownTranslation = translate.current;
        effects.push(refreshAttachments.of(null));
      }
      if (currentAttributes.current !== shownAttributes) {
        shownAttributes = currentAttributes.current;
        effects.push(attributes.current.reconfigure(shownAttributes));
      }
      const [prediction, hint] = placeholderInputs();
      if (prediction !== shownPrediction || hint !== shownHint) {
        [shownPrediction, shownHint] = [prediction, hint];
        effects.push(
          placeholderSlot.current.reconfigure(
            composerPlaceholder(prediction, hint),
          ),
        );
      }
      syncPresence();
      if (effects.length) view.dispatch({ effects });
    };
    const view = new EditorView({
      parent: host.current,
      root: root ?? document,
      doc: doc.getText("text").toString(),
      extensions: [
        EditorView.lineWrapping,
        // Match the caret to the text metrics, including an empty placeholder.
        drawSelection(),
        EditorView.domEventHandlers({
          focus: activate,
          keydown: (event, view) => {
            activate();
            if (
              event.key !== "Enter" ||
              event.isComposing ||
              event.keyCode === 229 ||
              view.compositionStarted ||
              event.shiftKey ||
              event.altKey
            )
              return false;

            const { command, plainEnterSends, disconnected } =
              shortcutRef.current;
            const plain = !event.metaKey && !event.ctrlKey;
            if (plain) {
              if (currentCompletions(view.state).length) {
                // Keep Enter with the Skill picker, even during its opening delay.
                acceptCompletion(view);
                return true;
              }
              if (disconnected || !plainEnterSends) return insertNewline(view);
            } else if (
              !(command
                ? event.metaKey && !event.ctrlKey
                : event.ctrlKey && !event.metaKey)
            ) {
              return false;
            }
            if (
              !disconnected &&
              !(predictionRef.current && !view.state.doc.length)
            )
              send.current();
            return true;
          },
          pointerdown: activate,
          input: activate,
          blur: clearCursor,
          compositionstart: (_event, editor) => {
            cancelAnimationFrame(frame);
            composingActive = true;
            settling = true;
            editor.dom.classList.add(predictionStyles.composing);
            root?.host.classList.add(predictionStyles.composing);
            compositionRef.current?.(true);
          },
          compositionend: (_event, editor) => {
            cancelAnimationFrame(frame);
            composingActive = false;
            compositionRef.current?.(false);
            // Keep the ghost hidden until CodeMirror reads the final IME edit.
            frame = requestAnimationFrame(() => {
              settling = false;
              editor.dom.classList.remove(predictionStyles.composing);
              root?.host.classList.remove(predictionStyles.composing);
              if (stale) refresh();
            });
          },
        }),
        ...(attachments
          ? [
              composerAttachments(
                draft,
                () => attachmentContext.current!,
                () => translate.current,
              ),
            ]
          : []),
        attributes.current.of(shownAttributes),
        skills.current.of([]),
        placeholderSlot.current.of(
          composerPlaceholder(shownPrediction, shownHint),
        ),
        keymap.of([
          { key: "Tab", run: (view) => acceptRef.current?.(view) ?? false },
          {
            key: "Escape",
            run: (view) => {
              if (
                currentCompletions(view.state).length ||
                !predictionRef.current
              )
                return false;
              predictionRef.current.dismiss();
              return true;
            },
          },
          { key: "Shift-Enter", run: insertNewline },
          ...yUndoManagerKeymap,
          ...composerWordKeymap,
          ...defaultKeymap,
        ]),
        yCollab(doc.getText("text"), awareness, { undoManager: draft.undo }),
        composerCaretLabels,
        composerTheme,
      ],
    });
    editorDocs.set(view, doc);
    view.scrollDOM.classList.add("a13n-scrollbar");
    currentView.current = view;
    refreshEditor.current = refresh;
    if (editor) editor.current = view;
    window.addEventListener("blur", clearCursor);
    document.addEventListener("visibilitychange", clearCursor);
    let scheduled = false;
    const unsubscribe = draft.subscribe(() => {
      if (scheduled) return;
      scheduled = true;
      // Draft changes can arrive during a CodeMirror update.
      queueMicrotask(() => {
        scheduled = false;
        refresh();
      });
    });
    syncPresence();
    return () => {
      disposed = true;
      clearTimeout(idle);
      cancelAnimationFrame(frame);
      if (composingActive) compositionRef.current?.(false);
      refreshEditor.current = () => {};
      unsubscribe();
      window.removeEventListener("blur", clearCursor);
      document.removeEventListener("visibilitychange", clearCursor);
      awareness.off("update", publish);
      currentView.current = null;
      if (editor) editor.current = null;
      editorDocs.delete(view);
      root?.host.classList.remove(predictionStyles.composing);
      view.destroy();
      awareness.destroy();
      report.current({
        name: person.current.display_name,
        color: person.current.color,
        anchor: null,
        head: null,
      });
    };
  }, [root, draft, doc, editor]);
  useEffect(() => {
    refreshEditor.current();
  }, [attachments, contentAttributes, prediction?.text, t]);
  useEffect(() => {
    currentView.current?.requestMeasure();
  }, [appearance.sizes.composer]);
  useEffect(() => {
    if (autoFocus) currentView.current?.focus();
  }, [autoFocus, root, draft, doc, editor]);
  useEffect(() => {
    const view = currentView.current;
    if (!view) return;
    closeCompletion(view);
    const reportSkillError = (message: string | null) =>
      skillLoading.current.onSkillLoadError?.(message);
    reportSkillError(null);
    let disposed = false;
    let loaded = false;
    let pending: ReturnType<LoadSkills> | undefined;
    const loadCatalog: LoadSkills = () =>
      (pending ??= load.current!()
        .then((catalog) => {
          if (!disposed) {
            loaded = true;
            reportSkillError(null);
            view.dispatch({ effects: refreshSkills.of(catalog) });
          }
          return catalog;
        })
        .finally(() => {
          pending = undefined;
        }));
    const loadIfNeeded = () => {
      if (
        load.current &&
        !skillLoading.current.submitting &&
        !loaded &&
        view.state.doc.toString().includes("$")
      )
        void loadCatalog().catch(() => {
          /* Ordinary editing remains available. */
        });
    };
    view.dispatch({
      effects: skills.current.reconfigure(
        loadSkills || externalCommands
          ? [
              composerSkills,
              EditorView.updateListener.of((update) => {
                if (
                  update.transactions.some((tr) =>
                    tr.annotation(pickedCompletion),
                  )
                ) {
                  draft.undo.stopCapturing();
                }
                if (update.docChanged && intent.current) {
                  const previous = update.startState.doc.toString();
                  const next = update.state.doc.toString();
                  const nextCommand = localCommandPrefix(next);
                  const previousName = /^\/([a-z-]*)/i
                    .exec(previous)?.[1]
                    ?.toLowerCase();
                  const prefixLength = (previousName?.length ?? 0) + 1;
                  for (const transaction of update.transactions) {
                    if (!transaction.docChanged) continue;
                    let touchesPrefix = false;
                    let typedSpace = false;
                    transaction.changes.iterChanges(
                      (from, to, _fromB, _toB, inserted) => {
                        if (
                          from < prefixLength ||
                          (from === prefixLength &&
                            /^[a-z-]/i.test(inserted.toString()))
                        )
                          touchesPrefix = true;
                        if (
                          from === to &&
                          nextCommand?.end === from + 1 &&
                          inserted.toString() === " "
                        )
                          typedSpace = true;
                      },
                    );
                    const mark = intent.current.current;
                    if (touchesPrefix) {
                      mark.owner = transaction.isUserEvent("input")
                        ? (nextCommand?.name ?? null)
                        : null;
                      mark.peer = null;
                    }
                    if (
                      typedSpace &&
                      nextCommand &&
                      mark.owner === nextCommand.name &&
                      !mark.peer &&
                      transaction.isUserEvent("input.type") &&
                      !view.compositionStarted &&
                      localRef.current.some(
                        (item) =>
                          item.name === nextCommand.name &&
                          (item.kind === "Mode" || item.name === "goal"),
                      )
                    ) {
                      queueMicrotask(() => {
                        if (
                          !disposed &&
                          !view.compositionStarted &&
                          view.state.doc.toString() === next
                        )
                          actionRef.current?.(
                            nextCommand.name,
                            view,
                            nextCommand.end,
                          );
                      });
                    }
                  }
                }
                if (!update.docChanged) return;
                if (!update.state.doc.length) reportSkillError(null);
                if (
                  update.transactions.some(typedSkillTrigger) ||
                  (externalCommands &&
                    view.hasFocus &&
                    update.state.doc.toString() === "/")
                ) {
                  // CodeMirror can open completion once this input update finishes.
                  queueMicrotask(() => {
                    if (!disposed && !skillLoading.current.submitting)
                      startCompletion(view);
                  });
                } else loadIfNeeded();
              }),
              tooltips({ parent: pickerHost.current!, position: "absolute" }),
              autocompletion({
                override: [
                  ...(externalCommands
                    ? [
                        localCommandCompletion(
                          () => localRef.current,
                          (name, view, end) =>
                            actionRef.current?.(name, view, end),
                        ),
                        acpCommandCompletion(
                          () => commands.current,
                          (name) => {
                            if (intent.current)
                              intent.current.current.peer = name;
                          },
                        ),
                      ]
                    : []),
                  ...(loadSkills
                    ? [
                        skillCompletion(loadCatalog, {
                          onError: (error) => {
                            if (
                              !disposed &&
                              !skillLoading.current.submitting &&
                              view.state.doc.length
                            )
                              reportSkillError(
                                error instanceof Error ? error.message : "",
                              );
                          },
                          commandNames: () =>
                            new Set(
                              [...commands.current, ...localRef.current].map(
                                (item) => item.name.toLowerCase(),
                              ),
                            ),
                        }),
                      ]
                    : []),
                ],
                activateOnTyping: false,
                defaultKeymap: false,
                icons: false,
                aboveCursor: true,
                tooltipClass: () => skillStyles.picker,
                optionClass: (option) => {
                  const source = (option as Partial<SkillOption>).source;
                  return source === "acp-command" ||
                    source === "Mode" ||
                    source === "Action"
                    ? skillStyles.option
                    : `${skillStyles.option} ${skillStyles.skillOption}`;
                },
                addToOptions: [
                  { position: 10, render: commandPickerIcon },
                  {
                    position: 90,
                    render: (option) => {
                      const key = (option as Partial<SkillOption>).source;
                      const label = key ? skillSourceLabel(key) : undefined;
                      if (!label) return null;
                      const source = document.createElement("span");
                      source.className = skillStyles.source;
                      source.textContent = t(label);
                      return source;
                    },
                  },
                ],
              }),
              Prec.highest(
                keymap.of([
                  ...completionKeymap,
                  { key: "Tab", run: acceptCompletion },
                ]),
              ),
            ]
          : [],
      ),
    });
    if (loadSkills) {
      view.dispatch({ effects: refreshSkills.of(undefined) });
      loadIfNeeded();
    }
    if (
      externalCommands &&
      !skillLoading.current.submitting &&
      view.hasFocus &&
      acpCommandPrefix(view.state.doc.toString())
    ) {
      startCompletion(view);
    }
    return () => {
      disposed = true;
    };
  }, [
    root,
    draft,
    doc,
    editor,
    skillContext,
    externalCommands,
    !!loadSkills,
    t,
  ]);
  useEffect(() => {
    report.current({ name: profile.display_name, color: profile.color });
  }, [profile]);
  const surface = (
    <>
      <div ref={host} />
      <div className={skillStyles.anchor}>
        <div className={skillStyles.pickerHeader}>
          <span>{t(externalCommands ? "Commands & skills" : "Skills")}</span>
          <button
            type="button"
            aria-label={t("Dismiss suggestions")}
            aria-keyshortcuts="Escape"
            title={t("Dismiss suggestions (Esc)")}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => {
              const view = currentView.current;
              if (view) {
                closeCompletion(view);
                view.focus();
              }
            }}
          >
            <X size={14} aria-hidden />
          </button>
        </div>
        <div ref={pickerHost} />
      </div>
    </>
  );
  return (
    <div className={predictionStyles.editor}>
      <div
        ref={isolateEditor ? attach : undefined}
        data-presence-anchor="composer"
        data-composer-host={isolateEditor ? "" : undefined}
      >
        {isolateEditor ? root && createPortal(surface, root) : surface}
      </div>
      {prediction && (
        <div className={predictionStyles.actions}>
          <Button
            variant="ghost"
            size="xs"
            className={predictionStyles.accept}
            aria-label={t("Use suggestion")}
            aria-keyshortcuts="Tab"
            tooltip
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => {
              const view = currentView.current;
              if (view && acceptRef.current?.(view)) view.focus();
            }}
          >
            <kbd className={predictionStyles.key} aria-hidden="true">
              {t("Tab")}
            </kbd>
            <span className={predictionStyles.touch} aria-hidden="true">
              {t("Use suggestion")}
            </span>
          </Button>
          <Button
            variant="ghost"
            size="icon-xs"
            className={predictionStyles.dismiss}
            aria-label={t("Dismiss suggestion")}
            aria-keyshortcuts="Escape"
            title={t("Dismiss suggestion (Esc)")}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => prediction.dismiss()}
          >
            <X aria-hidden="true" />
          </Button>
        </div>
      )}
    </div>
  );
}
