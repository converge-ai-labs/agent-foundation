import { useConnectivity } from "../shell/connection";
import { useTranslation } from "../i18n";
import {
  useEffectEvent,
  useEffect,
  useRef,
  useState,
  type RefObject,
} from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import {
  Button,
  Popover,
  PopoverTrigger,
  PopoverPopup,
  PopoverTitle,
  Tooltip,
  TooltipTrigger,
  TooltipPopup,
} from "a13n-ui";
import {
  ListBullets,
  DotsThree,
  CircleNotch,
  ArrowClockwise,
} from "@phosphor-icons/react";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { historySignal, retryHistoryRead, useHistoryRecovery } from "./queries";
import { inputAttachment, inputLongText } from "./input-content";
import { inputSource, type LocalInput } from "./local-input";
import type { DisplayPart } from "./display-projection";
import styles from "./input-navigation.module.css";

type InputItem = Schema<"InputPreview">;

function isThreadMessage({ metadata }: Schema<"TranscriptPart">) {
  const ui = metadata?.harness_ui;
  return (
    metadata?.source_id === "a13n-harness-ui.thread-message-context" ||
    (!!ui && typeof ui === "object" && "thread_message" in ui)
  );
}

// Unlike scrollIntoView, this never moves the transcript or the page.
function revealCurrent(list: HTMLElement | null) {
  const current = list?.querySelector<HTMLElement>("[aria-current]");
  if (!list || !current || !list.clientHeight) return;
  const top = current.offsetTop;
  const bottom = top + current.offsetHeight;
  if (top < list.scrollTop) list.scrollTop = top;
  else if (bottom > list.scrollTop + list.clientHeight)
    list.scrollTop = bottom - list.clientHeight;
  return current;
}

