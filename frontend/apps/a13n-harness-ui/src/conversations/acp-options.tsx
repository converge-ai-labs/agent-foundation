import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useEffect, useRef } from "react";
import { useTranslation } from "../i18n";
import { errorMessage } from "../i18n/error-message";
import {
  acpModelIdentity,
  ModelIcon,
  ModelIdentity,
} from "../shell/model-identity";
import { ErrorNotice } from "../shell/ui";
import { ApiError, result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import type { ComposerBlock } from "./composer";
import {
  SettingsChoices,
  SettingsRow,
  useComposerSettings,
} from "./composer-settings";
import panelStyles from "./composer-settings.module.css";

export function acpOptionsKey(
  threadId: string,
  agentId?: string,
  cwd?: string,
) {
  return ["thread", threadId, "acp-options", agentId, cwd] as const;
}

export function useAcpCommands(
  threadId: string,
  enabled: boolean,
  agentId?: string,
  cwd?: string,
) {
  const { client } = useTransport();
  return useQuery({
    // Session selection scope; command revisions arrive over the summary WS.
    queryKey: ["thread", threadId, "acp-commands", agentId, cwd],
    enabled,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/acp-commands", {
          params: { path: { thread_id: threadId } },
          signal,
        }),
      ),
  });
}

export function useAcpOptions(
  threadId: string,
  enabled: boolean,
  active: boolean,
  agentId?: string,
  cwd?: string,
) {
  const { client } = useTransport();
  return useQuery<Schema<"AcpOption">[]>({
    queryKey: acpOptionsKey(threadId, agentId, cwd),
    enabled: enabled && !active,
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: Infinity,
    retryOnMount: false,
    refetchOnReconnect: false,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/acp-options", {
          params: { path: { thread_id: threadId } },
          signal,
        }),
      ),
  });
}

export function useAcpOptionChange(
  threadId: string,
  active: boolean,
  agentId?: string,
  cwd?: string,
) {
  const transport = useTransport();
  const queries = useQueryClient();
  const scopeKey = JSON.stringify(acpOptionsKey(threadId, agentId, cwd));
  const activeScope = useRef(scopeKey);
  activeScope.current = scopeKey;
  const activeRun = useRef(active);
  activeRun.current = active;
  const mutation = useMutation({
    mutationFn: ({
      change,
      threadId: targetThreadId,
    }: {
      change: Schema<"AcpOptionChange">;
      threadId: string;
      scopeKey: string;
      queryKey: ReturnType<typeof acpOptionsKey>;
    }) =>
      result(
        transport.client.PUT("/api/threads/{thread_id}/acp-options", {
          params: { path: { thread_id: targetThreadId } },
          body: change,
        }),
      ),
    onSuccess: async (updated, vars) => {
      await queries.cancelQueries({ queryKey: vars.queryKey, exact: true });
      if (activeScope.current !== vars.scopeKey || activeRun.current) return;
      queries.setQueryData(vars.queryKey, updated);
      void queries.invalidateQueries({
        queryKey: ["thread", vars.threadId, "context-usage"],
      });
    },
  });
  const reset = mutation.reset;
  useEffect(() => {
    reset();
  }, [scopeKey, active, reset]);
  const matchesScope = mutation.variables?.scopeKey === scopeKey;
  const isPending = !active && mutation.isPending && matchesScope;
  const error = !active && matchesScope ? mutation.error : null;
  const mutate = (change: Schema<"AcpOptionChange">) => {
    if (active) return;
    mutation.mutate({
      change,
      threadId,
      scopeKey,
      queryKey: acpOptionsKey(threadId, agentId, cwd),
    });
  };
  return {
    mutate,
    reset,
    isPending,
    error,
  };
}

