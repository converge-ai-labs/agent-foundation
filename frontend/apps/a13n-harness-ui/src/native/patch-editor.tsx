import { useMemo, useState } from "react";
import { createPortal } from "react-dom";
import {
  Decoration,
  EditorView,
  GutterMarker,
  ViewPlugin,
  gutter,
  showTooltip,
  tooltips,
  type Tooltip,
  type TooltipView,
} from "@codemirror/view";
import { EditorState, StateEffect, StateField } from "@codemirror/state";
import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import type { Schema } from "../transport/client";
import { SourceEditor } from "../configuration/editor";
import { canCaptureThread, DiffCaptureAction } from "./capture";
import { supportsLineRanges, type LineRange } from "./buffer";
import { patchLines, type PatchLine } from "./patch";
import styles from "./native.module.css";

class FileLines extends GutterMarker {
  constructor(readonly line: PatchLine) {
    super();
  }
  eq(other: FileLines) {
    return (
      this.line.oldLine === other.line.oldLine &&
      this.line.newLine === other.line.newLine
    );
  }
  toDOM() {
    const element = document.createElement("span");
    for (const value of [this.line.oldLine, this.line.newLine]) {
      const number = document.createElement("span");
      number.textContent = value?.toString() ?? "";
      element.append(number);
    }
    return element;
  }
}

type PatchTooltip = Tooltip & {
  end: number;
  range: LineRange;
  newLine?: number;
};

type SelectionPopup = { dom: HTMLElement; tooltip: PatchTooltip };

function selectionTooltip(
  publish: (popup: SelectionPopup | null) => void,
  lines: readonly PatchLine[],
  canCapture: boolean,
  canOpen: boolean,
) {
  // A stable constructor lets CodeMirror move the same tooltip DOM while
  // React replaces the action state only when the selection changes.
  const create = (view: EditorView): TooltipView => {
    const dom = view.dom.ownerDocument.createElement("div");
    dom.className = styles.diffSelectionTooltip;
    const report = () => {
      const tooltip = view.state.field(field);
      if (tooltip) publish({ dom, tooltip });
    };
    return {
      dom,
      offset: { x: 0, y: 6 },
      mount: report,
      update(update) {
        if (update.selectionSet || update.docChanged) report();
      },
      destroy() {
        publish(null);
      },
    };
  };
  const tooltip = (state: EditorState): PatchTooltip | null => {
    const { empty, from, to } = state.selection.main;
    if (empty) return null;
    const startLine = state.doc.lineAt(from).number;
    const newLine = canOpen ? lines[startLine - 1]?.newLine : undefined;
    if (!canCapture && newLine == null) return null;
    return {
      pos: from,
      end: to,
      above: true,
      create,
      range: {
        start_line: startLine,
        end_line: state.doc.lineAt(to - 1).number,
      },
      newLine,
    };
  };
  const setVisible = StateEffect.define<boolean>();
  const field = StateField.define<PatchTooltip | null>({
    create: tooltip,
    update(current, transaction) {
      for (const effect of transaction.effects) {
        if (effect.is(setVisible))
          return effect.value ? tooltip(transaction.state) : null;
      }
      return transaction.selection || transaction.docChanged
        ? tooltip(transaction.state)
        : current;
    },
    provide: (field) => showTooltip.from(field),
  });
  // The tooltip buttons live inside the view but outside its content DOM.
  const dismiss = ViewPlugin.define((view) => {
    const isInside = (target: EventTarget | null) =>
      target instanceof Node && view.dom.contains(target);
    const onFocusIn = (event: FocusEvent) => {
      if (
        !isInside(event.relatedTarget) &&
        !view.state.field(field) &&
        !view.state.selection.main.empty
      )
        view.dispatch({ effects: setVisible.of(true) });
    };
    const onFocusOut = (event: FocusEvent) => {
      if (!isInside(event.relatedTarget) && view.state.field(field))
        view.dispatch({ effects: setVisible.of(false) });
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || !view.state.field(field)) return;
      event.preventDefault();
      event.stopPropagation();
      if (!view.hasFocus) view.focus();
      view.dispatch({ effects: setVisible.of(false) });
    };
    view.dom.addEventListener("focusin", onFocusIn);
    view.dom.addEventListener("focusout", onFocusOut);
    view.dom.addEventListener("keydown", onKeyDown, true);
    return {
      destroy() {
        view.dom.removeEventListener("focusin", onFocusIn);
        view.dom.removeEventListener("focusout", onFocusOut);
        view.dom.removeEventListener("keydown", onKeyDown, true);
      },
    };
  });
  return [field, dismiss];
}

