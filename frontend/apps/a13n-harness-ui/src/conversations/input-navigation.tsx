import { useConnectivity } from "../shell/connection";
import { useTranslation } from "../i18n";
import { useCallback, useEffect, useState, type RefObject } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import {
  Button,
  Popover,
  PopoverTrigger,
  PopoverPopup,
  PopoverTitle,
} from "a13n-ui";
import {
  ListBullets,
  CircleNotch,
  ArrowClockwise,
} from "@phosphor-icons/react";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { historySignal, retryHistoryRead, useHistoryRecovery } from "./queries";
import { inputAttachment, inputLongText } from "./input-content";
import type { LocalInput } from "./local-input";
import styles from "./input-navigation.module.css";

type InputItem = Pick<
  Schema<"TranscriptTurn">,
  "turn_id" | "preview" | "output_preview"
>;

export function InputNavigation({
  threadId,
  continuation,
  localInputs,
  turns,
  hasEarlier,
  hasLater = false,
  reader,
  revision,
  onSelect,
}: {
  threadId: string;
  continuation?: string | null;
  localInputs: LocalInput[];
  turns: Schema<"TranscriptTurn">[];
  hasEarlier: boolean;
  hasLater?: boolean;
  reader: RefObject<HTMLDivElement | null>;
  revision: unknown;
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const { owns } = useConnectivity();
  const [active, setActive] = useState<string>();
  const [open, setOpen] = useState(false);
  // On phones the trigger floats over prose, so it appears while reading moves.
  const [scrolling, setScrolling] = useState(false);
  const needsDirectory = !!continuation && (hasEarlier || hasLater);
  const query = useInfiniteQuery({
    queryKey: ["thread", threadId, "inputs", continuation],
    enabled: open && needsDirectory,
    staleTime: Infinity,
    retry: retryHistoryRead,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/inputs", {
          params: {
            path: { thread_id: threadId },
            query: {
              expected_continuation_id: continuation ?? undefined,
              cursor: pageParam,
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
  // Merge oldest-first directory pages with the currently loaded turns and
  // accepted local sends, deduplicating by turn_id so newer turns never vanish.
  const loadedById = new Map<string, InputItem>(
    turns.map((turn) => [turn.turn_id, turn]),
  );
  const directoryItems: InputItem[] = [];
  const seen = new Set<string>();
  for (const page of query.data?.pages ?? []) {
    for (const turn of page.turns) {
      if (seen.has(turn.turn_id)) continue;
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
    if (seen.has(turn.turn_id)) continue;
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
  const update = useCallback(() => {
    const element = reader.current;
    if (!element) return;
    const top = element.getBoundingClientRect().top + 80;
    const sections = [
      ...element.querySelectorAll<HTMLElement>("[data-turn-id]"),
    ];
    const current =
      sections.find(
        (section) => section.getBoundingClientRect().bottom > top,
      ) ?? sections.at(-1);
    setActive(current?.dataset.turnId);
  }, [reader]);
  useEffect(update, [update, revision]);
  useEffect(() => {
    const element = reader.current;
    if (!element) return;
    element.addEventListener("scroll", update, { passive: true });
    const resize =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(update);
    if (element.firstElementChild) resize?.observe(element.firstElementChild);
    return () => {
      element.removeEventListener("scroll", update);
      resize?.disconnect();
    };
  }, [reader, threadId, update]);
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
    setActive(id);
    onSelect(id);
  };
  const totalCount = directoryItems.length + tailItems.length;
  if (totalCount < 2 && !hasEarlier && !hasLater && !query.isError) return null;
  const localError = query.isError && !owns(query.error);
  const showLoadControl =
    !owns(query.error) && (query.isFetching || query.hasNextPage || localError);
  const tailNumbered =
    directoryItems.length > 0
      ? !query.hasNextPage && query.isSuccess
      : !hasEarlier;
  const moreLabel = query.isFetching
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
  const MoreIcon = query.isFetching
    ? CircleNotch
    : localError
      ? ArrowClockwise
      : undefined;
  const loadControl = showLoadControl ? (
    <Button
      variant="ghost"
      size="sm"
      className={styles.more}
      disabled={query.isFetching}
      onClick={loadMore}
    >
      {MoreIcon && (
        <MoreIcon
          aria-hidden="true"
          className={query.isFetching ? styles.spinner : undefined}
        />
      )}
      {moreLabel}
    </Button>
  ) : null;
  const renderItem = (item: InputItem, number?: number) => (
    <button
      type="button"
      key={item.turn_id}
      aria-current={active === item.turn_id ? "location" : undefined}
      onClick={() => select(item.turn_id)}
    >
      {number !== undefined && <small>{number}</small>}
      <span className={styles.menuPreview}>
        <span>{item.preview}</span>
        <span className={styles.menuOutput}>
          {t("Output: {{output}}", {
            output: item.output_preview || t("No saved output"),
          })}
        </span>
      </span>
    </button>
  );
  return (
    <div className={styles.root} data-revealed={scrolling || open || undefined}>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          render={
            <Button variant="ghost" size="icon-sm" className={styles.trigger} />
          }
          aria-label={t("Input history")}
          title={t("Input history")}
        >
          <ListBullets aria-hidden="true" />
        </PopoverTrigger>
        <PopoverPopup side="bottom" align="start" className={styles.menu}>
          <PopoverTitle>{t("Input history")}</PopoverTitle>
          <nav aria-label={t("Input history")}>
            {directoryItems.length === 0 && loadControl}
            {directoryItems.map((item, index) => renderItem(item, index + 1))}
            {directoryItems.length > 0 && tailItems.length > 0 && loadControl}
            {tailItems.map((item, index) =>
              renderItem(
                item,
                tailNumbered ? directoryItems.length + index + 1 : undefined,
              ),
            )}
            {directoryItems.length > 0 && tailItems.length === 0 && loadControl}
          </nav>
        </PopoverPopup>
      </Popover>
    </div>
  );
}
