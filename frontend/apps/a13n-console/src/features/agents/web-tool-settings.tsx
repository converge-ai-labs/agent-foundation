import { SparkleIcon } from "@phosphor-icons/react";
import {
  Checkbox,
  ChoiceField,
  FormField,
  Input,
  Label,
  OrderedList,
} from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useWorkspace } from "../../layout/workspace";
import type { Schema } from "../../shared/api";
import { ErrorNotice, InlineLoading } from "../../shared/feedback";
import { ByteSizeField, FieldHelp } from "../../shared/forms";
import { ProviderIcon } from "../../shared/identity";
import { providersPath } from "../providers/navigation";
import {
  eligibleWebProvider,
  restrictedDomains,
  webBackends,
  withWebBackends,
  type ToolConfig,
  type WebOperation,
  type WebProvider,
  type WebProviderMetadata,
} from "./toolset-state";
import styles from "./agents.module.css";

type Config = ToolConfig;

export function WebToolSettings({
  operation,
  providers,
  types,
  providerError,
  providersPending,
  retryProviders,
  config,
  onChange,
  readOnly,
  nativeAllowed,
  enabled,
}: {
  operation: WebOperation;
  providers: WebProvider[];
  types: WebProviderMetadata[];
  providerError: Error | null;
  providersPending: boolean;
  retryProviders: () => void;
  config: Config;
  onChange: (config: Config) => void;
  readOnly: boolean;
  nativeAllowed: boolean;
  enabled: boolean;
}) {
  const { t } = useTranslation();
  const { workspace, can } = useWorkspace();
  const backends = webBackends(config);
  const useNative = backends[0] === "native";
  const hostBackends = backends.filter((id) => id !== "native");
  const restricted = restrictedDomains(config);
  const hostRequired = restricted || !nativeAllowed;
  const eligible = providers.filter((provider) =>
    eligibleWebProvider(provider, types, operation, restricted),
  );
  const options = eligible
    .filter((provider) => !hostBackends.includes(provider.id))
    .map((provider) => ({
      value: provider.id,
      label: `${provider.name} · ${t(provider.workspace_id ? "Workspace" : "Organization")}`,
      icon: <ProviderIcon type={provider.type} />,
    }));
  const nameOf = (id: string) =>
    id === "native"
      ? t("Native")
      : (providers.find((provider) => provider.id === id)?.name ?? id);
  const setBackends = (next: string[]) =>
    onChange(withWebBackends(config, next));
  const setHosts = (next: string[]) =>
    setBackends(useNative ? ["native", ...next] : next);
  const route = hostRequired ? hostBackends : backends;
  const nativeOptions = objectOptions(config.native);
  const changeOption = (key: string, value?: Schema["JsonValue"]) => {
    const next = { ...nativeOptions };
    if (value === undefined) delete next[key];
    else next[key] = value;
    const updated = { ...config };
    if (Object.keys(next).length) updated.native = next;
    else delete updated.native;
    onChange(updated);
  };
  const unavailable = hostBackends.some(
    (id) => !eligible.some((provider) => provider.id === id),
  );
  return (
    <>
      <div className={styles.webBackendEditor}>
        <div className={styles.webBackendHeader}>
          <h4 className="m-0 text-sm font-medium">{t("Backends")}</h4>
          {enabled && route.length > 0 && (
            <p className={styles.webBackendHint}>
              {route.map(nameOf).join(" → ")}
            </p>
          )}
        </div>
        <div className={styles.webRouteBranch}>
          <div>
            <Label className="flex items-center gap-2">
              <Checkbox
                checked={useNative}
                disabled={readOnly || (!useNative && hostRequired)}
                onCheckedChange={(checked) =>
                  setBackends(
                    checked === true
                      ? ["native", ...hostBackends]
                      : hostBackends,
                  )
                }
              />
              <SparkleIcon
                size={14}
                className="shrink-0 text-muted-foreground"
                aria-hidden="true"
              />
              <span>{t("Native")}</span>
              <span className={styles.webPriorityBadge} aria-hidden="true">
                {t("Priority 1")}
              </span>
            </Label>
            <p className={styles.webBackendHint}>
              {t(
                "Model provider built-in. Used first when supported and unrestricted; otherwise falls back to Host backends below.",
              )}
            </p>
            {hostRequired && (
              <p
                className={styles.webBackendHint}
                role={useNative && !hostBackends.length ? "alert" : undefined}
              >
                {t(
                  "Domain restrictions or tool permissions require a Host backend.",
                )}
              </p>
            )}
          </div>
          {useNative && (
            <details className={styles.webNativeOptions}>
              <summary>{t("Native options")}</summary>
              {operation === "search" ? (
                <div className={styles.webNativeFields}>
                  <ChoiceField
                    label={t("Search context size")}
                    value={String(
                      nativeOptions.search_context_size ?? "medium",
                    )}
                    options={[
                      { value: "low", label: t("Low") },
                      { value: "medium", label: t("Medium") },
                      { value: "high", label: t("High") },
                    ]}
                    onValueChange={(value) =>
                      changeOption(
                        "search_context_size",
                        value === "medium" ? undefined : value,
                      )
                    }
                    readOnly={readOnly}
                  />
                  <div>
                    <Label className="flex items-center gap-2">
                      <Checkbox
                        checked={nativeOptions.external_web_access !== false}
                        disabled={readOnly}
                        onCheckedChange={(checked) =>
                          changeOption(
                            "external_web_access",
                            checked === true ? undefined : false,
                          )
                        }
                      />
                      <span>{t("Live web access")}</span>
                    </Label>
                    <p className={styles.webBackendHint}>
                      {t(
                        "Fetch live web pages during search. Turn off for cached results only (OpenAI Responses).",
                      )}
                    </p>
                  </div>
                </div>
              ) : (
                <div className={styles.webNativeFields}>
                  <FormField readOnly={readOnly} label={t("Maximum uses")}>
                    <Input
                      type="number"
                      min={1}
                      value={String(nativeOptions.max_uses ?? "")}
                      onChange={(event) =>
                        changeOption(
                          "max_uses",
                          event.target.value
                            ? Number(event.target.value)
                            : undefined,
                        )
                      }
                    />
                  </FormField>
                </div>
              )}
            </details>
          )}
          <div>
            <h5 className={styles.webSubLabel}>
              {useNative ? t("Fallback order") : t("Host backends")}
            </h5>
            {hostBackends.length > 0 ? (
              <OrderedList
                items={hostBackends.map((id) => {
                  const provider = providers.find((item) => item.id === id);
                  return {
                    id,
                    label: nameOf(id),
                    identity: provider ? (
                      <span className="flex min-w-0 items-center gap-2">
                        <ProviderIcon type={provider.type} />
                        <span className="truncate">{provider.name}</span>
                      </span>
                    ) : undefined,
                    removeDisabled:
                      useNative &&
                      hostRequired &&
                      hostBackends.length === 1 &&
                      eligible.some((item) => item.id === id),
                  };
                })}
                onChange={setHosts}
                readOnly={readOnly}
                labels={{
                  up: (name) => t("Move {{name}} up", { name }),
                  down: (name) => t("Move {{name}} down", { name }),
                  remove: (name) => t("Remove {{name}}", { name }),
                }}
              />
            ) : (
              useNative && (
                <p className={styles.webBackendHint}>
                  {t("No Host fallback configured.")}
                </p>
              )
            )}
            {(!readOnly || can("write")) && (
              <div className="mt-1.5 flex items-center gap-3">
                {!readOnly &&
                  (providersPending ? (
                    <InlineLoading width="9rem" />
                  ) : (
                    <ChoiceField
                      hideLabel
                      label={t("Add backend")}
                      placeholder={t("Add backend")}
                      disabled={!options.length}
                      options={options}
                      onValueChange={(id) => setHosts([...hostBackends, id])}
                    />
                  ))}
                {can("write") && (
                  <a
                    href={providersPath("web", workspace)}
                    className={styles.webProviderLink}
                  >
                    {t("Manage")}
                  </a>
                )}
              </div>
            )}
            {!providersPending && !providerError && unavailable && (
              <p role="alert" className="text-sm text-destructive">
                {t(
                  "A selected backend is unavailable or does not support this operation and its restrictions.",
                )}
              </p>
            )}
            <ErrorNotice error={providerError} retry={retryProviders} />
          </div>
        </div>
      </div>
      {operation === "search" ? (
        <FormField readOnly={readOnly} label={t("Maximum results")}>
          <Input
            type="number"
            min={1}
            max={10}
            value={Number(config.max_results ?? 5)}
            onChange={(event) =>
              onChange({ ...config, max_results: Number(event.target.value) })
            }
          />
        </FormField>
      ) : (
        <WebContentSize
          config={config}
          onChange={onChange}
          readOnly={readOnly}
          defaultValue={524288}
          max={4194304}
        />
      )}

      <DomainSettings config={config} onChange={onChange} readOnly={readOnly} />
    </>
  );
}

