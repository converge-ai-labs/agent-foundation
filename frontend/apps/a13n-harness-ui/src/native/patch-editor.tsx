import {
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type Ref,
} from "react";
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

const TOOLTIP_DISMISS_AFTER_ADD_MS = 1200;

export type TooltipBounds = {
  top: number;
  left: number;
  bottom: number;
  right: number;
};

export type PatchEditorHandle = {
  jumpHunk: (direction: "next" | "prev", topMargin: number) => void;
};

class FileLines extends GutterMarker {
  constructor(
    private readonly oldLine?: number,
    private readonly newLine?: number,
  ) {
    super();
  }
  eq(other: FileLines) {
    return this.oldLine === other.oldLine && this.newLine === other.newLine;
  }
  toDOM() {
    const span = document.createElement("span");
    const oldCell = document.createElement("span");
    oldCell.textContent = this.oldLine == null ? "" : String(this.oldLine);
    const newCell = document.createElement("span");
    newCell.textContent = this.newLine == null ? "" : String(this.newLine);
    span.append(oldCell, newCell);
    return span;
  }
}

type PatchTooltip = Tooltip & {
  end: number;
  range: LineRange;
  newLine?: number;
};

type SelectionPopup = { dom: HTMLElement; tooltip: PatchTooltip };

const setTooltipVisible = StateEffect.define<boolean>();