function selectionTooltipSpace(view: EditorView) {
  const page = view.dom.ownerDocument.documentElement;
  const stream = view.dom.closest<HTMLElement>(`.${styles.diffScroll}`);
  if (!stream)
    return {
      top: 0,
      left: 0,
      bottom: page.clientHeight,
      right: page.clientWidth,
    };
  const { top, left } = stream.getBoundingClientRect();
  const header = view.dom
    .closest(`.${styles.diffCard}`)
    ?.querySelector<HTMLElement>(`.${styles.diffHeader}`);
  // A fixed tooltip should stay inside the visible stream, including when
  // its editor is taller than the pane or the file header is sticky.
  return {
    top: Math.max(0, top + (header?.offsetHeight ?? 0)),
    left: Math.max(0, left + stream.clientLeft),
    bottom: Math.min(page.clientHeight, top + stream.clientHeight),
    right: Math.min(
      page.clientWidth,
      left + stream.clientLeft + stream.clientWidth,
    ),
  };
}

type PatchEditorProps = {
  value: Schema<"GitDiff">;
  threadId?: string;
  disabled: boolean;
  openLine?: (line: number) => void;
  lines?: readonly PatchLine[];
  lineJump?: { line: number; topMargin: number };
};

export function PatchEditor(props: PatchEditorProps) {
  // Equal patch text can have a different revision. Never carry selection or
  // capture feedback into that replacement document.
  return <PatchDocument key={props.value.revision} {...props} />;
}

function PatchDocument({
  value,
  threadId,
  disabled,
  openLine,
  lines: parsedLines,
  lineJump,
}: PatchEditorProps) {
  const { t } = useTranslation();
  const text = value.text ?? "";
  const [popup, setPopup] = useState<SelectionPopup | null>(null);
  const lines = useMemo(
    () => parsedLines ?? patchLines(text),
    [parsedLines, text],
  );
  const canCapture =
    value.presentation === "text" &&
    canCaptureThread(threadId) &&
    supportsLineRanges(text);
  const canOpen = Boolean(openLine);
  const extensions = useMemo(() => {
    const doc = EditorState.create({ doc: text }).doc;
    return [
      canCapture || canOpen
        ? [
            selectionTooltip(setPopup, lines, canCapture, canOpen),
            tooltips({ tooltipSpace: selectionTooltipSpace }),
          ]
        : [],
      gutter({
        class: "cm-diffLineNumbers",
        lineMarker: (view, line) =>
          new FileLines(lines[view.state.doc.lineAt(line.from).number - 1]),
      }),
      EditorView.decorations.of(
        Decoration.set(
          lines.map((line, index) =>
            Decoration.line({ class: `cm-diff-${line.kind}` }).range(
              doc.line(index + 1).from,
            ),
          ),
        ),
      ),
      EditorView.theme({
        // CodeMirror's base gutter layout sets display:flex !important.
        ".cm-gutters .cm-lineNumbers, .cm-gutters .cm-foldGutter": {
          display: "none !important",
        },
        ".cm-content, .cm-gutters": {
          fontFamily: "var(--a13n-mono)",
          lineHeight: "1.65",
        },
        ".cm-content": { minHeight: "0" },
        "&:has(.cm-content:focus-visible)": {
          outline: "1px solid var(--a13n-signal)",
          outlineOffset: "-1px",
        },
        // Opaque diff line fills would cover CodeMirror's default selection
        // layer. Draw the translucent selection above the text and fills.
        ".cm-selectionLayer": { zIndex: "1 !important", pointerEvents: "none" },
        ".cm-line": { paddingInline: "12px" },
        ".cm-diffLineNumbers .cm-gutterElement > span": { display: "flex" },
        ".cm-diffLineNumbers .cm-gutterElement > span > span": {
          minWidth: "3ch",
          textAlign: "right",
          paddingInline: "6px",
          boxSizing: "content-box",
        },
        ".cm-diffLineNumbers .cm-gutterElement > span > span + span": {
          borderLeft: "1px solid var(--a13n-border)",
        },
        ".cm-diff-addition": { backgroundColor: "var(--diff-added)" },
        ".cm-diff-deletion": { backgroundColor: "var(--diff-deleted)" },
        ".cm-diff-hunk": {
          backgroundColor: "var(--diff-hunk)",
          color: "var(--a13n-secondary)",
        },
        ".cm-diff-metadata": { color: "var(--a13n-secondary)" },
        ".cm-activeLine, .cm-activeLineGutter": {
          backgroundColor: "transparent",
        },
      }),
    ];
  }, [canCapture, canOpen, lines, text]);
  const selectedNewLine = popup?.tooltip.newLine;
  return (
    <div className={styles.patchEditor}>
      <SourceEditor
        value={text}
        lineJump={lineJump}
        language="plain"
        fill
        readOnly
        wrap={false}
        extensions={extensions}
        label={t("Git patch with old and new file line numbers")}
      />
      {popup &&
        createPortal(
          <div onMouseDown={(event) => event.preventDefault()}>
            {canCapture && (
              <DiffCaptureAction
                key={`${popup.tooltip.pos}:${popup.tooltip.end}`}
                source={{ diff: value }}
                threadId={threadId}
                range={popup.tooltip.range}
                disabled={disabled}
              />
            )}
            {openLine && selectedNewLine != null && (
              <Button
                size="sm"
                variant="ghost"
                disabled={disabled}
                onClick={() => openLine(selectedNewLine)}
              >
                {t("Open selected line")}
              </Button>
            )}
          </div>,
          popup.dom,
        )}
    </div>
  );
}