function WebContentSize({
  config,
  onChange,
  readOnly,
  defaultValue,
  max,
}: {
  config: Config;
  onChange: (config: Config) => void;
  readOnly: boolean;
  defaultValue: number;
  max: number;
}) {
  const { t } = useTranslation();
  const value =
    typeof config.max_content_bytes === "number"
      ? config.max_content_bytes
      : undefined;
  return (
    <ByteSizeField
      label={t("Maximum content size")}
      min={1}
      max={max}
      readOnly={readOnly}
      value={readOnly ? (value ?? defaultValue) : value}
      defaultValue={defaultValue}
      onValueChange={(next) => {
        const draft = { ...config };
        if (next === undefined) delete draft.max_content_bytes;
        else draft.max_content_bytes = next;
        onChange(draft);
      }}
    />
  );
}

function objectOptions(value?: Schema["JsonValue"]): ToolConfig {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as ToolConfig)
    : {};
}

export function WebLocalSettings({
  tool,
  config,
  onChange,
  readOnly,
}: {
  tool: "fetch" | "download";
  config: Config;
  onChange: (config: Config) => void;
  readOnly: boolean;
}) {
  const { t } = useTranslation();
  return (
    <>
      {tool === "fetch" && (
        <WebContentSize
          config={config}
          onChange={onChange}
          readOnly={readOnly}
          defaultValue={262144}
          max={262144}
        />
      )}
      <DomainSettings config={config} onChange={onChange} readOnly={readOnly} />
    </>
  );
}

