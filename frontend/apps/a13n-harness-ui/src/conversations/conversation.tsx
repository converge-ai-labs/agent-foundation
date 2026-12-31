import { ConnectionFields } from "./connection-fields";
import { pageLifecycle, pageVisible } from "../page-lifecycle";
import { useThreadLinks } from "../native/thread-links";

import { useConnectorOffers } from "../connectors/offers";
import { scheduleHref } from "../schedules/queries";
import { MessageBranchProvider } from "./message-branch";
import { useReaderScrollbar } from "./reader-fades";
import { configurationErrorKind } from "./configuration-conflict";
import { useTranslation } from "../i18n";
import {
  type ComponentProps,
  type ReactNode,
  useContext,
  useCallback,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  Link,
  Navigate,
  useLocation,
  useParams,
  useSearchParams,
} from "react-router";
import { BOT_THREAD_ID } from "../bot-identity";
import { flashInboxPost, ThreadInboxContext } from "../inbox";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Input, ModalFrame } from "a13n-ui";
import { ArrowDown, Sparkle } from "@phosphor-icons/react";
import { result, type Schema } from "../transport/client";
import {
  useGuestAccess,
  useSelectors,
  useSources,
  useStatus,
  useTransport,
} from "../transport/context";
import { canShareThread, SharePanel } from "../sharing";
import coordinatorStyles from "./coordinator.module.css";
import { ErrorNotice } from "../shell/ui";
import type { Profile } from "../shell/presence";
import { readPreference, writePreference } from "../shell/preferences";
import {
  Composer,
  ReadOnlyComposer,
  submitContinuation,
  submitDraft,
  type RestorePendingPrompt,
  useDraft,
  type ComposerBlock,
} from "./composer";
import type { DictationTarget } from "./dictation-context";
import { useDebug } from "../shell/debug";
import {
  AppContextProvider,
  useAppContextSelection,
} from "../mcp-apps/context-selection";
import { ComposerStatus } from "./composer-status";
import {
  currentGoal,
  goalIsActive,
  type GoalDocumentMode,
  type GoalEdit,
} from "./goal-status";
import { GoalDocumentSheet, type GoalDocumentTarget } from "./goal-document";
import { RunActivity } from "./run-activity";
import {
  AcpOptions,
  acpBoundModelId,
  acpModelOption,
  acpOptionLabel,
  acpOptionsKey,
  acpRunBlock,
  acpThinkingOption,
  useAcpCommands,
  useAcpOptionChange,
  useAcpOptions,
} from "./acp-options";
import {
  GuestModelBadge,
  SavedEnvironments,
  ThreadRunChoices,
} from "./thread-run-choices";
import { Decisions, useDecisionPlacement } from "./decisions";
import { AcpQuotaPanel, useAcpQuotaAlert } from "../configuration/acp-usage";
import { CodexQuotaPanel, useCodexQuotaAlert } from "./codex-quota";
import { McpInputs, useMcpInputRequests } from "./mcp-inputs";
import { ConversationDetails } from "./details";
import {
  canPromoteCoordinator,
  CoordinatorSettings,
} from "./coordinator-settings";
import { WorkInspector } from "./work-inspector";
import { RootFailureNotice, rootFailureState } from "./failure-notice";
import { PendingPromptActions, usePendingAttachments } from "./pending-prompt";
import {
  refreshThreadLists,
  rewindHistory,
  transcriptHistory,
  useHistory,
  useOperation,
  useThread,
} from "./queries";
import { refreshSubmission, refreshThread } from "./refresh";
import { refreshActivity } from "./activity-updates";
import { applyThreadMutation } from "./thread-updates";
import {
  showFocusedOutput,
  type DisplayBlock,
  type FocusDisplay,
} from "./stream";
import type { InlineEdit } from "./message-edit";
import { useLiveThread, useLiveThreadControl } from "./live-threads";
import { useConnectivity } from "../shell/connection";
import {
  ConversationUnavailable,
  isUnavailableChat,
} from "./conversation-unavailable";
import { LiveConnectionStatus } from "./live-connection";
import {
  ConversationTranscript,
  EarlierHistoryBoundary,
  type PublishedMessage,
} from "./transcript";
import { PauseConversationFollowing } from "./execution-details";
import { inputSource, conversationTitle, type LocalInput } from "./local-input";
import { InputNavigation } from "./input-navigation";
import { coversTurnInput } from "./display-projection";
import {
  captureReadingAnchor,
  prependHeight,
  restoreReadingAnchor,
  type EarlierRead,
  type ReadingAnchor,
} from "./reading-anchor";
import { AsyncQuestions } from "./async-questions";
import { useDirectSubmissionRecovery } from "./new-draft-session";
import styles from "./conversation.module.css";
import layout from "../shell/workbench.module.css";
import { useResultTracker, useThreadReadState } from "./results";
import { observeSavedResult } from "./result-visibility";
import { useThreadInbox } from "./thread-inbox";
import { ReplyAnnotations } from "./reply-annotations";
import {
  ConversationOpening,
  useInitialHistoryFill,
  useInitialReady,
} from "./opening";
import { earlierPrefetchEdge, useReaderScrollIntent } from "./reader-scroll";
import { canDeleteThread, DeleteThread } from "./delete-thread";

export function ConversationPage(props: {
  profile: Profile;
  unauthorized: () => void;
}) {
  const { threadId = "" } = useParams();
  const location = useLocation();
  const thread = useThread(threadId === BOT_THREAD_ID ? "" : threadId).data
    ?.thread;
  if (thread?.schedule_id && thread.schedule_occurrence_id)
    return (
      <Navigate
        to={{
          pathname: scheduleHref(
            thread.schedule_id,
            thread.schedule_occurrence_id,
          ),
          search: location.search,
          hash: location.hash,
        }}
        replace
      />
    );
  if (threadId === BOT_THREAD_ID)
    return (
      <Navigate
        to={{ pathname: "/bot", search: location.search, hash: location.hash }}
        replace
      />
    );
  return <Conversation key={threadId} threadId={threadId} {...props} />;
}
function SubmissionEvidence({
  threadId,
  draft,
}: {
  threadId: string;
  draft: ReturnType<typeof useDraft>;
}) {
  const { display, revision } = useLiveThread(threadId);
  useEffect(() => {
    draft.confirmSubmission(
      new Set(
        Array.from(display.blocks.values(), (block) =>
          (block.kind === "user" || block.kind === "media") &&
          !block.subagentRunId
            ? inputSource(block)
            : undefined,
        ),
      ),
    );
  }, [display, revision, draft]);
  return null;
}

export function Conversation(
  props: ComponentProps<typeof ConversationContent>,
) {
  return (
    <AppContextProvider key={props.threadId}>
      <ConversationContent {...props} />
    </AppContextProvider>
  );
}
function findInboxPost(container: HTMLElement, callId: string) {
  return container.querySelector<HTMLElement>(
    `[data-inbox-call="${CSS.escape(callId)}"]`,
  );
}

const EMPTY_BLOCKS: DisplayBlock[] = [];
const EMPTY_INPUTS: LocalInput[] = [];
function savedOutputs(entries: Schema<"TranscriptEntry">[]) {
  return entries.flatMap(({ position, parts, failures }) => {
    const output = parts.findLast(
      (part) =>
        part.metadata?.display !== false &&
        [
          "assistant",
          "thinking",
          "tool_call",
          "tool_result",
          "app_card",
        ].includes(part.kind),
    );
    return output || failures?.length
      ? [{ position, id: output?.display_id, size: output?.text?.length ?? 0 }]
      : [];
  });
}

function atReaderBottom(element: HTMLDivElement) {
  return element.scrollHeight - element.scrollTop - element.clientHeight <= 1;
}

// The boundary consumes every presentation update, but switches saved history
// and its complementary live suffix in the same render. Controls observe only
// lifecycle, connection and usage changes.
function FocusedTranscript({
  threadId,
  continuation,
  hasLater,
  runId,
  replacingHistory,
  onLayout,
  children,
}: {
  threadId: string;
  continuation?: string | null;
  hasLater: boolean;
  runId?: string | null;
  replacingHistory: boolean;
  onLayout: (blocks: DisplayBlock[]) => void;
  children: (
    display: FocusDisplay,
    presentation: FocusDisplay,
    live: boolean,
    blocks: DisplayBlock[],
  ) => ReactNode;
}) {
  const { display, revision } = useLiveThread(threadId);
  const presentation = display.presentationFor(continuation);
  const live =
    !hasLater &&
    showFocusedOutput(presentation, continuation, runId, replacingHistory);
  const blocks = useMemo(
    () => (live ? presentation.blocksAfter(continuation) : EMPTY_BLOCKS),
    [live, presentation, continuation, revision],
  );
  useLayoutEffect(() => onLayout(blocks), [onLayout, blocks]);
  return children(display, presentation, live, blocks);
}

