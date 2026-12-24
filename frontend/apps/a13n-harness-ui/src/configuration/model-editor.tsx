import { GroupMember } from "./subscription-group";
import { accountReadyForUse } from "../setup/account-status";
import { useModelChoices, ModelChoicesStatus } from "../setup/model-choices";
import { ModelAdvanced } from "./model-advanced";
import { SettingsDisclosure } from "../shell/settings";
import { SchemaForm } from "../forms/schema-form";
import type { FormSchema, Json } from "../forms/schema";
import { CredentialSourceField } from "./credential-source";
import { useTranslation } from "../i18n";
import { ModelIcon } from "../shell/model-identity";
import { SettingsTextField as TextField } from "../shell/settings";
import { SettingsChoice as ChoiceField } from "../shell/settings";
import { SettingsRow, SettingsSection } from "../shell/settings";
import type { ReactNode } from "react";
import layout from "./settings.module.css";
import { useEffect, useId, useRef, useState } from "react";
import {
  ArrowCounterClockwise,
  CaretDown,
  CaretUp,
} from "@phosphor-icons/react";
import management from "./management.module.css";
import modelEditor from "./model-editor.module.css";
import { Link } from "react-router";
import { groupPath } from "./settings-tabs";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Button,
  Checkbox,
  FormField,
  SearchPicker,
  Tabs,
  TabsList,
  TabsTab,
  TabsPanel,
} from "a13n-ui";
import { useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import { ProviderAccount } from "../setup/accounts";
import { useSubscriptions } from "../setup/subscription-catalog";
import { readDocument, updateDocument } from "./documents";
import { ResourceChoice } from "./resource-choice";
import { ResourceDescriptionField } from "./resource-description";
import {
  modelCacheOptions,
  modelPromptCacheMode,
  promptCacheKeys,
  withModelPromptCache,
} from "./prompt-cache";

type Recipe = Schema<"ModelRecipe">;
type Connection = Schema<"ModelConnection">;
const COMPACTION_DEFAULT_PERCENT = 90;
const REMINDER_DEFAULT_PERCENT = 65;

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function thresholdPercent(value: number | null | undefined) {
  return isFiniteNumber(value)
    ? String(Number((value * 100).toPrecision(15)))
    : "";
}

export function ThresholdField({
  label,
  description,
  defaultPercent,
  placeholder = String(defaultPercent),
  min,
  value,
  disabled = false,
  onChange,
}: {
  label: string;
  description?: string;
  defaultPercent: number;
  placeholder?: string;
  min: number;
  value: number | null | undefined;
  disabled?: boolean;
  onChange: (ratio: number | undefined) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [draft, setDraft] = useState<{
    text: string;
    ratio: number | undefined;
  }>();
  const currentDraft = draft?.ratio === value ? draft : undefined;
  // Keep partial decimal text for our own edits; discard it when the recipe changes.
  if (draft && !currentDraft) setDraft(undefined);
  const text = currentDraft?.text ?? thresholdPercent(value);
  const current = text === "" ? defaultPercent : Number(text);
  // Stepping uses a whole-percent floor; typing still allows fractions below it.
  const floor = Math.ceil(min);
  const canIncrease = !disabled && current < 100;
  const canDecrease = !disabled && current > floor;

  const commit = (next: string) => {
    const parsed = Number(next);
    if (!Number.isFinite(parsed)) return;
    const ratio = next === "" ? undefined : parsed / 100;
    setDraft({ text: next, ratio });
    onChange(ratio);
  };
  const step = (direction: 1 | -1) => {
    if (direction === 1 ? !canIncrease : !canDecrease) return;
    const next = Math.round((current + direction) * 1e6) / 1e6;
    commit(String(Math.min(100, Math.max(floor, next))));
  };

  return (
    <SettingsRow
      className={modelEditor.thresholdRow}
      label={label}
      description={description}
      controlId={id}
    >
      <div className={modelEditor.thresholdControl} data-slot="input-control">
        <input
          id={id}
          type="number"
          inputMode="decimal"
          min={min}
          max={100}
          step="any"
          autoComplete="off"
          placeholder={placeholder}
          aria-describedby={description ? `${id}-description` : undefined}
          value={text}
          disabled={disabled}
          onChange={(event) => {
            const input = event.currentTarget;
            if (!input.validity.badInput) commit(input.value);
          }}
          onKeyDown={(event) => {
            if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
            event.preventDefault();
            step(event.key === "ArrowUp" ? 1 : -1);
          }}
        />
        <div className={modelEditor.thresholdButtons}>
          <button
            type="button"
            aria-label={t("Increase {{field}}", { field: label })}
            disabled={!canIncrease}
            onClick={() => step(1)}
          >
            <CaretUp aria-hidden="true" size={12} />
          </button>
          <button
            type="button"
            aria-label={t("Decrease {{field}}", { field: label })}
            disabled={!canDecrease}
            onClick={() => step(-1)}
          >
            <CaretDown aria-hidden="true" size={12} />
          </button>
        </div>
      </div>
    </SettingsRow>
  );
}

function estimateThresholdTokens(
  window: unknown,
  ratio: unknown,
  allowZero = false,
) {
  if (
    isFiniteNumber(window) &&
    window > 0 &&
    isFiniteNumber(ratio) &&
    ratio <= 1 &&
    (ratio > 0 || (allowZero && ratio === 0))
  )
    return Math.round(window * ratio);
}

export type ModelEditorDraft = {
  connection: string;
  modelId: string;
  baseUrl: string;
  authentication?: Recipe["authentication"];
  configuration?: Record<string, Json>;
};

export function connectionId(
  recipe: Recipe | null,
  connections: readonly Connection[],
) {
  if (!recipe) return connections[0]?.id ?? "";
  return (
    connections.find(
      (item) =>
        item.authentication === recipe.authentication.kind &&
        item.provider === recipe.route.split(":")[0],
    )?.id ?? recipe.route.split(":")[0]
  );
}

function CredentialField({
  connection,
  value,
  onChange,
}: {
  connection: Connection;
  value: Recipe["authentication"] | undefined;
  onChange: (value: Recipe["authentication"]) => void;
}) {
  return (
    <CredentialSourceField
      suggestedEnv={connection.credential_env ?? undefined}
      value={
        value?.kind === "api_key"
          ? {
              env: value.env ?? undefined,
              credential_ref: value.credential_ref ?? undefined,
            }
          : undefined
      }
      onChange={(next) =>
        onChange({ kind: "api_key", ...(next ?? { credential_ref: "" }) })
      }
    />
  );
}

/** Shared draft editor. Preparing a connection never publishes configuration. */
type ModelEditorProps = {
  nameField?: ReactNode;
  descriptionField?: ReactNode;
  value: Recipe | null;
  onChange: (recipe: Recipe, suggestedName?: string) => void;
  onReady?: (ready: boolean) => void;
  onRecipeReady?: (ready: boolean) => void;
  draft?: ModelEditorDraft;
  onDraftChange?: (draft: ModelEditorDraft) => void;
  setup?: { detectedEnvKeys: readonly string[] };
  onDefaultsAvailable?: (available: boolean) => void;
};

export function ModelEditor(props: ModelEditorProps) {
  const choices = useModelChoices();
  const status = <ModelChoicesStatus query={choices} />;
  if (!choices.data)
    return props.onDefaultsAvailable ? (
      <TabsPanel value="connection">{status}</TabsPanel>
    ) : (
      status
    );
  return (
    <>
      {!props.setup && status}
      <LoadedModelEditor {...props} choices={choices.data} />
    </>
  );
}

function LoadedModelEditor({
  nameField,
  descriptionField,
  choices,
  value,
  onChange,
  onReady,
  onRecipeReady,
  draft,
  onDraftChange,
  setup,
  onDefaultsAvailable,
}: ModelEditorProps & { choices: Schema<"ModelChoices"> }) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const [connection, setConnection] = useState(
    () => draft?.connection ?? connectionId(value, choices.connections ?? []),
  );
  const [modelId, setModelId] = useState(
    () =>
      draft?.modelId ?? value?.route.slice(value.route.indexOf(":") + 1) ?? "",
  );
  const [baseUrl, setBaseUrl] = useState(
    () => draft?.baseUrl ?? String(value?.model_configuration?.base_url ?? ""),
  );
  const [authentication, setAuthentication] = useState(
    draft?.authentication ?? value?.authentication,
  );
  const [baseSearch, setBaseSearch] = useState("");
  const [modelSearch, setModelSearch] = useState("");
  const [customContext, setCustomContext] = useState(false);
  const [customAffinity, setCustomAffinity] = useState(false);
  const [accountReady, setAccountReady] = useState(false);
  const [accountIdentity, setAccountIdentity] = useState("");
  const savedRoute = value?.route;
  const savedConnection = connectionId(value, choices.connections ?? []);
  const previousConnection = useRef(savedConnection);
  const previousRoute = useRef(savedRoute);
  useEffect(() => {
    if (
      (previousRoute.current !== savedRoute ||
        previousConnection.current !== savedConnection) &&
      value
    ) {
      setConnection(savedConnection);
      setModelId(value.route.slice(value.route.indexOf(":") + 1));
    }
    previousRoute.current = savedRoute;
    previousConnection.current = savedConnection;
  }, [savedRoute, savedConnection]);
  const savedAuthentication = JSON.stringify(value?.authentication);
  const previousAuth = useRef(savedAuthentication);
  useEffect(() => {
    if (previousAuth.current !== savedAuthentication)
      setAuthentication(value?.authentication);
    previousAuth.current = savedAuthentication;
  }, [savedAuthentication]);
  const savedBaseUrl = String(value?.model_configuration?.base_url ?? "");
  const previousUrl = useRef(savedBaseUrl);
  useEffect(() => {
    if (previousUrl.current !== savedBaseUrl) setBaseUrl(savedBaseUrl);
    previousUrl.current = savedBaseUrl;
  }, [savedBaseUrl]);
  const selected = choices.connections?.find((item) => item.id === connection);
  const effectiveId =
    modelId || (!value ? (selected?.default_model ?? "") : "");
  const effectiveUrl = baseUrl || (!value ? (selected?.base_url ?? "") : "");
  const api = selected?.authentication === "api_key";
  const nativeProvider =
    selected?.account?.managed_accounts && selected.account.supports_groups
      ? selected.account.provider
      : undefined;
  const [pluginConfiguration, setPluginConfiguration] = useState<
    Record<string, Json>
  >(() => draft?.configuration ?? {});
  useEffect(() => {
    onDraftChange?.({
      connection,
      modelId,
      baseUrl,
      authentication,
      configuration: pluginConfiguration,
    });
  }, [
    connection,
    modelId,
    baseUrl,
    authentication,
    pluginConfiguration,
    onDraftChange,
  ]);
  const selectedConfiguration =
    savedConnection === connection && value
      ? (value.model_configuration ?? {})
      : pluginConfiguration;
  const readyMember = (id: string) =>
    subscriptions.data?.accounts.some(
      (item) =>
        item.account.id === id &&
        item.account.provider === nativeProvider &&
        accountReadyForUse(item),
    );
  const subscriptions = useSubscriptions(!!nativeProvider);
  const selectedGroup =
    authentication && "group" in authentication
      ? authentication.group
      : undefined;
  const adopted = nativeProvider
    ? (
        subscriptions.data?.adoption as
          Record<string, { group_created?: boolean }> | undefined
      )?.[nativeProvider]?.group_created
    : false;
  const groupId = selectedGroup ?? `${nativeProvider}-default`;
  const nativeGroup = subscriptions.data?.groups.find(
    (item) => item.id === groupId && item.provider === nativeProvider,
  );
  const groupReady = nativeGroup?.accounts?.some((member) =>
    readyMember(member.account),
  );
  const defaultAccountId = `acct-${nativeProvider}-default`;
  const defaultEnabled =
    subscriptions.data?.accounts.find(
      (item) => item.account.id === defaultAccountId,
    )?.account.enabled !== false;
  const showDefaultAccount =
    subscriptions.isSuccess &&
    defaultEnabled &&
    ((!selectedGroup && !adopted && !nativeGroup) ||
      (!groupReady &&
        nativeGroup?.accounts?.length === 1 &&
        nativeGroup.accounts[0].account === defaultAccountId));
  const catalog = useQuery({
    queryKey: ["model-directory"],
    queryFn: ({ signal }) =>
      result(client.GET("/api/models/catalog", { signal })),
    enabled: api,
  });
  const options = useQuery({
    queryKey: [
      "model-options",
      connection,
      effectiveId,
      effectiveUrl,
      value?.base_model,
      value?.settings,
    ],
    queryFn: ({ signal }) =>
      result(
        client.POST("/api/models/options", {
          body: {
            connection,
            model_id: effectiveId,
            base_url: effectiveUrl,
            base_model:
              value?.route === `${selected?.provider}:${effectiveId}`
                ? value?.base_model
                : undefined,
            settings: value?.settings,
          },
          signal,
        }),
      ),
    enabled: !!selected && !!effectiveId,
  });
  const presets = options.data?.presets ?? [];
  const cacheProvider = selected?.provider ?? value?.route.split(":")[0];
  const cacheOptions = modelCacheOptions(
    cacheProvider,
    effectiveId,
    value?.settings,
  );
  const supportsCacheControl = cacheOptions.length > 0;
  const presetOwns = (key: string) =>
    !supportsCacheControl || !promptCacheKeys.has(key);
  const presetKeys = [
    ...new Set(
      presets
        .flatMap((preset) => Object.keys(preset.settings))
        .filter(presetOwns),
    ),
  ];
  const selectedPreset = presets.find((preset) =>
    presetKeys.every(
      (key) =>
        JSON.stringify(value?.settings?.[key]) ===
        JSON.stringify(preset.settings[key]),
    ),
  );
  const characteristics = value?.model_characteristics;
  const contextBudget = characteristics?.context_window_tokens;
  const contextChoices = options.data?.context_choices ?? [];
  const knownContextWindow = options.data?.known_context_window;
  const contextWindow = contextBudget ?? knownContextWindow;
  const compaction = characteristics?.compact_threshold;
  const reminder = characteristics?.proactive_context_management_threshold;
  const compactionTokens = estimateThresholdTokens(
    contextWindow,
    compaction === undefined ? COMPACTION_DEFAULT_PERCENT / 100 : compaction,
  );
  const reminderTokens = estimateThresholdTokens(
    contextWindow,
    reminder === undefined ? REMINDER_DEFAULT_PERCENT / 100 : reminder,
    true,
  );
  const affinityHeader = String(
    value?.model_configuration?.session_affinity_header ?? "",
  );
  const matches =
    !!value &&
    connectionId(value, choices.connections ?? []) === connection &&
    value.route ===
      `${selected?.provider ?? value.route.split(":")[0]}:${effectiveId}` &&
    String(value.model_configuration?.base_url ?? "") === effectiveUrl;
  const authReady = api
    ? authentication?.kind === "api_key" &&
      !!(authentication.env || authentication.credential_ref)
    : nativeProvider
      ? nativeGroup
        ? !!groupReady
        : showDefaultAccount && accountReady
      : accountReady;
  // Publishing a recipe is independent of account login. Never publish the
  // previous recipe while the editor displays unapplied connection choices.
  const recipeReady = matches && (api ? !!authReady : true);
  useEffect(() => {
    onRecipeReady?.(recipeReady);
  }, [recipeReady, onRecipeReady]);
  useEffect(() => {
    onReady?.(recipeReady && !!authReady);
  }, [recipeReady, authReady, onReady]);
  // An in-flight prepare may not replace later input or advanced source edits.
  const revision = JSON.stringify([
    connection,
    effectiveId,
    effectiveUrl,
    authentication,
    selectedConfiguration,
    value,
  ]);
  const latest = useRef(revision);
  latest.current = revision;
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const prepare = useMutation({
    mutationFn: async (reset: boolean) => ({
      revision,
      recipe: await result(
        client.POST("/api/models/prepare", {
          body: {
            connection,
            model_id: effectiveId,
            base_url: effectiveUrl,
            base_model:
              value?.route === `${selected?.provider}:${effectiveId}`
                ? value?.base_model
                : undefined,
            ...(selected?.configuration_schema
              ? { model_configuration: selectedConfiguration }
              : {}),
            ...(!reset && value
              ? {
                  settings: value.settings ?? {},
                  model_characteristics: value.model_characteristics ?? {},
                }
              : {}),
            ...(authentication &&
            selected &&
            authentication.kind === selected.authentication &&
            (authentication.kind !== "plugin_subscription" ||
              authentication.provider === selected.provider)
              ? { authentication }
              : {}),
          },
        }),
      ),
    }),
    onSuccess: (prepared) => {
      if (!mounted.current || prepared.revision !== latest.current) return;
      setModelId(
        prepared.recipe.route.slice(prepared.recipe.route.indexOf(":") + 1),
      );
      setBaseUrl(String(prepared.recipe.model_configuration?.base_url ?? ""));
      const { pricing: _pricing, ...recipe } = prepared.recipe;
      const nextRecipe: Recipe = {
        ...recipe,
        model_configuration: api
          ? {
              ...value?.model_configuration,
              ...prepared.recipe.model_configuration,
              base_url: prepared.recipe.model_configuration?.base_url,
            }
          : prepared.recipe.model_configuration,
      };
      // Record our own emission so the external-value sync effects do not mistake
      // it for an external edit if the user switches connection before value echoes back.
      previousRoute.current = nextRecipe.route;
      previousConnection.current = connectionId(
        nextRecipe,
        choices.connections ?? [],
      );
      previousAuth.current = JSON.stringify(nextRecipe.authentication);
      previousUrl.current = String(
        nextRecipe.model_configuration?.base_url ?? "",
      );
      onChange(nextRecipe, options.data?.name);
    },
  });
  useEffect(() => {
    if (matches || !selected || !effectiveId || (api && !authReady)) return;
    const timer = setTimeout(() => prepare.mutate(false), 200);
    return () => clearTimeout(timer);
  }, [revision, matches, authReady]);
  const discoveryEpoch = useRef(0);
  useEffect(() => {
    discoveryEpoch.current += 1;
  }, [connection, authReady, accountIdentity, groupId]);
  const discovery = useMutation({
    mutationFn: async () => {
      const epoch = discoveryEpoch.current;
      const provider = selected!.account!.provider;
      const models = await result(
        client.POST("/api/auth/accounts/{provider}/models", {
          params: {
            path: { provider },
            query: {
              account_id: nativeGroup?.accounts?.find((member) =>
                readyMember(member.account),
              )?.account,
            },
          },
        }),
      );
      return { epoch, models, identity: accountIdentity, connection };
    },
  });
  const currentDiscovery =
    authReady &&
    discovery.data?.epoch === discoveryEpoch.current &&
    discovery.data.identity === accountIdentity &&
    discovery.data.connection === connection
      ? discovery.data.models
      : undefined;
  const update = (change: Partial<Recipe>) => {
    if (value) onChange({ ...value, ...change });
  };
  const setAuth = (auth: Recipe["authentication"]) => {
    setAuthentication(auth);
    if (matches) update({ authentication: auth });
  };
  const directory = (catalog.data?.items ?? []).filter(
    (item) => item.connection === connection,
  );
  const candidates = new Map(
    (selected?.models ?? []).map((item) => [
      item.value,
      {
        value: item.value,
        label: item.label,
        description: t("Release recommendation"),
      },
    ]),
  );
  for (const item of directory)
    if (!candidates.has(item.model_id))
      candidates.set(item.model_id, {
        value: item.model_id,
        label: item.name,
        description: [
          item.model_id,
          item.context_window
            ? t("{{count, number}} context", { count: item.context_window })
            : "",
          item.released ?? "",
        ]
          .filter(Boolean)
          .join(" - "),
      });
  if (currentDiscovery)
    for (const item of currentDiscovery)
      candidates.set(item.value, {
        value: item.value,
        label: item.label,
        description: t("Account catalog"),
      });
  if (effectiveId && !candidates.has(effectiveId))
    candidates.set(effectiveId, {
      value: effectiveId,
      label: effectiveId,
      description: t("Custom model ID"),
    });
  if (modelSearch.trim() && !candidates.has(modelSearch.trim()))
    candidates.set(modelSearch.trim(), {
      value: modelSearch.trim(),
      label: modelSearch.trim(),
      description: t("Use custom model ID"),
    });
  const baseModels = choices.base_models ?? [];
  const currentBase = value?.base_model;
  const query = baseSearch.trim().toLowerCase();
  const baseOptions = baseModels
    .filter((item) =>
      (item.label + " " + item.value).toLowerCase().includes(query),
    )
    .slice(0, 50);
  if (currentBase && !baseOptions.some((item) => item.value === currentBase)) {
    baseOptions.unshift(
      baseModels.find((item) => item.value === currentBase) ?? {
        value: currentBase,
        label: currentBase,
      },
    );
  }
  const effectiveServiceTier = (() => {
    const native = value?.settings?.openai_service_tier;
    if (native) return native;
    const generic = value?.settings?.service_tier;
    if (generic) return generic;
    return undefined;
  })();
  const serviceTierConflict = (() => {
    const extraBody = value?.settings?.extra_body;
    return (
      extraBody != null &&
      typeof extraBody === "object" &&
      !Array.isArray(extraBody) &&
      "service_tier" in extraBody
    );
  })();
  const defaultsSummary = [
    selectedPreset ? t(selectedPreset.label) : t("Custom settings"),
    contextBudget
      ? t("{{count, number}} context", { count: contextBudget })
      : t("Model default context"),
    value?.settings?.max_tokens
      ? t("{{count, number}} output", {
          count: Number(value?.settings.max_tokens),
        })
      : null,
    serviceTierConflict
      ? null
      : effectiveServiceTier === "priority"
        ? t("Priority speed")
        : effectiveServiceTier === "ultrafast"
          ? t("Ultrafast")
          : null,
  ]
    .filter(Boolean)
    .join(" - ");
  const modelPicker = (
    <SettingsRow label={t("Model")}>
      <SearchPicker
        label={t("Model")}
        placeholder={t("Find a model")}
        emptyMessage={t("Search or enter a custom model ID.")}
        onSearchChange={setModelSearch}
        value={effectiveId}
        onValueChange={setModelId}
        groups={[
          {
            label: api
              ? t("Recommendations & public directory")
              : t("Subscription models"),
            options: [...candidates.values()].map((item) => ({
              ...item,
              icon: <ModelIcon name={item.value} />,
            })),
          },
        ]}
      />
    </SettingsRow>
  );
  const baseUrlField = (
    <TextField
      label={t("Base URL")}
      value={effectiveUrl}
      onChange={setBaseUrl}
      description={t(
        "Optional API address. Leave out credentials, query parameters and URL fragments.",
      )}
    />
  );
  const providerConfiguration = selected?.configuration_schema && (
    <SettingsSection title={t("Provider configuration")}>
      <SchemaForm
        schema={selected.configuration_schema as FormSchema}
        value={selectedConfiguration as Json}
        preserveOmitted
        onChange={(next) => {
          const config = (next ?? {}) as Record<string, Json>;
          if (matches) update({ model_configuration: config });
          else setPluginConfiguration(config);
        }}
      />
    </SettingsSection>
  );
  const groupDetails = nativeProvider && selected?.account && (
    <>
      <ErrorNotice
        error={subscriptions.error}
        retry={() => void subscriptions.refetch()}
      />
      {subscriptions.isPending && <p role="status">{t("Loading accounts…")}</p>}
      {nativeGroup?.accounts?.map((member) => (
        <div key={member.account}>
          <GroupMember id={member.account} catalog={subscriptions} />
        </div>
      ))}
      {showDefaultAccount ? (
        <ProviderAccount
          key={connection}
          connection={selected.account}
          inline
          onReady={setAccountReady}
          onIdentity={setAccountIdentity}
        />
      ) : (
        subscriptions.data &&
        !nativeGroup?.accounts?.length && (
          <p>
            {nativeGroup
              ? t("This group needs a connected member account.")
              : t("Group missing")}
          </p>
        )
      )}
      {subscriptions.data && (
        <Link to={groupPath(nativeGroup?.id)}>
          {nativeGroup ? t("Manage group") : t("Account groups")}
        </Link>
      )}
    </>
  );
  const discoverModels = selected?.account?.model_discovery && (
    <>
      <Button
        disabled={!authReady}
        loading={discovery.isPending}
        onClick={() => discovery.mutate()}
      >
        {t("Load models")}
      </Button>
      <small>{t("Loads models available to the connected account.")}</small>
      <ErrorNotice error={discovery.error} />
      {currentDiscovery?.length === 0 && (
        <p role="status">
          {t("No compatible models found. You can enter a model ID instead.")}
        </p>
      )}
    </>
  );
  const showReasoningMode =
    selected?.provider !== "openai-codex" &&
    (options.data?.reasoning_mode?.supported ||
      value?.settings?.openai_reasoning_mode != null);
  const anthropic = cacheProvider === "anthropic";
  const cacheMode = modelPromptCacheMode(
    value?.settings,
    cacheOptions,
    anthropic,
  );
  const cacheLabels = {
    automatic: t("Automatic", { context: "cache" }),
    disabled: t("Disabled"),
    "5m": anthropic ? t("Block caching (5 min)") : t("5 min"),
    "1h": anthropic ? t("Block caching (1 hour)") : t("1 hour"),
    "30m": t("30 min"),
    "12h": t("12 hours"),
  };
  const cacheControl = matches && value && supportsCacheControl && (
    <ChoiceField
      label={t("Prompt caching")}
      description={
        cacheMode === "custom"
          ? t("Choosing a mode replaces the custom cache settings.")
          : t("Automatic follows Settings → Models.")
      }
      value={cacheMode}
      options={[
        ...cacheOptions.map((mode) => ({
          value: mode,
          label: cacheLabels[mode],
        })),
        ...(cacheMode === "custom"
          ? [{ value: "custom", label: t("Custom") }]
          : []),
      ]}
      onValueChange={(mode) => {
        const chosen = cacheOptions.find((option) => option === mode);
        if (chosen)
          update({
            settings: withModelPromptCache(value.settings, chosen, anthropic),
          });
      }}
    />
  );
  const modelDefaults = selected && matches && value && (
    <>
      <SettingsSection>
        {!api && !authReady && (
          <p className={layout.groupHint}>
            {t("Connect an account before running this model.")}
          </p>
        )}
        {["openai-responses", "openai-codex"].includes(selected.provider) && (
          <SettingsRow label={t("Use WebSocket")}>
            <Checkbox
              aria-label={t("Use WebSocket")}
              checked={value.settings?.openai_transport === "websocket"}
              onCheckedChange={(checked) =>
                update({
                  settings: {
                    ...value.settings,
                    openai_transport: checked ? "websocket" : "http",
                  },
                })
              }
            />
          </SettingsRow>
        )}
        <ChoiceField
          label={t("Settings preset")}
          value={selectedPreset?.value ?? ""}
          options={[
            ...(!selectedPreset
              ? [{ value: "", label: t("Custom settings") }]
              : []),
            ...presets.map((item, index) => ({
              value: item.value,
              label:
                index === 0
                  ? t("{{preset}} (default)", { preset: t(item.label) })
                  : t(item.label),
            })),
          ]}
          onValueChange={(preset) => {
            const settings = options.data?.presets.find(
              (item) => item.value === preset,
            )?.settings;
            if (settings) {
              const next = { ...value.settings };
              for (const choice of options.data?.presets ?? [])
                for (const key of Object.keys(choice.settings))
                  if (presetOwns(key)) delete next[key];
              for (const [key, value] of Object.entries(settings))
                if (presetOwns(key)) next[key] = value;
              update({ settings: next });
            }
          }}
        />
        {cacheControl}
        {showReasoningMode && (
          <ChoiceField
            label={t("Reasoning mode")}
            value={String(value.settings?.openai_reasoning_mode ?? "")}
            description={
              options.data?.reasoning_mode?.reason ??
              t(
                "Separate from reasoning effort. Pro access and usage depend on your provider.",
              )
            }
            options={[
              { value: "", label: t("Provider default") },
              {
                value: "standard",
                label: t("Standard"),
                disabled: !options.data?.reasoning_mode?.supported,
              },
              {
                value: "pro",
                label: t("Pro"),
                disabled: !options.data?.reasoning_mode?.supported,
              },
              ...(![undefined, null, "standard", "pro"].includes(
                value.settings?.openai_reasoning_mode as
                  string | null | undefined,
              )
                ? [
                    {
                      value: String(value.settings?.openai_reasoning_mode),
                      label: t("Current: {{value}}", {
                        value: value.settings?.openai_reasoning_mode,
                      }),
                      disabled: true,
                    },
                  ]
                : []),
            ]}
            onValueChange={(mode) => {
              const settings = { ...value.settings };
              if (mode) settings.openai_reasoning_mode = mode;
              else delete settings.openai_reasoning_mode;
              update({ settings });
            }}
          />
        )}
        {options.data?.supports_service_tier && (
          <ChoiceField
            label={t("Service speed")}
            value={
              serviceTierConflict
                ? "__extra_body__"
                : effectiveServiceTier === undefined
                  ? ""
                  : String(effectiveServiceTier)
            }
            description={
              serviceTierConflict
                ? t(
                    "Fast is controlled by extra_body or extra_headers. Edit the Model configuration first.",
                  )
                : undefined
            }
            options={[
              ...(serviceTierConflict
                ? [
                    {
                      value: "__extra_body__",
                      label: t("Custom (extra_body)"),
                      disabled: true,
                    },
                  ]
                : []),
              {
                value: "",
                label: t("Provider default"),
                disabled: serviceTierConflict,
              },
              {
                value: "default",
                label: t("Standard"),
                disabled: serviceTierConflict,
              },
              {
                value: "priority",
                label: t("Fast - priority usage"),
                disabled: serviceTierConflict,
              },
              ...(!serviceTierConflict &&
              effectiveServiceTier !== undefined &&
              effectiveServiceTier !== "default" &&
              effectiveServiceTier !== "priority"
                ? [
                    {
                      value: String(effectiveServiceTier),
                      label: t("Current: {{value}}", {
                        value: effectiveServiceTier,
                      }),
                      disabled: true,
                    },
                  ]
                : []),
            ]}
            onValueChange={(tier) => {
              if (serviceTierConflict || tier === "__extra_body__") return;
              const settings = { ...value.settings };
              delete settings.service_tier;
              if (tier) settings.openai_service_tier = tier;
              else delete settings.openai_service_tier;
              update({ settings });
            }}
          />
        )}
      </SettingsSection>
      <SettingsSection title={t("Context")}>
        <ChoiceField
          label={t("Context budget")}
          description={t("Token budget Harness uses for context management.")}
          value={
            customContext ||
            (contextBudget != null &&
              !contextChoices.some((choice) => choice.value === contextBudget))
              ? "custom"
              : contextBudget == null
                ? ""
                : String(contextBudget)
          }
          options={[
            { value: "", label: t("Native default") },
            { value: "custom", label: t("Custom budget") },
            ...contextChoices.map((choice) => ({
              value: String(choice.value),
              label: t("{{label}} - {{count, number}} tokens", {
                label: choice.label,
                count: choice.value,
              }),
            })),
          ]}
          onValueChange={(context) => {
            setCustomContext(context === "custom");
            if (context === "custom") return;
            update({
              model_characteristics: {
                ...value.model_characteristics,
                context_window_tokens: context ? Number(context) : null,
              },
            });
          }}
        />
        {(customContext ||
          (contextBudget != null &&
            !contextChoices.some(
              (choice) => choice.value === contextBudget,
            ))) && (
          <TextField
            label={t("Working context budget")}
            type="number"
            value={String(
              value.model_characteristics?.context_window_tokens ?? "",
            )}
            onChange={(input) =>
              update({
                model_characteristics: {
                  ...value.model_characteristics,
                  context_window_tokens: input ? Number(input) : null,
                },
              })
            }
            description={
              knownContextWindow
                ? t("Bundled limit: {{count, number}} tokens.", {
                    count: knownContextWindow,
                  })
                : t("Leave blank to use the model's default.")
            }
          />
        )}
        <ThresholdField
          label={t("Auto-compaction threshold (%)")}
          min={0.01}
          defaultPercent={COMPACTION_DEFAULT_PERCENT}
          value={compaction}
          onChange={(ratio) =>
            update({
              model_characteristics: {
                ...characteristics,
                compact_threshold: ratio,
              },
            })
          }
          description={
            compactionTokens === undefined
              ? t(
                  "Automatically compacts context at this threshold. Default: 90%.",
                )
              : t(
                  "Automatically compacts context at this threshold. Default: 90%. About {{count, number}} tokens.",
                  { count: compactionTokens },
                )
          }
        />
        <ThresholdField
          label={t("Context reminder threshold (%)")}
          min={0}
          defaultPercent={REMINDER_DEFAULT_PERCENT}
          placeholder={reminder === null ? t("Off") : undefined}
          value={reminder}
          onChange={(ratio) =>
            update({
              model_characteristics: {
                ...characteristics,
                proactive_context_management_threshold: ratio,
              },
            })
          }
          description={
            reminderTokens === undefined
              ? t("Reminds the Agent to manage context. Default: 65%.")
              : t(
                  "Reminds the Agent to manage context. Default: 65%. About {{count, number}} tokens.",
                  { count: reminderTokens },
                )
          }
        />
      </SettingsSection>
      <ModelAdvanced
        value={value}
        update={update}
        defaults={options.data?.characteristics}
      />
      {selected.supports_session_affinity && (
        <SettingsSection title={t("Gateway")}>
          <ChoiceField
            label={t("Gateway session affinity")}
            value={
              customAffinity ||
              (affinityHeader &&
                !choices.session_affinity_presets?.some(
                  (preset) => preset.header === affinityHeader,
                ))
                ? "custom"
                : affinityHeader
            }
            options={[
              { value: "", label: t("None") },
              { value: "custom", label: t("Custom header") },
              ...(choices.session_affinity_presets ?? []).map((preset) => ({
                value: preset.header,
                label: preset.label,
              })),
            ]}
            onValueChange={(header) => {
              setCustomAffinity(header === "custom");
              if (header === "custom") return;
              const config = { ...value.model_configuration };
              if (header) config.session_affinity_header = header;
              else delete config.session_affinity_header;
              update({ model_configuration: config });
            }}
          />
          {(customAffinity ||
            (affinityHeader &&
              !choices.session_affinity_presets?.some(
                (preset) => preset.header === affinityHeader,
              ))) && (
            <TextField
              label={t("Session affinity header")}
              value={String(
                value.model_configuration?.session_affinity_header ?? "",
              )}
              onChange={(header) => {
                const config = { ...value.model_configuration };
                if (header) config.session_affinity_header = header;
                else delete config.session_affinity_header;
                update({ model_configuration: config });
              }}
              description={t(
                "Optional session header for compatible gateways. Subscription connections manage sessions automatically.",
              )}
            />
          )}
        </SettingsSection>
      )}
      <div>
        <Button
          variant="ghost"
          loading={prepare.isPending}
          onClick={() => prepare.mutate(true)}
        >
          <ArrowCounterClockwise aria-hidden="true" />
          {t("Reset defaults")}
        </Button>
      </div>
    </>
  );
  const defaultsAvailable = !!(modelDefaults || cacheControl);
  useEffect(
    () => onDefaultsAvailable?.(defaultsAvailable),
    [onDefaultsAvailable, defaultsAvailable],
  );
  if (setup && selected) {
    const env = selected.credential_env;
    return (
      <div className={management.modelEditor}>
        <ErrorNotice errors={[options.error, prepare.error]} />
        {api ? (
          <>
            {env && setup.detectedEnvKeys.includes(env) && (
              <SettingsRow label={t("Detected server key")} description={env}>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={
                    authentication?.kind === "api_key" &&
                    authentication.env === env
                  }
                  onClick={() => setAuth({ kind: "api_key", env })}
                >
                  {t("Use server key")}
                </Button>
              </SettingsRow>
            )}
            <CredentialField
              connection={selected}
              value={authentication}
              onChange={setAuth}
            />
          </>
        ) : selected.account ? (
          <>
            {nativeProvider ? (
              groupDetails
            ) : (
              <ProviderAccount
                connection={selected.account}
                inline
                onReady={setAccountReady}
                onIdentity={setAccountIdentity}
              />
            )}
            {discoverModels}
          </>
        ) : null}
        {modelPicker}
        {selected.supports_base_url &&
          (["openai-chat", "cloudflare"].includes(selected.provider) ? (
            baseUrlField
          ) : (
            <SettingsDisclosure
              label={t("Base URL")}
              customized={!!baseUrl && baseUrl !== selected.base_url}
            >
              {baseUrlField}
            </SettingsDisclosure>
          ))}
        {providerConfiguration}
        {modelDefaults && (
          <SettingsDisclosure label={t("Model defaults")}>
            {modelDefaults}
          </SettingsDisclosure>
        )}
        {!matches && prepare.isPending && (
          <small role="status">{t("Preparing model…")}</small>
        )}
        {!matches && prepare.isError && (
          <Button variant="outline" onClick={() => prepare.mutate(false)}>
            {t("Retry")}
          </Button>
        )}
      </div>
    );
  }
  const panels = (
    <>
      <TabsPanel
        value="connection"
        data-editor-tab="connection"
        keepMounted
        className={management.modelPanel}
      >
        {nameField}
        {descriptionField}
        <SettingsSection>
          <ResourceChoice
            label={t("Model connection")}
            placeholder={t("Search connections…")}
            description={
              !selected ? t("Edit this connection in YAML.") : undefined
            }
            value={connection}
            options={
              choices.connections?.map((item) => ({
                value: item.id,
                label: item.label,
              })) ?? []
            }
            onValueChange={(id) => {
              if (id === connection) return;
              const next = choices.connections!.find((item) => item.id === id)!;
              setConnection(id);
              setModelId(next.default_model);
              setBaseUrl(next.base_url ?? "");
              setAuthentication(undefined);
              setPluginConfiguration({});
              setAccountReady(false);
            }}
          />
          {modelPicker}

          <SettingsRow
            label={t("Base model")}
            description={t(
              "Identifies the model behind this connection for usage and cost estimates.",
            )}
          >
            <SearchPicker
              label={t("Base model")}
              placeholder={t("Search base models…")}
              emptyMessage={t("No matching models")}
              disabled={!value || !matches}
              value={currentBase ?? "auto"}
              onSearchChange={setBaseSearch}
              onValueChange={(id) =>
                update({ base_model: id === "auto" ? undefined : id })
              }
              groups={[
                {
                  label: "",
                  options: [
                    {
                      value: "auto",
                      label: t("Automatic (use request model)"),
                    },
                    ...baseOptions.map((item) => ({
                      ...item,
                      description: item.value,
                      icon: <ModelIcon name={item.value} />,
                    })),
                  ],
                },
              ]}
            />
          </SettingsRow>
          {currentBase &&
            !baseModels.some((item) => item.value === currentBase) && (
              <small role="status">
                {t("This base model is missing from the current catalog.")}
              </small>
            )}
          {api && (catalog.isPending || catalog.error) && (
            <small role="status">
              {catalog.isPending
                ? t("Loading model directory…")
                : t(
                    "Couldn't load the model list. Enter a model ID or choose a suggested model.",
                  )}
            </small>
          )}
          {selected?.supports_base_url && baseUrlField}
        </SettingsSection>
        {choices.diagnostics?.map((diagnostic) => (
          <p key={diagnostic} role="status">
            {diagnostic}
          </p>
        ))}
        {providerConfiguration}
        {selected && (api || selected.account) && (
          <SettingsSection title={t("Authentication")}>
            {selected &&
              (api ? (
                <CredentialField
                  key={connection}
                  connection={selected}
                  value={authentication}
                  onChange={setAuth}
                />
              ) : nativeProvider && selected.account ? (
                <div className={layout.accountConnection}>
                  <ChoiceField
                    label={t("Account group")}
                    value={
                      selectedGroup === `${nativeProvider}-default`
                        ? ""
                        : (selectedGroup ?? "")
                    }
                    onValueChange={(group) => {
                      const kind = selected.authentication;
                      if (kind === "plugin_subscription")
                        setAuth({
                          kind,
                          provider: nativeProvider,
                          group: group || undefined,
                        });
                      else if (
                        kind === "codex_subscription" ||
                        kind === "grok_subscription"
                      )
                        setAuth({ kind, group: group || undefined });
                    }}
                    options={[
                      {
                        value: "",
                        label: t("Default group"),
                        hint:
                          !nativeGroup && adopted
                            ? t(
                                "Default group is missing. Select or create a group.",
                              )
                            : undefined,
                      },
                      ...(subscriptions.data?.groups
                        .filter(
                          (item) =>
                            item.provider === nativeProvider &&
                            item.id !== `${nativeProvider}-default`,
                        )
                        .map((item) => ({
                          value: item.id,
                          label: item.name,
                          hint: t("Account group summary", {
                            count: item.accounts?.length ?? 0,
                            strategy:
                              item.strategy === "weighted"
                                ? t("By weight")
                                : t("In order"),
                          }),
                        })) ?? []),
                    ]}
                  />
                  {groupDetails}
                </div>
              ) : selected.account ? (
                <ProviderAccount
                  key={connection}
                  connection={selected.account}
                  inline
                  onReady={setAccountReady}
                  onIdentity={setAccountIdentity}
                />
              ) : null)}
            {discoverModels}
          </SettingsSection>
        )}
        {!matches && prepare.isPending && (
          <small role="status">{t("Preparing model…")}</small>
        )}
        {!matches && prepare.isError && (
          <Button variant="outline" onClick={() => prepare.mutate(false)}>
            {t("Retry")}
          </Button>
        )}
        {selected && matches && value && (
          <p className={management.defaultsSummary}>
            <strong>{t("Defaults")}</strong>
            {defaultsSummary}
          </p>
        )}
      </TabsPanel>
      <TabsPanel
        value="defaults"
        data-editor-tab="defaults"
        keepMounted
        className={management.modelPanel}
      >
        {modelDefaults ||
          (cacheControl && <SettingsSection>{cacheControl}</SettingsSection>)}
      </TabsPanel>
    </>
  );
  return (
    <div className={management.modelEditor}>
      <ErrorNotice errors={[options.error, prepare.error]} />
      {onDefaultsAvailable ? (
        panels
      ) : (
        <Tabs defaultValue="connection" className={management.modelTabs}>
          <TabsList variant="underline" aria-label={t("Model settings")}>
            <TabsTab value="connection">{t("Connection")}</TabsTab>
            <TabsTab
              value="defaults"
              disabled={!modelDefaults && !cacheControl}
            >
              {t("Model defaults")}
            </TabsTab>
          </TabsList>
          {panels}
        </Tabs>
      )}
    </div>
  );
}

function isMapping(value: unknown): value is Record<string, Json> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isModelAuthentication(
  value: unknown,
): value is Recipe["authentication"] {
  if (!isMapping(value)) return false;
  const optionalString = (field: unknown) =>
    field == null || typeof field === "string";
  switch (value.kind) {
    case "api_key":
      return optionalString(value.env) && optionalString(value.credential_ref);
    case "plugin_subscription":
      return typeof value.provider === "string" && optionalString(value.group);
    case "codex_subscription":
    case "grok_subscription":
      return optionalString(value.group);
    case "chatgpt_subscription":
    case "copilot_subscription":
      return true;
    default:
      return false;
  }
}

export function ModelFields(props: {
  source: string;
  onChange: (source: string) => void;
  onReady?: (ready: boolean) => void;
  onDefaultsAvailable?: (available: boolean) => void;
  nameField?: ReactNode;
}) {
  const raw = readDocument(props.source)?.toJS();
  const recipe = readModelDraft(raw);
  return recipe.kind === "malformed" ? (
    <MalformedModelFields {...props} />
  ) : (
    <EditableModelFields {...props} raw={raw} value={recipe.value} />
  );
}

function MalformedModelFields({
  onReady,
  onDefaultsAvailable,
}: Pick<Parameters<typeof ModelFields>[0], "onReady" | "onDefaultsAvailable">) {
  const { t } = useTranslation();
  useEffect(() => {
    onReady?.(false);
    onDefaultsAvailable?.(false);
  }, [onReady, onDefaultsAvailable]);
  const hint = (
    <p role="status">
      {t("Fix the model settings in YAML to resume structured editing.")}
    </p>
  );
  return onDefaultsAvailable ? (
    <TabsPanel value="connection">{hint}</TabsPanel>
  ) : (
    hint
  );
}

type ModelDraft =
  | { kind: "malformed" }
  | { kind: "empty"; value: null }
  | { kind: "valid"; value: Recipe };

function readModelDraft(raw: unknown): ModelDraft {
  if (!isMapping(raw)) return { kind: "malformed" };
  const {
    route,
    authentication,
    base_model,
    settings,
    model_configuration,
    model_characteristics,
  } = raw;
  if (route == null && authentication == null)
    return { kind: "empty", value: null };
  if (
    typeof route !== "string" ||
    !route ||
    !isModelAuthentication(authentication) ||
    (base_model != null && typeof base_model !== "string") ||
    (settings !== undefined && !isMapping(settings)) ||
    (model_configuration !== undefined && !isMapping(model_configuration)) ||
    (model_characteristics != null && !isMapping(model_characteristics))
  )
    return { kind: "malformed" };
  const characteristics = model_characteristics
    ? { ...model_characteristics }
    : model_characteristics;
  if (
    characteristics &&
    "context_window" in characteristics &&
    (!("context_window_tokens" in characteristics) ||
      characteristics.context_window_tokens === characteristics.context_window)
  ) {
    characteristics.context_window_tokens = characteristics.context_window;
    delete characteristics.context_window;
  }
  return {
    kind: "valid",
    value: {
      route,
      authentication,
      base_model,
      settings,
      model_configuration,
      model_characteristics: characteristics as Recipe["model_characteristics"],
    },
  };
}

function EditableModelFields({
  nameField,
  source,
  onChange,
  onReady,
  onDefaultsAvailable,
  raw,
  value,
}: Parameters<typeof ModelFields>[0] & {
  raw: Record<string, Json>;
  value: Recipe | null;
}) {
  return (
    <ModelEditor
      nameField={nameField}
      descriptionField={
        <ResourceDescriptionField
          model
          value={typeof raw?.description === "string" ? raw.description : ""}
          onChange={(description) =>
            onChange(
              updateDocument(source, ["description"], description || undefined),
            )
          }
        />
      }
      value={value}
      onRecipeReady={onReady}
      onDefaultsAvailable={onDefaultsAvailable}
      onChange={(recipe, suggestedName) => {
        let next = source;
        if (!value && raw?.name === "Untitled" && suggestedName)
          next = updateDocument(next, ["name"], suggestedName);
        const fields = { ...recipe };
        const patch = (path: string[], previous: unknown, field: unknown) => {
          if (JSON.stringify(previous) === JSON.stringify(field)) return;
          if (
            previous &&
            field &&
            typeof previous === "object" &&
            typeof field === "object" &&
            !Array.isArray(previous) &&
            !Array.isArray(field)
          ) {
            const before = previous as Record<string, unknown>;
            const after = field as Record<string, unknown>;
            for (const key of new Set([
              ...Object.keys(before),
              ...Object.keys(after),
            ]))
              patch([...path, key], before[key], after[key]);
          } else next = updateDocument(next, path, field);
        };
        for (const [key, field] of Object.entries(fields))
          patch([key], raw?.[key], field);
        onChange(next);
      }}
    />
  );
}
