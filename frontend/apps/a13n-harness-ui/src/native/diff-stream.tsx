import {
  startTransition,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Button,
  Popover,
  PopoverPopup,
  PopoverTrigger,
  SegmentedControl,
} from "a13n-ui";
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowSquareOut,
  ArrowUp,
  CaretDoubleDown,
  CaretDoubleUp,
  CaretDown,
  CaretRight,
  MagnifyingGlass,
} from "@phosphor-icons/react";
import { useTranslation } from "../i18n";
import { useAppearance } from "../appearance/react";
import { readPreference, writePreference } from "../shell/preferences";
import { result } from "../transport/client";
import { useTransport } from "../transport/context";
import { ErrorNotice } from "../shell/ui";
import { DebugOnly } from "../shell/debug";
import { CaptureAction } from "./capture";
import {
  Changes,
  DiffFileIdentity,
  selectionKey,
  type DiffSelection,
} from "./changes";
import {
  PatchEditor,
  type PatchEditorHandle,
  type TooltipBounds,
  type ReadingAnchor,
} from "./patch-editor";
import { layoutPatch, parsePatch, type DiffMode } from "./patch";
import { gitPath } from "./buffer";
import styles from "./native.module.css";

const noDiffChoices: DiffSelection[] = [];
const DIFF_WINDOW_SIZE = 32;
const DIFF_WINDOW_STEP = 12;
const DIFF_WINDOW_LEAD = 8;
const DIFF_WINDOW_MARGIN = 480;
const ESTIMATED_EXPANDED_HEIGHT = 180;
const ESTIMATED_COLLAPSED_HEIGHT = 40;
const DIFF_STALE_MS = 60_000;
const DIFF_GC_MS = 5 * 60_000;
const SPLIT_MIN_WIDTH = 560;

type CardReader = {
  read: () => ReadingAnchor | undefined;
  restore: (anchor: ReadingAnchor) => void;
};

function diffWindowStart(index: number, total: number) {
  const maxStart = Math.max(0, total - DIFF_WINDOW_SIZE);
  return Math.max(0, Math.min(maxStart, index - DIFF_WINDOW_LEAD));
}

type NearState = {
  aboveViewport: boolean;
};