export function InputNavigation({
  threadId,
  continuation,
  localInputs,
  turns,
  hasEarlier,
  hasLater = false,
  reader,
  entries,
  onSelect,
}: {
  threadId: string;
  continuation?: string | null;
  localInputs: LocalInput[];
  turns: Schema<"TranscriptTurn">[];
  hasEarlier: boolean;
  hasLater?: boolean;
  reader: RefObject<HTMLDivElement | null>;
  entries: Schema<"TranscriptEntry">[];
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { client, shareId } = useTransport();
  const inputsPath = shareId
    ? "/api/threads/{thread_id}/inputs"
    : "/api/threads/{thread_id}/display/inputs";
  const { owns } = useConnectivity();
  const [active, setActive] = useState<string>();
  const [hovered, setHovered] = useState<number>();
  const [focused, setFocused] = useState<number>();
  const [open, setOpen] = useState(false);
  // On phones the trigger floats over prose, so it appears while reading moves.
  const [scrolling, setScrolling] = useState(false);
  const waveOrigin = hovered ?? focused;
  const rail = useRef<HTMLElement>(null);
  const menu = useRef<HTMLElement>(null);
  const excluded = new Set<string>();
  const unknown = new Set<string>();
  let index = 0;
  for (const turn of turns) {
    if (turn.schedule_origin || turn.thread_message) excluded.add(turn.turn_id);
    else if (turn.thread_message == null) {
      // Hidden prefixes occupy ordinals but produce no entries. Inspect the
      // first request and its siblings, never a later steering request.
      while (
        index < entries.length &&
        entries[index].position < turn.input_position
      )
        index++;
      for (let i = index; i < entries.length; i++) {
        const entry = entries[i];
        if (
          entry.position >= turn.end_position ||
          entry.message_kind !== "request"
        )
          break;
        const primary = entry.parts.some((part: DisplayPart) => {
          const group = part.inputGroup ?? inputSource(part);
          return group ? group === turn.turn_id : i === index;
        });
        if (!primary) break;
        if (entry.parts.some(isThreadMessage)) {
          excluded.add(turn.turn_id);
          break;
        }
      }
      if (continuation && !excluded.has(turn.turn_id))
        unknown.add(turn.turn_id);
    }
  }
  const needsDirectory =
    !!continuation && (hasEarlier || hasLater || unknown.size > 0);
  const query = useInfiniteQuery({
    queryKey: ["thread", threadId, "inputs", continuation, inputsPath],
    enabled: needsDirectory,
    staleTime: Infinity,
    retry: retryHistoryRead,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      result(
        client.GET(inputsPath, {
          params: {
            path: { thread_id: threadId },
            query: {
              expected_continuation_id: continuation ?? undefined,
              cursor: pageParam,
              ...(shareId ? { navigation_only: true } : {}),
            },
          },
          signal: historySignal(signal),
        }),
      ),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const retryRead = useHistoryRecovery(
    threadId,
    continuation,
    query.error,
    query.refetch,
    query.isSuccess,
  );
  // Merge oldest-first directory pages with loaded turns and accepted local
  // sends, deduplicating by turn_id so newer ticks never vanish above 100 turns.
  const loadedById = new Map<string, InputItem>(
    turns.map((turn) => [turn.turn_id, turn]),
  );
  const directoryItems: InputItem[] = [];
  const seen = new Set(excluded);
  for (const page of query.data?.pages ?? []) {
    for (const turn of page.turns) {
      if (
        seen.has(turn.turn_id) ||
        ("thread_message" in turn && turn.thread_message) ||
        ("schedule_origin" in turn && turn.schedule_origin)
      )
        continue;
      seen.add(turn.turn_id);
      const loaded = loadedById.get(turn.turn_id);
      directoryItems.push(
        loaded && !turn.output_preview && loaded.output_preview
          ? { ...turn, output_preview: loaded.output_preview }
          : turn,
      );
    }
  }
  const tailItems: InputItem[] = [];
  for (const turn of turns) {
    if (seen.has(turn.turn_id) || unknown.has(turn.turn_id)) continue;
    seen.add(turn.turn_id);
    tailItems.push(turn);
  }
  for (const input of localInputs) {
    if (
      input.action !== "send" ||
      input.state !== "accepted" ||
      seen.has(input.id)
    )
      continue;
    seen.add(input.id);
    tailItems.push({
      turn_id: input.id,
      preview:
        input.parts
          .filter((part) => part.metadata?.display !== false)
          .map((part) => {
            const attachment = inputAttachment(part.metadata);
            return (
              inputLongText(part.metadata, attachment)?.preview ||
              (attachment?.name ?? part.text ?? "")
            );
          })
          .join(" ")
          .trim()
          .slice(0, 512) || t("Attachment"),
    });
  }
  const tailNumbered =
    directoryItems.length > 0
      ? !query.hasNextPage && query.isSuccess
      : !hasEarlier;
  const items = [...directoryItems, ...tailItems];
  const navigable = new Map(items.map((item, i) => [item.turn_id, i]));
  const predecessor = (id: string) => {
    const i = navigable.get(id)!;
    // Only the first tail item can have an unloaded gap before it.
    if (i === directoryItems.length && !tailNumbered)
      return { known: false, id: undefined };
    return { known: true, id: items[i - 1]?.turn_id };
  };
  const update = useEffectEvent(() => {
    const element = reader.current;
    if (!element) return;
    const top = element.getBoundingClientRect().top;
    let current: string | undefined;
    let firstAfter: { id: string; visible: boolean } | undefined;
    for (const section of element.querySelectorAll<HTMLElement>(
      "[data-turn-id]",
    )) {
      const id = section.dataset.turnId!;
      if (!navigable.has(id)) continue;
      const rect = section.getBoundingClientRect();
      if (!rect.height) continue;
      if (rect.top <= top + 80) {
        current = id;
        continue;
      }
      firstAfter = { id, visible: rect.top < top + element.clientHeight };
      break;
    }
    // A partial window can start in reports owned by an unmounted input.
    if (!current && firstAfter) {
      const prior = predecessor(firstAfter.id);
      if (prior.known)
        current = prior.id ?? (firstAfter.visible ? firstAfter.id : undefined);
    }
    if (current || firstAfter) setActive(current);
    else
      setActive((previous) =>
        previous && navigable.has(previous) ? previous : undefined,
      );
  });
  useEffect(() => {
    update();
  }, [entries, turns, localInputs, query.data, tailNumbered]);
  useEffect(() => {
    const element = reader.current;
    if (!element) return;
    const sync = () => update();
    element.addEventListener("scroll", sync, { passive: true });
    const resize =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(sync);
    if (element.firstElementChild) resize?.observe(element.firstElementChild);
    return () => {
      element.removeEventListener("scroll", sync);
      resize?.disconnect();
    };
  }, [reader, threadId]);
  useEffect(() => {
    if (!rail.current?.matches(":hover, :focus-within"))
      revealCurrent(rail.current);
  }, [active, query.data, waveOrigin]);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let revealed = false;
    const reveal = () => {
      revealed = true;
      setScrolling(true);
      clearTimeout(timer);
      timer = setTimeout(() => {
        revealed = false;
        setScrolling(false);
      }, 2000);
    };
    // Only the reader's own touch or wheel movement reveals the trigger, so a
    // jump that scrolls programmatically never covers the turn it lands on.
    // Momentum scrolling keeps a revealed trigger visible. Listen at the
    // document so a remounted reader element (for example after a workspace
    // layout change) still reveals; scroll does not bubble, so capture.
    const gesture = (event: Event) => {
      if (
        event.target instanceof Node &&
        reader.current?.contains(event.target)
      )
        reveal();
    };
    const scroll = (event: Event) => {
      if (revealed && event.target === reader.current) reveal();
    };
    const options = { capture: true, passive: true };
    document.addEventListener("touchmove", gesture, options);
    document.addEventListener("wheel", gesture, options);
    document.addEventListener("scroll", scroll, options);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("touchmove", gesture, options);
      document.removeEventListener("wheel", gesture, options);
      document.removeEventListener("scroll", scroll, options);
    };
  }, [reader]);
  const select = (id: string) => {
    setOpen(false);
    onSelect(id);
  };
  const localError = query.isError && !owns(query.error);
  const canLoad = !owns(query.error) && (query.hasNextPage || localError);
  if (items.length < 2 && !canLoad) return null;
  const moreLabel = query.isFetchingNextPage
    ? t("Loading more inputs")
    : localError
      ? t("Retry input navigation")
      : t("Load more inputs");
  const loadMore = () => {
    if (owns(query.error)) return;
    if (query.isFetchNextPageError) void query.fetchNextPage();
    else if (localError) void retryRead();
    else if (query.hasNextPage) void query.fetchNextPage();
    else void query.refetch();
  };
  const MoreIcon = query.isFetchingNextPage
    ? CircleNotch
    : localError
      ? ArrowClockwise
      : DotsThree;
  const preview = (item: InputItem) => item.preview.trim() || t("Input");
  const label = (item: InputItem, number?: number) => {
    if (number !== undefined && !item.preview.trim())
      return t("Input {{number}}", { number });
    const text = preview(item).replace(/\s+/g, " ");
    const short = text.length > 96 ? `${text.slice(0, 95)}…` : text;
    return number === undefined
      ? short
      : t("Input {{number}}: {{preview}}", { number, preview: short });
  };
  const renderTick = (
    item: InputItem,
    visualIndex: number,
    number?: number,
  ) => (
    <Tooltip key={item.turn_id}>
      <TooltipTrigger
        render={<button type="button" className={styles.tick} />}
        aria-label={label(item, number)}
        aria-current={active === item.turn_id ? "location" : undefined}
        data-proximity={
          waveOrigin === undefined
            ? undefined
            : Math.abs(visualIndex - waveOrigin)
        }
        delay={80}
        onMouseEnter={() => setHovered(visualIndex)}
        onFocus={() => setFocused(visualIndex)}
        onBlur={() => setFocused(undefined)}
        onClick={() => select(item.turn_id)}
      >
        <span aria-hidden="true" />
      </TooltipTrigger>
      <TooltipPopup side="right" align="center" className={styles.preview}>
        <small>
          {number !== undefined
            ? t("Input {{number}}", { number })
            : t("Input history")}
        </small>
        <p>{preview(item)}</p>
        <div className={styles.output}>
          <small>{t("Output")}</small>
          <p className={!item.output_preview ? styles.emptyOutput : undefined}>
            {item.output_preview || t("No saved output")}
          </p>
        </div>
      </TooltipPopup>
    </Tooltip>
  );
  const renderMenuButton = (item: InputItem, number?: number) => (
    <button
      type="button"
      key={item.turn_id}
      aria-label={label(item, number)}
      aria-current={active === item.turn_id ? "location" : undefined}
      onClick={() => select(item.turn_id)}
    >
      {number !== undefined && <small>{number}</small>}
      <span className={styles.menuPreview}>
        <span>{preview(item)}</span>
        <span className={styles.menuOutput}>
          {t("Output: {{output}}", {
            output: item.output_preview || t("No saved output"),
          })}
        </span>
      </span>
    </button>
  );
  const railMore = canLoad ? (
    <Button
      variant="ghost"
      size="icon-sm"
      aria-label={moreLabel}
      title={moreLabel}
      disabled={query.isFetching}
      onClick={loadMore}
    >
      <MoreIcon aria-hidden="true" />
    </Button>
  ) : null;
  const menuMore = canLoad ? (
    <Button
      variant="ghost"
      size="sm"
      disabled={query.isFetching}
      onClick={loadMore}
    >
      {moreLabel}
    </Button>
  ) : null;
  return (
    <>
      <nav
        ref={rail}
        className={styles.rail}
        aria-label={t("Input timeline")}
        onMouseLeave={() => setHovered(undefined)}
      >
        {directoryItems.length === 0 && railMore}
        {directoryItems.map((item, index) =>
          renderTick(item, index, index + 1),
        )}
        {directoryItems.length > 0 && tailItems.length > 0 && railMore}
        {tailItems.map((item, index) =>
          renderTick(
            item,
            directoryItems.length + index,
            tailNumbered ? directoryItems.length + index + 1 : undefined,
          ),
        )}
        {directoryItems.length > 0 && tailItems.length === 0 && railMore}
      </nav>
      <div
        className={styles.mobile}
        data-revealed={scrolling || open || undefined}
      >
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger
            render={
              <Button
                variant="ghost"
                size="icon-sm"
                className={styles.mobileTrigger}
              />
            }
            aria-label={t("Input history")}
          >
            <ListBullets aria-hidden="true" />
          </PopoverTrigger>
          <PopoverPopup
            side="bottom"
            align="start"
            className={styles.menu}
            initialFocus={() => revealCurrent(menu.current) ?? true}
          >
            <PopoverTitle>{t("Input history")}</PopoverTitle>
            <nav ref={menu} aria-label={t("Input history")}>
              {directoryItems.length === 0 && menuMore}
              {directoryItems.map((item, index) =>
                renderMenuButton(item, index + 1),
              )}
              {directoryItems.length > 0 && tailItems.length > 0 && menuMore}
              {tailItems.map((item, index) =>
                renderMenuButton(
                  item,
                  tailNumbered ? directoryItems.length + index + 1 : undefined,
                ),
              )}
              {directoryItems.length > 0 && tailItems.length === 0 && menuMore}
            </nav>
          </PopoverPopup>
        </Popover>
      </div>
    </>
  );
}
