import { ConnectionFields } from "./connection-fields";
import { useConnectivity } from "../shell/connection";
import { useWorktreeMode } from "../native/thread-links";
import { AcpQuotaPanel, useAcpQuotaAlert } from "../configuration/acp-usage";
import { CodexQuotaPanel, useCodexQuotaAlert } from "./codex-quota";
import {
  selectedLocalDirectory,
  selectedWorkingDirectory,
} from "../configuration/environment-selection";
import {
  AcpOptionFields,
  acpBoundModelId,
  acpModelOption,
  acpOptionLabel,
  acpRunBlock,
  acpSelectedLabels,
  acpSelectedRoles,
  acpThinkingOption,
} from "./acp-options";
import {
  useContext,
  useEffect,
  useId,
  useMemo,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { Link, useLocation, useMatch, useNavigate } from "react-router";
import { useTranslation } from "../i18n";
import { errorMessage } from "../i18n/error-message";
import {
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { CaretDown, Folder, NotePencil, Trash } from "@phosphor-icons/react";
import { Button, SearchPicker } from "a13n-ui";
import {
  useProjects,
  useSelectors,
  useSetup,
  useSources,
  useTransport,
} from "../transport/context";
import { ApiError, result, type Schema } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import type { Profile } from "../shell/presence";
import { Composer, useDraft, type ComposerBlock } from "./composer";
import type { SubmissionPreparation } from "./submit-draft";
import { ComposerDrafts, NewConversationDrafts } from "./composer-drafts";
import { isNewDraftId } from "./attachment-path";
import {
  clearOfflineDraft,
  newDraftId,
  offlineDraftForEntry,
  restoreOfflineDraft,
  threadIdForNewDraft,
} from "./new-draft";
import {
  LegacyDraftRecovery,
  newDraftDetailKey,
  settingsBody,
  useDiscardNewDraft,
  useNewDraftSession,
} from "./new-draft-session";
import { useNewDrafts } from "./unsent";
import { draftPath, draftPreview, draftsPath } from "./drafts-page";
import {
  coordinatorAvailability,
  previewReadiness,
} from "./new-conversation-preview";
import { attachmentSelections, isReadyAttachment } from "./inline-attachments";
import {
  RunEnvironments,
  ThreadRunChoices,
  type CreationEnvironment,
} from "./thread-run-choices";
import { refreshThreadLists } from "./queries";
import { conversationTitle } from "./local-input";
import { ConversationTranscript } from "./transcript";
import { ConversationOpening, useInitialReady } from "./opening";
import conversation from "./conversation.module.css";
import styles from "./new-conversation.module.css";

export function newConversationPath(
  projectId: string | null = null,
  coordinatorThreadId?: string,
) {
  return `/new?project=${encodeURIComponent(projectId ?? "")}${coordinatorThreadId ? `&coordinator=${encodeURIComponent(coordinatorThreadId)}` : ""}`;
}

export function NewConversationPage(props: {
  profile: Profile;
  unauthorized: () => void;
  coordinatorByDefault?: boolean;
  preserveHomeUrl?: boolean;
}) {
  const { t } = useTranslation();
  const setup = useSetup();
  const scope = setup.data?.draft_scope ?? undefined;
  const location = useLocation();
  const routeDraftId = useMatch("/drafts/:draftId")?.params.draftId;
  const state = location.state as {
    newDraftIntent?: string;
    draftEntryKey?: string;
  } | null;
  const entryKey = state?.draftEntryKey ?? location.key;
  const localId = useMemo(() => newDraftId(), [entryKey]);
  const entry = useRef<{ key: string; draftId: string }>(undefined);
  // A recovered setup request must not replace an editor already opened after
  // the first failed read. The verified scope governs subsequent persistence.
  const awaitingScope =
    setup.isPending && !setup.isFetched && setup.fetchStatus !== "idle";
  const draftId =
    routeDraftId ??
    state?.newDraftIntent ??
    (entry.current?.key === entryKey ? entry.current.draftId : undefined) ??
    offlineDraftForEntry(scope, entryKey) ??
    localId;
  useLayoutEffect(() => {
    if (!awaitingScope) entry.current = { key: entryKey, draftId };
  }, [awaitingScope, entryKey, draftId]);
  const search = new URLSearchParams(location.search);
  if (!isNewDraftId(draftId)) return <MissingDraft />;
  if (awaitingScope)
    return (
      <section className={styles.page}>
        <p role="status" className={styles.recoveryStatus}>
          {t("Preparing your chat…")}
        </p>
      </section>
    );
  return (
    <NewConversation
      key={draftId}
      entryKey={entryKey}
      draftId={draftId}
      opened={!!routeDraftId}
      scope={scope}
      requestedProject={search.get("project") || null}
      requestedOwner={search.get("coordinator") || undefined}
      coordinatorOverride={
        search.has("coordinatorMode")
          ? search.get("coordinatorMode") === "true"
          : undefined
      }
      {...props}
    />
  );
}

function MissingDraft() {
  const { t } = useTranslation();
  return (
    <section className={styles.page}>
      <p className={styles.recoveryStatus}>
        {t("This draft is no longer available.")}{" "}
        <Link to="/new">{t("New chat")}</Link>
      </p>
    </section>
  );
}

function NewConversation({
  draftId: threadId,
  entryKey,
  opened,
  scope,
  requestedProject,
  requestedOwner,
  profile,
  unauthorized,
  coordinatorByDefault = false,
  coordinatorOverride,
  preserveHomeUrl = false,
}: {
  draftId: string;
  entryKey: string;
  opened: boolean;
  scope?: string;
  requestedProject: string | null;
  requestedOwner?: string;
  coordinatorOverride?: boolean;
  coordinatorByDefault?: boolean;
  preserveHomeUrl?: boolean;
  profile: Profile;
  unauthorized: () => void;
}) {
  const { t } = useTranslation();
  const transport = useTransport();
  const queries = useQueryClient();
  const selectors = useSelectors();
  const projects = useProjects();
  const setup = useSetup();
  const navigate = useNavigate();
  const location = useLocation();
  const drafts = useContext(NewConversationDrafts);
  const composers = useContext(ComposerDrafts);
  const [offline] = useState(() =>
    restoreOfflineDraft(scope, threadId, composers),
  );
  const legacyRecovery = useContext(LegacyDraftRecovery);
  const composerDraft = useDraft(threadId);
  const active = useRef(false);
  const handedOff = useRef(false);
  useLayoutEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      // The outgoing route can still render until navigation commits. Keep
      // its alias alive so useDraft cannot replace the visible first input.
      if (handedOff.current && composers.get(threadId) === composerDraft)
        composers.delete(threadId);
    };
  }, [composerDraft, composers, threadId]);
  const [preparing, setPreparing] = useState(false);
  const coordinatorDefault = Boolean(
    requestedProject &&
    !requestedOwner &&
    (coordinatorOverride ?? coordinatorByDefault),
  );
  const session = useNewDraftSession({
    draftId: threadId,
    composer: composerDraft,
    store: drafts,
    entryKey,
    opened,
    offline,
    scope,
    initial: offline ?? {
      defaults: { project_id: requestedProject },
      coordinatorThreadId: requestedOwner,
    },
    coordinatorDefault,
    onMaterialized: () => {
      if (active.current) void navigate(draftPath(threadId), { replace: true });
    },
  });
  const {
    defaults,
    coordinatorThreadId: ownerId,
    acpOptions: savedAcp,
  } = session.settings;
  const convertedId =
    composerDraft.convertedThreadId ?? session.detail.data?.converted_thread_id;
  const discard = useDiscardNewDraft();
  const availableDrafts = useNewDrafts(!session.materialized);
  const matchingDrafts =
    availableDrafts.data?.filter(
      (row) =>
        (row.project_id ?? null) === (defaults.project_id ?? null) &&
        (row.coordinator_thread_id ?? undefined) === ownerId,
    ) ?? [];
  const { owns } = useConnectivity();
  const choicesDisabled =
    preparing ||
    (session.materialized && !session.loaded) ||
    discard.isPending ||
    !!convertedId;
  function handoffComposer(targetThreadId: string) {
    const existing = composers.get(targetThreadId);
    if (!existing) composers.set(targetThreadId, composerDraft);
    else if (targetThreadId === threadIdForNewDraft(threadId))
      existing.mergeLocalInputFrom(composerDraft);
    else existing.mergeUnacknowledgedFrom(composerDraft);
  }
  function openConversation(targetThreadId?: string | null) {
    if (!active.current || !targetThreadId) return;
    const reviewing = !!composerDraft.localCaptureUnderReview;
    session.finishHandoff();
    handoffComposer(targetThreadId);
    handedOff.current = true;
    drafts.unregister(threadId);
    if (!reviewing) clearOfflineDraft(scope, threadId);
    void queries.invalidateQueries({ queryKey: ["new-drafts"] });
    void refreshThreadLists(queries);
    void navigate(`/threads/${encodeURIComponent(targetThreadId)}?compose=1`, {
      replace: true,
    });
  }
  useEffect(() => {
    if (convertedId && !preparing) openConversation(convertedId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [convertedId, preparing]);
  const owner = useQuery({
    queryKey: ["thread", ownerId, "detail"],
    enabled: !!ownerId,
    queryFn: ({ signal }) =>
      result(
        transport.client.GET("/api/threads/{thread_id}", {
          params: { path: { thread_id: ownerId! } },
          signal,
        }),
      ),
  });
  const preview = useQuery({
    queryKey: [
      "new-thread-preview",
      defaults,
      ownerId,
      owner.data?.thread.configuration.version,
    ],
    enabled: !session.materialized || session.loaded,
    queryFn: ({ signal }) =>
      result(
        transport.client.POST("/api/threads/configuration-preview", {
          params: { query: { coordinator_thread_id: ownerId } },
          body: defaults,
          signal,
        }),
      ),
  });
  function replaceBlankScope(
    projectId: string | null,
    coordinatorThreadId?: string,
  ) {
    if (session.materialized || (preserveHomeUrl && projectId === null)) return;
    const search = new URLSearchParams(location.search);
    search.set("project", projectId ?? "");
    if (coordinatorThreadId) search.set("coordinator", coordinatorThreadId);
    else search.delete("coordinator");
    void navigate(
      { pathname: location.pathname, search: `?${search}` },
      {
        replace: true,
        state: { newDraftIntent: threadId },
      },
    );
  }
  const change = (patch: Schema<"NewThreadDefaults">) => {
    if (choicesDisabled) return;
    session.changeSettings({
      defaults: { ...defaults, ...patch },
      ...("agent_id" in patch || "project_id" in patch
        ? { acpOptions: undefined }
        : {}),
    });
    if ("project_id" in patch)
      replaceBlankScope(patch.project_id ?? null, ownerId);
  };
  const project = projects.data?.find(
    (item) => item.project_id === defaults.project_id,
  );
  const replaceEnvironment = (environment: CreationEnvironment) => {
    if (choicesDisabled) return;
    const next = { ...defaults };
    delete next.local_roots;
    delete next.environment_bindings;
    delete next.default_environment;
    delete next.browser_bindings;
    delete next.environment_profile_id;
    session.changeSettings({
      defaults: { ...next, ...environment },
      acpOptions: undefined,
    });
  };
  const effective = preview.data?.configuration;
  const ownerConfiguration = owner.data?.thread.configuration;
  const creationProject = projects.data?.find(
    (item) =>
      item.project_id ===
      (effective?.project_id ??
        ownerConfiguration?.project_id ??
        defaults.project_id),
  );
  const previewProjectDirectories =
    effective?.working_directory_mode === "project" ? effective : undefined;
  const inheritedDirectories = ownerId
    ? ownerConfiguration
    : creationProject
      ? {
          local_roots: creationProject.roots,
          environment_bindings: creationProject.defaults?.environment_bindings,
          default_environment: creationProject.defaults?.default_environment,
          browser_bindings: creationProject.defaults?.browser_bindings,
        }
      : previewProjectDirectories;
  const followDirectories = ownerId
    ? "coordinator"
    : creationProject || defaults.project_id || effective?.project_id
      ? "project"
      : undefined;
  const effectiveRoots = effective?.local_roots ?? [];
  const effectiveDefault = selectedWorkingDirectory(effective ?? {});
  const dictationProject = projects.data?.find(
    (item) => item.project_id === effective?.project_id,
  );
  const projectScope =
    dictationProject &&
    effectiveRoots.length === dictationProject.roots.length &&
    effectiveRoots.every(
      (path, index) => path === dictationProject.roots[index],
    ) &&
    effectiveDefault ===
      selectedWorkingDirectory({
        local_roots: dictationProject.roots,
        default_environment: dictationProject.defaults?.default_environment,
        environment_bindings: dictationProject.defaults?.environment_bindings,
      });
  const effectiveRoot = selectedLocalDirectory(
    effectiveRoots,
    effectiveDefault,
    effective?.environment_bindings?.map((item) => item.alias),
  );
  const worktreeAvailable = useWorktreeMode(
    effective?.project_id &&
      effective.environment_profile_id === "environment-native"
      ? effectiveRoot
      : undefined,
  );

  const effectiveAgent = selectors.data?.agents.find(
    (item) => item.agent_id === effective?.agent_source.id,
  );
  const acpAgent =
    effective?.agent_source.kind === "acp_agent"
      ? effective.agent_source.id
      : undefined;
  const acpEnabled = !!acpAgent && !convertedId;
  const acpProject = effective?.project_id ?? undefined;
  const acpKey = JSON.stringify([
    acpAgent,
    acpProject,
    ownerId,
    effective?.local_roots?.[0],
  ]);
  const activeAcpKey = useRef(acpKey);
  activeAcpKey.current = acpKey;
  const acpParams = {
    path: { agent_id: acpAgent ?? "" },
    query: { project_id: acpProject, coordinator_thread_id: ownerId },
  };
  const override = Object.keys(savedAcp?.values ?? {}).length
    ? savedAcp
    : undefined;
  const acpBaseKey = ["acp-agent-options", acpKey] as const;
  const acpBase = useQuery<Schema<"AcpOptionsPreview">>({
    queryKey: acpBaseKey,
    enabled: acpEnabled && !override,
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: Infinity,
    retryOnMount: false,
    refetchOnReconnect: false,
    queryFn: ({ signal }) =>
      result(
        transport.client.POST("/api/acp-agents/{agent_id}/options", {
          params: acpParams,
          signal,
          body: { defaults },
        }),
      ),
  });
  const acpQueryKey = ["new-acp-options", threadId, acpKey] as const;
  const acpOverride = useQuery<Schema<"AcpOptionsPreview">>({
    queryKey: acpQueryKey,
    enabled: acpEnabled && !!override,
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: Infinity,
    retryOnMount: false,
    refetchOnReconnect: false,
    queryFn: override
      ? ({ signal }) =>
          result(
            transport.client.POST("/api/acp-agents/{agent_id}/options", {
              params: acpParams,
              signal,
              body: { selection: override, defaults },
            }),
          )
      : skipToken,
  });
  const overrideError = acpOverride.error;
  const resettingOverride =
    !!override &&
    overrideError instanceof ApiError &&
    overrideError.code === "acp_option_invalid";
  useEffect(() => {
    if (resettingOverride) {
      session.changeSettings({ acpOptions: undefined });
      void queries.invalidateQueries({
        queryKey: ["acp-agent-options", acpKey],
        exact: true,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [acpKey, resettingOverride, queries]);
  const acp = override ? acpOverride : acpBase;
  const acpModel = acpModelOption(acp.data?.options);
  const acpModelId = acpBoundModelId(acp.data?.options);
  const acpReadError = resettingOverride ? null : acp.error;
  const acpChange = useMutation({
    mutationFn: ({
      change,
      data,
      params,
    }: {
      change: Schema<"AcpOptionChange">;
      data: Schema<"AcpOptionsPreview">;
      key: string;
      queryKey: typeof acpQueryKey;
      params: typeof acpParams;
    }) =>
      result(
        transport.client.POST("/api/acp-agents/{agent_id}/options", {
          params,
          body: {
            selection: { scope: data.scope, values: data.selections },
            change,
            defaults,
          },
        }),
      ),
    onSuccess: async (updated, vars) => {
      const { key, queryKey } = vars;
      const baseKey = ["acp-agent-options", key];
      await Promise.all([
        queries.cancelQueries({ queryKey, exact: true }),
        queries.cancelQueries({ queryKey: baseKey, exact: true }),
      ]);
      if (activeAcpKey.current !== key) return;
      const labels = acpSelectedLabels(updated.options, updated.selections);
      const roles = acpSelectedRoles(updated.options, updated.selections);
      const selection: Schema<"AcpOptionSelection"> = {
        scope: updated.scope,
        values: updated.selections,
        ...(Object.keys(labels).length ? { labels } : {}),
        ...(Object.keys(roles).length ? { roles } : {}),
      };
      if (Object.keys(updated.selections ?? {}).length) {
        queries.setQueryData(queryKey, updated);
        session.changeSettings({ acpOptions: selection });
      } else {
        session.changeSettings({ acpOptions: undefined });
        void queries.invalidateQueries({ queryKey: baseKey, exact: true });
      }
    },
    onError: (error, vars) => {
      if (error instanceof ApiError && error.code === "acp_option_invalid") {
        void queries.invalidateQueries({
          queryKey: ["acp-agent-options", vars.key],
          exact: true,
        });
        void queries.invalidateQueries({
          queryKey: vars.queryKey,
          exact: true,
        });
      }
    },
  });
  const resetAcpChange = acpChange.reset;
  useEffect(() => {
    resetAcpChange();
  }, [acpKey, convertedId, resetAcpChange]);
  const acpChangeMatches = acpChange.variables?.key === acpKey;
  const acpUpdating = acpEnabled && acpChange.isPending && acpChangeMatches;
  const acpUpdateError =
    acpEnabled && acpChangeMatches ? acpChange.error : null;
  const antigravityAgentId =
    effectiveAgent?.preset === "antigravity" && acpAgent ? acpAgent : undefined;
  const acpQuotaAlert = useAcpQuotaAlert(antigravityAgentId, acpModelId);
  const nativeModelId = !acpAgent
    ? (defaults.default_model_id ?? effectiveAgent?.model_id)
    : undefined;
  const selectedNativeModel = nativeModelId
    ? selectors.data?.models?.find((item) => item.model_id === nativeModelId)
    : undefined;
  const codexSubscriptionGroupId =
    selectedNativeModel?.subscription?.provider === "codex"
      ? selectedNativeModel.subscription.group_id
      : undefined;
  const codexQuotaAlert = useCodexQuotaAlert({
    enabled: !!codexSubscriptionGroupId,
    groupId: codexSubscriptionGroupId,
    modelId: selectedNativeModel?.model_id,
    modelRoute: selectedNativeModel?.route,
  });
  const sources = useSources(acpEnabled);
  const acpSource =
    acpAgent &&
    sources.data?.sources.find(
      (item) =>
        item.resource_kind === "acp_agent" &&
        item.resource_ids.includes(acpAgent),
    );
  const acpAuthPath = acpSource
    ? `/settings/source?${new URLSearchParams({ path: acpSource.relative_path })}`
    : undefined;
  const effectiveEnvironment = selectors.data?.environments.find(
    (item) => item.profile_id === effective?.environment_profile_id,
  );
  const ownerAvailable =
    !ownerId ||
    (!owner.isError &&
      !!owner.data &&
      owner.data.thread.role === "coordinator" &&
      !owner.data.thread.archived &&
      owner.data.thread.configuration.project_id === defaults.project_id &&
      !!project);
  const clearOwner = () => {
    if (choicesDisabled) return;
    session.changeSettings({
      coordinatorThreadId: undefined,
      coordinator: false,
      acpOptions: undefined,
    });
    replaceBlankScope(defaults.project_id ?? null);
  };
  const acpBlock = acpEnabled
    ? acpRunBlock({
        agentName: effectiveAgent?.name ?? acpAgent,
        hasData: acp.data !== undefined,
        hasModel: !!acpModelId && !resettingOverride,
        modelOption: acpModel,
        isFetching: acp.isFetching || resettingOverride,
        isError: !resettingOverride && acp.isError,
        error: acpReadError,
        updating: acpUpdating,
        updateError: acpUpdateError,
        onDismissUpdateError: () => acpChange.reset(),
        acpAuthPath,
        t,
      })
    : null;
  const readiness = previewReadiness({
    hasConfiguration: Boolean(preview.data),
    isFetching: preview.isFetching,
    isError: preview.isError,
  });
  const waitingForConnection: ComposerBlock = {
    kind: "loading",
    message: t("Waiting for the connection…"),
  };
  const runBlock: ComposerBlock | null =
    ownerId && (owner.isPending || projects.isPending)
      ? {
          kind: "loading",
          message: t("Checking coordinator status…"),
        }
      : ownerId && !ownerAvailable
        ? owns(owner.error) || owns(projects.error)
          ? waitingForConnection
          : {
              kind: "action_required",
              message: t(
                "The coordinator must be available in this project. Retry or remove the assignment.",
              ),
              showWhenEmpty: !owner.error,
              action: {
                label: t("Retry"),
                onClick: () => {
                  void owner.refetch();
                  void projects.refetch();
                },
              },
              secondaryAction: {
                label: t("Remove assignment"),
                onClick: clearOwner,
              },
            }
        : readiness === "pending"
          ? {
              kind: "loading",
              message: t("Updating chat settings…"),
            }
          : readiness === "failed"
            ? owns(preview.error)
              ? waitingForConnection
              : {
                  kind: "error",
                  message: t("Review chat settings before sending."),
                  showWhenEmpty: false,
                }
            : acpBlock
              ? acpBlock
              : !selectors.isSuccess
                ? selectors.isError
                  ? owns(selectors.error)
                    ? waitingForConnection
                    : {
                        kind: "error",
                        message: t("Could not load model settings."),
                        detail: errorMessage(selectors.error, t),
                        showWhenEmpty: true,
                        action: {
                          label: t("Retry"),
                          onClick: () => void selectors.refetch(),
                        },
                      }
                  : {
                      kind: "loading",
                      message: t("Loading model settings…"),
                    }
                : null;
  const [showAvailable, setShowAvailable] = useState(false);
  const pageReady = useInitialReady(
    showAvailable ||
      (!selectors.isPending && !projects.isPending && !preview.isPending),
  );
  // Match the saved chat while the native agent’s optimistic echo is visible.
  const handingOver = composerDraft.localInputs.some(
    (input) => input.state !== "rejected" && input.state !== "unknown",
  );
  function submissionSettings(coordinator: boolean) {
    return {
      ...session.settings,
      coordinator,
      acpOptions:
        acpAgent && savedAcp && (!acp.data || savedAcp.scope === acp.data.scope)
          ? savedAcp
          : undefined,
    };
  }
  function prepareDirectThread({
    coordinator,
    signal,
    captureInput,
    hasAttachments,
  }: Pick<SubmissionPreparation, "signal" | "captureInput"> & {
    coordinator: boolean;
    hasAttachments: boolean;
  }) {
    signal.throwIfAborted();
    const recovering = session.directSendReserved;
    if (
      !recovering &&
      (hasAttachments || !session.startDirectSend(() => captureInput("local")))
    )
      return;
    const target = threadIdForNewDraft(threadId);
    const params = { path: { thread_id: target } };
    const readThread = () =>
      result(transport.client.GET("/api/threads/{thread_id}", { params }));
    return (async () => {
      if (recovering) {
        try {
          await readThread();
          return { threadId: target, skipSubmit: true };
        } catch (failure) {
          if (
            !(failure instanceof ApiError) ||
            failure.code !== "thread_missing"
          )
            throw failure;
          // An explicit retry may recover the same create-only identity. Open
          // it for review before any Send, whether it is new or already exists.
          signal.throwIfAborted();
        }
      }
      try {
        const created = await result(
          transport.client.POST("/api/threads", {
            body: {
              thread_id: target,
              ...settingsBody(submissionSettings(coordinator), false),
            },
          }),
        );
        if (created.thread_id !== target)
          throw new Error("Chat creation acknowledgement was incomplete.");
        return { threadId: target, skipSubmit: recovering };
      } catch (failure) {
        if (
          failure instanceof ApiError &&
          !failure.localFallback &&
          failure.status >= 400 &&
          failure.status < 500 &&
          failure.status !== 408 &&
          failure.code !== "thread_exists"
        ) {
          if (!recovering) session.releaseDirectSend();
          throw failure;
        }
        // A lost acknowledgement or existing ID permits a read, not a Send.
        try {
          await readThread();
        } catch {
          throw failure;
        }
        return { threadId: target, skipSubmit: true };
      }
    })();
  }
  async function promote({
    coordinator,
    sourceId,
    signal,
  }: Pick<SubmissionPreparation, "sourceId" | "signal"> & {
    coordinator: boolean;
  }) {
    const params = { path: { draft_id: threadId } };
    const next = submissionSettings(coordinator);
    if (
      next.acpOptions !== savedAcp ||
      coordinator !== (session.settings.coordinator ?? coordinatorDefault)
    ) {
      session.changeSettings(next);
    }
    try {
      const version = await session.saveSettings();
      signal.throwIfAborted();
      const promoted = await result(
        transport.client.POST("/api/new-drafts/{draft_id}/promote", {
          params,
          body: { expected_version: version, source_id: sourceId },
        }),
      );
      handoffComposer(promoted.thread.thread_id);
      return {
        threadId: promoted.thread.thread_id,
        skipSubmit: !promoted.created_now,
      };
    } catch (error) {
      await session.reconcileConflict(error);
      // Read the draft marker after an uncertain promotion; never replay Send.
      void queries.invalidateQueries({ queryKey: newDraftDetailKey(threadId) });
      throw error;
    }
  }
  if (
    session.detail.error instanceof ApiError &&
    session.detail.error.code === "draft_missing" &&
    !composerDraft.hasUnsentInput
  )
    return <MissingDraft />;
  const conflict =
    session.error instanceof ApiError &&
    session.error.code === "draft_config_conflict";
  const showStrip =
    !session.materialized &&
    !composerDraft.hasUnsentInput &&
    matchingDrafts.length > 0;
  return (
    <ConversationOpening
      ready={pageReady}
      label={t("Preparing your chat…")}
      onContinue={() => setShowAvailable(true)}
    >
      <section
        className={styles.page}
        aria-label={t("New chat")}
        data-handover={handingOver || undefined}
      >
        <span className={styles.srOnly} role="status">
          {preparing || composerDraft.submission.kind === "pending"
            ? t("Sending…")
            : ""}
        </span>
        {handingOver && (
          <div className={conversation.readerFrame}>
            <div
              className={`${conversation.reading} a13n-scrollbar`}
              tabIndex={0}
            >
              <div
                className={conversation.transcript}
                data-harness-region="transcript"
              >
                <ConversationTranscript
                  entries={[]}
                  blocks={[]}
                  localInputs={composerDraft.localInputs}
                  threadId={threadId}
                />
              </div>
            </div>
          </div>
        )}
        <div className={styles.inputArea}>
          <h1 className={styles.welcome}>{t("What can I help with?")}</h1>
          <fieldset className={styles.context} disabled={choicesDisabled}>
            <legend className={styles.srOnly}>{t("Chat settings")}</legend>
            <div className={styles.location}>
              <Folder aria-hidden="true" />
              <SearchPicker
                label={t("Project")}
                popupClassName={styles.choicePopup}
                placeholder={t("Without a project")}
                emptyMessage={t("No projects found.")}
                disabled={choicesDisabled || !!ownerId}
                value={defaults.project_id ?? ""}
                onValueChange={(value) => change({ project_id: value || null })}
                groups={[
                  {
                    label: t("Projects"),
                    options: [
                      { value: "", label: t("Without a project") },
                      ...(projects.data ?? []).map((item) => ({
                        value: item.project_id,
                        label: item.name,
                      })),
                      ...(defaults.project_id && !project && !projects.isPending
                        ? [
                            {
                              value: defaults.project_id,
                              label: t("{{id}} (unavailable)", {
                                id: defaults.project_id,
                              }),
                              disabled: true,
                            },
                          ]
                        : []),
                    ],
                  },
                ]}
              />
            </div>
          </fieldset>
          {!session.materialized && legacyRecovery && (
            <div className={styles.legacyRecovery}>
              <span role="status">
                {t(
                  "Check the previous chat before sending its recovered draft.",
                )}
              </span>
              <Link
                to={`/threads/${encodeURIComponent(legacyRecovery.threadId)}?compose=1`}
              >
                {t("Open chat")}
              </Link>
              <Button
                size="sm"
                variant="ghost"
                onClick={legacyRecovery.dismiss}
              >
                {t("Dismiss")}
              </Button>
            </div>
          )}
          {conflict && (
            <p className={styles.recoveryStatus} role="status">
              {t(
                "Draft settings changed elsewhere. Review them before sending.",
              )}
            </p>
          )}
          <ErrorNotice
            inline
            error={conflict ? undefined : session.error}
            retry={session.retry}
          />
          <ErrorNotice inline error={discard.error ?? session.detail.error} />
          {attachmentSelections(composerDraft.doc).some(
            ({ key, id }) =>
              !isReadyAttachment(id) && !composerDraft.uploads.has(key),
          ) && (
            <p role="alert">
              {t(
                "Reattach missing files before sending. Local attachments are lost on reload; uploaded files stay with their original chat.",
              )}
            </p>
          )}
          <ErrorNotice
            errors={[
              owner.error,
              preview.error,
              selectors.error,
              projects.error,
            ]}
            retry={() => {
              if (ownerId) void owner.refetch();
              void preview.refetch();
              void selectors.refetch();
              void projects.refetch();
            }}
          />
          {((preview.error && !owns(preview.error)) || setup.data?.needed) && (
            <Link className={styles.setup} to="/setup">
              {t("Continue setup")}
            </Link>
          )}
          <div className={styles.composerSlot}>
            <Composer
              dictation={
                selectors.data?.dictation
                  ? {
                      words: selectors.data.dictation.context_words ?? 2000,
                      streaming: selectors.data.dictation.backend === "codex",
                      projectId: projectScope
                        ? (effective?.project_id ?? undefined)
                        : undefined,
                    }
                  : undefined
              }
              autoFocus={pageReady}
              worktreeAvailable={worktreeAvailable}
              threadId={threadId}
              activity={{ state: "inactive" }}
              owner={
                ownerId
                  ? {
                      title: owner.data
                        ? conversationTitle(owner.data.thread)
                        : ownerId,
                      onRemove: clearOwner,
                      locked: choicesDisabled,
                    }
                  : undefined
              }
              coordinator={
                ownerId
                  ? undefined
                  : {
                      active: false,
                      ...coordinatorAvailability(
                        effective?.project_id,
                        Boolean(preview.error),
                        session.settings.coordinator ?? coordinatorDefault,
                      ),
                      locked: choicesDisabled,
                    }
              }
              runBlock={runBlock}
              profile={profile}
              unauthorized={unauthorized}
              reconcile={() => {
                void refreshThreadLists(queries);
              }}
              local={
                !session.materialized ||
                !!session.detail.data?.converted_thread_id
              }
              preThread
              onCoordinatorChange={(coordinator) =>
                session.changeSettings({ coordinator })
              }
              acpCommands={acpAgent ? acp.data?.commands : undefined}
              externalAgent={!!acpAgent}
              skillDefaults={defaults}
              skillCoordinator={
                ownerId
                  ? {
                      id: ownerId,
                      configurationVersion:
                        owner.data?.thread.configuration.version,
                    }
                  : undefined
              }
              materializeDraft={async () => {
                await session.ensureMaterialized();
              }}
              prepareDirectThread={prepareDirectThread}
              prepareThread={promote}
              onPreparing={setPreparing}
              onSubmitted={openConversation}
              onReviewOutcome={() =>
                openConversation(
                  convertedId ??
                    (composerDraft.localCaptureUnderReview
                      ? threadIdForNewDraft(threadId)
                      : undefined),
                )
              }
              secondaryAction={
                session.materialized &&
                composerDraft.hasUnsentInput &&
                !convertedId && (
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    className={styles.discardAction}
                    aria-label={t("Discard draft")}
                    title={t("Discard draft")}
                    loading={discard.isPending}
                    disabled={choicesDisabled}
                    onClick={() =>
                      discard.mutate(threadId, {
                        onSuccess: () => {
                          if (!active.current) return;
                          void navigate(
                            newConversationPath(defaults.project_id),
                            {
                              replace: true,
                            },
                          );
                        },
                        onError: (failure) => {
                          void session.reconcileConflict(failure);
                        },
                      })
                    }
                  >
                    <Trash aria-hidden="true" />
                  </Button>
                )
              }
              connections={
                <ConnectionFields
                  creation
                  value={defaults}
                  inherited={effective}
                  acp={!!acpAgent}
                  agentId={effective?.agent_source.id}
                  disabled={choicesDisabled || preview.isPending}
                  onChange={change}
                />
              }
              leadingControls={
                <RunEnvironments
                  catalog={selectors.data}
                  configuration={effective}
                  value={defaults}
                  inheritedDirectories={inheritedDirectories}
                  inheritedProfile={
                    creationProject?.defaults?.environment_profile ?? undefined
                  }
                  follow={followDirectories}
                  directoriesAvailable={
                    ownerId
                      ? !!ownerConfiguration &&
                        ownerConfiguration.working_directories_available !==
                          false
                      : !followDirectories ||
                        !!creationProject ||
                        !!previewProjectDirectories
                  }
                  localAcp={!!acpAgent}
                  disabled={choicesDisabled}
                  onChange={replaceEnvironment}
                />
              }
              controls={() => {
                const modelOption = acpModelOption(acp.data?.options);
                return (
                  <ThreadRunChoices
                    catalog={selectors.data}
                    agentId={defaults.agent_id ?? ""}
                    defaultAgentId={effectiveAgent?.agent_id}
                    modelId={defaults.default_model_id ?? undefined}
                    controls={defaults.model_controls ?? {}}
                    onControlsChange={(controls) =>
                      change({ model_controls: controls })
                    }
                    disabled={choicesDisabled}
                    onAgentChange={(value) => {
                      change({
                        agent_id: value || null,
                        default_model_id: null,
                        model_controls: {},
                      });
                    }}
                    externalLoading={acpBlock?.kind === "loading"}
                    externalModel={acpOptionLabel(
                      modelOption,
                      t("No model selected"),
                    )}
                    externalModelId={
                      modelOption && modelOption.value !== ""
                        ? String(modelOption.value)
                        : undefined
                    }
                    externalThinking={acpOptionLabel(
                      acpThinkingOption(acp.data?.options),
                    )}
                    quotaAlert={acpQuotaAlert ?? codexQuotaAlert}
                    quota={
                      antigravityAgentId ? (
                        <AcpQuotaPanel
                          agentId={antigravityAgentId}
                          modelId={acpModelId}
                        />
                      ) : codexSubscriptionGroupId ? (
                        <CodexQuotaPanel
                          groupId={codexSubscriptionGroupId}
                          modelId={selectedNativeModel?.model_id}
                          modelRoute={selectedNativeModel?.route}
                        />
                      ) : undefined
                    }
                    externalOptions={
                      acpAgent && (
                        <AcpOptionFields
                          key={acpKey}
                          options={acp.data?.options}
                          preset={effectiveAgent?.preset}
                          loading={acpBlock?.kind === "loading"}
                          disabled={
                            choicesDisabled || acpUpdating || resettingOverride
                          }
                          error={acpUpdateError ?? acpReadError}
                          onChange={(change) =>
                            acp.data &&
                            acpChange.mutate({
                              change,
                              data: acp.data,
                              key: acpKey,
                              queryKey: acpQueryKey,
                              params: acpParams,
                            })
                          }
                        />
                      )
                    }
                    onModelChange={(value) =>
                      change({
                        default_model_id: value ?? null,
                        model_controls: {},
                      })
                    }
                  />
                );
              }}
            />
            {showStrip && !handingOver && (
              <DraftStrip
                drafts={matchingDrafts}
                projectId={defaults.project_id}
              />
            )}
          </div>
        </div>
      </section>
    </ConversationOpening>
  );
}

function DraftStrip({
  drafts,
  projectId,
}: {
  drafts: readonly Schema<"NewDraftSummary">[];
  projectId?: string | null;
}) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const listId = useId();
  const discard = useDiscardNewDraft();
  const latest = drafts[0];
  if (!latest) return null;
  const latestPreview = draftPreview(latest, t);
  const multiple = drafts.length > 1;
  const discarding = (draftId: string) =>
    discard.isPending && discard.variables === draftId;
  return (
    <div className={styles.draftStrip} role="group" aria-label={t("Drafts")}>
      <div className={styles.draftStripRow}>
        <Link
          className={styles.draftStripLink}
          to={draftPath(latest.draft_id)}
          title={latestPreview}
        >
          <NotePencil aria-hidden="true" />
          <span className={styles.draftPreview}>{latestPreview}</span>
          <span className={styles.draftContinue}>{t("Continue")}</span>
        </Link>
        {multiple ? (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className={styles.draftToggle}
            aria-controls={listId}
            aria-expanded={expanded}
            onClick={() => setExpanded(!expanded)}
          >
            {t("{{count, number}} drafts", { count: drafts.length })}
            <CaretDown aria-hidden="true" />
          </Button>
        ) : (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className={styles.discardAction}
            loading={discarding(latest.draft_id)}
            onClick={() => discard.mutate(latest.draft_id)}
          >
            {t("Discard")}
          </Button>
        )}
      </div>
      {multiple && (
        <div
          id={listId}
          className={styles.draftStripDetails}
          hidden={!expanded}
        >
          <ul>
            {drafts.slice(0, 5).map((draft) => {
              const preview = draftPreview(draft, t);
              return (
                <li key={draft.draft_id} className={styles.draftStripRow}>
                  <Link
                    className={styles.draftStripLink}
                    to={draftPath(draft.draft_id)}
                    title={preview}
                  >
                    <span className={styles.draftPreview}>{preview}</span>
                    {!!draft.preview_text?.trim() &&
                      !!draft.attachment_count && (
                        <span className={styles.draftAttachmentCount}>
                          {t("{{count, number}} attachments", {
                            count: draft.attachment_count,
                          })}
                        </span>
                      )}
                  </Link>
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    className={styles.discardAction}
                    aria-label={t("Discard draft: {{title}}", {
                      title: preview,
                    })}
                    title={t("Discard draft")}
                    loading={discarding(draft.draft_id)}
                    onClick={() => discard.mutate(draft.draft_id)}
                  >
                    <Trash aria-hidden="true" />
                  </Button>
                </li>
              );
            })}
          </ul>
          <Link className={styles.draftViewAll} to={draftsPath(projectId)}>
            {t("View all")}
          </Link>
        </div>
      )}
      <ErrorNotice inline error={discard.error} />
    </div>
  );
}