export function DiffView({
  selection,
  threadId,
  openFile,
  choices = noDiffChoices,
  navigate,
  onVisibleChange,
  navigationRequest,
  showFilePicker = true,
  onCollapseSidebarForSplit,
  visible = true,
  toolbarHost,
}: {
  selection: DiffSelection;
  threadId?: string;
  openFile: (path: string, line?: number) => void;
  choices?: DiffSelection[];
  navigate?: (selection: DiffSelection) => void;
  onVisibleChange?: (selection: DiffSelection) => void;
  navigationRequest?: number;
  showFilePicker?: boolean;
  onCollapseSidebarForSplit?: () => void;
  visible?: boolean;
  toolbarHost?: HTMLElement | null;
}) {
  const { t } = useTranslation();
  const scroll = useRef<HTMLDivElement>(null);
  const cardNodes = useRef(new Map<string, HTMLElement>());
  const cardReaders = useRef(new Map<string, CardReader>());
  const reading = useRef<{
    key: string;
    anchor: ReadingAnchor;
    beforeSidebarCollapse: boolean;
  }>(undefined);
  const [preferredMode, setPreferredMode] = useState<DiffMode>(() =>
    readPreference("changes-diff-mode", "unified") === "split"
      ? "split"
      : "unified",
  );
  const [wideDiff, setWideDiff] = useState(false);
  const effectiveMode = wideDiff ? preferredMode : "unified";
  const splitDisabled = !wideDiff && !onCollapseSidebarForSplit;
  const { appearance } = useAppearance();
  const lineHeight = Math.ceil(appearance.sizes.code * 1.65);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const [nearViewport, setNearViewport] = useState<Map<string, NearState>>(
    () => new Map(),
  );
  const [scrollingUp, setScrollingUp] = useState(false);
  const bodyHeights = useMemo(
    () => new Map<string, number>(),
    [effectiveMode, lineHeight],
  );
  const cardHeights = useMemo(
    () => new Map<string, number>(),
    [effectiveMode, lineHeight],
  );
  const keys = useMemo(() => choices.map(selectionKey), [choices]);
  const selectedKey = selectionKey(selection);
  const choiceIndex = keys.indexOf(selectedKey);
  const index = choiceIndex < 0 ? keys.length : choiceIndex;
  // A deep link or picker can select a file outside the main Changes filter.
  const extra = choiceIndex < 0 ? selection : null;
  const entries = useMemo(
    () => (extra ? [...choices, extra] : choices),
    [choices, extra],
  );
  const entryKeys = useMemo(
    () => (extra ? [...keys, selectionKey(extra)] : keys),
    [keys, extra],
  );
  const [windowStart, setWindowStart] = useState(() =>
    diffWindowStart(index, entries.length),
  );
  const clampedStart = Math.min(
    windowStart,
    Math.max(0, entries.length - DIFF_WINDOW_SIZE),
  );
  const windowEnd = Math.min(entries.length, clampedStart + DIFF_WINDOW_SIZE);
  const pendingAnchor = useRef<{ key: string; offset: number }>(undefined);
  const wasVisible = useRef(false);
  const lastEntryKeys = useRef(entryKeys);
  const request = navigationRequest ?? selectedKey;
  const handledNavigation = useRef<{
    request: typeof request;
    selection: string;
    awaitingChoices: boolean;
  }>(undefined);
  const programmaticTop = useRef<number>(undefined);
  const lastScrollTop = useRef(0);
  const canPick = !!navigate && showFilePicker;
  const allCollapsed = entryKeys.every((key) => collapsed.has(key));

  const estimatedCardHeight = (key: string) =>
    collapsed.has(key)
      ? ESTIMATED_COLLAPSED_HEIGHT
      : (cardHeights.get(key) ?? ESTIMATED_EXPANDED_HEIGHT);

  let topSpacerHeight = 0;
  for (let i = 0; i < clampedStart; i++)
    topSpacerHeight += estimatedCardHeight(entryKeys[i]!);
  let bottomSpacerHeight = 0;
  for (let i = windowEnd; i < entries.length; i++)
    bottomSpacerHeight += estimatedCardHeight(entryKeys[i]!);

  useEffect(() => {
    if (!canPick || !visible) setPickerOpen(false);
  }, [canPick, visible]);

  const rememberReading = (key: string, beforeSidebarCollapse = false) => {
    const anchor = cardReaders.current.get(key)?.read();
    reading.current = anchor && { key, anchor, beforeSidebarCollapse };
  };
  const latestSelection = useRef(selectedKey);
  latestSelection.current = selectedKey;
  const lastWidth = useRef(0);
  useLayoutEffect(() => {
    const root = scroll.current;
    if (!root || !visible) return;
    const measure = (width: number) => {
      if (!width) return;
      if (lastWidth.current >= SPLIT_MIN_WIDTH !== width >= SPLIT_MIN_WIDTH) {
        // The toolbar moves during sidebar collapse. Keep the anchor from
        // before that layout change until the Split layout can restore it.
        if (reading.current?.beforeSidebarCollapse) {
          reading.current.beforeSidebarCollapse = false;
        } else {
          rememberReading(latestSelection.current);
        }
        setWideDiff(width >= SPLIT_MIN_WIDTH);
      }
      lastWidth.current = width;
    };
    measure(root.clientWidth || root.getBoundingClientRect().width);
    const observer =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(([entry]) => {
            if (entry) measure(entry.contentRect.width);
          });
    observer?.observe(root);
    return () => observer?.disconnect();
  }, [visible]);

  const geometry = useRef({ effectiveMode, lineHeight });
  useLayoutEffect(() => {
    const previous = geometry.current;
    geometry.current = { effectiveMode, lineHeight };
    if (
      previous.effectiveMode === effectiveMode &&
      previous.lineHeight === lineHeight
    )
      return;
    const saved = reading.current;
    const root = scroll.current;
    if (!saved || !root || !visible) return;
    cardReaders.current.get(saved.key)?.restore(saved.anchor);
    programmaticTop.current = lastScrollTop.current = root.scrollTop;
  }, [effectiveMode, lineHeight, visible]);

  useLayoutEffect(() => {
    const root = scroll.current;
    const becameVisible = visible && !wasVisible.current;
    wasVisible.current = visible;
    if (!visible || !root) return;
    const targetInWindow = index >= clampedStart && index < windowEnd;
    if (lastEntryKeys.current !== entryKeys && !targetInWindow)
      handledNavigation.current = undefined;
    lastEntryKeys.current = entryKeys;
    const previous = handledNavigation.current;
    const choicesArrived = previous?.awaitingChoices && choices.length > 0;
    const navigateToFile =
      previous?.request !== request ||
      (choicesArrived && previous.selection === selectedKey);
    const align = (element: Element, offset = 0) => {
      const targetTop =
        root.scrollTop +
        element.getBoundingClientRect().top -
        root.getBoundingClientRect().top -
        offset;
      root.scrollTop = Math.max(0, targetTop);
      // The resulting scroll event may report a subpixel-adjusted position.
      programmaticTop.current = lastScrollTop.current = root.scrollTop;
    };
    if (navigateToFile) {
      pendingAnchor.current = undefined;
      setScrollingUp(false);
      const atEdge =
        (clampedStart > 0 && index - clampedStart < 3) ||
        (windowEnd < entries.length && windowEnd - index <= 4);
      const centered = diffWindowStart(index, entries.length);
      if ((!targetInWindow || atEdge) && clampedStart !== centered) {
        setWindowStart(centered);
        return;
      }
      const target = cardNodes.current.get(selectedKey);
      if (!target) return;
      handledNavigation.current = {
        request,
        selection: selectedKey,
        awaitingChoices: choices.length === 0,
      };
      setCollapsed((previous) => {
        if (!previous.has(selectedKey)) return previous;
        const next = new Set(previous);
        next.delete(selectedKey);
        return next;
      });
      align(target);
    } else {
      // Window shifts, collapse-all, and sticky-card collapse preserve reading position.
      const anchor = becameVisible
        ? { key: selectedKey, offset: 0 }
        : pendingAnchor.current;
      pendingAnchor.current = undefined;
      if (!anchor) return;
      const card = cardNodes.current.get(anchor.key);
      if (!card) return;
      align(card, anchor.offset);
    }
  }, [
    choices.length,
    clampedStart,
    collapsed,
    entries.length,
    entryKeys,
    index,
    request,
    selectedKey,
    visible,
    windowEnd,
  ]);

  useEffect(() => {
    const root = scroll.current;
    if (!visible || !root || typeof IntersectionObserver === "undefined")
      return;
    const observer = new IntersectionObserver(
      (observations) => {
        setNearViewport((previous) => {
          let changed = false;
          const next = new Map(previous);
          for (const observation of observations) {
            const key = (observation.target as HTMLElement).dataset.diffKey;
            if (!key) continue;
            if (
              observation.isIntersecting &&
              observation.intersectionRatio > 0
            ) {
              const rootTop = observation.rootBounds?.top;
              const aboveViewport =
                rootTop !== undefined &&
                observation.boundingClientRect.bottom <= rootTop;
              const existing = next.get(key);
              if (!existing || existing.aboveViewport !== aboveViewport) {
                next.set(key, { aboveViewport });
                changed = true;
              }
            } else if (next.delete(key)) {
              changed = true;
            }
          }
          return changed ? next : previous;
        });
      },
      // Look ahead both above and below the viewport; above-viewport cards without
      // a measured height stay deferred until the reader actually scrolls up.
      { root, rootMargin: "320px 0px 600px 0px", threshold: 0.001 },
    );
    for (let position = clampedStart; position < windowEnd; position++) {
      const card = cardNodes.current.get(entryKeys[position]!);
      if (card) observer.observe(card);
    }
    return () => observer.disconnect();
  }, [clampedStart, entryKeys, visible, windowEnd]);

  useLayoutEffect(() => {
    const mounted = new Set(entryKeys.slice(clampedStart, windowEnd));
    setNearViewport((previous) => {
      let pruned = false;
      for (const key of previous.keys()) {
        if (!mounted.has(key)) {
          pruned = true;
          break;
        }
      }
      if (!pruned) return previous;
      const next = new Map<string, NearState>();
      for (const [key, state] of previous)
        if (mounted.has(key)) next.set(key, state);
      return next;
    });
  }, [clampedStart, entryKeys, windowEnd]);

  const indexAtScrollOffset = (offset: number) => {
    let accumulated = 0;
    for (let i = 0; i < entries.length; i++) {
      accumulated += estimatedCardHeight(entryKeys[i]!);
      if (accumulated > offset) return i;
    }
    return Math.max(0, entries.length - 1);
  };

  const syncScroll = () => {
    const root = scroll.current;
    if (!visible || !root || !entries.length) return;
    const scrollTop = root.scrollTop;
    const direction = scrollTop - lastScrollTop.current;
    const expected = programmaticTop.current;
    programmaticTop.current = undefined;
    lastScrollTop.current = scrollTop;
    if (expected !== undefined && Math.abs(scrollTop - expected) <= 1) return;
    if (handledNavigation.current)
      handledNavigation.current.awaitingChoices = false;
    if (direction < 0 && !scrollingUp) setScrollingUp(true);
    else if (direction > 0 && scrollingUp) setScrollingUp(false);

    const mountedCards: { position: number; element: HTMLElement }[] = [];
    for (let position = clampedStart; position < windowEnd; position++) {
      const element = cardNodes.current.get(entryKeys[position]!);
      if (element) mountedCards.push({ position, element });
    }
    if (!mountedCards.length) return;

    const top = root.getBoundingClientRect().top;
    const firstCardTop = mountedCards[0]!.element.getBoundingClientRect().top;
    const lastCardBottom =
      mountedCards[mountedCards.length - 1]!.element.getBoundingClientRect()
        .bottom;
    const jumpedAboveWindow = clampedStart > 0 && firstCardTop > top + 1;
    const jumpedBelowWindow =
      windowEnd < entries.length && lastCardBottom < top;
    if (jumpedAboveWindow || jumpedBelowWindow) {
      const targetIndex = indexAtScrollOffset(scrollTop);
      const nextStart = diffWindowStart(targetIndex, entries.length);
      if (nextStart !== clampedStart) setWindowStart(nextStart);
      if (targetIndex !== index)
        startTransition(() => onVisibleChange?.(entries[targetIndex]!));
      return;
    }

    // Find the last mounted card whose start has passed the reading edge.
    let low = 0;
    let high = mountedCards.length;
    while (low < high) {
      const middle = Math.floor((low + high) / 2);
      if (mountedCards[middle]!.element.getBoundingClientRect().top <= top + 1)
        low = middle + 1;
      else high = middle;
    }
    const active = mountedCards[Math.max(0, low - 1)]!;
    const next = active.position;
    rememberReading(entryKeys[next]!);

    let nextStart = clampedStart;
    if (
      direction < 0 &&
      clampedStart > 0 &&
      top - firstCardTop < DIFF_WINDOW_MARGIN
    ) {
      nextStart = Math.max(
        0,
        clampedStart - DIFF_WINDOW_STEP,
        next - DIFF_WINDOW_SIZE + 1,
      );
    } else if (
      direction > 0 &&
      windowEnd < entries.length &&
      lastCardBottom - (top + root.clientHeight) < DIFF_WINDOW_MARGIN
    ) {
      nextStart = Math.min(
        clampedStart + DIFF_WINDOW_STEP,
        Math.max(0, entries.length - DIFF_WINDOW_SIZE),
        next,
      );
    }
    if (nextStart !== clampedStart) {
      pendingAnchor.current = {
        key: entryKeys[next]!,
        offset: active.element.getBoundingClientRect().top - top,
      };
      setWindowStart(nextStart);
    }
    if (next !== index)
      startTransition(() => onVisibleChange?.(entries[next]!));
  };

  const toggleCard = (key: string) => {
    const root = scroll.current;
    const card = cardNodes.current.get(key);
    const collapsing = !collapsed.has(key);
    // Keep a sticky card's header anchored when collapsing it mid-scroll.
    if (
      collapsing &&
      root &&
      card &&
      card.getBoundingClientRect().top < root.getBoundingClientRect().top - 1
    ) {
      pendingAnchor.current = { key, offset: 0 };
    }
    setCollapsed((previous) => {
      const next = new Set(previous);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  };

  const streamControls = (
    <div className={styles.diffHeaderActions}>
      <SegmentedControl
        label={t("Diff layout")}
        value={effectiveMode}
        className={styles.diffModeToggle}
        onValueChange={(mode) => {
          if (mode !== "unified" && mode !== "split") return;
          const collapseSidebar = mode === "split" && !wideDiff;
          rememberReading(selectedKey, collapseSidebar);
          setPreferredMode(mode);
          writePreference("changes-diff-mode", mode);
          if (collapseSidebar) onCollapseSidebarForSplit?.();
        }}
        options={[
          { value: "unified", label: t("Unified") },
          {
            value: "split",
            label: t("Split"),
            disabled: splitDisabled,
            tooltip: splitDisabled
              ? t("Widen the diff pane to use Split view")
              : undefined,
          },
        ]}
      />
      {entries.length > 1 && (
        <>
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={allCollapsed ? t("Expand all") : t("Collapse all")}
            title={allCollapsed ? t("Expand all") : t("Collapse all")}
            onClick={() => {
              pendingAnchor.current = { key: selectedKey, offset: 0 };
              setCollapsed(new Set(allCollapsed ? [] : entryKeys));
            }}
          >
            {allCollapsed ? <CaretDoubleDown /> : <CaretDoubleUp />}
          </Button>
          {navigate && (
            <nav
              className={styles.changeNavigation}
              aria-label={t("Review changed files")}
            >
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t("Previous file")}
                title={t("Previous file")}
                disabled={index <= 0}
                onClick={() => navigate(entries[index - 1]!)}
              >
                <ArrowLeft />
              </Button>
              <span>
                {index + 1} / {entries.length}
              </span>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t("Next file")}
                title={t("Next file")}
                disabled={index >= entries.length - 1}
                onClick={() => navigate(entries[index + 1]!)}
              >
                <ArrowRight />
              </Button>
            </nav>
          )}
        </>
      )}
    </div>
  );

  const portalControls = !canPick && Boolean(toolbarHost);
  const showToolbar = !portalControls;

  return (
    <section className={styles.diffStream} aria-label={t("Reviewed Git diff")}>
      {portalControls &&
        toolbarHost &&
        streamControls &&
        createPortal(streamControls, toolbarHost)}
      {showToolbar && (
        <div className={styles.diffToolbar}>
          {canPick && (
            <div className={styles.diffPickerSlot}>
              <Popover open={pickerOpen} onOpenChange={setPickerOpen}>
                <PopoverTrigger
                  render={
                    <Button
                      variant="ghost"
                      size="sm"
                      className={styles.diffPickerTrigger}
                      aria-label={t("Switch changed file")}
                      title={selection.path}
                    />
                  }
                >
                  <DiffFileIdentity path={selection.path} />
                  <CaretDown size={12} aria-hidden />
                </PopoverTrigger>
                <PopoverPopup
                  align="start"
                  className={styles.changePickerPopup}
                >
                  {pickerOpen && (
                    <div
                      className={`${styles.changePickerBody} a13n-scrollbar`}
                    >
                      <Changes
                        variant="picker"
                        threadId={threadId}
                        path={selection.repository_path}
                        selected={selection}
                        select={(next) => {
                          if (!next) return;
                          navigate(next);
                          setPickerOpen(false);
                        }}
                        openFile={(target) => {
                          setPickerOpen(false);
                          openFile(target);
                        }}
                      />
                    </div>
                  )}
                </PopoverPopup>
              </Popover>
            </div>
          )}
          {!portalControls && streamControls}
        </div>
      )}
      <div
        className={`${styles.diffScroll} a13n-scrollbar`}
        ref={scroll}
        onScroll={syncScroll}
      >
        {topSpacerHeight > 0 && (
          <div
            aria-hidden
            className={styles.diffSpacer}
            style={{ height: topSpacerHeight }}
          />
        )}
        {entries.slice(clampedStart, windowEnd).map((entry, offset) => {
          const position = clampedStart + offset;
          const key = entryKeys[position]!;
          const near = nearViewport.get(key);
          const allowNear =
            near !== undefined &&
            (!near.aboveViewport || scrollingUp || bodyHeights.has(key));
          return (
            <DiffCard
              key={key}
              entryKey={key}
              registerNode={(node) => {
                if (node) cardNodes.current.set(key, node);
                else cardNodes.current.delete(key);
              }}
              scrollRoot={scroll}
              selection={entry}
              nearby={
                visible &&
                (position === index || position === index + 1 || allowNear)
              }
              mode={effectiveMode}
              lineHeight={lineHeight}
              readers={cardReaders.current}
              bodyHeights={bodyHeights}
              cardHeights={cardHeights}
              collapsed={collapsed.has(key)}
              onToggle={() => toggleCard(key)}
              threadId={threadId}
              openFile={openFile}
            />
          );
        })}
        {bottomSpacerHeight > 0 && (
          <div
            aria-hidden
            className={styles.diffSpacer}
            style={{ height: bottomSpacerHeight }}
          />
        )}
        {entries.length > 1 && <div aria-hidden className={styles.diffTail} />}
      </div>
    </section>
  );
}

