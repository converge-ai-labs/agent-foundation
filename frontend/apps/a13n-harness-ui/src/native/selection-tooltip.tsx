import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { StateEffect, StateField, type EditorState } from "@codemirror/state";
import {
  ViewPlugin,
  getTooltip,
  showTooltip,
  tooltips,
  type EditorView,
  type Tooltip,
  type TooltipView,
} from "@codemirror/view";
import type { LineRange } from "./buffer";
import styles from "./native.module.css";

const DISMISS_AFTER_ADD_MS = 1200;
const setTooltipVisible = StateEffect.define<boolean>();

type Selection = Tooltip & { end: number; range: LineRange };
type Popup = { dom: HTMLElement; tooltip: Selection; view: EditorView };

function selectionTooltip(publish: (popup: Popup | null) => void) {
  // Keep the tooltip DOM stable when CodeMirror moves it to a new selection.
  const create = (view: EditorView): TooltipView => {
    const dom = view.dom.ownerDocument.createElement("div");
    dom.className = styles.selectionTooltip;
    const report = () => {
      const tooltip = view.state.field(field);
      if (tooltip) publish({ dom, tooltip, view });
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
  const tooltip = (state: EditorState): Selection | null => {
    const { empty, from, to } = state.selection.main;
    if (empty) return null;
    const range = {
      start_line: state.doc.lineAt(from).number,
      end_line: state.doc.lineAt(to - 1).number,
    };
    return { pos: from, end: to, above: true, create, range };
  };
  const field = StateField.define<Selection | null>({
    create: tooltip,
    update(current, transaction) {
      for (const effect of transaction.effects) {
        if (effect.is(setTooltipVisible))
          return effect.value ? tooltip(transaction.state) : null;
      }
      // Selecting a Find match is navigation, not a deliberate text selection.
      if (transaction.docChanged || transaction.isUserEvent("select.search"))
        return null;
      return transaction.selection ? tooltip(transaction.state) : current;
    },
    provide: (field) => showTooltip.from(field),
  });
  const dismiss = ViewPlugin.define((view) => {
    const isInside = (target: EventTarget | null) => {
      if (!(target instanceof Node)) return false;
      const active = view.state.field(field);
      return (
        view.contentDOM.contains(target) ||
        (active && getTooltip(view, active)?.dom.contains(target))
      );
    };
    const onFocusIn = (event: FocusEvent) => {
      if (
        isInside(event.target) &&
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

function returnFocusToSelection({ dom, view }: Popup) {
  if (dom.contains(dom.ownerDocument.activeElement)) view.focus();
}

export function useSelectionTooltip({ enabled }: { enabled: boolean }) {
  const [popup, setPopup] = useState<Popup | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const extensions = useMemo(
    () =>
      enabled
        ? [
            selectionTooltip(setPopup),
            tooltips({
              tooltipSpace(view) {
                const { top, left, bottom, right } =
                  view.scrollDOM.getBoundingClientRect();
                const page = view.dom.ownerDocument.documentElement;
                return {
                  top: Math.max(0, top),
                  left: Math.max(0, left),
                  bottom: Math.min(page.clientHeight, bottom),
                  right: Math.min(page.clientWidth, right),
                };
              },
            }),
          ]
        : [],
    [enabled],
  );
  const key = popup ? `${popup.tooltip.pos}:${popup.tooltip.end}` : undefined;
  const dom = popup?.dom;
  useEffect(() => () => window.clearTimeout(timer.current), [dom, key]);
  const dismiss = () => {
    if (!popup) return;
    returnFocusToSelection(popup);
    popup.view.dispatch({ effects: setTooltipVisible.of(false) });
  };
  return {
    extensions,
    popup,
    key,
    dismiss,
    dismissAfterAdd() {
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(dismiss, DISMISS_AFTER_ADD_MS);
    },
  };
}

export function SelectionTooltip({
  popup,
  children,
}: {
  popup: Popup | null;
  children: ReactNode;
}) {
  return (
    popup &&
    createPortal(
      <div
        onMouseDown={(event) => event.preventDefault()}
        // A keyboard-activated button can become disabled while the capture
        // is pending. Return focus to the selection before that causes blur.
        onClickCapture={() => returnFocusToSelection(popup)}
      >
        {children}
      </div>,
      popup.dom,
    )
  );
}
