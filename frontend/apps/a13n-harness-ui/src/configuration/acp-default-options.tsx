import { useQuery } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { isMap } from "yaml";
import { useState } from "react";
import { useTranslation } from "../i18n";
import { acpModelIdentity, ModelIcon } from "../shell/model-identity";
import { SettingsRow, SettingsSection } from "../shell/settings";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import type { AcpConnectionStatus } from "./acp-auth";
import { readDocument } from "./documents";
import { ResourceChoice } from "./resource-choice";

type Option = Schema<"AcpOption">;
type Value = Option["value"];

const AGENT_DEFAULT = "__agent_default__";

export type AcpOptionsSource = {
  agentId: string;
  revision: string;
  content: string;
  executableDirty: boolean;
  status: AcpConnectionStatus;
};

function optionOrder({ category, id }: Option) {
  if (category === "model" || id === "model") return 0;
  if (
    category === "thought_level" ||
    id === "thought_level" ||
    id === "reasoning_effort"
  )
    return 1;
  if (category === "mode" || id === "mode") return 2;
  return 3;
}

export function AcpDefaultOptions({
  source,
  saved,
  preset,
  onChange,
}: {
  source: string;
  saved?: AcpOptionsSource;
  preset: string;
  onChange: (source: string) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const document = readDocument(source);
  const mapping = document?.get("default_options", true);
  const entries = new Map<string, unknown>(
    isMap(mapping) ? Object.entries(mapping.toJSON()) : [],
  );
  const savedDocument = readDocument(saved?.content ?? "");
  const savedMapping = savedDocument?.get("default_options", true);
  const savedEntries = new Map<string, unknown>(
    isMap(savedMapping) ? Object.entries(savedMapping.toJSON()) : [],
  );
  const canLoad =
    !!saved &&
    !saved.executableDirty &&
    saved.status !== "checking" &&
    saved.status !== "executable_missing";
  const [loadedAgent, setLoadedAgent] = useState<string>();
  const editable = canLoad && loadedAgent === saved.agentId;
  const params = { path: { agent_id: saved?.agentId ?? "" } };
  const queryKey = [
    "acp-agent-options",
    "settings",
    saved?.agentId,
    saved?.revision,
  ] as const;
  const base = useQuery({
    queryKey,
    enabled: editable,
    retry: false,
    staleTime: Infinity,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/acp-agents/{agent_id}/options", { params, signal }),
      ),
  });
  const model = base.data?.options.find((option) => optionOrder(option) === 0);
  const savedModel = model ? savedEntries.get(model.id) : undefined;
  const draftModel = model ? entries.get(model.id) : undefined;
  const previewModel = draftModel ?? base.data?.peer_model?.value;
  const previewChange =
    model &&
    draftModel !== savedModel &&
    typeof previewModel === "string" &&
    model.choices?.some(({ value }) => value === previewModel)
      ? { id: model.id, value: previewModel }
      : undefined;
  const draft = useQuery<Schema<"AcpOptionsPreview">>({
    queryKey: [...queryKey, base.data?.scope, previewChange],
    enabled: editable && !!base.data && !!previewChange,
    retry: false,
    placeholderData: (previous) => previous,
    queryFn: ({ signal }) =>
      result(
        client.POST("/api/acp-agents/{agent_id}/options", {
          params,
          body: {
            selection: { scope: base.data!.scope, values: {} },
            change: previewChange!,
          },
          signal,
        }),
      ),
  });
  const active = previewChange ? draft : base;
  const updatingModel =
    !!previewChange && (draft.isPending || draft.isFetching || draft.isError);
  const preview = editable ? (active.data ?? base.data) : undefined;
  const options = preview?.options ?? [];
  const discovering = editable && (base.isPending || updatingModel);
  const inactive = discovering
    ? []
    : [...entries].filter(
        ([id]) => !options.some((option) => option.id === id),
      );

  const set = (id: string, value: Value | undefined) => {
    if (!document) return;
    if (value === undefined) {
      document.deleteIn(["default_options", id]);
      if (isMap(mapping) && !mapping.items.length)
        document.delete("default_options");
    } else {
      document.setIn(["default_options", id], value);
    }
    onChange(document.toString());
  };

  const statusMessage = !saved
    ? t("Save this Agent to discover its session options.")
    : saved.executableDirty
      ? t("Save the executable changes to discover session options.")
      : saved.status === "executable_missing"
        ? t("The configured executable was not found.")
        : saved.status === "checking"
          ? t("Checking whether the Agent is ready…")
          : base.isError && saved.status === "auth_required"
            ? t("Sign in to discover session options.")
            : !editable
              ? t(
                  "Discover the session options available in the default project.",
                )
              : active.isError
                ? t("Could not read the Agent’s session options.")
                : active.isFetching
                  ? t("Loading Agent options…")
                  : !options.length
                    ? t("This Agent exposes no session options.")
                    : undefined;

  const showInlineStatus =
    statusMessage !== undefined && (!options.length || active.isError);

  return (
    <SettingsSection
      title={t("Default options")}
      description={
        options.length > 0 && !active.isError ? (
          <span className="flex items-center justify-between gap-4">
            <span role={active.isFetching ? "status" : undefined}>
              {active.isFetching
                ? t("Loading Agent options…")
                : t("Used when starting new sessions with this Agent.")}
            </span>
            {editable && (
              <Button
                variant="ghost"
                size="sm"
                className="-my-1 text-muted-foreground hover:text-foreground"
                disabled={active.isFetching}
                onClick={() => void active.refetch()}
              >
                {t("Refresh")}
              </Button>
            )}
          </span>
        ) : undefined
      }
      variant="grouped"
    >
      {showInlineStatus && (
        <SettingsRow
          label={
            <span
              role={
                active.isFetching || saved?.status === "checking"
                  ? "status"
                  : undefined
              }
              className="text-muted-foreground"
            >
              {statusMessage}
            </span>
          }
        >
          {editable ? (
            <Button
              variant="ghost"
              size="sm"
              className="text-muted-foreground hover:text-foreground"
              disabled={active.isFetching}
              onClick={() => void active.refetch()}
            >
              {t("Refresh")}
            </Button>
          ) : canLoad ? (
            <Button
              variant="outline"
              size="sm"
              onClick={() => setLoadedAgent(saved.agentId)}
            >
              {t("Load options")}
            </Button>
          ) : null}
        </SettingsRow>
      )}
      {[...options]
        .sort((a, b) => optionOrder(a) - optionOrder(b))
        .map((option) => {
          const current = entries.get(option.id);
          const isModel = optionOrder(option) === 0;
          const choices =
            typeof option.value === "boolean"
              ? [
                  { value: true, name: t("Enabled") },
                  { value: false, name: t("Disabled") },
                ]
              : (option.choices ?? []).filter(({ value }) => value !== "");
          const upstreamModel = isModel ? preview?.peer_model : undefined;
          const peerDefaultLabel = upstreamModel
            ? upstreamModel.name
            : !entries.has(option.id) &&
                !savedEntries.has(option.id) &&
                option.value !== ""
              ? (choices.find((choice) => choice.value === option.value)
                  ?.name ?? String(option.value))
              : undefined;
          const unavailable =
            entries.has(option.id) &&
            !choices.some(({ value }) => value === current);
          const icon = (name: string, value: string) => (
            <ModelIcon
              name={name}
              modelIdentity={acpModelIdentity(name, value, preset)}
            />
          );
          const value =
            current === undefined ? AGENT_DEFAULT : JSON.stringify(current);
          return (
            <ResourceChoice
              key={option.id}
              label={option.name}
              value={value}
              disabled={!isModel && updatingModel}
              description={
                unavailable && (isModel || !updatingModel)
                  ? t(
                      "This value is unavailable. New sessions use the Agent default.",
                    )
                  : (option.description ?? undefined)
              }
              onValueChange={(next) =>
                set(
                  option.id,
                  next === AGENT_DEFAULT
                    ? undefined
                    : choices.find(
                        (choice) => JSON.stringify(choice.value) === next,
                      )?.value,
                )
              }
              options={[
                {
                  value: AGENT_DEFAULT,
                  label: peerDefaultLabel
                    ? t("Agent default ({{name}})", { name: peerDefaultLabel })
                    : t("Agent default"),
                  icon: upstreamModel
                    ? icon(upstreamModel.name, upstreamModel.value)
                    : undefined,
                },
                ...choices.map((choice) => ({
                  value: JSON.stringify(choice.value),
                  label: choice.name,
                  description:
                    "description" in choice
                      ? (choice.description ?? undefined)
                      : undefined,
                  icon: isModel
                    ? icon(choice.name, String(choice.value))
                    : undefined,
                })),
                ...(unavailable
                  ? [
                      {
                        value,
                        label: t("{{value}} (unavailable)", {
                          value: String(current),
                        }),
                        disabled: true,
                      },
                    ]
                  : []),
              ]}
            />
          );
        })}
      {inactive.length > 0 && (
        <SettingsRow
          label={preview ? t("Inactive defaults") : t("Configured defaults")}
          description={t("These values can be removed here or edited in YAML.")}
        >
          {null}
        </SettingsRow>
      )}
      {inactive.map(([id, value]) => (
        <SettingsRow
          key={id}
          label={<code>{id}</code>}
          description={<code>{String(value)}</code>}
        >
          <Button
            variant="ghost"
            size="sm"
            className="text-muted-foreground hover:text-foreground"
            aria-label={t("Remove {{name}}", { name: id })}
            onClick={() => set(id, undefined)}
          >
            {t("Remove")}
          </Button>
        </SettingsRow>
      ))}
    </SettingsSection>
  );
}