function ConversationContent({
  threadId,
  profile,
  unauthorized,
  publication,
}: {
  threadId: string;
  profile: Profile;
  unauthorized: () => void;
  publication?: {
    threadAvailable: boolean;
    ready: boolean;
    revision: string;
    completionVersion: number;
    messages: PublishedMessage[];
    liveBlocks?: DisplayBlock[];
    history?: {
      revision: unknown;
      hasEarlier: boolean;
      isFetching: boolean;
      isFetchingEarlier: boolean;
      isError: boolean;
      error?: unknown;
      fetchEarlier: () => Promise<unknown>;
    };
    activity?: ReactNode;
    composer:
      ReactNode | ((dictation: DictationTarget | undefined) => ReactNode);
    status: ReactNode;
  };
}) {
  const { t } = useTranslation();
  const transport = useTransport();
  const debug = useDebug();
  const { canSubmit, canSubmitNow, owns, recoveryEpoch } = useConnectivity();
  const disconnected = !canSubmit;
  const appContexts = useAppContextSelection();
  const queries = useQueryClient();
  const guest = useGuestAccess();
  const detail = useThread(
    publication && !publication.threadAvailable ? "" : threadId,
    undefined,
    !!guest,
  );
  const selectors = useSelectors();
  const status = useStatus();
  const mcpInputs = useMcpInputRequests(threadId, !guest && !!detail.data);
  const hasPendingMcpInput = !guest && !!mcpInputs.data?.length;
  const responseNeeded =
    hasPendingMcpInput || !!detail.data?.deferred_requests?.length;
  const readOnly = !!detail.data?.thread.memory_scope;
  const connectorOffers = useConnectorOffers(
    threadId,
    !guest && !!detail.data && !readOnly,
  );
  const isBot = threadId === BOT_THREAD_ID;
  const links = useThreadLinks(
    guest || publication || !detail.data || readOnly ? undefined : threadId,
  );
  const canCompose =
    !publication &&
    !isBot &&
    !readOnly &&
    (!guest || guest.grant.permission === "prompt");
  const isCoordinator = detail.data?.thread.role === "coordinator";
  const ownerId = detail.data?.thread.coordinator_thread_id;
  const accessibleOwner =
    ownerId &&
    (!guest ||
      guest.grant.scope === "project" ||
      ownerId === guest.grant.target_id)
      ? ownerId
      : undefined;
  const owner = useThread(accessibleOwner ?? "");
  const resultTracker = useResultTracker();
  const tracker = readOnly ? undefined : resultTracker;
  useEffect(() => {
    if (detail.data) tracker?.observe(detail.data.thread, detail.dataUpdatedAt);
  }, [detail.data, detail.dataUpdatedAt, tracker]);
  const [goalOpenRequest, setGoalOpenRequest] = useState(0);
  const [goalDocument, setGoalDocument] = useState<GoalDocumentTarget>();
  const goalTriggerRef = useRef<HTMLButtonElement>(null);
  const editGoal = useMutation({
    mutationFn: ({
      threadId,
      change,
    }: {
      threadId: string;
      change: GoalEdit;
    }) =>
      result(
        transport.client.PATCH("/api/threads/{thread_id}/goal", {
          params: { path: { thread_id: threadId } },
          body: change,
        }),
      ),
    retry: false,
    onSettled: (_data, _error, { threadId }) =>
      queries.invalidateQueries({
        queryKey: ["thread", threadId, "detail"],
        exact: true,
      }),
  });
  const cancelGoal = useMutation({
    mutationFn: ({
      threadId,
      continuationId,
    }: {
      threadId: string;
      continuationId: string;
    }) =>
      result(
        transport.client.POST("/api/threads/{thread_id}/cancel-goal", {
          params: { path: { thread_id: threadId } },
          body: { expected_continuation_id: continuationId },
        }),
      ),
    retry: false,
    onSuccess: (updated, { threadId, continuationId }) => {
      queries.setQueryData<Schema<"ThreadDetail">>(
        ["thread", threadId, "detail"],
        (current) =>
          current?.continuation_id === continuationId &&
          current.thread.root_activity.state === "inactive"
            ? updated
            : current,
      );
    },
    onSettled: (_data, _error, { threadId }) =>
      queries.invalidateQueries({
        queryKey: ["thread", threadId, "detail"],
        exact: true,
      }),
  });
  const configurationChange = useMutation({
    mutationFn: ({
      version,
      patch,
    }: {
      version: number;
      patch: Schema<"ThreadConfigurationPatch">;
    }) =>
      result(
        transport.client.PATCH("/api/threads/{thread_id}/configuration", {
          params: { path: { thread_id: threadId } },
          body: { expected_version: version, patch },
        }),
      ),
    onSuccess: (updated) => {
      applyThreadMutation(queries, updated);
    },
    onSettled: () => {
      refreshThread(queries, threadId, "configuration");
      refreshActivity(queries, transport, threadId);
    },
  });
  const [modelSettingsError, setModelSettingsError] = useState<unknown>();
  const refreshConfiguration = async () => {
    const updated = await detail.refetch();
    return updated.isSuccess ? updated.data.thread.configuration : undefined;
  };
  const chooseSettings = async (patch: Schema<"ThreadConfigurationPatch">) => {
    if (!detail.data || configurationChange.isPending) return;
    setModelSettingsError(undefined);
    try {
      await configurationChange.mutateAsync({
        version: detail.data.thread.configuration.version,
        patch,
      });
    } catch (error) {
      setModelSettingsError(error);
      if (configurationErrorKind(error) === "conflict")
        await refreshConfiguration();
    }
  };
  const [search, setSearch] = useSearchParams();
  const dialog = search.get("dialog");
  const closeDialog = () =>
    setSearch(
      (current) => {
        current.delete("dialog");
        return current;
      },
      { replace: true },
    );
  const draft = useDraft(threadId, "history");
  useDirectSubmissionRecovery(threadId, draft);
  const [selectedTurn, setSelectedTurn] = useState<string>();
  const lastRenderedWindow = useRef(selectedTurn);
  const [historyReset, setHistoryReset] =
    useState<ReturnType<typeof rewindHistory>>();
  const [messageEditPending, setMessageEditPending] = useState(false);
  const [composerPreparing, setComposerPreparing] = useState(false);
  const pendingJump = useRef<{ id: string; inbox: boolean } | undefined>(
    undefined,
  );
  const pendingLivePost = useRef<{ runId: string; callId: string }>(undefined);
  const reader = useRef<HTMLDivElement>(null);
  const readingAnchor = useRef<ReadingAnchor | undefined>(undefined);
  const scrollIntent = useReaderScrollIntent();
  const history = useHistory(
    threadId,
    detail.data?.continuation_id,
    !!detail.data,
    selectedTurn,
    historyReset,
    readingAnchor,
  );
  const publicationHistory = publication?.history;
  const hasEarlier = history.hasNextPage || publicationHistory?.hasEarlier;
  const fetchingEarlier =
    history.isFetchingNextPage || publicationHistory?.isFetchingEarlier;
  const fetchingHistory = history.isFetching || publicationHistory?.isFetching;
  const earlierError =
    history.isFetchNextPageError ||
    history.openingEarlierFailed ||
    publicationHistory?.isError;
  const showEarlierError =
    history.openingEarlierFailed ||
    (history.isFetchNextPageError && !owns(history.error)) ||
    (publicationHistory?.isError && !owns(publicationHistory.error));
  const {
    display,
    connection,
    reconnections,
    reset: resetFocus,
  } = useLiveThreadControl(publication?.liveBlocks ? "" : threadId);
  const pendingPrompt = detail.data
    ? detail.data.pending_prompt
    : display.snapshot?.thread.pending_prompt;
  const pendingAttachments = usePendingAttachments(
    transport,
    threadId,
    pendingPrompt,
  );
  const restorePendingRef = useRef<RestorePendingPrompt | undefined>(undefined);
  const pendingExecutionRef = useRef<string | undefined>(undefined);
  useLayoutEffect(() => {
    pendingExecutionRef.current = pendingPrompt?.execution_id;
  }, [pendingPrompt?.execution_id]);
  const [showAvailable, setShowAvailable] = useState(false);
  const bypassOpening = !!(
    publication?.ready ||
    showAvailable ||
    draft.localInputs.length > 0 ||
    pendingPrompt ||
    detail.isError ||
    history.isError ||
    detail.data?.thread.parent_thread_id ||
    (selectedTurn && history.data)
  );
  const initialFilled = useInitialHistoryFill(reader, {
    enabled: !!detail.data && !!history.data && !publication,
    skip: bypassOpening,
    hasEarlier: !!hasEarlier,
    canLoad: !history.isPreviousHistory && canSubmit && !history.isFetching,
    source: history.openingSource,
    pageCount: history.data?.pages.length ?? 0,
    earlierCursor: history.data?.pages.at(-1)?.earlier_turns_cursor,
    load: history.loadOpeningEarlier,
  });
  // Readiness is independent of focused replay and editor sync.
  const pageReady = useInitialReady(bypassOpening || initialFilled);
  const rename = !isBot && !guest && !readOnly && dialog === "rename";
  const renameInput = useRef<HTMLInputElement>(null);
  const setRename = (open: boolean) => {
    if (!open) closeDialog();
  };
  const [deleting, setDeleting] = useState(false);
  const [inspectionActions, setInspectionActions] =
    useState<HTMLDivElement | null>(null);
  const inspection = !guest && dialog === "details";
  const setInspection = (open: boolean) => {
    if (!open) closeDialog();
  };
  const scrollScope = guest ? "session" : "local";
  const scrollKey = guest
    ? `share.${guest.grant.share_id}.scroll.${threadId}`
    : `scroll.${threadId}`;
  const [initialScroll] = useState(() =>
    readPreference(scrollKey, "", scrollScope),
  );
  const restoreScroll = useRef(initialScroll);
  const follow = useRef(true);
  const [scrolledAway, setScrolledAway] = useState(false);
  const scrollFrame = useRef<number | null>(null);
  const rememberReadingPosition = useCallback(
    (element: HTMLDivElement, anchorRestored = false) => {
      if (!anchorRestored)
        readingAnchor.current = follow.current
          ? undefined
          : captureReadingAnchor(element);
      setScrolledAway(scrollFrame.current === null && !atReaderBottom(element));
    },
    [],
  );
  const stopScrolling = useCallback(() => {
    if (scrollFrame.current !== null) cancelAnimationFrame(scrollFrame.current);
    scrollFrame.current = null;
  }, []);
  const scrollToLatest = useCallback(
    (instant = false) => {
      const element = reader.current;
      if (!element || !pageVisible()) return;
      if (
        instant ||
        window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ) {
        stopScrolling();
        element.scrollTop = Math.max(
          0,
          element.scrollHeight - element.clientHeight,
        );
        scrollIntent.sync(element);
        return;
      }
      if (scrollFrame.current !== null) return;
      let previous = performance.now();
      const step = (now: number) => {
        if (!follow.current || !pageVisible()) {
          scrollFrame.current = null;
          return;
        }
        const target = Math.max(0, element.scrollHeight - element.clientHeight);
        const distance = target - element.scrollTop;
        if (Math.abs(distance) < 1) {
          element.scrollTop = target;
          scrollIntent.sync(element);
          scrollFrame.current = null;
          return;
        }
        // Some browsers quantize scrollTop to whole pixels. Keep progressing
        // near the target instead of scheduling frames forever below one pixel.
        element.scrollTop +=
          Math.sign(distance) *
          Math.max(
            1,
            Math.abs(distance) *
              (1 - Math.exp(-Math.min(now - previous, 64) / 65)),
          );
        scrollIntent.sync(element);
        previous = now;
        scrollFrame.current = requestAnimationFrame(step);
      };
      scrollFrame.current = requestAnimationFrame(step);
    },
    [stopScrolling, scrollIntent],
  );
  useEffect(() => {
    const unsubscribe = pageLifecycle.subscribe((next, previous) => {
      if (next.phase !== "visible") stopScrolling();
      else if (previous.phase !== "visible" && follow.current)
        scrollToLatest(true);
    });
    return () => {
      unsubscribe();
      stopScrolling();
    };
  }, [scrollToLatest, stopScrolling]);
  const interruptScroll = useCallback(() => {
    pendingLivePost.current = undefined;
    stopScrolling();
    follow.current = false;
    if (reader.current) rememberReadingPosition(reader.current);
  }, [rememberReadingPosition, stopScrolling]);
  const earlierRead = useRef<EarlierRead | null>(null);
  const earlierBoundary = JSON.stringify([
    history.data?.pages.findLast((page) => page.entries.length)?.entries[0]
      ?.position,
    publication?.messages[0]?.message_id,
  ]);
  const requestEarlier = useCallback(
    (trigger: "scroll" | "edge" | "retry") => {
      const element = reader.current;
      if (
        !pageReady ||
        !element ||
        !canSubmitNow() ||
        !hasEarlier ||
        history.isPreviousHistory ||
        fetchingHistory ||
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
      if (history.hasNextPage) void history.fetchNextPage();
      if (publicationHistory?.hasEarlier)
        void publicationHistory.fetchEarlier();
    },
    [
      pageReady,
      canSubmitNow,
      hasEarlier,
      fetchingHistory,
      earlierBoundary,
      history.openingSource,
      earlierError,
      history.hasNextPage,
      history.isPreviousHistory,
      history.fetchNextPage,
      publicationHistory,
    ],
  );
  const [newOutput, setNewOutput] = useState(false);
  const { clearAnchor } = history;
  const backToLatest = useCallback(() => {
    pendingJump.current = undefined;
    pendingLivePost.current = undefined;
    earlierRead.current = null;
    readingAnchor.current = undefined;
    clearAnchor();
    setSelectedTurn(undefined);
    follow.current = true;
    setScrolledAway(false);
    setNewOutput(false);
    scrollToLatest();
  }, [clearAnchor, scrollToLatest]);
  const reconcile = useCallback(() => {
    refreshThread(queries, threadId, "reconcile");
    refreshActivity(queries, transport, threadId);
    if (threadId === BOT_THREAD_ID)
      void queries.invalidateQueries({ queryKey: ["bot"] });
  }, [queries, transport, threadId]);
  const decisions = useDecisionPlacement(
    detail.data?.deferred_requests?.length ? (
      guest ? (
        <p role="status">{t("Waiting for the instance owner to respond.")}</p>
      ) : (
        <Decisions
          threadId={threadId}
          continuation={detail.data.continuation_id}
          reconcile={reconcile}
        />
      )
    ) : null,
  );
  const { entries, turns } = useMemo(
    () => transcriptHistory(history.data?.pages),
    [history.data],
  );
  const latestPage = history.data?.pages[0];
  const hasLater = !!(latestPage?.later_turns_cursor === undefined
    ? latestPage?.newer_cursor
    : latestPage.later_turns_cursor);
  const findTurn = useCallback(
    ({ id, inbox }: { id: string; inbox: boolean }) => {
      // An accepted Send starts with a composer source ID. The saved window
      // may arrive before navigation learns its canonical turn ID.
      const entry = inbox
        ? undefined
        : entries.find((row) =>
            row.parts.some((part) => inputSource(part) === id),
          );
      const canonical = entry
        ? (turns.findLast(
            (turn) =>
              turn.input_position <= entry.position &&
              entry.position < turn.end_position,
          )?.turn_id ?? id)
        : id;
      const sections =
        reader.current?.querySelectorAll<HTMLElement>("[data-turn-id]") ?? [];
      for (const section of sections) {
        if (
          section.dataset.turnId !== id &&
          section.dataset.turnId !== canonical
        )
          continue;
        // An answer or steer alone is not the input. A targeted window can
        // cover an unlabelled hidden prefix with no corresponding DOM row.
        if (
          inbox ||
          section.querySelector(":scope > [data-turn-input]") ||
          (selectedTurn === id &&
            !history.isPending &&
            !history.isPreviousHistory &&
            history.data?.pages.some((page) =>
              coversTurnInput(page, canonical),
            ))
        )
          return section;
      }
    },
    [
      entries,
      turns,
      selectedTurn,
      history.isPending,
      history.isPreviousHistory,
      history.data,
    ],
  );
  // An Inbox jump lands on its post inside the turn when that post is rendered.
  const pendingPost = useRef<string | undefined>(undefined);
  const landJump = useCallback(
    (anchor: HTMLElement, highlight: boolean) => {
      const element = reader.current!;
      element.scrollTop +=
        anchor.getBoundingClientRect().top -
        element.getBoundingClientRect().top -
        24;
      scrollIntent.sync(element);
      anchor.focus({ preventScroll: true });
      if (highlight) flashInboxPost(anchor);
      rememberReadingPosition(element);
      pendingJump.current = undefined;
      pendingPost.current = undefined;
    },
    [rememberReadingPosition, scrollIntent],
  );
  const landSavedJump = useCallback(
    (target: HTMLElement) => {
      const post = pendingPost.current
        ? findInboxPost(target, pendingPost.current)
        : null;
      landJump(post ?? target, !!post);
    },
    [landJump],
  );
  const jumpToInput = (id: string, inbox = false) => {
    interruptScroll();
    earlierRead.current = null;
    restoreScroll.current = "";
    if (!inbox) pendingPost.current = undefined;
    const jump = { id, inbox };
    const target = findTurn(jump);
    pendingJump.current = jump;
    if (target) {
      if (history.isPreviousHistory)
        setSelectedTurn(lastRenderedWindow.current);
      landSavedJump(target);
    } else if (selectedTurn === id && history.isError) void history.retryRead();
    else setSelectedTurn(id);
  };
  useLayoutEffect(() => {
    if (!pendingJump.current || history.isPending) return;
    if (history.isPreviousHistory) {
      if (history.isError) pendingJump.current = undefined;
      return;
    }
    const target = findTurn(pendingJump.current);
    if (target && reader.current) landSavedJump(target);
    else pendingJump.current = undefined;
  }, [
    entries,
    history.isPreviousHistory,
    history.isPending,
    history.isError,
    findTurn,
    landSavedJump,
  ]);
  const inboxItem = guest ? null : search.get("inbox");
  const [inboxProblem, setInboxProblem] = useState<unknown>();
  const [openingInboxItem, setOpeningInboxItem] = useState(false);
  const openInboxItem = useEffectEvent((itemId: string) => {
    setOpeningInboxItem(true);
    setSearch(
      (current) => {
        current.delete("inbox");
        return current;
      },
      { replace: true },
    );
    setInboxProblem(undefined);
    pendingLivePost.current = undefined;
    const path = { params: { path: { item_id: itemId } } };
    // Opening the item reads it and locates its posting Run or saved turn.
    void Promise.all([
      result(
        transport.client.PATCH("/api/inbox/{item_id}", {
          ...path,
          body: { read: true },
        }),
      ),
      result(transport.client.GET("/api/inbox/{item_id}/location", path)),
    ])
      .then(
        ([item, location]) => {
          void queries.invalidateQueries({ queryKey: ["inbox"] });
          if (location.active_run_id) {
            pendingPost.current = undefined;
            restoreScroll.current = "";
            backToLatest();
            // A live turn anchor means there is no peer tool-call card to find.
            if (!location.turn_id && item.tool_call_id)
              pendingLivePost.current = {
                runId: location.active_run_id,
                callId: item.tool_call_id,
              };
            return;
          }
          if (!location.continuation_id) return; // This post links to the chat, not its transcript.
          if (!location.turn_id)
            return setInboxProblem(
              new Error(
                t("This Inbox item is not in the chat's current history."),
              ),
            );
          pendingPost.current = item.tool_call_id ?? undefined;
          jumpToInput(location.turn_id, true);
        },
        (error: unknown) => setInboxProblem(error),
      )
      .finally(() => setOpeningInboxItem(false));
  });
  useEffect(() => {
    if (inboxItem) openInboxItem(inboxItem);
  }, [inboxItem]);
  const unknownSubmission =
    draft.submission.kind === "unknown" ? draft.submission : undefined;
  useEffect(() => {
    if (canSubmit && unknownSubmission?.sourceId)
      refreshSubmission(queries, {
        kind: "unknown",
        threadId,
        receipt: unknownSubmission.receipt,
      });
  }, [canSubmit, unknownSubmission, recoveryEpoch, queries, threadId]);
  const reconcileSavedInputs = useCallback(
    (savedEntries: Schema<"TranscriptEntry">[]) => {
      const saved = new Set(
        savedEntries.flatMap((entry) => entry.parts.map(inputSource)),
      );
      draft.confirmSubmission(saved);
      const retained = draft.localInputs.filter(
        (input) => !saved.has(input.id),
      );
      if (retained.length !== draft.localInputs.length) {
        draft.localInputs = retained;
        draft.notify();
      }
    },
    [draft],
  );
  useEffect(
    () => reconcileSavedInputs(entries),
    [entries, reconcileSavedInputs, unknownSubmission],
  );
  useEffect(() => {
    if (pendingPrompt)
      draft.confirmSubmission(new Set([pendingPrompt.source_id]));
    const execution = detail.data?.thread.last_execution;
    const retained = draft.localInputs.filter((input) => {
      if (input.id === pendingPrompt?.source_id) return false;
      const accepted = input.sendReceipt;
      if (!accepted || !execution) return true;
      if (accepted.receipt_id !== execution.execution_id) {
        return (
          Date.parse(accepted.submitted_at) > Date.parse(execution.submitted_at)
        );
      }
      // If the terminal detail has neither a retained prompt nor a selected
      // history cut, this preview must not survive as a second recovery copy.
      return (
        !!detail.data?.continuation_id ||
        (execution.status !== "failed" && execution.status !== "cancelled") ||
        detail.dataUpdatedAt < (input.acknowledgedAt ?? Infinity)
      );
    });
    if (retained.length !== draft.localInputs.length) {
      draft.localInputs = retained;
      draft.notify();
    }
  }, [
    detail.data,
    detail.dataUpdatedAt,
    pendingPrompt,
    draft,
    draft.localInputs,
    unknownSubmission,
  ]);
  // Only an immediate local action implies navigation intent. A later ACP
  // acknowledgement must not move a reader who has navigated away since.
  const latestLocalInput = draft.localInputs.findLast(
    (input) => !input.steerReceipt && !input.deferredPreview,
  )?.id;
  const previousLocalInput = useRef(latestLocalInput);
  useLayoutEffect(() => {
    if (latestLocalInput && latestLocalInput !== previousLocalInput.current) {
      setSelectedTurn(undefined);
      pendingJump.current = undefined;
      earlierRead.current = null;
      readingAnchor.current = undefined;
      clearAnchor();
      follow.current = true;
      setScrolledAway(false);
      setNewOutput(false);
      scrollToLatest(true);
    }
    previousLocalInput.current = latestLocalInput;
  }, [clearAnchor, latestLocalInput, scrollToLatest]);
  const continuation = history.data?.pages[0]?.continuation_id;
  const publishedBlocks = useMemo(() => {
    if (!publication?.liveBlocks) return undefined;
    const savedIds = new Set<string>();
    const savedCalls = new Set<string>();
    for (const entry of entries) {
      for (const part of entry.parts) {
        if (part.display_id) savedIds.add(part.display_id);
        if (part.kind === "tool_result" && part.tool_call_id)
          savedCalls.add(part.tool_call_id);
      }
    }
    return publication.liveBlocks.filter(
      (block) =>
        !savedIds.has(block.id) &&
        !(block.toolCallId && savedCalls.has(block.toolCallId)),
    );
  }, [entries, publication?.liveBlocks]);
  const lastTurn = turns.at(-1);
  const completionVersion =
    publication?.completionVersion ??
    (history.isPreviousHistory || history.isError
      ? 0
      : (history.data?.pages[0]?.completion_version ?? 0));
  const readState = useThreadReadState(threadId);
  const threadRole = detail.data?.thread.role ?? readState?.role;
  useLayoutEffect(
    () => tracker?.registerReadView(threadId),
    [tracker, threadId],
  );
  useEffect(() => {
    if (
      hasLater ||
      !pageReady ||
      !tracker ||
      threadRole === "worker" ||
      (!publication &&
        (!history.data || history.isPreviousHistory || history.isError)) ||
      !readState?.unread ||
      (readState.completion?.version ?? 0) !== completionVersion
    )
      return;
    const element = reader.current;
    if (!element) return;
    return observeSavedResult(element, () => {
      if (!earlierRead.current && !fetchingEarlier && !restoreScroll.current)
        void tracker.acknowledge(
          threadId,
          completionVersion,
          readState.read_state_version ?? 0,
        );
    });
  }, [
    pageReady,
    tracker,
    threadId,
    threadRole,
    completionVersion,
    readState?.unread,
    readState?.read_state_version,
    readState?.completion?.version,
    history.isPreviousHistory,
    history.isError,
    hasLater,
    history.data,
    publication?.revision,
    fetchingEarlier,
  ]);
  const inboxReadBlocked = useCallback(
    () => !!earlierRead.current || !!fetchingEarlier || !!pendingJump.current,
    [fetchingEarlier],
  );
  const threadInbox = useThreadInbox({
    threadId,
    autoMarkRead: status.data?.app?.inbox_auto_mark_read ?? false,
    enabled: !!detail.data || !!publication?.threadAvailable,
    canRead:
      pageReady &&
      !hasLater &&
      !inboxItem &&
      !openingInboxItem &&
      (publication
        ? publication.ready && !publicationHistory?.isError
        : history.isSuccess && !history.isPreviousHistory),
    reader,
    blocked: inboxReadBlocked,
    savedEntries: entries,
    savedTurns: turns,
    publications: publication?.messages,
  });
  const operation = detail.data?.thread.root_activity;
  const hasSteerPreview = draft.localInputs.some((input) => input.steerReceipt);
  const observingSteer =
    draft.submission.kind === "pending" &&
    draft.submission.action === "steer" &&
    !!draft.submission.sourceId;
  useEffect(() => {
    // Reconcile saved inputs above before retiring any unmatched previews.
    // Stop acceptance is not a terminal observation. Wait for current detail
    // and its corresponding history before retiring the old receipt.
    if (
      !hasSteerPreview ||
      !operation ||
      detail.isFetching ||
      !detail.isSuccess ||
      !history.isSuccess ||
      history.isPreviousHistory ||
      history.isFetching ||
      hasLater
    )
      return;
    if (operation.state === "inactive" || operation.receipt_id)
      draft.finishSteers(
        operation.state === "inactive" ? null : operation.receipt_id,
      );
  }, [
    draft,
    hasSteerPreview,
    operation,
    detail.isFetching,
    detail.isSuccess,
    history.isSuccess,
    history.isPreviousHistory,
    history.isFetching,
    hasLater,
    draft.submission,
  ]);
  const [lastReceipt, setLastReceipt] = useState<string | null>(null);
  useEffect(() => {
    if (display.snapshot)
      setLastReceipt(
        display.snapshot.root_operation?.receipt.receipt_id ?? null,
      );
  }, [display.snapshot]);
  useEffect(() => {
    if (operation?.receipt_id) setLastReceipt(operation.receipt_id);
  }, [operation?.receipt_id]);
  const receipt =
    operation?.receipt_id ??
    lastReceipt ??
    (draft.submission.kind === "accepted"
      ? draft.submission.receipt
      : undefined);
  const rewindConversation = useCallback(
    (
      replacement: Schema<"MessageEditReceipt">,
      input: LocalInput,
      target: InlineEdit,
    ) => {
      const receiptId = replacement.receipt.receipt_id;
      const detailKey = ["thread", threadId, "detail"];
      void queries.cancelQueries({ queryKey: detailKey, exact: true });
      for (const section of [
        "history",
        "turn-history",
        "inputs",
        "branch-points",
      ]) {
        queries.removeQueries({ queryKey: ["thread", threadId, section] });
      }
      // A live input may have just been included in a saved checkpoint. Match its
      // turn or authored source before treating the whole saved window as prefix.
      const key = target.selection.turn_key;
      const inputPosition =
        target.inputPosition ??
        turns.find((turn) => turn.turn_id === key)?.input_position ??
        entries.find((entry) =>
          entry.parts.some((part) => part.metadata?.source_id === key),
        )?.position ??
        Infinity;
      setHistoryReset(
        rewindHistory(replacement.continuation_id, inputPosition, {
          entries,
          turns,
        }),
      );
      queries.setQueryData<Schema<"ThreadDetail">>(detailKey, (current) => {
        if (
          !current ||
          current.thread.root_activity.receipt_id === receiptId ||
          current.thread.last_execution?.execution_id === receiptId
        )
          return current;
        return {
          ...current,
          continuation_id: replacement.continuation_id,
          pending_prompt: undefined,
          history_revision:
            replacement.history_revision ?? (current.history_revision ?? 0) + 1,
          deferred_requests: [],
          thread: {
            ...current.thread,
            last_execution: null,
            completion: null,
            root_activity: { state: "preparing", receipt_id: receiptId },
          },
        };
      });
      resetFocus();
      setLastReceipt(receiptId);
      pendingPost.current = undefined;
      restoreScroll.current = "";
      draft.localInputs = [
        ...draft.localInputs.filter((item) => item.steerReceipt),
        input,
      ];
      draft.submission = {
        kind: "accepted",
        action: "send",
        receipt: receiptId,
      };
      draft.notify();
      backToLatest();
      reconcile();
    },
    [
      backToLatest,
      draft,
      entries,
      queries,
      reconcile,
      resetFocus,
      threadId,
      turns,
    ],
  );
  const observedOperation = useOperation(
    threadId,
    operation?.receipt_id ??
      (draft.submission.kind === "accepted"
        ? draft.submission.receipt
        : receipt),
  );
  // Advance only after the replacement history query arrives. SSE completion alone
  // is not evidence that continuation was saved.
  const presentation = display.presentationFor(continuation);
  const showLive =
    !hasLater &&
    showFocusedOutput(
      presentation,
      continuation,
      operation?.run_id,
      history.isPreviousHistory,
    );
  const saved = useMemo(() => savedOutputs(entries), [entries]);
  const savedTail = saved.at(-1);
  const lastSaved = useRef<{
    tail: typeof savedTail;
    end: number;
    ready: boolean;
  }>({ tail: undefined, end: 0, ready: false });
  const observedLiveSizes = useRef(new Map<string, number>());
  const layoutTranscript = (liveBlocks?: DisplayBlock[]) => {
    const element = reader.current;
    if (!pageReady || !element || (!history.data && !publication)) return;
    const switchedWindow = lastRenderedWindow.current !== selectedTurn;
    const restored = !!restoreScroll.current;
    if (restoreScroll.current) {
      try {
        const saved = JSON.parse(restoreScroll.current);
        if (typeof saved.top === "number" && saved.follow === false) {
          element.scrollTop = saved.top;
          follow.current = false;
        }
      } catch {
        /* Ignore an invalid personal scroll preference. */
      }
      restoreScroll.current = "";
    }
    if (history.anchorUnavailable) {
      follow.current = true;
      readingAnchor.current = undefined;
      clearAnchor();
      setNewOutput(false);
    }
    const growth = prependHeight(
      earlierRead,
      element,
      history.openingSource,
      earlierBoundary,
      !!fetchingEarlier,
    );
    let anchorRestored = false;
    if (follow.current) {
      if (scrollFrame.current === null) scrollToLatest(true);
    } else if (!restored && !pendingJump.current) {
      anchorRestored = restoreReadingAnchor(
        element,
        readingAnchor.current,
        growth,
      );
    }
    const previousTail = lastSaved.current.tail;
    const seen = observedLiveSizes.current;
    const unseenSaved = ({ id, size }: NonNullable<typeof savedTail>) =>
      id == null || size > (seen.get(id) ?? -1);
    const savedAdvanced =
      !!savedTail &&
      (savedTail.position >= lastSaved.current.end
        ? saved.some(
            (output) =>
              output.position >= lastSaved.current.end && unseenSaved(output),
          )
        : previousTail &&
          savedTail.position === previousTail.position &&
          savedTail.id === previousTail.id &&
          savedTail.size > previousTail.size &&
          unseenSaved(savedTail));
    let liveAdvanced = false;
    for (const block of liveBlocks ?? EMPTY_BLOCKS) {
      if (block.diagnostic || block.metadata?.display === false) continue;
      const size = block.text.length + (block.result?.length ?? 0);
      if (size > (seen.get(block.id) ?? -1)) {
        seen.set(block.id, size);
        liveAdvanced = true;
      }
    }
    if (
      !follow.current &&
      !restored &&
      !switchedWindow &&
      !pendingJump.current &&
      !hasLater &&
      !history.isPreviousHistory &&
      lastSaved.current.ready &&
      (savedAdvanced || liveAdvanced)
    )
      setNewOutput(true);
    lastSaved.current = {
      tail: savedTail,
      end: latestPage?.total ?? 0,
      ready: !hasLater,
    };
    scrollIntent.sync(element);
    rememberReadingPosition(element, anchorRestored);
    if (!history.isPreviousHistory) lastRenderedWindow.current = selectedTurn;
  };
  // Replay or the terminal checkpoint can supply the card after we return to Latest.
  const landPendingLivePost = () => {
    const pending = pendingLivePost.current;
    const element = reader.current;
    if (
      !pending ||
      !pageReady ||
      !element ||
      hasLater ||
      history.isPreviousHistory
    )
      return;
    const post = findInboxPost(element, pending.callId);
    if (post) {
      interruptScroll();
      landJump(post, true);
      setNewOutput(false);
    } else if (
      detail.data?.thread.last_execution?.run_id === pending.runId &&
      detail.data.thread.root_activity?.run_id !== pending.runId &&
      detail.data.continuation_id === continuation
    ) {
      pendingLivePost.current = undefined;
    }
  };
  const readerLayout = useRef<number | undefined>(undefined);
  const nextLayoutContent = useRef<DisplayBlock[] | undefined>(undefined);
  const applyReaderLayout = useEffectEvent(() => {
    const content = nextLayoutContent.current;
    nextLayoutContent.current = undefined;
    layoutTranscript(content);
    landPendingLivePost();
  });
  const scheduleReaderLayout = useCallback((content?: DisplayBlock[]) => {
    if (content !== undefined) nextLayoutContent.current = content;
    readerLayout.current ??= requestAnimationFrame(() => {
      readerLayout.current = undefined;
      applyReaderLayout();
    });
  }, []);
  // Parent commits (including the first saved page) settle the scroll before
  // passive top-edge pagination runs. Token-only child commits use the frame.
  useLayoutEffect(() => {
    if (readerLayout.current !== undefined) {
      cancelAnimationFrame(readerLayout.current);
      readerLayout.current = undefined;
    }
    applyReaderLayout();
  }, [
    pageReady,
    history.data,
    history.anchorUnavailable,
    publicationHistory?.revision,
    publicationHistory?.error,
    history.error,
    fetchingEarlier,
    responseNeeded,
    saved,
  ]);
  useLayoutEffect(
    () => () => {
      if (readerLayout.current !== undefined)
        cancelAnimationFrame(readerLayout.current);
      readerLayout.current = undefined;
    },
    [],
  );
  useEffect(() => {
    const element = reader.current;
    const content = element?.firstElementChild;
    if (
      !pageReady ||
      !element ||
      !content ||
      typeof ResizeObserver === "undefined"
    )
      return;
    const observer = new ResizeObserver(() => {
      // ResizeObserver already runs immediately before paint. Only the state
      // and live-follow work can wait until the next animation frame.
      if (
        !follow.current &&
        !pendingJump.current &&
        !restoreReadingAnchor(element, readingAnchor.current)
      ) {
        readingAnchor.current = captureReadingAnchor(element);
        scrollIntent.sync(element);
      }
      scheduleReaderLayout();
    });
    observer.observe(element);
    observer.observe(content);
    return () => observer.disconnect();
  }, [pageReady, scheduleReaderLayout, scrollIntent]);
  useLayoutEffect(() => {
    const element = reader.current;
    if (!pageReady) return;
    return () => {
      if (element)
        writePreference(
          scrollKey,
          JSON.stringify({ top: element.scrollTop, follow: follow.current }),
          scrollScope,
        );
    };
  }, [scrollKey, scrollScope, pageReady]);
  useEffect(() => {
    if (!guest && detail.data && !detail.data.thread?.archived)
      writePreference("last-thread", threadId);
  }, [threadId, detail.data, guest]);
  const metadata = useMutation({
    mutationFn: (patch: { title?: string | null; archived?: boolean }) =>
      result(
        transport.client.PATCH("/api/threads/{thread_id}/metadata", {
          params: { path: { thread_id: threadId } },
          body: {
            expected_version: detail.data!.thread.metadata_version,
            patch,
          },
        }),
      ),
    onSuccess: (updated, patch) => {
      tracker?.observe(updated);
      applyThreadMutation(queries, updated);
      if (patch.archived !== undefined) {
        if (patch.archived) {
          setInspection(false);
        }
        void refreshThreadLists(queries);
      }
      setRename(false);
    },
    onSettled: () => {
      refreshThread(queries, threadId, "metadata");
      refreshActivity(queries, transport, threadId);
    },
  });
  const resetMetadata = metadata.reset;
  useEffect(() => {
    resetMetadata();
  }, [dialog, threadId, resetMetadata]);
  const thread = detail.data?.thread;
  const predictionCapabilities = guest ?? status.data?.app;
  const sourceKind = thread?.configuration.agent_source.kind;
  const acpAgent =
    thread?.configuration.agent_source.kind === "acp_agent"
      ? thread.configuration.agent_source.id
      : undefined;
  const acpActive = thread?.root_activity.state !== "inactive";
  const acpOptionsEnabled =
    !!acpAgent && !guest && !readOnly && !thread?.archived;
  const savedExternalModel =
    detail.data?.model_display?.model_name ?? undefined;
  const savedExternalModelId =
    detail.data?.model_display?.model_id ?? savedExternalModel;
  const savedExternalThinking =
    detail.data?.model_display?.thinking_summary ?? undefined;
  const acpCwd = thread?.configuration.local_roots?.[0];
  const optionsKey = useMemo(
    () => acpOptionsKey(threadId, acpAgent, acpCwd),
    [threadId, acpAgent, acpCwd],
  );
  const acpOptionsScope = JSON.stringify(optionsKey);
  const [acpPickerScope, setAcpPickerScope] = useState<string>();
  const snapshotOperation = display.snapshot?.root_operation;
  const { savedFailure, settled, retainedFailure } = rootFailureState(
    observedOperation.data ??
      (snapshotOperation?.receipt.receipt_id === receipt
        ? snapshotOperation
        : undefined),
    thread?.last_execution ?? display.snapshot?.thread.thread.last_execution,
  );
  const failureCode = savedFailure?.code ?? retainedFailure?.error_code;
  const failedCatalogReceipt =
    failureCode === "acp_catalog_unavailable"
      ? (settled?.receipt.receipt_id ??
        retainedFailure?.execution_id ??
        failureCode)
      : null;
  const pickerScope = JSON.stringify([acpOptionsScope, failedCatalogReceipt]);
  const acpPickerOpened = acpPickerScope === pickerScope;
  const acpOptionsFetchEnabled =
    acpOptionsEnabled &&
    !acpActive &&
    (acpPickerOpened ||
      (savedExternalModel
        ? queries.getQueryData(optionsKey) !== undefined
        : !failedCatalogReceipt));
  const acpOptions = useAcpOptions(
    threadId,
    acpOptionsFetchEnabled,
    acpActive,
    acpAgent,
    acpCwd,
  );
  const ownerCanCompose = !guest && !readOnly && !thread?.archived;
  const modelOption = acpModelOption(acpOptions.data);
  const thinkingOption = acpThinkingOption(acpOptions.data);
  const selectedAgent = selectors.data?.agents.find(
    (item) => item.agent_id === thread?.configuration.agent_source.id,
  );
  const acpPreset = acpAgent
    ? (detail.data?.model_display?.model_identity ?? selectedAgent?.preset)
    : undefined;
  const antigravityAgentId =
    ownerCanCompose && acpAgent && acpPreset === "antigravity"
      ? acpAgent
      : undefined;
  const boundExternalModelId = acpBoundModelId(acpOptions.data);
  const effectiveExternalModelId = boundExternalModelId ?? savedExternalModelId;
  const acpQuotaAlert = useAcpQuotaAlert(
    antigravityAgentId,
    effectiveExternalModelId,
    acpActive,
  );
  const nativeModelId =
    thread?.configuration.agent_source.kind === "agent"
      ? (thread.configuration.default_model_id ?? selectedAgent?.model_id)
      : undefined;
  const selectedNativeModel = nativeModelId
    ? selectors.data?.models?.find((item) => item.model_id === nativeModelId)
    : undefined;
  const codexSubscriptionGroupId =
    ownerCanCompose && selectedNativeModel?.subscription?.provider === "codex"
      ? selectedNativeModel.subscription.group_id
      : undefined;
  const codexMainAccount = acpActive
    ? observedOperation.data?.main_account
    : thread?.last_execution?.main_account;
  const codexQuotaAlert = useCodexQuotaAlert({
    enabled: !!codexSubscriptionGroupId,
    groupId: codexSubscriptionGroupId,
    modelId: selectedNativeModel?.model_id,
    modelRoute: selectedNativeModel?.route,
    active: acpActive,
  });
  const acpChange = useAcpOptionChange(threadId, acpActive, acpAgent, acpCwd);
  const lastAcpReconcile = useRef<string>(undefined);
  useEffect(() => {
    // A newer detail can reveal an option change whose Summary event was missed.
    if (
      !acpOptionsFetchEnabled ||
      acpOptions.isFetching ||
      acpOptions.isError ||
      acpChange.isPending ||
      !savedExternalModelId ||
      acpOptions.data === undefined ||
      modelOption?.value_known === false ||
      boundExternalModelId === savedExternalModelId ||
      detail.dataUpdatedAt <= acpOptions.dataUpdatedAt
    )
      return;
    const observation = JSON.stringify([
      acpOptionsScope,
      acpOptions.dataUpdatedAt,
      savedExternalModelId,
    ]);
    if (lastAcpReconcile.current === observation) return;
    lastAcpReconcile.current = observation;
    void queries.invalidateQueries({ queryKey: optionsKey, exact: true });
  }, [
    acpChange.isPending,
    acpOptions.data,
    acpOptions.dataUpdatedAt,
    acpOptions.isError,
    acpOptions.isFetching,
    acpOptionsFetchEnabled,
    acpOptionsScope,
    boundExternalModelId,
    detail.dataUpdatedAt,
    modelOption?.value_known,
    optionsKey,
    queries,
    savedExternalModelId,
  ]);
  const acpCommands = useAcpCommands(
    threadId,
    !!acpAgent && !guest && !readOnly && !thread?.archived,
    acpAgent,
    acpCwd,
  );
  const sources = useSources(!!acpAgent);
  const acpSource =
    acpAgent &&
    sources.data?.sources.find(
      (item) =>
        item.resource_kind === "acp_agent" &&
        item.resource_ids.includes(acpAgent),
    );
  const acpAuthPath = acpSource
    ? `/settings/source?${new URLSearchParams({ path: acpSource.relative_path, returnThread: threadId })}`
    : undefined;

  const worktreeAvailable =
    !thread?.app_id && !!links.data?.worktree_mode_available;
  const selectedConfiguration = thread?.configuration;
  const selectedControls = selectedConfiguration?.model_controls;
  const inspectControls = useQuery({
    queryKey: ["thread", threadId, "configuration"],
    enabled:
      !guest &&
      !!selectedControls &&
      Object.values(selectedControls).some((value) => value != null),
    queryFn: ({ signal }) =>
      result(
        transport.client.GET("/api/threads/{thread_id}/configuration", {
          params: { path: { thread_id: threadId } },
          signal,
        }),
      ),
  });
  const controlsError =
    inspectControls.data?.next_run.configuration.version ===
    selectedConfiguration?.version
      ? inspectControls.data?.next_model_controls_error
      : undefined;
  const modelSettingsUncertain =
    configurationErrorKind(modelSettingsError) === "uncertain";
  const unavailable =
    !publication &&
    detail.isError &&
    (isUnavailableChat(detail.error) ||
      (!detail.data && !draft.localInputs.length && !showLive));
  useReaderScrollbar(reader, !unavailable && !thread?.parent_thread_id);
  const pageError = [
    detail.error,
    !history.isFetchNextPageError ? history.error : null,
    selectors.error,
    mcpInputs.error,
    !rename && !inspection && metadata.error,
  ].find((error) => error && !owns(error));
  const feedback = pageError ? (
    <ErrorNotice
      inline
      error={pageError}
      retry={() => {
        if (history.error) {
          if (selectedTurn && history.isPreviousHistory)
            pendingJump.current = {
              id: selectedTurn,
              inbox: !!pendingPost.current,
            };
          void history.retryRead();
        } else reconcile();
        if (selectors.error) void selectors.refetch();
        if (!rename && !inspection && metadata.error)
          void detail.refetch().then((updated) => {
            if (updated.isSuccess) {
              metadata.reset();
            }
          });
      }}
    />
  ) : inboxProblem ? (
    <ErrorNotice inline error={inboxProblem} />
  ) : !!detail.data &&
    !disconnected &&
    history.isPending &&
    !history.data &&
    !showLive ? (
    <span role="status">{t("Loading messages\u2026")}</span>
  ) : null;
  const connectionStatus =
    !disconnected && !feedback ? (
      <LiveConnectionStatus
        connection={connection}
        reconnections={reconnections}
      />
    ) : null;
  const goal = currentGoal(thread, observedOperation.data);
  const showGoal = !!goal && !publication && !readOnly;
  const ownsGoal =
    showGoal && !guest && !transport.shareId && !thread?.archived;
  const canEditGoal = ownsGoal && !disconnected;
  const inspectGoal = ownsGoal && goalIsActive(goal?.status);
  const openGoalDocument = (mode: GoalDocumentMode) => {
    if (!goal) return;
    setGoalDocument({
      threadId,
      goal,
      continuationId: detail.data?.continuation_id,
      mode,
    });
  };
  const waitingGoal =
    ownsGoal &&
    isCoordinator &&
    goal?.status === "waiting" &&
    thread?.root_activity.state === "inactive";
  const activeGoal =
    ownsGoal &&
    (thread?.root_activity.state === "preparing" ||
      thread?.root_activity.state === "running") &&
    ["working", "checking", "auditing", "waiting"].includes(
      goal?.status ?? "working",
    );
  const goalContinuationId = detail.data?.continuation_id;
  const cancellingGoal =
    cancelGoal.isPending && cancelGoal.variables.threadId === threadId;
  const onCancelGoal =
    waitingGoal &&
    goalContinuationId &&
    !disconnected &&
    !composerPreparing &&
    draft.submission.kind !== "pending" &&
    draft.submission.kind !== "unknown"
      ? () => {
          if (
            !cancelGoal.isPending &&
            canSubmitNow() &&
            draft.submission.kind !== "pending" &&
            draft.submission.kind !== "unknown"
          ) {
            cancelGoal.mutate({ threadId, continuationId: goalContinuationId });
          }
        }
      : undefined;
  const acpBlock = acpOptionsFetchEnabled
    ? acpRunBlock({
        agentName:
          selectors.data?.agents.find((item) => item.agent_id === acpAgent)
            ?.name ??
          acpAgent ??
          "",
        hasData: !!savedExternalModel || acpOptions.data !== undefined,
        hasModel: !!effectiveExternalModelId,
        modelOption,
        isFetching: acpOptions.isFetching,
        isError: acpOptions.isError,
        error: acpOptions.error,
        updating: acpChange.isPending,
        updateError: acpChange.error,
        onDismissUpdateError: acpChange.reset,
        acpAuthPath,
        t,
      })
    : null;
  const runBlock: ComposerBlock | null =
    !detail.data && !detail.isError
      ? { kind: "loading", message: t("Loading chat…") }
      : detail.isError
        ? {
            kind: "error",
            message: t("Could not load chat."),
            coveredByFeedback: true,
          }
        : configurationChange.isPending
          ? { kind: "loading", message: t("Updating chat settings…") }
          : modelSettingsUncertain || controlsError
            ? {
                kind: "error",
                message:
                  controlsError || t("Refresh settings before trying again."),
              }
            : acpBlock
              ? acpBlock
              : thread?.root_activity.state === "inactive" &&
                  !detail.data?.available_actions?.includes("run")
                ? detail.data?.deferred_requests?.length
                  ? {
                      kind: "action_required",
                      message: guest
                        ? t("Waiting for the instance owner to respond.")
                        : t("Respond to pending requests before sending."),
                      showWhenEmpty: false,
                    }
                  : {
                      kind: "action_required",
                      message: t(
                        "Chat status is unavailable or out of date. Refresh before sending.",
                      ),
                      action: disconnected
                        ? undefined
                        : {
                            label: t("Refresh chat"),
                            onClick: reconcile,
                          },
                    }
                : null;
  const retryFailure = useCallback(() => {
    if (!canSubmitNow()) return;
    void submitContinuation(draft, transport, threadId, {
      captureAppContext: () => appContexts?.capture(threadId) ?? [],
    }).finally(reconcile);
  }, [appContexts, canSubmitNow, draft, reconcile, threadId, transport]);
  const lastExecution =
    thread?.last_execution ?? display.snapshot?.thread.thread.last_execution;
  const matchingPrompt =
    pendingPrompt && lastExecution?.execution_id === pendingPrompt.execution_id;
  const pendingStatus = matchingPrompt ? lastExecution.status : "superseded";
  const retryBusy =
    disconnected ||
    cancellingGoal ||
    thread?.root_activity.state !== "inactive" ||
    draft.submission.kind === "pending" ||
    draft.submission.kind === "unknown";
  const canRetry = !isBot && !guest && !readOnly && !thread?.archived;
  const promptActions = pendingPrompt && (
    <PendingPromptActions
      key={pendingPrompt.execution_id}
      draft={draft}
      prompt={pendingPrompt}
      restore={
        canCompose && !thread?.archived
          ? async (append) => {
              await restorePendingRef.current?.({
                parts: pendingPrompt.parts,
                append,
                stillCurrent: () =>
                  pendingExecutionRef.current === pendingPrompt.execution_id,
              });
            }
          : undefined
      }
      retry={
        canRetry && pendingPrompt.can_retry
          ? () => {
              if (
                !canSubmitNow() ||
                pendingExecutionRef.current !== pendingPrompt.execution_id
              )
                return;
              void submitDraft(draft, transport, threadId, "send", {
                retryOf: pendingPrompt.execution_id,
                onSettled: (outcome) => refreshSubmission(queries, outcome),
              }).finally(reconcile);
            }
          : undefined
      }
      retryDisabled={retryBusy || !!runBlock}
    />
  );
  const pendingOwnsFailure =
    matchingPrompt &&
    (pendingStatus === "failed" || pendingStatus === "unknown");
  const recoveryNotice =
    pendingPrompt &&
    !pendingOwnsFailure &&
    pendingStatus !== "preparing" &&
    pendingStatus !== "running" ? (
      <section className={styles.pendingPromptNotice}>
        <p role="status">
          {pendingStatus === "cancelled"
            ? t("Stopped before the message was added to the conversation.")
            : t("This message was not added to the conversation.")}
        </p>
        <div className={styles.recoveryActions}>{promptActions}</div>
      </section>
    ) : null;
  const failureNotice =
    !matchingPrompt || pendingOwnsFailure ? (
      <RootFailureNotice
        lastExecution={lastExecution}
        acpAuthPath={acpAuthPath}
        threadId={threadId}
        receipt={matchingPrompt ? pendingPrompt.execution_id : receipt}
        display={display}
        continuationId={detail.data?.continuation_id}
        completedContinuationId={thread?.completion?.continuation_id}
        retry={!matchingPrompt && canRetry ? retryFailure : undefined}
        retryDisabled={
          retryBusy ||
          !!runBlock ||
          (waitingGoal && draft.mode !== "normal") ||
          (draft.submission.kind === "accepted" &&
            draft.submission.receipt !== receipt)
        }
        recovery={pendingOwnsFailure ? promptActions : undefined}
      />
    ) : null;
  const terminalTurn = useMemo(
    () =>
      !matchingPrompt &&
      thread?.root_activity.state === "inactive" &&
      (thread.last_execution?.status === "cancelled" ||
        thread.last_execution?.status === "failed") &&
      thread.last_execution.completed_at &&
      continuation === detail.data?.continuation_id &&
      lastTurn &&
      lastTurn.end_position === latestPage?.total &&
      lastTurn.final_position == null
        ? {
            id: lastTurn.turn_id,
            time: thread.last_execution.completed_at,
            notice: failureNotice,
          }
        : undefined,
    [
      matchingPrompt,
      thread?.root_activity.state,
      thread?.last_execution?.status,
      thread?.last_execution?.completed_at,
      continuation,
      detail.data?.continuation_id,
      lastTurn,
      latestPage?.total,
      failureNotice,
    ],
  );
  if (unavailable)
    return (
      <ConversationUnavailable
        guest={!!guest}
        error={detail.error}
        reconnecting={owns(detail.error)}
        retry={() => void detail.refetch()}
        retrying={detail.isFetching}
        back={
          (guest && {
            to:
              guest.grant.scope === "thread"
                ? `/threads/${encodeURIComponent(guest.grant.target_id)}`
                : "/",
            label:
              guest.grant.scope === "thread"
                ? t("Back to shared thread")
                : t("Back to shared project"),
          }) ||
          undefined
        }
        hasDraft={
          !!draft.doc.getText("text").length ||
          !!draft.doc.getMap("attachments").size
        }
      />
    );

  if (thread?.parent_thread_id)
    return (
      <div>
        <h1>{t("Child chat")}</h1>
        <p>
          {t(
            "View this subagent from its parent chat. You can't send messages here.",
          )}
        </p>
        <Link to={`/threads/${encodeURIComponent(thread.parent_thread_id)}`}>
          {t("Open parent chat")}
        </Link>
      </div>
    );
  const dictation =
    !guest && selectors.data?.dictation
      ? {
          words: selectors.data.dictation.context_words ?? 2000,
          streaming: selectors.data.dictation.backend === "codex",
          reader,
          title: thread?.title ?? "",
          threadId,
        }
      : undefined;
  const showComposer = canCompose && !thread?.archived;
  const showReadOnlyComposer =
    !!guest && !canCompose && !thread?.archived && !!detail.data;
  const hasComposer = showComposer || showReadOnlyComposer;
  const composerOwner = accessibleOwner
    ? {
        title: owner.data
          ? conversationTitle(
              owner.data.thread,
              [],
              guest ? t("Untitled thread") : t("Untitled chat"),
            )
          : accessibleOwner,
        to: `/threads/${encodeURIComponent(accessibleOwner)}`,
      }
    : undefined;
  const renderWorkInspector =
    !publication?.liveBlocks && !readOnly && detail.data
      ? (identity?: ReactNode) => (
          <WorkInspector
            composerIdentity={identity}
            className={hasComposer ? styles.composerWorkInspector : undefined}
            showDetails={!isBot || debug.enabled}
            threadId={threadId}
            connectionStatus={publication?.status ?? connectionStatus}
            status={
              thread && !thread.archived ? (
                <ComposerStatus
                  threadId={threadId}
                  receipt={receipt}
                  busy={thread.root_activity.state !== "inactive"}
                  liveRecordId={
                    showLive ? display.contextUsage?.recordId : undefined
                  }
                  acpContext={showLive ? display.acpContext : undefined}
                  acpCost={showLive ? display.acpCost : undefined}
                  acpUsageCoverage={
                    showLive ? display.acpUsageCoverage : undefined
                  }
                  external={!!acpAgent}
                  liveTokens={
                    showLive ? display.contextUsage?.tokens : undefined
                  }
                />
              ) : undefined
            }
            connected={connection === "Live"}
            goal={showGoal ? goal : null}
            goalOpenRequest={goalOpenRequest}
            canEditGoal={canEditGoal}
            onOpenGoalDocument={openGoalDocument}
            goalTriggerRef={goalTriggerRef}
            autoFollowup={thread?.auto_followup}
            onCancelGoal={onCancelGoal}
            cancellingGoal={cancellingGoal}
            activity={thread?.root_activity}
            external={!!acpAgent}
            onUseGoal={
              ownsGoal &&
              goal &&
              thread?.root_activity.state === "inactive" &&
              detail.data?.available_actions?.includes("run") &&
              draft.submission.kind !== "pending" &&
              draft.submission.kind !== "unknown"
                ? () => {
                    const text = draft.doc.getText("text");
                    text.insert(
                      text.length,
                      `${text.length ? "\n\n" : ""}${goal.objective}`,
                    );
                    draft.mode = "goal";
                    draft.notify();
                  }
                : undefined
            }
          />
        )
      : undefined;
  const content = (
    <>
      <div className={styles.page}>
        {!guest && !readOnly && thread?.archived && (
          <div className={styles.warning}>
            <p>{t("This chat is archived. Its history remains available.")}</p>
            <Button
              variant="outline"
              loading={metadata.isPending}
              onClick={() => metadata.mutate({ archived: false })}
            >
              {t("Restore chat")}
            </Button>
          </div>
        )}
        <div className={styles.readerFrame}>
          {!publication && (
            <InputNavigation
              threadId={threadId}
              continuation={
                detail.data?.continuation_id ??
                (turns.length ? continuation : undefined)
              }
              historyRevision={detail.data?.history_revision ?? 0}
              localInputs={draft.localInputs}
              turns={history.isPreviousHistory ? [] : turns}
              reader={reader}
              pendingTurn={
                history.isPending ? pendingJump.current?.id : undefined
              }
              onSelect={jumpToInput}
            />
          )}
          <div
            ref={reader}
            className={`${styles.reading} a13n-scrollbar`}
            onWheel={(event) => {
              if (event.deltaY < 0) {
                const element = event.currentTarget;
                const scrollable =
                  element.scrollHeight > element.clientHeight + 1;
                if (!scrollable) requestEarlier("edge");
                else {
                  scrollIntent.gesture();
                  interruptScroll();
                }
              }
            }}
            onTouchStart={scrollIntent.gesture}
            onTouchMove={scrollIntent.gesture}
            onPointerDown={scrollIntent.gesture}
            onPointerMove={(event) => {
              if (event.buttons) scrollIntent.gesture();
            }}
            onKeyDown={(event) => {
              if (["ArrowUp", "PageUp", "Home"].includes(event.key)) {
                const element = event.currentTarget;
                const scrollable =
                  element.scrollHeight > element.clientHeight + 1;
                if (!scrollable) requestEarlier("edge");
                else {
                  scrollIntent.gesture();
                  interruptScroll();
                }
              }
            }}
            onScroll={() => {
              if (!pageReady) return;
              const element = reader.current!;
              const upward = scrollIntent.upward(element);
              const atBottom = !hasLater && atReaderBottom(element);
              // Layout-driven scroll events must not detach an active follower.
              if (upward && !atBottom) interruptScroll();
              if (atBottom && scrollFrame.current === null && !follow.current) {
                follow.current = true;
                earlierRead.current = null;
                readingAnchor.current = undefined;
                clearAnchor();
              }
              if (follow.current) setNewOutput(false);
              rememberReadingPosition(element);
              if (upward && !atBottom) requestEarlier("scroll");
            }}
          >
            <div className={styles.transcript} data-harness-region="transcript">
              {hasEarlier && (
                <EarlierHistoryBoundary
                  loading={!!fetchingEarlier}
                  failed={!!showEarlierError}
                  disabled={history.isPreviousHistory || !canSubmit}
                  retry={() => requestEarlier("retry")}
                />
              )}
              {(unknownSubmission?.sourceId ||
                observingSteer ||
                hasSteerPreview) && (
                <SubmissionEvidence threadId={threadId} draft={draft} />
              )}
              <>
                <PauseConversationFollowing value={interruptScroll}>
                  <MessageBranchProvider
                    receipt={operation?.receipt_id}
                    runId={operation?.run_id}
                    thread={threadId}
                    draft={draft}
                    continuation={detail.data?.continuation_id ?? continuation}
                    acpCommands={acpAgent ? acpCommands.data : undefined}
                    blocked={
                      composerPreparing ||
                      draft.submission.kind === "pending" ||
                      draft.submission.kind === "unknown"
                    }
                    onEditPending={setMessageEditPending}
                    onRewound={rewindConversation}
                    enabled={
                      !!thread &&
                      !publication &&
                      !isBot &&
                      !guest &&
                      !readOnly &&
                      thread.role === "ordinary" &&
                      !thread.parent_thread_id &&
                      !thread.schedule_id &&
                      !thread.memory_scope &&
                      (thread.configuration.agent_source.kind === "agent" ||
                        thread.configuration.agent_source.kind === "app" ||
                        thread.configuration.agent_source.kind ===
                          "acp_agent") &&
                      !thread.archived
                    }
                    active={!!operation && operation.state !== "inactive"}
                  >
                    <FocusedTranscript
                      threadId={threadId}
                      continuation={continuation}
                      hasLater={hasLater}
                      runId={operation?.run_id}
                      replacingHistory={history.isPreviousHistory}
                      onLayout={scheduleReaderLayout}
                    >
                      {(display, presentation, showLive, liveBlocks) => (
                        <ConversationTranscript
                          publications={publication?.messages}
                          hasEarlier={history.hasNextPage}
                          hasLater={hasLater}
                          connectorOffers={
                            !guest ? connectorOffers.data : undefined
                          }
                          terminalTurn={terminalTurn}
                          currentFailureRunId={
                            thread?.last_execution?.status === "failed"
                              ? thread.last_execution.run_id
                              : undefined
                          }
                          entries={entries}
                          running={
                            operation?.state === "running" &&
                            presentation === display &&
                            operation.run_id === presentation.runId
                          }
                          blocks={
                            hasLater
                              ? EMPTY_BLOCKS
                              : (publishedBlocks ??
                                (showLive ? liveBlocks : EMPTY_BLOCKS))
                          }
                          localInputs={
                            hasLater ? EMPTY_INPUTS : draft.localInputs
                          }
                          pendingPrompt={hasLater ? undefined : pendingPrompt}
                          pendingRecovery={
                            !!(pendingOwnsFailure || recoveryNotice)
                          }
                          pendingAttachments={pendingAttachments}
                          turns={turns}
                          continuation={continuation}
                          gap={showLive && display.gap}
                          threadId={threadId}
                          activity={
                            publication?.activity ??
                            (!readOnly &&
                            !showGoal &&
                            !hasLater &&
                            !thread?.archived &&
                            !responseNeeded ? (
                              <RunActivity
                                recovery={display.recovery}
                                activity={operation}
                                submission={draft.submission}
                                operation={observedOperation.data}
                                lastExecution={thread?.last_execution}
                              />
                            ) : undefined)
                          }
                          pending={
                            !hasLater && detail.data?.deferred_requests?.length
                              ? {
                                  requestIds: detail.data.deferred_requests
                                    .filter(
                                      (request) =>
                                        request.tool_name ===
                                        "ask_user_question",
                                    )
                                    .map((request) => request.request_id),
                                  content: decisions.slot,
                                }
                              : undefined
                          }
                        />
                      )}
                    </FocusedTranscript>
                    {decisions.portal}
                    {!guest && !hasLater && (
                      <McpInputs
                        threadId={threadId}
                        requests={mcpInputs.data}
                        reconcile={() => void mcpInputs.refetch()}
                      />
                    )}
                  </MessageBranchProvider>
                </PauseConversationFollowing>
                {hasLater && (
                  <div className={styles.historyActions}>
                    <Button
                      variant="ghost"
                      loading={history.isFetchingPreviousPage}
                      disabled={
                        !canSubmit ||
                        history.isPreviousHistory ||
                        owns(history.error)
                      }
                      onClick={() => {
                        if (canSubmitNow()) void history.fetchPreviousPage();
                      }}
                    >
                      {t(
                        history.isFetchPreviousPageError && !owns(history.error)
                          ? "Retry loading"
                          : "Load newer",
                      )}
                    </Button>
                  </div>
                )}
                {!hasLater && recoveryNotice}
                {!terminalTurn &&
                  (!matchingPrompt || !hasLater) &&
                  failureNotice}

                {((guest && !canCompose) || readOnly || isCoordinator) &&
                  !entries.length &&
                  !draft.localInputs.length &&
                  !pendingPrompt &&
                  thread?.root_activity.state === "inactive" &&
                  !showLive &&
                  !history.isPending &&
                  !history.error && (
                    <div
                      className={`${styles.empty} ${isCoordinator ? coordinatorStyles.intro : ""}`}
                    >
                      {guest && !canCompose ? (
                        <>
                          <h2>{t("No messages yet")}</h2>
                          <p>
                            {t(
                              "Messages will appear here when this chat gets started.",
                            )}
                          </p>
                        </>
                      ) : readOnly ? (
                        <>
                          <h2>{t("No organization history yet")}</h2>
                          <p>
                            {t(
                              "Automatic memory updates appear here. Viewing this page won't start a run.",
                            )}
                          </p>
                        </>
                      ) : isCoordinator ? (
                        <>
                          <h2>{t("What are we working on?")}</h2>
                          <p>
                            {t(
                              "Share a goal. I’ll help plan the work and bring results back here.",
                            )}
                          </p>
                        </>
                      ) : null}
                    </div>
                  )}
              </>
            </div>
          </div>
        </div>
        {(newOutput || hasLater || (responseNeeded && scrolledAway)) && (
          <Button
            className={styles.newOutput}
            variant="outline"
            onClick={backToLatest}
          >
            <ArrowDown />
            {responseNeeded && (hasLater || scrolledAway)
              ? t("Response needed")
              : newOutput
                ? t("New output")
                : t("Back to latest")}
          </Button>
        )}
        {!hasComposer && renderWorkInspector?.()}
        {readOnly && connectionStatus && (
          <div className={styles.conversationFeedback}>{connectionStatus}</div>
        )}
        {!hasComposer && feedback && (
          <div className={styles.conversationFeedback}>{feedback}</div>
        )}
        {publication?.status && !detail.data && (
          <div className={styles.conversationFeedback}>
            {publication.status}
          </div>
        )}
        {typeof publication?.composer === "function"
          ? publication.composer(dictation)
          : publication?.composer}
        {showReadOnlyComposer && (
          <ReadOnlyComposer
            renderHeader={renderWorkInspector}
            feedback={feedback}
            notice={t("View-only link - Following this thread live.")}
            owner={composerOwner}
            coordinatorActive={isCoordinator}
            controls={<GuestModelBadge model={detail.data?.model_display} />}
          />
        )}
        {showComposer && !guest && !readOnly && thread && !thread.archived && (
          <AsyncQuestions key={thread.thread_id} threadId={thread.thread_id} />
        )}
        {showComposer && (
          <Composer
            renderHeader={renderWorkInspector}
            waitingGoal={waitingGoal}
            activeGoal={activeGoal}
            onCancelGoal={onCancelGoal}
            cancellingGoal={cancellingGoal}
            worktreeAvailable={worktreeAvailable}
            dictation={dictation}
            feedback={feedback}
            feedbackError={
              pageError ??
              (cancelGoal.variables?.threadId === threadId
                ? cancelGoal.error
                : undefined)
            }
            suppressConnectionNotice={
              disconnected || connection !== "Live" || !!pageError
            }
            autoFocus={pageReady && search.get("compose") === "1"}
            threadId={threadId}
            activity={thread?.root_activity ?? { state: "inactive" }}
            acpCommands={acpAgent ? acpCommands.data : undefined}
            externalAgent={
              thread?.configuration.agent_source.kind === "acp_agent"
            }
            owner={composerOwner}
            coordinator={
              thread && !thread.app_id && thread.role !== "worker"
                ? guest
                  ? thread.role === "coordinator"
                    ? { active: true, available: false }
                    : undefined
                  : {
                      active: thread.role === "coordinator",
                      available: canPromoteCoordinator(
                        thread,
                        !!detail.data?.deferred_requests?.length,
                      ),
                      unavailableReason: !thread.configuration.project_id
                        ? "no_project"
                        : detail.data?.deferred_requests?.length
                          ? "pending_requests"
                          : undefined,
                    }
                : undefined
            }
            runBlock={runBlock}
            editingMessage={messageEditPending}
            restorePendingRef={restorePendingRef}
            onPreparing={setComposerPreparing}
            onInspectGoal={
              inspectGoal
                ? () => setGoalOpenRequest((value) => value + 1)
                : undefined
            }
            continuationId={detail.data?.continuation_id}
            predictionEnabled={
              ((sourceKind === "agent" &&
                predictionCapabilities?.input_prediction_enabled) ||
                (sourceKind === "acp_agent" &&
                  predictionCapabilities?.input_prediction_acp_enabled)) &&
              !isBot &&
              !readOnly &&
              !thread?.archived &&
              !thread?.app_id &&
              (thread?.role !== "worker" ||
                predictionCapabilities?.input_prediction_include_workers) &&
              thread?.last_execution?.status === "completed" &&
              !detail.data?.deferred_requests?.length
            }
            canClearContext={
              !detail.isError &&
              (detail.data?.available_actions?.includes("clear_context") ??
                false)
            }
            connections={
              !guest &&
              !readOnly &&
              !thread?.archived &&
              !thread?.app_id &&
              selectedConfiguration &&
              (sourceKind === "agent" || sourceKind === "acp_agent") && (
                <>
                  <ConnectionFields
                    value={selectedConfiguration}
                    acp={sourceKind === "acp_agent"}
                    agentId={selectedConfiguration.agent_source.id}
                    disabled={
                      configurationChange.isPending ||
                      modelSettingsUncertain ||
                      draft.submission.kind === "pending" ||
                      draft.submission.kind === "unknown"
                    }
                    onChange={chooseSettings}
                  />
                  <ErrorNotice
                    error={modelSettingsError}
                    retry={
                      modelSettingsUncertain
                        ? () =>
                            void refreshConfiguration().then((next) => {
                              if (next) setModelSettingsError(undefined);
                            })
                        : undefined
                    }
                  />
                </>
              )
            }
            leadingControls={
              guest ? undefined : thread?.configuration.agent_source.kind ===
                "live" ? (
                <Link to="/settings/voice">{t("Live settings")}</Link>
              ) : thread?.app_id ? (
                <Link to="/settings/apps">{t("App Plugins")}</Link>
              ) : (
                selectedConfiguration && (
                  <SavedEnvironments
                    configuration={selectedConfiguration}
                    coordinatorThreadId={ownerId}
                    active={thread?.root_activity.state !== "inactive"}
                    disabled={
                      configurationChange.isPending ||
                      draft.submission.kind === "pending" ||
                      draft.submission.kind === "unknown"
                    }
                    save={(version, patch) =>
                      configurationChange.mutateAsync({ version, patch })
                    }
                    refresh={refreshConfiguration}
                  />
                )
              )
            }
            controls={() =>
              guest ? (
                <GuestModelBadge model={detail.data?.model_display} />
              ) : thread?.configuration.agent_source.kind === "live" ||
                thread?.app_id ? null : (
                <ThreadRunChoices
                  catalog={selectors.data}
                  agentId={thread?.configuration.agent_source.id ?? ""}
                  modelId={selectedConfiguration?.default_model_id ?? undefined}
                  controls={{
                    thinking: selectedControls?.thinking ?? undefined,
                    fast: selectedControls?.fast ?? undefined,
                    reasoning_mode:
                      selectedControls?.reasoning_mode ?? undefined,
                  }}
                  onControlsChange={(controls) =>
                    void chooseSettings({ model_controls: controls })
                  }
                  active={thread?.root_activity.state !== "inactive"}
                  settingsError={modelSettingsError}
                  modelControlsError={controlsError}
                  onClearControls={() =>
                    void chooseSettings({ model_controls: {} })
                  }
                  onRefreshSettings={() => {
                    void refreshConfiguration().then((next) => {
                      if (next) setModelSettingsError(undefined);
                    });
                  }}
                  disabled={
                    !thread ||
                    configurationChange.isPending ||
                    modelSettingsUncertain ||
                    draft.submission.kind === "pending" ||
                    draft.submission.kind === "unknown"
                  }
                  onExternalOptionsOpen={() => setAcpPickerScope(pickerScope)}
                  externalLoading={acpBlock?.kind === "loading"}
                  externalModel={
                    acpOptionLabel(modelOption) ?? savedExternalModel
                  }
                  externalModelId={effectiveExternalModelId}
                  externalThinking={
                    acpOptionLabel(thinkingOption) ?? savedExternalThinking
                  }
                  quotaAlert={acpQuotaAlert ?? codexQuotaAlert}
                  quota={
                    antigravityAgentId ? (
                      <AcpQuotaPanel
                        agentId={antigravityAgentId}
                        modelId={effectiveExternalModelId}
                      />
                    ) : codexSubscriptionGroupId ? (
                      <CodexQuotaPanel
                        groupId={codexSubscriptionGroupId}
                        modelId={selectedNativeModel?.model_id}
                        modelRoute={selectedNativeModel?.route}
                        mainAccount={codexMainAccount}
                        active={acpActive}
                      />
                    ) : undefined
                  }
                  externalOptions={
                    <AcpOptions
                      threadId={threadId}
                      active={acpActive}
                      agentId={acpAgent}
                      preset={acpPreset}
                      cwd={acpCwd}
                      options={acpOptions}
                      change={acpChange}
                    />
                  }
                  onAgentChange={(value) => {
                    void chooseSettings({
                      agent_id: value,
                      default_model_id: null,
                    });
                  }}
                  onModelChange={(value) => {
                    void chooseSettings({ default_model_id: value ?? null });
                  }}
                />
              )
            }
            profile={profile}
            unauthorized={unauthorized}
            reconcile={reconcile}
          />
        )}
        {guest &&
          detail.data &&
          !hasComposer &&
          (!canCompose || (accessibleOwner && owner.data)) && (
            <p className={styles.composerConnection}>
              {!canCompose && (
                <span>{t("View-only link - Following this thread live.")}</span>
              )}
              {accessibleOwner && owner.data && (
                <>
                  {!canCompose && <span aria-hidden="true">{" · "}</span>}
                  <Link to={`/threads/${encodeURIComponent(accessibleOwner)}`}>
                    {t("Managed by {{name}}", {
                      name: conversationTitle(
                        owner.data.thread,
                        [],
                        guest ? t("Untitled thread") : t("Untitled chat"),
                      ),
                    })}
                  </Link>
                </>
              )}
            </p>
          )}
        {!guest && canShareThread(thread) && (
          <SharePanel
            open={dialog === "share"}
            onClose={closeDialog}
            threadId={threadId}
            projectId={thread?.configuration.project_id}
          />
        )}
        <ModalFrame
          open={rename}
          initialFocus={renameInput}
          onOpenChange={setRename}
          title={t("Rename chat")}
          closeLabel={t("Close")}
        >
          {rename && thread && (
            <RenameChatForm
              key={threadId}
              threadId={threadId}
              inputRef={renameInput}
              initialTitle={thread.title ?? ""}
              modelId={selectedConfiguration?.default_model_id ?? undefined}
              saving={metadata.isPending}
              error={metadata.error}
              onCancel={() => setRename(false)}
              onSave={(title) => metadata.mutate({ title: title || null })}
            />
          )}
        </ModalFrame>
        <ModalFrame
          open={inspection}
          onOpenChange={setInspection}
          title={t("Chat details")}
          closeLabel={t("Close dialog")}
          footer={
            <>
              <Button variant="outline" onClick={() => setInspection(false)}>
                {t("Close")}
              </Button>
              <div
                ref={setInspectionActions}
                className={styles.settingsActions}
              />
            </>
          }
          size="lg"
        >
          <ConversationDetails
            actionsContainer={inspectionActions}
            threadId={threadId}
            receipt={receipt}
            continuation={detail.data?.continuation_id}
            reconcile={reconcile}
            management={
              <div className={styles.detailActions}>
                {!isBot && !readOnly && thread && (
                  <CoordinatorSettings
                    thread={thread}
                    pending={!!detail.data?.deferred_requests?.length}
                  />
                )}
                {!thread?.archived &&
                  detail.data?.available_actions?.includes("archive") && (
                    <Button
                      variant="outline"
                      loading={metadata.isPending}
                      onClick={() => metadata.mutate({ archived: true })}
                    >
                      {t("Archive chat")}
                    </Button>
                  )}
                {!guest && thread && canDeleteThread(thread) && (
                  <Button
                    variant="destructive-outline"
                    onClick={() => {
                      setInspection(false);
                      setDeleting(true);
                    }}
                  >
                    {t("Delete chat")}
                  </Button>
                )}
                {!rename && metadata.error && (
                  <ErrorNotice error={metadata.error} inline />
                )}
              </div>
            }
            readOnly={readOnly}
          />
        </ModalFrame>
      </div>
      {deleting && thread && (
        <DeleteThread thread={thread} close={() => setDeleting(false)} />
      )}
    </>
  );
  return (
    <>
      <ConversationOpening
        ready={pageReady}
        label={t("Opening chat…")}
        onContinue={() => setShowAvailable(true)}
      >
        <ReplyAnnotations
          dictation={dictation}
          reader={reader}
          draft={draft}
          enabled={canCompose && !thread?.archived}
        >
          <ThreadInboxContext value={threadInbox}>{content}</ThreadInboxContext>
        </ReplyAnnotations>
      </ConversationOpening>
      {goalDocument && (
        <GoalDocumentSheet
          target={goalDocument}
          live={{ goal: goal ?? null, continuationId: goalContinuationId }}
          activity={thread?.root_activity}
          writable={
            !guest &&
            !readOnly &&
            !transport.shareId &&
            !thread?.archived &&
            !disconnected
          }
          onSave={(threadId, change) =>
            editGoal.mutateAsync({ threadId, change })
          }
          onReadLatest={async () => {
            const fresh = await detail.refetch({ throwOnError: true });
            const receiptId = fresh.data?.thread.root_activity.receipt_id;
            if (
              fresh.data?.thread.root_activity.state !== "inactive" &&
              receiptId
            ) {
              await queries.fetchQuery({
                queryKey: ["thread", threadId, "operation", receiptId],
                queryFn: ({ signal }) =>
                  result(
                    transport.client.GET("/api/operations/{receipt_id}", {
                      params: { path: { receipt_id: receiptId } },
                      signal,
                    }),
                  ),
              });
            }
          }}
          onClosed={() => setGoalDocument(undefined)}
          returnFocus={goalTriggerRef}
        />
      )}
    </>
  );
}

function RenameChatForm({
  threadId,
  inputRef,
  initialTitle,
  modelId,
  saving,
  error,
  onCancel,
  onSave,
}: {
  threadId: string;
  inputRef: React.RefObject<HTMLInputElement | null>;
  initialTitle: string;
  modelId?: string;
  saving: boolean;
  error: unknown;
  onCancel: () => void;
  onSave: (title: string) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const [title, setTitle] = useState(initialTitle);
  const suggestion = useMutation({
    mutationFn: () =>
      result(
        client.POST("/api/threads/{thread_id}/title-suggestion", {
          params: {
            path: { thread_id: threadId },
            query: { model_id: modelId },
          },
        }),
      ),
    onSuccess: setTitle,
  });
  return (
    <form
      className={styles.form}
      onSubmit={(event) => {
        event.preventDefault();
        onSave(title);
      }}
    >
      <div className={styles.renameField}>
        <Input
          ref={inputRef}
          aria-label={t("Title")}
          placeholder={t("Title")}
          value={title}
          maxLength={512}
          disabled={suggestion.isPending || saving}
          onChange={(event) => setTitle(event.target.value)}
        />
        <Button
          type="button"
          className={styles.generateTitle}
          variant="ghost"
          size="icon-sm"
          loading={suggestion.isPending}
          disabled={saving}
          aria-label={t("Generate title")}
          onClick={() => suggestion.mutate()}
        >
          {!suggestion.isPending && <Sparkle aria-hidden="true" />}
        </Button>
      </div>
      <ErrorNotice errors={[suggestion.error, error]} />
      <div className={layout.dialogActions}>
        <Button
          type="button"
          variant="ghost"
          disabled={saving}
          onClick={onCancel}
        >
          {t("Cancel")}
        </Button>
        <Button type="submit" loading={saving} disabled={suggestion.isPending}>
          {t("Save")}
        </Button>
      </div>
    </form>
  );
}
