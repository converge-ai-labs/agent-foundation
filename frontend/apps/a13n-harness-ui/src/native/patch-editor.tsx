import { useTranslation } from "../i18n";
import { useMemo, useState } from "react";
import { Decoration, EditorView, GutterMarker, gutter } from "@codemirror/view";
import { EditorState } from "@codemirror/state";
import { Button } from "a13n-ui";
import { ArrowUp, ArrowDown } from "@phosphor-icons/react";
import type { Schema } from "../transport/client";
import { SourceEditor } from "../configuration/editor";
import { CaptureContext } from "./capture";
import type { LineRange } from "./buffer";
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

export function PatchEditor({
  value,
  threadId,
  disabled,
  openLine,
}: {
  value: Schema<"GitDiff">;
  threadId?: string;
  disabled: boolean;
  openLine?: (line: number) => void;
}) {
  const { t } = useTranslation();
  const text = value.text ?? "";
  const [range, setRange] = useState<LineRange>();
  const lines = useMemo(() => patchLines(text), [text]);
  const hunks = useMemo(
    () =>
      lines.flatMap((line, index) =>
        line.kind === "hunk" ? [{ line: index + 1 }] : [],
      ),
    [lines],
  );
  const [hunk, setHunk] = useState(-1);
  const extensions = useMemo(() => {
    const doc = EditorState.create({ doc: text }).doc;
    return [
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
  }, [lines, text]);
  return (
    <>
      <div className={styles.diffSummary}>
        <span title={t("Unified diff")}>
          {value.comparison === "staged"
            ? t("HEAD → index")
            : value.comparison === "unstaged"
              ? t("Index → worktree")
              : value.comparison === "branch"
                ? value.base_ref
                  ? t("{{base}} → HEAD", { base: value.base_ref })
                  : t("Branch → HEAD")
                : t("New file")}
        </span>
        <span className={styles.addedCount}>
          +{lines.filter((line) => line.kind === "addition").length}
        </span>
        <span className={styles.deletedCount}>
          −{lines.filter((line) => line.kind === "deletion").length}
        </span>
        <nav aria-label={t("Review changed lines")}>
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={t("Previous change")}
            title={t("Previous change")}
            disabled={hunk <= 0}
            onClick={() => setHunk(hunk - 1)}
          >
            <ArrowUp />
          </Button>
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={t("Next change")}
            title={t("Next change")}
            disabled={hunk >= hunks.length - 1}
            onClick={() => setHunk(hunk + 1)}
          >
            <ArrowDown />
          </Button>
        </nav>
        {range && openLine && lines[range.start_line - 1]?.newLine != null && (
          <Button
            size="sm"
            variant="ghost"
            disabled={disabled}
            onClick={() => openLine(lines[range.start_line - 1]!.newLine!)}
          >
            {t("Open selected line")}
          </Button>
        )}
      </div>
      <div className={`${styles.editor} ${styles.patchEditor}`}>
        <SourceEditor
          value={text}
          lineJump={hunks[hunk]}
          language="plain"
          fill
          readOnly
          wrap={false}
          extensions={extensions}
          label={t("Git patch with old and new file line numbers")}
          onSelection={setRange}
        />
      </div>
      {range && (
        <small className={styles.path}>
          {t("Selected patch lines {{start}}–{{end}} (including headers)", {
            start: range.start_line,
            end: range.end_line,
          })}
        </small>
      )}
      <CaptureContext
        source={{ diff: value }}
        threadId={threadId}
        selection={range}
        disabled={disabled}
      />
    </>
  );
}
