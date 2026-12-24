import { useInitialHistoryFill } from "./opening";
import { earlierPrefetchEdge, useReaderScrollIntent } from "./reader-scroll";
import { WorkPanel } from "./work-activity";
import { ThreadLinksPanel } from "../native/thread-links";
import { BackgroundStateIcon } from "./background-state-icon";
import { TerminalWindow, Wrench, CirclesThree } from "@phosphor-icons/react";
import { ChildInputLabels } from "./input-content";
import {
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useMemo,
  useRef,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import { useTransport } from "../transport/context";
import { result } from "../transport/client";
import { useConnectivity } from "../shell/connection";
import { ErrorNotice } from "../shell/ui";
import { useBackground } from "./background-context";
import {
  backgroundKey,
  backgroundItems,
  SECTION_LABELS,
  targetSection,
  type BackgroundTarget,
  type BackgroundItem,
} from "./background-work";
import {
  BackgroundList,
  ChildStop,
  SubagentGlyph,
  ToolCancel,
} from "./background-card";
import { ConversationTranscript, EarlierHistoryBoundary } from "./transcript";
import {
  captureReadingAnchor,
  prependHeight,
  restoreReadingAnchor,
  type EarlierRead,
  type ReadingAnchor,
} from "./reading-anchor";
import { sourceText, parsed, describeTool } from "./tool-presentation";
import styles from "./background.module.css";
import { ModelIdentity } from "../shell/model-identity";
import { modelControlMessage } from "./model-control-messages";
import { ViewLink } from "../native/view-link";
import { useHistory, useThread, transcriptHistory } from "./queries";
import { useChildControlState } from "./child-controls";
import { ShellOutput } from "./tool-call";

export function BackgroundPanel({ target }: { target: BackgroundTarget }) {
  if (target.kind === "tasks" || target.kind === "notes")
    return (
      <WorkPanel
        threadId={target.threadId}
        section={target.kind}
        selection={target.selection}
      />
    );
  if (target.kind === "worktrees" || target.kind === "links")
    return (
      <ThreadLinksPanel threadId={target.threadId} section={target.kind} />
    );
  return <ExecutionPanel target={target} />;
}
function ExecutionPanel({ target }: { target: BackgroundTarget }) {
  const { t } = useTranslation();
  const bg = useBackground();
  const listed = bg.items.find(
    (item) => backgroundKey(item.target) === backgroundKey(target),
  );
  const { client } = useTransport();
  const captured = useQuery({
    queryKey: ["thread", target.threadId, "child-review", target.executionId],
    enabled:
      !listed && !bg.loading && target.kind === "child" && !!target.executionId,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/children", {
          params: {
            path: { thread_id: target.threadId },
            query: { execution_id: target.executionId },
          },
          signal,
        }),
      ),
  });
  const item =
    listed ??
    backgroundItems(
      target.threadId,
      captured.data?.executions ?? [],
      [],
      [],
      t,
    ).find((item) => backgroundKey(item.target) === backgroundKey(target));
  const section = targetSection(target);
  return (
    <section className={styles.panel} aria-label={target.title}>
      <header className={styles.panelHeader}>
        {target.kind === "child" ? (
          <SubagentGlyph id={target.id} running={item?.running} />
        ) : target.kind === "subagents" ? (
          <CirclesThree size={18} />
        ) : target.icon === "terminal" || target.kind === "process" ? (
          <TerminalWindow size={18} />
        ) : (
          <Wrench size={18} />
        )}
        <div className={styles.panelIdentity}>
          <h2 title={target.title}>
            {section ? t(SECTION_LABELS[section]) : target.title}
          </h2>
          {item?.child?.model && (
            <small className={styles.childModel}>
              <ModelIdentity
                name={item.child.model.name}
                modelIdentity={item.child.model.identity}
              />
              {modelControlMessage(
                item.child.model.thinking === "Provider default"
                  ? "Default"
                  : item.child.model.thinking,
                t,
              )}
            </small>
          )}
        </div>
        {section ? (
          <ViewLink
            getLink={() =>
              `${window.location.origin}/threads/${encodeURIComponent(target.threadId)}?native=${section}`
            }
          />
        ) : (
          <BackgroundStateIcon state={item?.state ?? "unavailable"} focusable />
        )}
        {item?.child && <ChildStop item={item} />}
        {item?.tool && <ToolCancel item={item} />}
      </header>
      {!section && <ErrorNotice error={bg.error} retry={bg.refresh} />}
      {section ? (
        <BackgroundList
          section={section === "subagents" ? "subagents" : "tools"}
        />
      ) : target.kind === "tool" ? (
        <ToolRecord target={target} item={item} />
      ) : !item ? (
        <p className={styles.empty}>
          {bg.loading || captured.isFetching
            ? t("Loading background work…")
            : t("This background item is unavailable.")}
        </p>
      ) : item.child ? (
        <ChildRecord key={item.child.child_thread_id} item={item} />
      ) : (
        <div className={styles.reader}>
          <h3>{t("Command")}</h3>
          <pre>{item.process?.command || t("Command unavailable")}</pre>
          <p>
            {t("Last observed state")}:{" "}
            <BackgroundStateIcon state={item.state} focusable />
          </p>
          {item.process?.exitCode !== undefined && (
            <p>
              {t("Exit code")}: {item.process.exitCode}
            </p>
          )}
          <p>{t("Inspection does not control or stop processes.")}</p>
          <p>{t("Output is in the corresponding tool call.")}</p>
        </div>
      )}
    </section>
  );
}
function ChildRecord({ item }: { item: BackgroundItem }) {
  const { t } = useTranslation();
  const bg = useBackground();
  const child = item.child!;
  const live = bg.display?.childOutput(child);
  const detail = useThread(
    child.child_thread_id,
    item.running
      ? (live?.recoveryCheckpoint ?? child.execution_id)
      : child.updated_at,
  );
  const readingAnchor = useRef<ReadingAnchor | undefined>(undefined);
  const history = useHistory(
    child.child_thread_id,
    detail.data?.continuation_id,
    !!detail.data,
    undefined,
    undefined,
    readingAnchor,
  );
  const page = history.data?.pages[0];
  const source = page?.continuation_id;
  const hasLater = !!page?.later_turns_cursor;
  const showLive = item.running && !hasLater;
  const blocks = showLive ? (live?.blocksAfter(source) ?? []) : [];
  const { entries, turns } = useMemo(
    () => transcriptHistory(history.data?.pages),
    [history.data],
  );
  const { state: controlState, update: updateControl } = useChildControlState(
    child.parent_thread_id,
    child.execution_id,
  );
  const reader = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const earlierRead = useRef<EarlierRead | null>(null);
  const earlierBoundary = JSON.stringify([
    history.data?.pages.findLast((page) => page.entries.length)?.entries[0]
      ?.position,
  ]);
  const intent = useReaderScrollIntent();
  const { canSubmit, canSubmitNow } = useConnectivity();
  const settled = useInitialHistoryFill(reader, {
    enabled: !!history.data,
    skip: detail.isError || history.isError || !!blocks.length,
    hasEarlier: history.hasNextPage,
    canLoad: !history.isPreviousHistory && canSubmit && !history.isFetching,
    source: history.openingSource,
    pageCount: history.data?.pages.length ?? 0,
    earlierCursor: history.data?.pages.at(-1)?.earlier_turns_cursor,
    load: history.loadOpeningEarlier,
  });
  const earlierError =
    history.isFetchNextPageError || history.openingEarlierFailed;
  const requestEarlier = (trigger: "scroll" | "edge" | "retry") => {
    const element = reader.current;
    if (
      !element ||
      !settled ||
      !canSubmitNow() ||
      !history.hasNextPage ||
      history.isPreviousHistory ||
      history.isFetching ||
      earlierRead.current ||
      (trigger !== "retry" && earlierError) ||
      (trigger === "edge" && element.scrollTop > 0) ||
      (trigger === "scroll" &&
        (follow.current ||
          element.scrollTop >= earlierPrefetchEdge(element.clientHeight)))
    )
      return;
    earlierRead.current = {
      source: history.openingSource,
      boundary: earlierBoundary,
      height: element.scrollHeight,
    };
    void history.fetchNextPage({ cancelRefetch: false });
  };
  const followLatest = () => {
    follow.current = true;
    earlierRead.current = null;
    readingAnchor.current = undefined;
    history.clearAnchor();
  };
  const positionReader = useEffectEvent(
    (element: HTMLDivElement, growth = 0) => {
      if (follow.current) {
        element.scrollTop = Math.max(
          0,
          element.scrollHeight - element.clientHeight,
        );
      } else if (
        !restoreReadingAnchor(element, readingAnchor.current, growth)
      ) {
        readingAnchor.current = captureReadingAnchor(element);
      }
      intent.sync(element);
    },
  );
  useLayoutEffect(() => {
    const element = reader.current;
    if (!element) return;
    if (history.anchorUnavailable) followLatest();
    const growth = prependHeight(
      earlierRead,
      element,
      history.openingSource,
      earlierBoundary,
      history.isFetchingNextPage,
    );
    positionReader(element, growth);
  });
  useLayoutEffect(() => {
    const element = reader.current;
    if (!element || !content.current || typeof ResizeObserver === "undefined")
      return;
    const observer = new ResizeObserver(() => positionReader(element));
    observer.observe(element);
    observer.observe(content.current);
    return () => observer.disconnect();
  }, [intent]);
  return (
    <>
      <div
        ref={reader}
        className={`${styles.reader} a13n-scrollbar`}
        data-execution-reader
        onWheel={(event) => {
          const element = event.currentTarget;
          const scrollable = element.scrollHeight > element.clientHeight + 1;
          if (scrollable) intent.gesture();
          else if (event.deltaY < 0) requestEarlier("edge");
        }}
        onTouchStart={intent.gesture}
        onTouchMove={intent.gesture}
        onPointerDown={intent.gesture}
        onPointerMove={(event) => {
          if (event.buttons) intent.gesture();
        }}
        onKeyDown={(event) => {
          if (["ArrowUp", "PageUp", "Home"].includes(event.key)) {
            const element = event.currentTarget;
            const scrollable = element.scrollHeight > element.clientHeight + 1;
            if (scrollable) intent.gesture();
            else requestEarlier("edge");
          }
        }}
        onScroll={() => {
          const element = reader.current!;
          const upward = intent.upward(element);
          if (upward) follow.current = false;
          else if (
            !follow.current &&
            !hasLater &&
            element.scrollHeight - element.clientHeight - element.scrollTop <= 1
          )
            followLatest();
          if (!follow.current)
            readingAnchor.current = captureReadingAnchor(element);
          if (upward) requestEarlier("scroll");
        }}
      >
        <ErrorNotice
          error={
            detail.error ??
            (history.isFetchNextPageError || history.isFetchPreviousPageError
              ? undefined
              : history.error)
          }
          retry={() =>
            void (detail.error ? detail.refetch() : history.retryRead())
          }
        />
        {!detail.isError &&
          history.isPending &&
          !entries.length &&
          !blocks.length && (
            <p role="status">{t("Loading subagent conversation…")}</p>
          )}
        <div
          ref={content}
          inert={!settled}
          style={{ visibility: settled ? undefined : "hidden" }}
        >
          {history.hasNextPage && (
            <EarlierHistoryBoundary
              loading={history.isFetchingNextPage}
              failed={earlierError}
              disabled={history.isPreviousHistory || !canSubmit}
              retry={() => requestEarlier("retry")}
            />
          )}
          <ChildInputLabels value={true}>
            <ConversationTranscript
              threadId={child.child_thread_id}
              entries={entries}
              turns={turns}
              blocks={blocks}
              localInputs={[]}
              continuation={source}
              running={showLive}
              gap={showLive && live?.gap}
            />
          </ChildInputLabels>
        </div>
        {child.failure && <p role="alert">{child.failure.message}</p>}
      </div>
      {hasLater && (
        <div className={styles.historyActions}>
          <Button
            variant="ghost"
            size="sm"
            loading={history.isFetchingPreviousPage}
            disabled={history.isPreviousHistory || history.isFetchingNextPage}
            onClick={() =>
              void history.fetchPreviousPage({ cancelRefetch: false })
            }
          >
            {t(
              history.isFetchPreviousPageError ? "Retry loading" : "Load newer",
            )}
          </Button>
          <Button variant="ghost" size="sm" onClick={followLatest}>
            {t("Back to latest")}
          </Button>
        </div>
      )}
      <ErrorNotice error={controlState.error} />
      {controlState.unknown && (
        <div className={styles.controlRecovery}>
          <p role="alert">
            {t("Couldn’t confirm delivery. Nothing was resent.")}
          </p>
          <Button variant="ghost" size="sm" onClick={bg.refresh}>
            {t("Refresh status")}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() =>
              updateControl({
                unknown: false,
                error: undefined,
                outcome: undefined,
              })
            }
          >
            {t("Allow new action")}
          </Button>
        </div>
      )}
    </>
  );
}
function ToolRecord({
  target,
  item,
}: {
  target: BackgroundTarget;
  item?: BackgroundItem;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const output = useQuery({
    queryKey: [
      "thread",
      target.threadId,
      "tool-executions",
      "output",
      target.id,
      item?.state,
    ],
    queryFn: ({ signal }) =>
      result(
        client.GET(
          "/api/threads/{thread_id}/tool-executions/{execution_id}/output",
          {
            params: {
              path: {
                thread_id: target.threadId,
                execution_id: target.id,
              },
            },
            signal,
          },
        ),
      ),
    refetchInterval: (query) =>
      (item?.running ?? query.state.data?.live) ? 2000 : false,
  });
  const input = item?.call?.input ?? parsed(output.data?.input);
  const tool = {
    id: target.id,
    name: item?.tool?.tool_name ?? output.data?.execution?.tool_name ?? "",
    input,
  };
  const info = describeTool(tool);
  return (
    <div className={`${styles.reader} a13n-scrollbar`}>
      <section>
        <h3>{t("Input")}</h3>
        <pre>
          {input != null
            ? info.shell
              ? info.command
              : sourceText(input)
            : t("Input unavailable")}
        </pre>
        {output.data?.input_truncated && <p>{t("Input truncated.")}</p>}
      </section>
      <section>
        <h3>{output.data?.live ? t("Live output") : t("Output")}</h3>
        <ErrorNotice error={output.error} retry={() => void output.refetch()} />
        {output.isPending && <p role="status">{t("Loading output…")}</p>}
        {output.data?.state === "pending" && (
          <p>
            {t(
              "Live output is unavailable for this tool. Its result will appear after completion.",
            )}
          </p>
        )}
        {output.data?.state === "expired" && <p>{t("Output expired.")}</p>}
        {output.data?.state === "unavailable" && (
          <p>{t("Output unavailable.")}</p>
        )}
        {output.data?.truncated && (
          <p role="status">
            {t("Output truncated. Showing the retained preview.")}
          </p>
        )}
        {output.data?.text != null &&
          (info.shell ? (
            <ShellOutput
              tool={{ ...tool, input: undefined, result: output.data.text }}
            />
          ) : (
            <pre>{sourceText(parsed(output.data.text))}</pre>
          ))}
      </section>
    </div>
  );
}
