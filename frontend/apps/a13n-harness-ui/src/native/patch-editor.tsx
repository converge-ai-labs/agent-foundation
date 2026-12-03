import {
  memo,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type Ref,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { ArrowDown, ArrowUp, X } from "@phosphor-icons/react";
import { Button, Input } from "a13n-ui";
import { codeTokenRoles, codeTokenVariables } from "a13n-ui/code-theme";
import { useTranslation } from "../i18n";
import { isFindShortcut } from "../platform/find-shortcut";
import type { Schema } from "../transport/client";
import type { TokenRange } from "../configuration/highlight-service";
import { canCaptureThread, DiffCaptureAction, downloadBlob } from "./capture";
import {
  MAX_DISPLAY_CHARS,
  hunkLabel,
  type DiffMode,
  type ParsedPatch,
  type PatchLayout,
  type PatchRow,
  type Span,
} from "./patch";
import { usePatchHighlighting } from "./patch-highlighting";
import {
  isCodeRow,
  nativePatchEndpoints,
  nativePatchSelection,
  patchCell,
  selectedPatchText,
  selectionDetails,
  type PatchSelection,
  type SelectionSide,
} from "./patch-selection";
import { lastAtOrBefore, usePatchWindow } from "./patch-window";
import styles from "./native.module.css";

const DISMISS_AFTER_ADD_MS = 1200;
export type TooltipBounds = {
  top: number;
  left: number;
  bottom: number;
  right: number;
};
export type ReadingAnchor = { raw: number; offset: number };
export type PatchEditorHandle = {
  find: (invoker: HTMLElement) => void;
  jumpHunk: (direction: "next" | "prev", topMargin: number) => void;
  readAnchor: (edge: number) => ReadingAnchor | undefined;
  restoreAnchor: (anchor: ReadingAnchor, edge: number) => void;
};

type Props = {
  value: Schema<"GitDiff">;
  patch: ParsedPatch;
  layouts: Record<DiffMode, PatchLayout>;
  mode: DiffMode;
  lineHeight: number;
  scrollRoot: RefObject<HTMLDivElement | null>;
  threadId?: string;
  disabled: boolean;
  openLine?: (line: number) => void;
  getTooltipBounds?: () => TooltipBounds | null;
  findHost?: RefObject<HTMLDivElement | null>;
  ref?: Ref<PatchEditorHandle>;
};

export function PatchEditor(props: Props) {
  return (
    <PatchDocument key={`${props.value.revision}:${props.mode}`} {...props} />
  );
}

function matchesRow(
  row: PatchRow | undefined,
  side: SelectionSide,
  needle: string,
) {
  if (!row) return false;
  if (row.kind !== "hunk") return row.text.toLowerCase().includes(needle);
  const { range, context } = hunkLabel(row.text, side);
  return `${range}${context}`.toLowerCase().includes(needle);
}

function PatchDocument({
  value,
  patch,
  layouts,
  mode,
  lineHeight,
  scrollRoot,
  threadId,
  disabled,
  openLine,
  getTooltipBounds,
  findHost,
  ref,
}: Props) {
  const { t } = useTranslation();
  const reader = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const left = useRef<HTMLDivElement>(null);
  const right = useRef<HTMLDivElement>(null);
  const [finding, setFinding] = useState(false);
  const [query, setQuery] = useState("");
  const [matchIndex, setMatchIndex] = useState(0);
  const findInput = useRef<HTMLInputElement>(null);
  const findPanel = useRef<HTMLDivElement>(null);
  const findInvoker = useRef<HTMLElement>(null);
  const layout = layouts[mode];
  const split = mode === "split" && !patch.fallback;
  const [selection, setSelection] = useState<PatchSelection>();
  const [dragging, setDragging] = useState<SelectionSide>();
  const dragSide = useRef<SelectionSide>(undefined);
  const nativeAnchor = useRef<{ range: Range; backward: boolean }>(undefined);
  const [selectionRows, setSelectionRows] = useState<readonly number[]>([]);
  const dismissed = useRef<string>(undefined);
  const gutterAnchor = useRef<{ side: SelectionSide; row: number }>(undefined);
  const focusRow = useRef<Partial<Record<SelectionSide, number>>>({});
  const pendingFocus = useRef<{ side: SelectionSide; row: number }>(undefined);
  const lastJump = useRef<{ index: number; top: number }>(undefined);
  const dismissTimer = useRef<number>(undefined);
  const canCapture = patch.supportsRanges && canCaptureThread(threadId);
  const { start, end, first, last } = usePatchWindow(
    scrollRoot,
    body,
    layout.rows.length,
    lineHeight,
  );
  const renderedRows = Array.from({ length: end - start }, (_, i) => start + i);
  for (const index of selectionRows) {
    if (index < start || index >= end) renderedRows.push(index);
  }
  renderedRows.sort((a, b) => a - b);
  const firstHunk =
    last > first ? Math.max(0, lastAtOrBefore(layout.hunkRows, first)) : 0;
  const lastHunk =
    last > first ? lastAtOrBefore(layout.hunkRows, last - 1) : -1;
  const highlight = usePatchHighlighting(
    patch,
    value.text ?? "",
    value.revision,
    value.path,
    value.original_path,
    firstHunk,
    lastHunk,
  );
  const details =
    selection && selectionDetails(layout, layouts.unified, selection);
  const selectionKey = selection && JSON.stringify(selection);
  const showActions =
    !dragging &&
    !!details &&
    (canCapture || (!!openLine && details.newLine != null));

  const needle = query.toLowerCase();
  const matches = useMemo(() => {
    if (!finding || !needle) return [];
    return layout.rows.flatMap(({ old, new: newer }, index) =>
      matchesRow(old, "old", needle) ||
      matchesRow(newer, split ? "new" : "unified", needle)
        ? [index]
        : [],
    );
  }, [finding, layout, needle, split]);
  const match = matches[matchIndex];

  function openFind(target: HTMLElement) {
    if (!findPanel.current?.contains(target)) findInvoker.current = target;
    setFinding(true);
    findInput.current?.focus();
    findInput.current?.select();
  }

  useLayoutEffect(() => {
    if (finding) findInput.current?.focus();
  }, [finding]);
  useLayoutEffect(() => {
    const viewport = scrollRoot.current;
    const content = body.current;
    if (match == null || !viewport || !content) return;
    const top = viewport.getBoundingClientRect().top;
    const panelBottom =
      findPanel.current?.getBoundingClientRect().bottom ?? top;
    viewport.scrollTop +=
      content.getBoundingClientRect().top +
      match * lineHeight -
      Math.max(top, panelBottom) -
      8;
  }, [match, needle, lineHeight, scrollRoot]);

  useImperativeHandle(
    ref,
    () => ({
      find: openFind,
      jumpHunk(direction, topMargin) {
        const viewport = scrollRoot.current;
        const content = body.current;
        const { hunkRows } = layout;
        if (!viewport || !content || !hunkRows.length) return;
        const edge = viewport.getBoundingClientRect().top + topMargin;
        const position =
          (edge - content.getBoundingClientRect().top) / lineHeight;
        const prev = lastJump.current;
        const index =
          prev && Math.abs(prev.top - viewport.scrollTop) < 1
            ? prev.index + (direction === "next" ? 1 : -1)
            : direction === "next"
              ? lastAtOrBefore(hunkRows, position + 4 / lineHeight) + 1
              : lastAtOrBefore(hunkRows, position - 4 / lineHeight);
        const target = Math.max(0, Math.min(index, hunkRows.length - 1));
        viewport.scrollTop +=
          content.getBoundingClientRect().top -
          edge +
          hunkRows[target]! * lineHeight;
        lastJump.current = { index: target, top: viewport.scrollTop };
      },
      readAnchor(edge) {
        if (!body.current || !layout.rows.length) return;
        const y = edge - body.current.getBoundingClientRect().top;
        const index = Math.max(
          0,
          Math.min(layout.rows.length - 1, Math.floor(y / lineHeight)),
        );
        const row = layout.rows[index]!;
        const raw = row.new?.rawPatchLine ?? row.old?.rawPatchLine;
        if (raw != null) return { raw, offset: y - index * lineHeight };
      },
      restoreAnchor(anchor, edge) {
        if (!scrollRoot.current || !body.current) return;
        const index = layout.rows.findIndex(
          ({ old, new: newer }) =>
            old?.rawPatchLine === anchor.raw ||
            newer?.rawPatchLine === anchor.raw,
        );
        if (index < 0) return;
        scrollRoot.current.scrollTop +=
          body.current.getBoundingClientRect().top -
          edge +
          index * lineHeight +
          Math.min(anchor.offset, lineHeight - 1);
      },
    }),
    [layout, lineHeight, scrollRoot],
  );

  useEffect(() => {
    const node = reader.current;
    if (!node) return;
    const doc = node.ownerDocument;
    let frame = 0;
    const read = () => {
      const native = doc.getSelection();
      const result = nativePatchSelection(node, native, layout);
      if (result && (!dragSide.current || result.side === dragSide.current)) {
        if (native) {
          const range = native.getRangeAt(0);
          nativeAnchor.current = {
            range: range.cloneRange(),
            backward:
              native.anchorNode !== range.startContainer ||
              native.anchorOffset !== range.startOffset,
          };
          const endpoints = nativePatchEndpoints(node, native);
          if (endpoints) {
            const { from, to } = endpoints;
            setSelectionRows((prev) =>
              prev[0] === from.index && (prev[1] ?? prev[0]) === to.index
                ? prev
                : from.index === to.index
                  ? [from.index]
                  : [from.index, to.index],
            );
          }
        }
        const key = JSON.stringify(result);
        if (dismissed.current !== key)
          setSelection((prev) =>
            JSON.stringify(prev) === key ? prev : result,
          );
        return;
      }
      if (
        dragSide.current &&
        native &&
        !native.isCollapsed &&
        native.anchorNode &&
        node.contains(native.anchorNode)
      ) {
        // user-select stops selection painting in the opposite column. Keep
        // the actual native range in the starting column as well.
        const saved = nativeAnchor.current;
        const valid = saved?.range;
        if (
          valid &&
          saved &&
          node.contains(valid.startContainer) &&
          node.contains(valid.endContainer)
        ) {
          const start = [valid.startContainer, valid.startOffset] as const;
          const end = [valid.endContainer, valid.endOffset] as const;
          native.setBaseAndExtent(
            ...(saved.backward
              ? ([...end, ...start] as const)
              : ([...start, ...end] as const)),
          );
        } else native.collapse(native.anchorNode, native.anchorOffset);
      }
      if (!dragSide.current && !popup.current?.contains(doc.activeElement)) {
        nativeAnchor.current = undefined;
        setSelectionRows((prev) => (prev.length ? [] : prev));
        dismissed.current = undefined;
        setSelection((prev) => (prev?.kind === "text" ? undefined : prev));
      }
    };
    const schedule = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(read);
    };
    const stop = () => {
      if (!dragSide.current) return;
      dragSide.current = undefined;
      setDragging(undefined);
      schedule();
    };
    doc.addEventListener("selectionchange", schedule);
    doc.addEventListener("pointerup", stop);
    doc.addEventListener("pointercancel", stop);
    return () => {
      cancelAnimationFrame(frame);
      doc.removeEventListener("selectionchange", schedule);
      doc.removeEventListener("pointerup", stop);
      doc.removeEventListener("pointercancel", stop);
    };
  }, [layout]);

  useEffect(
    () => () => window.clearTimeout(dismissTimer.current),
    [selectionKey],
  );

  const dismiss = (restore: boolean) => {
    if (selectionKey) dismissed.current = selectionKey;
    if (restore) {
      const active = selection?.side === "old" ? left.current : right.current;
      const target =
        selection?.kind === "gutter" &&
        active?.querySelector<HTMLElement>(
          `[data-gutter="${focusRow.current[selection.side]}"]`,
        );
      (target || active)?.focus({ preventScroll: true });
    }
    setSelection(undefined);
  };

  useLayoutEffect(() => {
    const overlay = popup.current;
    const viewport = scrollRoot.current;
    if (!showActions || !selection || !overlay || !viewport) return;
    const pane = selection.side === "old" ? left.current : right.current;
    if (!pane) return;
    let frame = 0;
    const place = () => {
      const frameRect = viewport.getBoundingClientRect();
      const clipping = getTooltipBounds?.() ?? frameRect;
      const paneRect = pane.getBoundingClientRect();
      const bounds = {
        top: clipping.top,
        bottom: clipping.bottom,
        left: Math.max(clipping.left, paneRect.left),
        right: Math.min(clipping.right, paneRect.right),
      };
      const rects = nativeAnchor.current?.range.getClientRects?.();
      const rect =
        rects &&
        Array.from(rects).find(
          (r) =>
            r.bottom > bounds.top &&
            r.top < bounds.bottom &&
            r.right > bounds.left &&
            r.left < bounds.right,
        );
      const { width, height } = overlay.getBoundingClientRect();
      const lastY = bounds.bottom - height;
      let y = bounds.top;
      if (frameRect.height) {
        if (selection.kind === "gutter") {
          const rowTop =
            body.current?.getBoundingClientRect().top ?? paneRect.top;
          const selectedTop = rowTop + selection.start * lineHeight;
          const selectedBottom = rowTop + (selection.end + 1) * lineHeight;
          const above = selectedTop - height - 4;
          const below = selectedBottom + 4;
          if (
            selectedBottom <= bounds.top ||
            selectedTop >= bounds.bottom ||
            (above < bounds.top && below > lastY)
          ) {
            overlay.style.visibility = "hidden";
            return;
          }
          y = above >= bounds.top ? above : below;
        } else {
          if (!rect || lastY < bounds.top) {
            overlay.style.visibility = "hidden";
            return;
          }
          const above = rect.top - height - 4;
          y = Math.max(
            bounds.top,
            Math.min(above >= bounds.top ? above : rect.bottom + 4, lastY),
          );
        }
      }
      overlay.style.visibility = "visible";
      const x = Math.max(
        bounds.left + 4,
        Math.min(rect?.left ?? bounds.left, bounds.right - width - 4),
      );
      overlay.style.left = `${x}px`;
      overlay.style.top = `${y}px`;
    };
    const schedule = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(place);
    };
    place();
    viewport.addEventListener("scroll", schedule, { passive: true });
    pane.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    const resize =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(schedule);
    resize?.observe(overlay);
    resize?.observe(viewport);
    return () => {
      cancelAnimationFrame(frame);
      viewport.removeEventListener("scroll", schedule);
      pane.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      resize?.disconnect();
    };
  }, [
    selection,
    showActions,
    scrollRoot,
    getTooltipBounds,
    start,
    end,
    lineHeight,
  ]);

  function focusGutter(side: SelectionSide, row: number) {
    focusRow.current[side] = row;
    const pane = side === "old" ? left.current : right.current;
    const target = pane?.querySelector<HTMLElement>(`[data-gutter="${row}"]`);
    if (target) {
      const previous = pane?.querySelector<HTMLElement>(
        `[data-gutter][tabindex="0"]`,
      );
      if (previous && previous !== target) previous.tabIndex = -1;
      target.tabIndex = 0;
      target.focus({ preventScroll: true });
    } else pendingFocus.current = { side, row };
    const viewport = scrollRoot.current;
    if (!viewport || !body.current) return;
    const root = viewport.getBoundingClientRect();
    const top = getTooltipBounds?.()?.top ?? root.top;
    const y = body.current.getBoundingClientRect().top + row * lineHeight;
    if (y < top) viewport.scrollTop += y - top;
    else if (y + lineHeight > root.bottom && root.height)
      viewport.scrollTop += y + lineHeight - root.bottom;
  }
  useLayoutEffect(() => {
    const requested = pendingFocus.current;
    if (!requested || requested.row < start || requested.row >= end) return;
    const pane = requested.side === "old" ? left.current : right.current;
    pane
      ?.querySelector<HTMLElement>(`[data-gutter="${requested.row}"]`)
      ?.focus({ preventScroll: true });
    pendingFocus.current = undefined;
  }, [start, end]);

  function selectGutter(side: SelectionSide, row: number, extend: boolean) {
    reader.current?.ownerDocument.getSelection()?.removeAllRanges();
    nativeAnchor.current = undefined;
    setSelectionRows([]);
    if (!extend || gutterAnchor.current?.side !== side)
      gutterAnchor.current = { row, side };
    const anchor = gutterAnchor.current!.row;
    focusGutter(side, row);
    setSelection({
      side,
      start: Math.min(row, anchor),
      end: Math.max(row, anchor),
      from: 0,
      to: 0,
      kind: "gutter",
    });
  }

  function column(side: SelectionSide) {
    const cells = [];
    let tabRow = focusRow.current[side];
    if (tabRow == null || tabRow < start || tabRow >= end) {
      tabRow = undefined;
      for (let index = start; index < end; index++) {
        const row = patchCell(layout, side, index);
        if (row && isCodeRow(row)) {
          tabRow = index;
          break;
        }
      }
    }
    let next = 0;
    const spacer = (until: number) => {
      if (until <= next) return;
      cells.push(
        <div
          key={`spacer-${next}`}
          aria-hidden
          style={{ height: (until - next) * lineHeight }}
        />,
      );
    };
    for (const index of renderedRows) {
      spacer(index);
      next = index + 1;
      const row = patchCell(layout, side, index);
      if (!row) {
        cells.push(
          <div aria-hidden key={index} className={styles.diffEmptySide} />,
        );
        continue;
      }
      const { oldLine, newLine } = row;
      const code = isCodeRow(row);
      const active =
        selection?.side === side &&
        selection.start <= index &&
        selection.end >= index;
      const tokenSide =
        side === "old" || row.kind === "deletion" ? "old" : "new";
      const sign =
        row.kind === "deletion" ? "−" : row.kind === "addition" ? "+" : "";
      const numberLabel =
        side === "old"
          ? t("Old line {{line}}", { line: oldLine })
          : side === "new"
            ? t("New line {{line}}", { line: newLine })
            : oldLine != null && newLine != null
              ? t("Old line {{old}}, new line {{new}}", {
                  old: oldLine,
                  new: newLine,
                })
              : oldLine != null
                ? t("Old line {{line}}", { line: oldLine })
                : t("New line {{line}}", { line: newLine });
      cells.push(
        <div
          key={index}
          className={styles.diffRow}
          data-kind={row.kind}
          data-find-match={
            index === match && matchesRow(row, side, needle) ? "" : undefined
          }
          data-selected={active && selection.kind === "gutter" ? "" : undefined}
        >
          {code && (
            <button
              type="button"
              className={styles.diffGutter}
              data-gutter={index}
              tabIndex={tabRow === index ? 0 : -1}
              aria-label={numberLabel}
              aria-pressed={active && selection.kind === "gutter"}
              onClick={(event) => selectGutter(side, index, event.shiftKey)}
              onKeyDown={(event) => {
                if (event.key !== "ArrowUp" && event.key !== "ArrowDown")
                  return;
                const step = event.key === "ArrowUp" ? -1 : 1;
                for (
                  let cursor = index + step;
                  cursor >= 0 && cursor < layout.rows.length;
                  cursor += step
                ) {
                  const target = patchCell(layout, side, cursor);
                  if (!target || !isCodeRow(target)) continue;
                  event.preventDefault();
                  if (event.shiftKey) {
                    gutterAnchor.current ??= { side, row: index };
                    selectGutter(side, cursor, true);
                  } else {
                    gutterAnchor.current = undefined;
                    setSelection(undefined);
                    focusGutter(side, cursor);
                  }
                  break;
                }
              }}
            >
              {side !== "new" && <span>{oldLine}</span>}
              {side !== "old" && <span>{newLine}</span>}
              <span className={styles.diffSign}>{sign}</span>
            </button>
          )}
          <PatchText
            row={row}
            index={index}
            side={side}
            tokens={highlight[tokenSide].get(row.rawPatchLine)}
            changed={layout.emphasis.get(row.rawPatchLine)}
            freeze={!!dragging || (active && selection.kind === "text")}
            marker={t("No newline at end of file")}
          />
        </div>,
      );
    }
    spacer(layout.rows.length);
    return (
      <div
        className={`${styles.diffColumn} a13n-scrollbar`}
        ref={side === "old" ? left : right}
        data-patch-column={side}
        data-locked={dragging && dragging !== side ? "" : undefined}
        aria-label={
          side === "old" ? t("Before") : side === "new" ? t("After") : undefined
        }
        role={split ? "group" : undefined}
        tabIndex={-1}
        onPointerDown={(event) => {
          const cell = (event.target as Element).closest<HTMLElement>(
            "[data-patch-text]",
          );
          if (event.button !== 0 || !cell) return;
          dismissed.current = undefined;
          // Keep at most the two native selection endpoints mounted when the
          // scroll window moves. The intervening text is copied from the model.
          if (!event.shiftKey) {
            nativeAnchor.current = undefined;
            setSelectionRows([Number(cell.dataset.patchText)]);
          }
          event.currentTarget.focus({ preventScroll: true });
          dragSide.current = side;
          setDragging(side);
        }}
      >
        <div
          className={styles.diffRows}
          style={
            { "--patch-line-width": `${longest[side]}ch` } as CSSProperties
          }
        >
          {cells}
        </div>
      </div>
    );
  }

  const longest = useMemo(() => {
    const result = { old: 0, new: 0, unified: 0 };
    if (layout.rows.length <= 250) return result;
    for (const { old, new: newer } of layout.rows) {
      if (old && isCodeRow(old))
        result.old = Math.max(
          result.old,
          Math.min(MAX_DISPLAY_CHARS, old.text.length),
        );
      if (newer && isCodeRow(newer)) {
        const side = split ? "new" : "unified";
        result[side] = Math.max(
          result[side],
          Math.min(MAX_DISPLAY_CHARS, newer.text.length),
        );
      }
    }
    return result;
  }, [layout, split]);

  const stepMatch = (step: number) => {
    if (matches.length)
      setMatchIndex(
        (current) => (current + step + matches.length) % matches.length,
      );
  };
  const search = finding && (
    <div
      className={styles.patchFind}
      role="search"
      aria-label={t("Find in patch")}
      ref={findPanel}
    >
      <Input
        ref={findInput}
        size="sm"
        aria-label={t("Find in patch")}
        placeholder={t("Find in patch")}
        value={query}
        onChange={(event) => {
          setQuery(event.target.value);
          setMatchIndex(0);
        }}
        onKeyDown={(event) => {
          if (event.key !== "Enter") return;
          event.preventDefault();
          stepMatch(event.shiftKey ? -1 : 1);
        }}
      />
      {!!query && (
        <span role="status">
          {matches.length ? matchIndex + 1 : 0} / {matches.length}
        </span>
      )}
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label={t("Previous match")}
        disabled={!matches.length}
        onClick={() => stepMatch(-1)}
      >
        <ArrowUp />
      </Button>
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label={t("Next match")}
        disabled={!matches.length}
        onClick={() => stepMatch(1)}
      >
        <ArrowDown />
      </Button>
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label={t("Close search")}
        onClick={closeFind}
      >
        <X />
      </Button>
    </div>
  );
  function closeFind() {
    setFinding(false);
    const invoker = findInvoker.current;
    (invoker?.isConnected ? invoker : reader.current)?.focus({
      preventScroll: true,
    });
  }

  return (
    <div
      className={styles.patchEditor}
      ref={reader}
      role="region"
      tabIndex={-1}
      aria-label={t("Git patch with old and new file line numbers")}
      style={
        {
          ...codeTokenVariables,
          "--patch-row-height": `${lineHeight}px`,
        } as CSSProperties
      }
      onCopy={(event) => {
        const native =
          reader.current &&
          nativePatchSelection(
            reader.current,
            reader.current.ownerDocument.getSelection(),
            layout,
          );
        const copy =
          native || (selection?.kind === "gutter" ? selection : undefined);
        if (!copy) return;
        event.clipboardData.setData(
          "text/plain",
          selectedPatchText(layout, copy),
        );
        event.preventDefault();
      }}
      onKeyDown={(event) => {
        if (isFindShortcut(event.nativeEvent)) {
          event.preventDefault();
          event.stopPropagation();
          openFind(event.target as HTMLElement);
          return;
        }
        if (
          finding &&
          event.key === "Escape" &&
          findPanel.current?.contains(event.target as Node)
        ) {
          event.preventDefault();
          event.stopPropagation();
          closeFind();
          return;
        }
        if (!showActions || !popup.current) return;
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          dismiss(true);
        } else if (
          event.key === "Tab" &&
          !event.shiftKey &&
          !popup.current.contains(event.target as Node) &&
          popup.current.style.visibility !== "hidden"
        ) {
          const button = popup.current.querySelector<HTMLElement>(
            "button:not(:disabled)",
          );
          if (button) {
            event.preventDefault();
            button.focus();
          }
        }
      }}
      onBlur={(event) => {
        if (
          event.relatedTarget &&
          !event.currentTarget.contains(event.relatedTarget)
        )
          dismiss(false);
      }}
    >
      {findHost?.current ? createPortal(search, findHost.current) : search}
      {!!patch.metadata.length && (
        <div className={styles.patchMetadata}>
          {patch.metadata.map((meta, i) => (
            <div key={i}>
              {meta.kind === "mode" ? (
                meta.from && meta.to ? (
                  t("Mode: {{from}} → {{to}}", meta)
                ) : meta.to ? (
                  t("New file · mode {{mode}}", { mode: meta.to })
                ) : (
                  t("Deleted file · mode {{mode}}", { mode: meta.from })
                )
              ) : meta.kind === "submodule" ? (
                <>
                  {t("Submodule: {{from}} → {{to}}", {
                    from: meta.from?.slice(0, 12) ?? "—",
                    to: meta.to?.slice(0, 12) ?? "—",
                  })}
                  {meta.dirty && <> · {t("Dirty")}</>}
                </>
              ) : (
                t(
                  meta.kind === "rename"
                    ? "Rename: {{from}} → {{to}}"
                    : "Copy: {{from}} → {{to}}",
                  meta,
                )
              )}
            </div>
          ))}
        </div>
      )}
      {(patch.fallback || patch.hasLongLines) && (
        <div className={styles.patchMetadata}>
          {patch.fallback === "conflict"
            ? t("Conflict · combined patch")
            : patch.fallback === "unrecognized"
              ? t("Raw patch · unrecognized format")
              : patch.fallback === "large"
                ? t("Large patch · bounded preview")
                : t("Long lines are shortened in the preview.")}
          {(patch.fallback === "large" || patch.hasLongLines) && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() =>
                downloadBlob(
                  new Blob([value.text ?? ""], { type: "text/x-diff" }),
                  `${value.path.split("/").at(-1) ?? "diff"}.patch`,
                )
              }
            >
              {t("Download patch")}
            </Button>
          )}
        </div>
      )}
      <div
        ref={body}
        className={styles.diffColumns}
        data-mode={split ? "split" : "unified"}
      >
        {split && column("old")}
        {column(split ? "new" : "unified")}
      </div>
      {showActions && details && (
        <div
          className={styles.diffSelectionTooltip}
          ref={popup}
          onMouseDown={(event) => event.preventDefault()}
        >
          {canCapture && (
            <DiffCaptureAction
              source={{ diff: value }}
              threadId={threadId}
              disabled={disabled}
              range={details.range}
              selectionKey={selectionKey}
              onAdded={() => {
                dismissTimer.current = window.setTimeout(
                  () => dismiss(false),
                  DISMISS_AFTER_ADD_MS,
                );
              }}
            />
          )}
          {openLine && details.newLine != null && (
            <Button
              size="sm"
              variant="ghost"
              disabled={disabled}
              onClick={() => openLine(details.newLine!)}
            >
              {t("Open selected line")}
            </Button>
          )}
          {canCapture && details.includesPaired && (
            <small>{t("Includes paired patch lines")}</small>
          )}
        </div>
      )}
    </div>
  );
}

