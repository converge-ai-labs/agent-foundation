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
import type { LocalInput } from "./local-input";
import styles from "./input-navigation.module.css";

export function InputNavigation({
  threadId,
  continuation,
  localInputs,
  turns,
  hasEarlier,
  reader,
  revision,
  onSelect,
}: {
  threadId: string;
  continuation?: string | null;
  localInputs: LocalInput[];
  turns: Schema<"TranscriptTurn">[];
  hasEarlier: boolean;
  reader: RefObject<HTMLDivElement | null>;
  revision: unknown;
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const { owns } = useConnectivity();
  const [active, setActive] = useState<string>();
  const [hovered, setHovered] = useState<number>();
  const [focused, setFocused] = useState<number>();
  const [open, setOpen] = useState(false);
  const [directoryRequested, setDirectoryRequested] = useState(false);
  // On phones the trigger floats over prose, so it appears while reading moves.
  const [scrolling, setScrolling] = useState(false);
  const waveOrigin = hovered ?? focused;
  const query = useInfiniteQuery({
    queryKey: ["thread", threadId, "inputs", continuation],
    enabled: !!continuation && directoryRequested,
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
  const items: Pick<
    Schema<"TranscriptTurn">,
    "turn_id" | "preview" | "output_preview"
  >[] = query.data?.pages.flatMap((page) => page.turns) ?? [...turns];
  for (const input of localInputs) {
    if (
      input.action !== "send" ||
      input.state !== "accepted" ||
      items.some((item) => item.turn_id === input.id)
    )
      continue;
    items.push({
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
    setActive(id);
    onSelect(id);
  };
  const canOpenDirectory = !!continuation && hasEarlier && !directoryRequested;
  if (
    items.length < 2 &&
    !canOpenDirectory &&
    !query.hasNextPage &&
    !query.isError
  )
    return null;
  const localError = query.isError && !owns(query.error);
  const moreLabel = query.isFetchingNextPage
    ? t("Loading more inputs")
    : localError
      ? t("Retry input navigation")
      : t("Load more inputs");
  const loadMore = () => {
    if (owns(query.error)) return;
    if (canOpenDirectory) {
      setDirectoryRequested(true);
      return;
    }
    if (query.isFetchNextPageError) void query.fetchNextPage();
    else if (localError) void retryRead();
    else if (query.hasNextPage) void query.fetchNextPage();
    else void query.refetch();
  };
  const canLoad =
    !owns(query.error) && (canOpenDirectory || query.hasNextPage || localError);
  const MoreIcon = query.isFetchingNextPage
    ? CircleNotch
    : localError
      ? ArrowClockwise
      : DotsThree;
  return (
    <>
      <nav
        className={styles.rail}
        aria-label={t("Input timeline")}
        onMouseLeave={() => setHovered(undefined)}
      >
        {items.map((item, index) => (
          <Tooltip key={item.turn_id}>
            <TooltipTrigger
              render={<button type="button" className={styles.tick} />}
              aria-label={t("Input {{number}}: {{preview}}", {
                number: index + 1,
                preview: item.preview,
              })}
              aria-current={active === item.turn_id ? "location" : undefined}
              data-proximity={
                waveOrigin === undefined
                  ? undefined
                  : Math.abs(index - waveOrigin)
              }
              delay={80}
              onMouseEnter={() => setHovered(index)}
              onFocus={() => setFocused(index)}
              onBlur={() => setFocused(undefined)}
              onClick={() => select(item.turn_id)}
            >
              <span aria-hidden="true" />
            </TooltipTrigger>
            <TooltipPopup
              side="right"
              align="center"
              className={styles.preview}
            >
              <small>{t("Input {{number}}", { number: index + 1 })}</small>
              <p>{item.preview}</p>
              <div className={styles.output}>
                <small>{t("Output")}</small>
                <p
                  className={
                    !item.output_preview ? styles.emptyOutput : undefined
                  }
                >
                  {item.output_preview || t("No saved output")}
                </p>
              </div>
            </TooltipPopup>
          </Tooltip>
        ))}
        {canLoad && (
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
        )}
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
          <PopoverPopup side="bottom" align="start" className={styles.menu}>
            <PopoverTitle>{t("Input history")}</PopoverTitle>
            <nav aria-label={t("Input history")}>
              {items.map((item, index) => (
                <button
                  type="button"
                  key={item.turn_id}
                  aria-current={
                    active === item.turn_id ? "location" : undefined
                  }
                  onClick={() => select(item.turn_id)}
                >
                  <small>{index + 1}</small>
                  <span className={styles.menuPreview}>
                    <span>{item.preview}</span>
                    <span className={styles.menuOutput}>
                      {t("Output: {{output}}", {
                        output: item.output_preview || t("No saved output"),
                      })}
                    </span>
                  </span>
                </button>
              ))}
            </nav>
            {canLoad && (
              <Button
                variant="ghost"
                size="sm"
                disabled={query.isFetching}
                onClick={loadMore}
              >
                {moreLabel}
              </Button>
            )}
          </PopoverPopup>
        </Popover>
      </div>
    </>
  );
}