function firstMappedNewLine(
  lines: readonly PatchLine[],
  startLine: number,
  endLine: number,
) {
  for (let line = startLine; line <= endLine; line++) {
    const mapped = lines[line - 1]?.newLine;
    if (mapped != null) return mapped;
  }
  return undefined;
}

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
    const endLine = state.doc.lineAt(to - 1).number;
    const newLine = canOpen
      ? firstMappedNewLine(lines, startLine, endLine)
      : undefined;
    if (!canCapture && newLine == null) return null;
    return {
      pos: from,
      end: to,
      above: true,
      create,
      range: { start_line: startLine, end_line: endLine },
      newLine,
    };
  };
  const field = StateField.define<PatchTooltip | null>({
    create: tooltip,
    update(current, transaction) {
      for (const effect of transaction.effects) {
        if (effect.is(setTooltipVisible))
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
        view.dispatch({ effects: setTooltipVisible.of(true) });
    };
    const onFocusOut = (event: FocusEvent) => {
      if (!isInside(event.relatedTarget) && view.state.field(field))
        view.dispatch({ effects: setTooltipVisible.of(false) });
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || !view.state.field(field)) return;
      event.preventDefault();
      event.stopPropagation();
      if (!view.hasFocus) view.focus();
      view.dispatch({ effects: setTooltipVisible.of(false) });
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

type PatchEditorProps = {
  value: Schema<"GitDiff">;
  threadId?: string;
  disabled: boolean;
  openLine?: (line: number) => void;
  lines?: readonly PatchLine[];
  hunks?: readonly number[];
  getTooltipBounds?: () => TooltipBounds | null;
  ref?: Ref<PatchEditorHandle>;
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
  hunks: parsedHunks,
  getTooltipBounds,
  ref,
}: PatchEditorProps) {
  const { t } = useTranslation();
  const text = value.text ?? "";
  const [popup, setPopup] = useState<SelectionPopup | null>(null);
  const editorView = useRef<EditorView | null>(null);
  const lastHunkIndex = useRef(-1);
  const dismissTimer = useRef<number | undefined>(undefined);
  const boundsCallback = useRef(getTooltipBounds);
  boundsCallback.current = getTooltipBounds;

  const lines = useMemo(
    () => parsedLines ?? patchLines(text),
    [parsedLines, text],
  );
  const hunks = useMemo(
    () =>
      parsedHunks ??
      lines.flatMap((line, index) => (line.kind === "hunk" ? [index + 1] : [])),
    [parsedHunks, lines],
  );

  useEffect(() => {
    return () => {
      if (dismissTimer.current !== undefined)
        window.clearTimeout(dismissTimer.current);
    };
  }, [popup?.tooltip.pos, popup?.tooltip.end]);

  useImperativeHandle(
    ref,
    () => ({
      jumpHunk(direction, topMargin) {
        const view = editorView.current;
        if (!view || !hunks.length) return;
        const clampedLine = (lineNumber: number) =>
          view.state.doc.line(
            Math.max(1, Math.min(lineNumber, view.state.doc.lines)),
          );
        const currentLineNumber = view.state.doc.lineAt(
          view.state.selection.main.head,
        ).number;
        const selectedHunkIndex = hunks.indexOf(currentLineNumber);
        const hunkTops = hunks.map(
          (lineNumber) => view.lineBlockAt(clampedLine(lineNumber).from).top,
        );
        const bounds = boundsCallback.current?.();
        const contentTop = view.contentDOM.getBoundingClientRect().top;
        const readingY = bounds ? bounds.top - contentTop : 0;
        const viewportSpan = bounds
          ? Math.max(0, bounds.bottom - bounds.top)
          : 0;
        const hasGeometry =
          bounds != null &&
          viewportSpan > 0 &&
          (hunks.length > 1
            ? hunkTops[hunkTops.length - 1]! > hunkTops[0]!
            : view.contentHeight > 0);
        const selectedHunkVisible =
          selectedHunkIndex >= 0 &&
          (!hasGeometry ||
            (hunkTops[selectedHunkIndex]! >= readingY - 4 &&
              hunkTops[selectedHunkIndex]! <= readingY + viewportSpan));
        let targetIndex = -1;
        if (selectedHunkVisible) {
          targetIndex =
            direction === "next"
              ? Math.min(hunks.length - 1, selectedHunkIndex + 1)
              : Math.max(0, selectedHunkIndex - 1);
        } else if (hasGeometry) {
          if (direction === "next") {
            targetIndex = hunkTops.findIndex((top) => top > readingY + 4);
            if (targetIndex < 0) targetIndex = hunks.length - 1;
          } else {
            for (let i = hunkTops.length - 1; i >= 0; i--) {
              if (hunkTops[i]! < readingY - 4) {
                targetIndex = i;
                break;
              }
            }
            if (targetIndex < 0) targetIndex = 0;
          }
        } else {
          targetIndex =
            direction === "next"
              ? Math.min(hunks.length - 1, lastHunkIndex.current + 1)
              : Math.max(0, lastHunkIndex.current - 1);
        }
        lastHunkIndex.current = targetIndex;
        const targetPos = clampedLine(hunks[targetIndex]!).from;
        view.dispatch({
          selection: { anchor: targetPos },
          effects: EditorView.scrollIntoView(targetPos, {
            y: "start",
            yMargin: topMargin,
          }),
        });
      },
    }),
    [hunks],
  );

  const canCapture =
    value.presentation === "text" &&
    canCaptureThread(threadId) &&
    supportsLineRanges(text);
  const canOpen = Boolean(openLine);
  const extensions = useMemo(() => {
    const doc = EditorState.create({ doc: text }).doc;
    const captureView = ViewPlugin.define((view) => {
      editorView.current = view;
      return {
        destroy() {
          if (editorView.current === view) editorView.current = null;
        },
      };
    });
    const tooltipSpace = (view: EditorView) => {
      const provided = boundsCallback.current?.();
      if (provided) return provided;
      const page = view.dom.ownerDocument.documentElement;
      return {
        top: 0,
        left: 0,
        bottom: page.clientHeight,
        right: page.clientWidth,
      };
    };
    return [
      captureView,
      canCapture || canOpen
        ? [
            selectionTooltip(setPopup, lines, canCapture, canOpen),
            tooltips({ tooltipSpace }),
          ]
        : [],
      gutter({
        class: "cm-diffLineNumbers",
        lineMarker: (view, line) => {
          const info = lines[view.state.doc.lineAt(line.from).number - 1];
          return info && (info.oldLine != null || info.newLine != null)
            ? new FileLines(info.oldLine, info.newLine)
            : null;
        },
        initialSpacer: () => new FileLines(9999, 9999),
      }),
      EditorView.decorations.of(
        Decoration.set(
          lines.flatMap((line, index) => {
            if (index >= doc.lines || line.kind === "context") return [];
            return [
              Decoration.line({
                attributes: { class: `cm-diff-${line.kind}` },
              }).range(doc.line(index + 1).from),
            ];
          }),
        ),
      ),
      EditorView.theme({
        "&": {
          fontSize: "var(--harness-code-size, 12px)",
          background: "transparent",
        },
        ".cm-scroller": {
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
          minWidth: "4.5ch",
          textAlign: "right",
          paddingRight: "6px",
          fontVariantNumeric: "tabular-nums",
        },
        ".cm-diff-addition": { backgroundColor: "var(--diff-added)" },
        ".cm-diff-deletion": { backgroundColor: "var(--diff-deleted)" },
        ".cm-diff-hunk": {
          backgroundColor: "var(--diff-hunk)",
          color: "var(--a13n-secondary)",
        },
        ".cm-diff-metadata": {
          color: "var(--a13n-secondary)",
        },
      }),
    ];
  }, [canCapture, canOpen, lines, text]);
  const selectedNewLine = popup?.tooltip.newLine;
  const selectionKey = popup
    ? `${popup.tooltip.pos}:${popup.tooltip.end}`
    : undefined;
  return (
    <div className={styles.patchEditor}>
      <SourceEditor
        value={text}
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
                source={{ diff: value }}
                threadId={threadId}
                range={popup.tooltip.range}
                selectionKey={selectionKey}
                disabled={disabled}
                onAdded={() => {
                  if (dismissTimer.current !== undefined)
                    window.clearTimeout(dismissTimer.current);
                  dismissTimer.current = window.setTimeout(() => {
                    editorView.current?.dispatch({
                      effects: setTooltipVisible.of(false),
                    });
                  }, TOOLTIP_DISMISS_AFTER_ADD_MS);
                }}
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
