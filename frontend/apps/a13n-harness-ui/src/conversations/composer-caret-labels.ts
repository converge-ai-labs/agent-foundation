import { EditorView, ViewPlugin, type ViewUpdate } from "@codemirror/view";

type MeasuredLabel = {
  label: HTMLDivElement;
  position: { x: number; y: number } | null;
};

const labelTheme = EditorView.theme({
  ".cm-ySelectionInfo": { display: "none" },
  ".cm-composerCaretLabels": {
    position: "absolute",
    inset: "0",
    // Above the scroller, below the composer's interactive popups.
    zIndex: 1,
    pointerEvents: "none",
    userSelect: "none",
  },
  ".cm-composerCaretLabel": {
    position: "absolute",
    left: 0,
    top: 0,
    transform: "translateY(-100%)",
    visibility: "hidden",
    boxSizing: "border-box",
    width: "max-content",
    maxWidth: "min(160px, 100%)",
    padding: "0 4px",
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
    fontSize: "var(--a13n-text-body)",
    fontWeight: "500",
    lineHeight: "20px",
    borderRadius: "4px 4px 4px 0",
    borderTop: "2px solid",
    color: "var(--a13n-text)",
    backgroundColor: "var(--a13n-canvas)",
    boxShadow: "var(--a13n-shadow-subtle)",
  },
});

// Keep the CRDT selection widgets in CodeMirror. Only their labels escape the
// scroller, following the rendered caret even across wraps and inline widgets.
const labels = ViewPlugin.fromClass(
  class {
    layer: HTMLDivElement;
    labels = new Map<HTMLElement, HTMLDivElement>();

    constructor(view: EditorView) {
      this.layer = view.dom.ownerDocument.createElement("div");
      this.layer.className = "cm-composerCaretLabels";
      this.layer.setAttribute("aria-hidden", "true");
      view.dom.append(this.layer);
      this.docViewUpdate(view);
    }

    docViewUpdate(view: EditorView) {
      const previous = this.labels;
      this.labels = new Map();
      for (const caret of view.contentDOM.querySelectorAll<HTMLElement>(
        ".cm-ySelectionCaret",
      )) {
        let label = previous.get(caret);
        if (!label) {
          const info = caret.querySelector(".cm-ySelectionInfo");
          if (!info) continue;
          label = this.layer.ownerDocument.createElement("div");
          label.className = "cm-composerCaretLabel";
          label.textContent = info.textContent;
          label.style.borderTopColor = caret.style.borderColor;
          this.layer.append(label);
        }
        this.labels.set(caret, label);
        previous.delete(caret);
      }
      for (const label of previous.values()) label.remove();
      this.measure(view);
    }

    update({ view, geometryChanged }: ViewUpdate) {
      if (geometryChanged) this.measure(view);
    }

    measure(view: EditorView) {
      if (this.labels.size) view.requestMeasure(this.measureRequest);
    }

    measureRequest = {
      read: ({ scrollDOM }: EditorView) => {
        const scroller = scrollDOM.getBoundingClientRect();
        const left = scroller.left + scrollDOM.clientLeft;
        const top = scroller.top + scrollDOM.clientTop;
        const right = left + scrollDOM.clientWidth;
        const bottom = top + scrollDOM.clientHeight;
        const layer = this.layer.getBoundingClientRect();
        return Array.from(this.labels, ([caret, label]) => {
          const rect = caret.getBoundingClientRect();
          if (
            rect.bottom <= top ||
            rect.top >= bottom ||
            rect.right <= left ||
            rect.left >= right
          )
            return { label, position: null };
          const width = label.getBoundingClientRect().width;
          return {
            label,
            position: {
              x:
                Math.max(left, Math.min(rect.left, right - width)) - layer.left,
              y: Math.max(top, rect.top) - layer.top,
            },
          };
        });
      },
      write: (labels: MeasuredLabel[]) => {
        for (const { label, position } of labels) {
          label.style.visibility = position ? "visible" : "hidden";
          if (position) {
            label.style.left = `${position.x}px`;
            label.style.top = `${position.y}px`;
          }
        }
      },
    };

    destroy() {
      this.layer.remove();
    }
  },
  {
    eventObservers: {
      scroll(_event, view) {
        this.measure(view);
      },
    },
  },
);

export const composerCaretLabels = [labelTheme, labels];