export function acpRunBlock({
  agentName,
  hasData,
  hasModel,
  modelOption,
  isFetching,
  isError,
  error,
  updating,
  updateError,
  onDismissUpdateError,
  acpAuthPath,
  t,
}: {
  agentName: string;
  hasData: boolean;
  hasModel: boolean;
  modelOption: Schema<"AcpOption"> | undefined;
  isFetching: boolean;
  isError: boolean;
  error: unknown;
  updating: boolean;
  updateError: unknown;
  onDismissUpdateError: () => void;
  acpAuthPath?: string;
  t: TFunction;
}): ComposerBlock | null {
  if (updating)
    return {
      kind: "loading",
      message: t("Updating {{agent}} options…", { agent: agentName }),
    };
  if (updateError)
    return {
      kind: "error",
      message: t("Could not update {{agent}} options.", { agent: agentName }),
      detail: errorMessage(updateError, t),
      showWhenEmpty: true,
      secondaryAction: {
        label: t("Keep current"),
        onClick: onDismissUpdateError,
      },
    };
  if ((isFetching && (!hasModel || isError)) || (!hasData && !isError))
    return {
      kind: "loading",
      message: hasData
        ? t("Refreshing {{agent}} options…", { agent: agentName })
        : t("Loading {{agent}} options…", { agent: agentName }),
    };
  const code = error instanceof ApiError ? error.code : undefined;
  if (code === "acp_auth_required")
    return {
      kind: "action_required",
      message: t("Sign in to {{agent}} before sending.", { agent: agentName }),
      showWhenEmpty: true,
      action: acpAuthPath
        ? { label: t("Open Agent authentication"), to: acpAuthPath }
        : undefined,
    };
  if (code === "acp_agent_missing")
    return {
      kind: "error",
      message: t(
        "The selected ACP agent is no longer available. Choose another agent or check Settings.",
      ),
      showWhenEmpty: true,
    };
  if (
    !hasModel &&
    modelOption?.value_known !== false &&
    modelOption?.choices?.some((choice) => choice.value.trim())
  )
    return {
      kind: "action_required",
      message: t("Choose a model for {{agent}} before sending.", {
        agent: agentName,
      }),
      showWhenEmpty: true,
    };
  return null;
}

export function acpModelOption(options?: Schema<"AcpOption">[]) {
  return options?.find(
    (option) => option.category === "model" || option.id === "model",
  );
}

export function acpBoundModelId(options?: Schema<"AcpOption">[]) {
  const value = acpModelOption(options)?.value;
  return typeof value === "string" ? value.trim() || undefined : undefined;
}

export function hasSelectableAcpModel(options?: Schema<"AcpOption">[]) {
  return Boolean(
    acpBoundModelId(options) ||
    acpModelOption(options)?.choices?.some((choice) => choice.value.trim()),
  );
}

export function acpThinkingOption(options?: Schema<"AcpOption">[]) {
  return options?.find(
    (option) =>
      option.category === "thought_level" ||
      option.id === "thought_level" ||
      option.id === "reasoning_effort",
  );
}

export function acpOptionLabel(
  option?: Schema<"AcpOption">,
  emptyLabel?: string,
) {
  if (option?.value_known === false) return undefined;
  if (option?.value === "") return emptyLabel;
  return option
    ? (option.choices?.find((choice) => choice.value === option.value)?.name ??
        option.value_label ??
        String(option.value))
    : undefined;
}

export function acpSelectedLabels(
  options?: readonly Schema<"AcpOption">[],
  values?: Record<string, string | boolean>,
): Record<string, string> {
  if (!options?.length || !values) return {};
  const labels: Record<string, string> = {};
  for (const option of options) {
    const selected = values[option.id];
    if (typeof selected !== "string" || !selected.trim()) continue;
    const match = option.choices?.find((choice) => choice.value === selected);
    const label = match?.name.trim();
    if (label) labels[option.id] = label;
  }
  return labels;
}

export function acpSelectedRoles(
  options?: readonly Schema<"AcpOption">[],
  values?: Record<string, string | boolean>,
): Record<string, string> {
  if (!options?.length || !values) return {};
  const roles: Record<string, string> = {};
  const model = options.find(
    (option) => option.category === "model" || option.id === "model",
  );
  if (model && model.id in values) roles.model = model.id;
  const thinking = options.find(
    (option) =>
      option.category === "thought_level" ||
      option.id === "thought_level" ||
      option.id === "reasoning_effort",
  );
  if (thinking && thinking.id in values) roles.thinking = thinking.id;
  return roles;
}

export function AcpOptions({
  threadId,
  active,
  agentId,
  preset,
  cwd,
  options,
  change,
}: {
  threadId: string;
  active: boolean;
  agentId?: string;
  preset?: string | null;
  cwd?: string;
  options: ReturnType<typeof useAcpOptions>;
  change?: ReturnType<typeof useAcpOptionChange>;
}) {
  const internalChange = useAcpOptionChange(threadId, active, agentId, cwd);
  const select = change ?? internalChange;
  return (
    <AcpOptionFields
      options={options.data}
      preset={preset}
      loading={
        select.isPending ||
        (options.isFetching &&
          (options.isError || !hasSelectableAcpModel(options.data)))
      }
      disabled={active || select.isPending}
      error={select.error ?? options.error}
      onChange={select.mutate}
    />
  );
}

