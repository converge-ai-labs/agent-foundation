import { useConnectivity } from "../shell/connection";
import { useTranslation } from "../i18n";
import {
  useEffectEvent,
  useEffect,
  useRef,
  useState,
  type RefObject,
} from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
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
import { ListBullets } from "@phosphor-icons/react";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { historySignal, retryHistoryRead, useHistoryRecovery } from "./queries";
import { inputAttachment, inputLongText } from "./input-content";
import type { LocalInput } from "./local-input";
import styles from "./input-navigation.module.css";

const RECENT_INPUTS = 12;
type InputItem = Schema<"InputHistoryEntry">;
type InputPage = Schema<"InputHistoryPage">;
type NavigationProps = {
  threadId: string;
  continuation?: string | null;
  historyRevision: number;
  localInputs: LocalInput[];
  turns: Schema<"TranscriptTurn">[];
  reader: RefObject<HTMLDivElement | null>;
  pendingTurn?: string;
  onSelect: (id: string) => void;
};

export function InputNavigation(props: NavigationProps) {
  const { shareId } = useTransport();
  // A checkpoint can reuse the prior page. A different access grant, Thread or
  // rewritten history starts a new observer and closes any old history list.
  const scope = [
    props.threadId,
    shareId ?? null,
    props.historyRevision,
  ] as const;
  return <RecentInputs key={JSON.stringify(scope)} {...props} scope={scope} />;
}

type Scope = readonly [
  threadId: string,
  shareId: string | null,
  revision: number,
];

function useInputHistoryRequest(threadId: string) {
  const { client } = useTransport();
  return (
    signal: AbortSignal,
    { cursor, continuation }: { cursor?: string; continuation?: string | null },
  ) =>
    result(
      client.GET("/api/threads/{thread_id}/input-history", {
        params: {
          path: { thread_id: threadId },
          query: {
            expected_continuation_id: continuation ?? undefined,
            cursor,
            limit: RECENT_INPUTS,
          },
        },
        signal: historySignal(signal),
      }),
    );
}

function itemLabel(item: InputItem, empty: string) {
  const text = item.preview.trim().replace(/\s+/g, " ") || empty;
  return text.length > 96 ? `${text.slice(0, 95)}…` : text;
}

// The directory returns newest first. Accepted sends appear immediately at
// the end of the desktop rail and deduplicate against their saved turn ID.
function inputIdentity(item: InputItem) {
  return item.composer_source_id ?? item.turn_id;
}

function indexedInputs(saved: readonly InputItem[]) {
  return new Set(saved.flatMap((item) => [item.turn_id, inputIdentity(item)]));
}

function mergeInputs(saved: readonly InputItem[], local: readonly InputItem[]) {
  const savedIds = indexedInputs(saved);
  return [
    ...local.filter((item) => !savedIds.has(item.turn_id)).reverse(),
    ...saved,
  ];
}