function DiffCard({
  selection,
  entryKey,
  registerNode,
  scrollRoot,
  nearby,
  bodyHeights,
  cardHeights,
  mode,
  lineHeight,
  readers,
  collapsed,
  onToggle,
  threadId,
  openFile,
}: {
  selection: DiffSelection;
  entryKey: string;
  registerNode: (node: HTMLElement | null) => void;
  scrollRoot: RefObject<HTMLDivElement | null>;
  nearby: boolean;
  bodyHeights: Map<string, number>;
  cardHeights: Map<string, number>;
  mode: DiffMode;
  lineHeight: number;
  readers: Map<string, CardReader>;
  collapsed: boolean;
  onToggle: () => void;
  threadId?: string;
  openFile: (path: string, line?: number) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const bodyId = useId();
  const card = useRef<HTMLElement>(null);
  const header = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const patchEditor = useRef<PatchEditorHandle>(null);
  const [captureError, setCaptureError] = useState<unknown>(null);
  const active = nearby && !collapsed;
  const diff = useQuery({
    queryKey: ["native", "diff", selection],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/host/git/diff", {
          params: { query: selection },
          signal,
        }),
      ),
    enabled: active,
    staleTime: DIFF_STALE_MS,
    gcTime: DIFF_GC_MS,
    refetchOnWindowFocus: false,
  });
  const value = active ? diff.data : undefined;
  useLayoutEffect(() => {
    const bodyEl = body.current;
    const cardEl = card.current;
    if (!value || !bodyEl) return;
    const measure = () => {
      const bodyHeight = bodyEl.getBoundingClientRect().height;
      if (bodyHeight > 0) bodyHeights.set(entryKey, bodyHeight);
      const cardHeight = cardEl?.getBoundingClientRect().height ?? 0;
      if (cardHeight > 0) cardHeights.set(entryKey, cardHeight);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(bodyEl);
    return () => observer.disconnect();
  }, [bodyHeights, cardHeights, entryKey, value]);
  const text = value?.presentation === "text" ? value.text : null;
  const patch = useMemo(
    () =>
      text == null ? null : parsePatch(text, value?.path, value?.original_path),
    [text, value?.path, value?.original_path],
  );
  const layouts = useMemo(() => patch && layoutPatch(patch), [patch]);
  const disabled = diff.isFetching || !!diff.error;
  const fullAxisLabel =
    selection.comparison === "staged"
      ? t("HEAD → index")
      : selection.comparison === "unstaged"
        ? t("Index → worktree")
        : selection.comparison === "branch"
          ? value?.base_ref
            ? t("{{base}} → HEAD", { base: value.base_ref })
            : t("Branch → HEAD")
          : t("New file");
  const compactAxisLabel =
    selection.comparison === "staged"
      ? t("Staged")
      : selection.comparison === "unstaged"
        ? t("Unstaged")
        : selection.comparison === "branch"
          ? (value?.base_ref ?? t("Committed"))
          : t("New", { context: "git" });
  const filePath = gitPath(selection.repository_path, selection.path);
  const toggleLabel = collapsed ? t("Expand diff") : t("Collapse diff");
  const getTooltipBounds = (): TooltipBounds | null => {
    const root = scrollRoot.current;
    if (!root) return null;
    const page = root.ownerDocument.documentElement;
    const { top, left } = root.getBoundingClientRect();
    const sticky = header.current?.getBoundingClientRect();
    return {
      top: Math.max(
        0,
        top,
        sticky && sticky.top <= top + 1 ? sticky.bottom : top,
      ),
      left: Math.max(0, left + root.clientLeft),
      bottom: Math.min(page.clientHeight, top + root.clientHeight),
      right: Math.min(
        page.clientWidth,
        left + root.clientLeft + root.clientWidth,
      ),
    };
  };
  useLayoutEffect(() => {
    if (!active) return;
    const edge = () =>
      (scrollRoot.current?.getBoundingClientRect().top ?? 0) +
      (header.current?.offsetHeight ?? 0);
    readers.set(entryKey, {
      read: () => patchEditor.current?.readAnchor(edge()),
      restore: (anchor) => patchEditor.current?.restoreAnchor(anchor, edge()),
    });
    return () => {
      readers.delete(entryKey);
    };
  }, [active, readers, entryKey, scrollRoot]);
  const jump = (direction: "next" | "prev") => {
    patchEditor.current?.jumpHunk(
      direction,
      (header.current?.offsetHeight ?? 0) + 4,
    );
  };

  return (
    <article
      ref={(node) => {
        card.current = node;
        registerNode(node);
      }}
      className={styles.diffCard}
      data-diff-key={entryKey}
      aria-label={`${selection.path} · ${fullAxisLabel}`}
    >
      <div className={styles.diffHeader} ref={header}>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={toggleLabel}
          title={toggleLabel}
          aria-expanded={!collapsed}
          aria-controls={bodyId}
          onClick={onToggle}
        >
          {collapsed ? <CaretRight /> : <CaretDown />}
        </Button>
        <div className={styles.diffFileLabel} title={selection.path}>
          <DiffFileIdentity path={selection.path} />
        </div>
        <span className={styles.diffSummary} title={fullAxisLabel}>
          <span className={styles.diffAxisBadge}>{compactAxisLabel}</span>
          {patch && (
            <>
              <span className={styles.addedCount}>+{patch.added}</span>
              <span className={styles.deletedCount}>−{patch.deleted}</span>
            </>
          )}
        </span>
        <div className={styles.diffHeaderActions}>
          {!collapsed && patch && patch.hunks.length > 1 && (
            <nav
              className={styles.changeNavigation}
              aria-label={t("Review changed lines")}
            >
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t("Previous change")}
                title={t("Previous change")}
                onClick={() => jump("prev")}
              >
                <ArrowUp />
              </Button>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t("Next change")}
                title={t("Next change")}
                onClick={() => jump("next")}
              >
                <ArrowDown />
              </Button>
            </nav>
          )}
          {!!layouts?.[mode].rows.length && (
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label={t("Find in patch")}
              title={t("Find in patch")}
              onClick={(event) =>
                patchEditor.current?.find(event.currentTarget)
              }
            >
              <MagnifyingGlass />
            </Button>
          )}
          {value && patch && (
            <CaptureAction
              source={{ diff: value }}
              threadId={threadId}
              disabled={disabled}
              iconOnly
              title={t("Add full diff to chat")}
              onError={setCaptureError}
            />
          )}
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t("Open in Files")}
            title={t("Open in Files")}
            onClick={() => openFile(filePath)}
          >
            <ArrowSquareOut />
          </Button>
        </div>
      </div>
      {captureError != null && (
        <div className={styles.diffCaptureError}>
          <ErrorNotice inline error={captureError} />
        </div>
      )}
      <div
        className={styles.diffBody}
        id={bodyId}
        hidden={collapsed}
        ref={body}
      >
        {!collapsed && (
          <>
            {active && (
              <ErrorNotice
                error={diff.error}
                retry={() => void diff.refetch()}
              />
            )}
            {!value && (!active || !diff.error) && (
              <div
                className={styles.diffPlaceholder}
                style={{ minHeight: bodyHeights.get(entryKey) }}
              >
                {active && diff.isFetching && (
                  <span role="status">{t("Reading comparison…")}</span>
                )}
              </div>
            )}
            {value && (
              <>
                {patch && layouts ? (
                  <PatchEditor
                    ref={patchEditor}
                    value={value}
                    threadId={threadId}
                    disabled={disabled}
                    patch={patch}
                    layouts={layouts}
                    mode={mode}
                    lineHeight={lineHeight}
                    scrollRoot={scrollRoot}
                    getTooltipBounds={getTooltipBounds}
                    findHost={header}
                    openLine={
                      selection.comparison === "unstaged" ||
                      selection.comparison === "untracked"
                        ? (line) => openFile(filePath, line)
                        : undefined
                    }
                  />
                ) : (
                  <p>
                    {value.presentation === "binary"
                      ? t(
                          "This isn't UTF-8 text. Open it in Files to attach the file instead.",
                        )
                      : t("No changes on this comparison axis.")}
                  </p>
                )}
                <DebugOnly>
                  <details className={styles.metadata}>
                    <summary>{t("Comparison version")}</summary>
                    <p>
                      {t("Repository: {{path}}", {
                        path: value.repository.root,
                      })}
                    </p>
                    <p>
                      {t("HEAD: {{head}}", {
                        head:
                          value.repository.head_oid ??
                          t("Empty tree (unborn HEAD)"),
                      })}
                    </p>
                    <p>
                      {t("Index: {{revision}}", {
                        revision: value.index_revision,
                      })}
                    </p>
                    <p>
                      {t("Diff revision: {{revision}}", {
                        revision: value.revision,
                      })}
                    </p>
                    <p>
                      {t("Git directory: {{path}}", {
                        path: value.repository.git_dir,
                      })}
                    </p>
                  </details>
                </DebugOnly>
              </>
            )}
          </>
        )}
      </div>
    </article>
  );
}