function DomainSettings({
  config,
  onChange,
  readOnly,
}: {
  config: Config;
  onChange: (config: Config) => void;
  readOnly: boolean;
}) {
  return (
    <>
      {(["allow_domains", "deny_domains"] as const).map((key) => (
        <DomainField
          key={key}
          name={key}
          value={Array.isArray(config[key]) ? (config[key] as string[]) : []}
          readOnly={readOnly}
          onChange={(domains) => onChange({ ...config, [key]: domains })}
        />
      ))}
    </>
  );
}

function DomainField({
  name,
  value,
  onChange,
  readOnly,
}: {
  name: string;
  value: string[];
  onChange: (domains: string[]) => void;
  readOnly: boolean;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(value.join(", "));
  const label = t(
    name === "allow_domains" ? "Include domains" : "Exclude domains",
  );
  const help = t(
    name === "allow_domains"
      ? "Only listed domains and their subdomains are allowed. Leave empty for no allowlist. Enter hostnames separated by commas, without URLs or wildcards."
      : "Listed domains and their subdomains are always blocked, even if included. Enter hostnames separated by commas, without URLs or wildcards.",
  );
  return (
    <FormField
      readOnly={readOnly}
      label={label}
      labelAction={
        <FieldHelp label={t("{{field}} help", { field: label })}>
          {help}
        </FieldHelp>
      }
    >
      <Input
        value={draft}
        placeholder="example.com, docs.example.org"
        onChange={(event) => {
          setDraft(event.target.value);
          onChange(
            event.target.value
              .split(",")
              .map((domain) => domain.trim())
              .filter(Boolean),
          );
        }}
      />
    </FormField>
  );
}