function RecentInputs({
  threadId,
  continuation,
  historyRevision,
  localInputs,
  turns,
  reader,
  pendingTurn,
  onSelect,
  scope,
}: NavigationProps & { scope: Scope }) {
  const { t } = useTranslation();
  const { owns } = useConnectivity();
  const [active, setActive] = useState<string>();
  const [hovered, setHovered] = useState<string>();
  const [focused, setFocused] = useState<string>();
  const [open, setOpen] = useState(false);
  const selectedFromList = useRef(false);
  const [scrolling, setScrolling] = useState(false);
  const read = useInputHistoryRequest(threadId);
  const query = useQuery({
    queryKey: [
      "thread",
      threadId,
      "inputs",
      continuation ?? null,
      scope,
      "recent",
    ],
    enabled: !!continuation,
    staleTime: Infinity,
    retry: retryHistoryRead,
    queryFn: ({ signal }) => read(signal, { continuation }),
  });
  useHistoryRecovery(
    threadId,
    continuation,
    query.error,
    query.refetch,
    query.isSuccess,
  );
  const current =
    query.data?.history_revision === historyRevision ? query.data : undefined;
  const lastPage = useRef<InputPage>(undefined);
  useEffect(() => {
    if (current) lastPage.current = current;
  }, [current]);
  const page = current ?? lastPage.current;
  const accepted = localInputs.flatMap((input): InputItem[] => {
    if (input.action !== "send" || input.state !== "accepted") return [];
    const preview = input.parts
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
      .slice(0, 512);
    return [
      {
        turn_id: input.id,
        composer_source_id: input.id,
        preview: preview || t("Attachment"),
      },
    ];
  });
  // The transcript can reconcile a Send before the recent directory arrives.
  // Carry its preview through that gap, until a newer directory page settles.
  const awaitingDirectory = useRef<
    Map<string, { item: InputItem; source?: string | null }>
  >(new Map());
  const acceptedIds = new Set(accepted.map((item) => item.turn_id));
  const savedIds = indexedInputs(page?.turns ?? []);
  const awaiting = new Map(
    [...awaitingDirectory.current].filter(
      ([id, { source }]) =>
        !savedIds.has(id) &&
        (acceptedIds.has(id) || !current || current.continuation_id === source),
    ),
  );
  for (const item of accepted) {
    if (!savedIds.has(item.turn_id)) {
      const prior = awaiting.get(item.turn_id);
      awaiting.set(
        item.turn_id,
        prior ? { ...prior, item } : { item, source: continuation },
      );
    }
  }
  useEffect(() => {
    awaitingDirectory.current = awaiting;
  });
  const local = [...awaiting.values()].map(({ item }) => item);
  const items = mergeInputs(page?.turns ?? [], local)
    .slice(0, RECENT_INPUTS)
    .reverse();
  const wave = items.findIndex((item) => item.turn_id === (hovered ?? focused));
  const observed = new Set([
    ...items.map((item) => item.turn_id),
    ...turns
      .filter((turn) => turn.thread_message === false && !turn.schedule_origin)
      .map((turn) => turn.turn_id),
  ]);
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
      if (!observed.has(id)) continue;
      const rect = section.getBoundingClientRect();
      if (!rect.height) continue;
      if (rect.top <= top + 80) current = id;
      else {
        // The window may start in reports after a saved input that is no
        // longer mounted. Only use a predecessor confirmed by the directory.
        const index =
          page?.turns.findIndex((turn) => turn.turn_id === id) ?? -1;
        if (!current && index >= 0) current = page?.turns[index + 1]?.turn_id;
        firstAfter = { id, visible: rect.top < top + element.clientHeight };
        break;
      }
    }
    if (current || firstAfter) {
      setActive(current ?? (firstAfter?.visible ? firstAfter.id : undefined));
    } else {
      setActive((previous) =>
        previous && observed.has(previous) ? previous : undefined,
      );
    }
  });
  useEffect(() => {
    update();
  }, [turns, localInputs, page]);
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
  }, [reader]);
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
  if (
    !open &&
    !items.length &&
    !page?.next_cursor &&
    (!query.error || owns(query.error))
  )
    return null;
  return (
    <div className={styles.rail} data-revealed={scrolling || open || undefined}>
      <Popover
        open={open}
        onOpenChange={(next) => {
          if (next) selectedFromList.current = false;
          setOpen(next);
        }}
      >
        <PopoverTrigger
          render={
            <Button
              variant="ghost"
              size="icon-sm"
              className={styles.historyTrigger}
            />
          }
          aria-label={t("Input history")}
          aria-busy={!!pendingTurn || undefined}
          title={t("Input history")}
        >
          <ListBullets aria-hidden="true" />
        </PopoverTrigger>
        <PopoverPopup
          side="right"
          align="start"
          className={styles.menu}
          finalFocus={() => !selectedFromList.current}
        >
          <PopoverTitle>{t("Input history")}</PopoverTitle>
          {open && (
            <InputHistoryList
              scope={scope}
              recent={page}
              local={local}
              active={active}
              onSelect={(id) => {
                selectedFromList.current = true;
                setOpen(false);
                onSelect(id);
              }}
            />
          )}
        </PopoverPopup>
      </Popover>
      <nav
        className={styles.ticks}
        aria-label={t("Input timeline")}
        onMouseLeave={() => setHovered(undefined)}
      >
        {items.map((item, index) => (
          <Tooltip key={inputIdentity(item)}>
            <TooltipTrigger
              render={<button type="button" className={styles.tick} />}
              aria-label={itemLabel(item, t("Input"))}
              aria-current={active === item.turn_id ? "location" : undefined}
              aria-busy={pendingTurn === item.turn_id || undefined}
              data-proximity={wave < 0 ? undefined : Math.abs(index - wave)}
              delay={80}
              onMouseEnter={() => setHovered(item.turn_id)}
              onFocus={() => setFocused(item.turn_id)}
              onBlur={() => setFocused(undefined)}
              onClick={() => onSelect(item.turn_id)}
            >
              <span aria-hidden="true" />
            </TooltipTrigger>
            <TooltipPopup
              side="right"
              align="center"
              className={styles.preview}
            >
              <small>{t("Input")}</small>
              <p>{item.preview.trim() || t("Input")}</p>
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
      </nav>
    </div>
  );
}

function InputHistoryList({
  scope,
  recent,
  local,
  active,
  onSelect,
}: {
  scope: Scope;
  recent: InputPage | undefined;
  local: InputItem[];
  active?: string;
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { owns } = useConnectivity();
  const [threadId, , revision] = scope;
  // Start with the current recent page, then hold the list still while it is
  // open. The rail continues refreshing independently with the selected head.
  const [initial] = useState(() => ({ recent, local }));
  const read = useInputHistoryRequest(threadId);
  const query = useInfiniteQuery({
    queryKey: [
      "thread",
      threadId,
      "inputs",
      initial.recent?.continuation_id ?? null,
      scope,
      "list",
    ],
    staleTime: Infinity,
    initialData: initial.recent
      ? { pages: [initial.recent], pageParams: [undefined] }
      : undefined,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) => read(signal, { cursor: pageParam }),
    retry: retryHistoryRead,
    getNextPageParam: (page) =>
      page.history_revision === revision
        ? (page.next_cursor ?? undefined)
        : undefined,
  });
  const retry = useHistoryRecovery(
    threadId,
    undefined,
    query.error,
    query.refetch,
    query.isSuccess,
  );
  const saved =
    query.data?.pages
      .filter((page) => page.history_revision === revision)
      .flatMap((page) => page.turns) ?? [];
  const seen = indexedInputs(saved);
  // Keep the open list in place. Resolve its captured local Send to the
  // canonical saved target as soon as the independently refreshed rail knows it.
  const confirmed = new Map(
    recent?.turns.map((item) => [inputIdentity(item), item]),
  );
  const newest = initial.local
    .filter((item) => !seen.has(item.turn_id))
    .map((item) => confirmed.get(inputIdentity(item)) ?? item);
  const items = mergeInputs(saved, newest);
  const localError = query.isError && !owns(query.error);
  const list = useRef<HTMLElement>(null);
  const revealOnOpen = useEffectEvent(() => {
    const current = list.current?.querySelector<HTMLElement>("[aria-current]");
    if (
      list.current &&
      current &&
      current.offsetTop + current.offsetHeight > list.current.clientHeight
    ) {
      list.current.scrollTop = current.offsetTop;
    }
  });
  useEffect(() => revealOnOpen(), []);
  return (
    <nav
      ref={list}
      aria-label={t("Input history")}
      aria-busy={query.isFetching || undefined}
    >
      {items.map((item) => (
        <button
          type="button"
          key={inputIdentity(item)}
          aria-label={itemLabel(item, t("Input"))}
          aria-current={active === item.turn_id ? "location" : undefined}
          onClick={() => onSelect(item.turn_id)}
        >
          <span className={styles.menuPreview}>
            <span>{item.preview.trim() || t("Input")}</span>
            <span className={styles.menuOutput}>
              {item.output_preview || t("No saved output")}
            </span>
          </span>
        </button>
      ))}
      {(query.hasNextPage || localError) && (
        <div className={styles.menuAction}>
          <Button
            variant="ghost"
            size="sm"
            disabled={query.isFetching}
            onClick={() => {
              if (query.hasNextPage) void query.fetchNextPage();
              else void retry();
            }}
          >
            {query.isFetchingNextPage
              ? t("Loading more inputs")
              : localError
                ? t("Retry input navigation")
                : t("Load older inputs")}
          </Button>
        </div>
      )}
      {query.isPending && !items.length && (
        <p className={styles.menuStatus} role="status">
          {t("Loading history…")}
        </p>
      )}
    </nav>
  );
}