export function AcpOptionFields({
  options,
  preset,
  loading,
  disabled: locked,
  error,
  onChange,
}: {
  options?: Schema<"AcpOption">[];
  preset?: string | null;
  loading: boolean;
  disabled: boolean;
  error: unknown;
  onChange: (change: Schema<"AcpOptionChange">) => void;
}) {
  const { t } = useTranslation();
  const catalogError =
    error instanceof ApiError && error.code === "acp_catalog_unavailable"
      ? t(
          "The ACP Agent did not provide a model catalog. Check the agent service or network.",
        )
      : undefined;
  const settings = useComposerSettings();
  const isModelOption = (option: Schema<"AcpOption">) =>
    option.category === "model" || option.id === "model";
  const optionChoices = (option: Schema<"AcpOption">) => {
    if (typeof option.value === "boolean")
      return [
        { label: t("Enabled"), value: "true" },
        { label: t("Disabled"), value: "false" },
      ];
    const model = isModelOption(option);
    return (option.choices ?? [])
      .filter(({ value }) => value !== "")
      .map(({ name, value, description }) => ({
        label: name,
        value,
        description: description ?? undefined,
        icon: model ? (
          <ModelIcon
            name={name}
            modelIdentity={acpModelIdentity(name, value, preset)}
          />
        ) : undefined,
      }));
  };
  const onSubpage = Boolean(settings?.page.startsWith("acp:"));
  const activeOption = onSubpage
    ? options?.find((option) => `acp:${option.id}` === settings?.page)
    : undefined;
  useEffect(() => {
    if (settings && onSubpage && !activeOption && !loading && !error && options)
      settings.navigate("root");
  }, [activeOption, error, loading, onSubpage, options, settings]);
  if (settings && onSubpage) {
    if (!activeOption)
      return (
        <>
          {loading && (
            <p className={panelStyles.optionHint} role="status">
              {t("Loading Agent options…")}
            </p>
          )}
          <ErrorNotice error={error} message={catalogError} />
        </>
      );
    const boolean = typeof activeOption.value === "boolean";
    const choices = optionChoices(activeOption);
    return (
      <SettingsChoices
        options={choices}
        value={
          activeOption.value_known === false ? "" : String(activeOption.value)
        }
        disabled={locked || !choices.length}
        onChange={(value) => {
          onChange({
            id: activeOption.id,
            value: boolean ? value === "true" : value,
          });
          settings.navigate("root");
        }}
        searchLabel={activeOption.name}
        searchPlaceholder={activeOption.description ?? activeOption.name}
        emptyLabel={t("No matching options.")}
      />
    );
  }
  if (settings && settings.page !== "root") return null;
  const modelOptions = options?.filter(isModelOption) ?? [];
  const controlOptions =
    options?.filter((option) => !isModelOption(option)) ?? [];
  const renderRow = (option: Schema<"AcpOption">) => {
    const boolean = typeof option.value === "boolean";
    const choices = optionChoices(option);
    const disabled = locked || !choices.length;
    const selectedLabel =
      option.value_known === false
        ? t("Unknown")
        : boolean
          ? choices.find(({ value }) => value === String(option.value))?.label
          : acpOptionLabel(option, t("Not selected"));
    const model = isModelOption(option);
    const hasModelValue = model && option.value !== "";
    return (
      <SettingsRow
        key={option.id}
        label={option.name}
        value={
          model ? (
            <ModelIdentity
              name={selectedLabel}
              modelIdentity={acpModelIdentity(
                hasModelValue ? selectedLabel : undefined,
                hasModelValue ? String(option.value) : undefined,
                preset,
              )}
            />
          ) : (
            selectedLabel
          )
        }
        disabled={disabled}
        onClick={() =>
          settings?.navigate(
            `acp:${option.id}`,
            model ? t("Select model") : option.name,
          )
        }
      />
    );
  };
  return (
    <>
      {loading && !options && (
        <p className={panelStyles.optionHint} role="status">
          {t("Loading Agent options…")}
        </p>
      )}
      {modelOptions.map(renderRow)}
      {controlOptions.length > 0 && (
        <div className={panelStyles.modelControls}>
          {controlOptions.map(renderRow)}
        </div>
      )}
      <ErrorNotice error={error} message={catalogError} />
    </>
  );
}