const PatchText = memo(
  function PatchText({
    row,
    side,
    index,
    tokens,
    marker,
    changed: changes,
  }: {
    row: PatchRow;
    side: SelectionSide;
    index: number;
    tokens?: readonly TokenRange[];
    changed?: Span[];
    freeze: boolean;
    marker: string;
  }) {
    const content = row.text.slice(0, MAX_DISPLAY_CHARS);
    const ellipsis = row.text.length !== content.length ? "…" : "";
    const attrs = { "data-patch-text": index, "data-patch-side": side };
    if (row.kind === "hunk") {
      const { range, context } = hunkLabel(row.text, side);
      const displayContext = context.slice(
        0,
        Math.max(0, MAX_DISPLAY_CHARS - range.length),
      );
      return (
        <span className={styles.diffHunk} {...attrs}>
          {range.slice(0, MAX_DISPLAY_CHARS)}
          {displayContext && <span>{displayContext}</span>}
          {(context.length !== displayContext.length ||
            range.length > MAX_DISPLAY_CHARS) &&
            "…"}
        </span>
      );
    }
    if (row.kind === "marker")
      return (
        <span className={styles.diffMarker} {...attrs}>
          ⤶ {marker}
        </span>
      );
    if (!tokens?.length && !changes?.length)
      return (
        <code className={styles.diffCode} {...attrs}>
          {content}
          {ellipsis}
        </code>
      );
    const spans = [];
    let at = 0;
    let tok = 0;
    let change = 0;
    while (at < content.length) {
      while (tokens?.[tok] && tokens[tok]![1] <= at) tok++;
      while (changes?.[change] && changes[change]![1] <= at) change++;
      const token = tokens?.[tok];
      const mark = changes?.[change];
      const role =
        token && token[0] <= at ? codeTokenRoles[token[2]] : undefined;
      const changed = mark && mark[0] <= at;
      const next = Math.min(
        content.length,
        token ? (token[0] > at ? token[0] : token[1]) : content.length,
        mark ? (changed ? mark[1] : mark[0]) : content.length,
      );
      spans.push(
        <span
          key={at}
          data-syntax={role}
          data-emphasis={changed ? "" : undefined}
        >
          {content.slice(at, next)}
        </span>,
      );
      at = next;
    }
    return (
      <code className={styles.diffCode} {...attrs}>
        {spans}
        {ellipsis}
      </code>
    );
  },
  (previous, next) =>
    previous.row === next.row &&
    previous.side === next.side &&
    previous.index === next.index &&
    previous.marker === next.marker &&
    previous.changed === next.changed &&
    (next.freeze || previous.tokens === next.tokens),
);
