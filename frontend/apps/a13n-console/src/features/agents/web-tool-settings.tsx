import { SparkleIcon } from "@phosphor-icons/react";
import {
  Checkbox,
  ChoiceField,
  FormField,
  Input,
  Label,
  OrderedList,
} from "a13n-ui";
import { useId, useState } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { useWorkspace } from "../../layout/workspace";
import type { Schema } from "../../shared/api";
import { ErrorNotice, InlineLoading } from "../../shared/feedback";
import { ByteSizeField, FieldHelp } from "../../shared/forms";
import { ProviderIcon } from "../../shared/identity";
import { providersPath } from "../providers/navigation";
import {
  webProviderIssue,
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
  validation,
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
  validation?: { backend: number; message: string };
}) {
  const { t } = useTranslation();
  const { workspace, can } = useWorkspace();
  const replaceId = useId();
  const backends = webBackends(config);
  const useNative = backends[0] === "native";
  const hostBackends = useNative ? backends.slice(1) : backends;
  const restricted = restrictedDomains(config);
  const hostRequired = restricted || !nativeAllowed;
  const catalogReady = !providersPending && !providerError;
  const issueOf = (provider: WebProvider) =>
    webProviderIssue(provider, types, operation, restricted);
  const options = catalogReady
    ? providers
        .filter((provider) => !hostBackends.includes(provider.id))
        .map((provider) => {
          const issue = issueOf(provider);
          return {
            value: provider.id,
            label: provider.name,
            group: t(provider.workspace_id ? "Workspace" : "Organization"),
            icon: <ProviderIcon type={provider.type} />,
            disabled: !!issue,
            hint: issue && providerIssueLabel(t, issue, operation),
          };
        })
    : [];
  const setBackends = (next: string[]) =>
    onChange(withWebBackends(config, next));
  const setHosts = (next: string[]) =>
    setBackends(useNative ? ["native", ...next] : next);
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
  const addLabel =
    hostBackends.length || useNative ? t("Add fallback") : t("Add backend");
  return (
    <>
      <div className={styles.webBackendEditor}>
        <h4 className="m-0 text-sm font-medium">{t("Backends")}</h4>
        <div>
          <Label className="flex items-center gap-2">
            <Checkbox
              checked={useNative}
              disabled={readOnly || (!useNative && hostRequired)}
              onCheckedChange={(checked) =>
                setBackends(
                  checked === true ? ["native", ...hostBackends] : hostBackends,
                )
              }
            />
            <SparkleIcon
              size={14}
              className="shrink-0 text-muted-foreground"
              aria-hidden="true"
            />
            <span>{t("Native")}</span>
          </Label>
          {hostRequired ? (
            <p className={styles.webBackendHint}>
              {t(
                restricted
                  ? "Domain restrictions require a Host backend."
                  : "This tool permission requires a Host backend.",
              )}
            </p>
          ) : (
            useNative && (
              <p className={styles.webBackendHint}>
                {t("Used first when supported by the model.")}
              </p>
            )
          )}
          {validation?.backend === 0 && useNative && (
            <p role="alert" className={styles.webBackendError}>
              {validation.message}
            </p>
          )}
        </div>
        <div>
          {hostBackends.length > 0 && (
            <>
              <h5 className={styles.webSubLabel}>
                {(useNative && !hostRequired) || hostBackends.length > 1
                  ? t("Fallback order")
                  : t("Host backend")}
              </h5>
              <OrderedList
                items={hostBackends.map((id, index) => {
                  const provider = providers.find((item) => item.id === id);
                  const name = provider?.name ?? id;
                  const issue =
                    provider &&
                    (catalogReady
                      ? issueOf(provider)
                      : !provider.enabled
                        ? "disabled"
                        : undefined);
                  const hint = issue
                    ? providerIssueLabel(t, issue, operation)
                    : !provider && catalogReady
                      ? t("Provider is not in the workspace catalog.")
                      : undefined;
                  const rowError =
                    validation?.backend === index + Number(useNative)
                      ? validation
                      : undefined;
                  const reportedReason = rowError?.message;
                  const catalogReason =
                    provider &&
                    (issue === "disabled"
                      ? `web_provider ${id} is disabled`
                      : issue === "unsupported-operation"
                        ? `${provider.type} does not support ${operation}`
                        : issue === "unsupported-restricted-scrape"
                          ? `${provider.type} cannot restrict scrape domains`
                          : undefined);
                  const message = [
                    hint,
                    reportedReason === catalogReason
                      ? undefined
                      : reportedReason,
                  ]
                    .filter(Boolean)
                    .join(" · ");
                  const controlId = `${replaceId}-${index}`;
                  return {
                    id,
                    label: name,
                    identity: provider ? (
                      <span className="flex min-w-0 items-center gap-2">
                        <ProviderIcon type={provider.type} />
                        <span className="truncate">{name}</span>
                      </span>
                    ) : undefined,
                    action: !readOnly && (
                      <ChoiceField
                        id={controlId}
                        hideLabel
                        label={t("Replace {{name}}", { name })}
                        placeholder={t("Replace")}
                        className={styles.webPicker}
                        data-field-layout="stacked"
                        popupClassName={styles.webProviderChoices}
                        disabled={!options.length}
                        options={options}
                        aria-describedby={
                          rowError || hint ? `${controlId}-status` : undefined
                        }
                        onValueChange={(replacement) => {
                          setBackends(
                            backends.map((backend, i) =>
                              i === index + Number(useNative)
                                ? replacement
                                : backend,
                            ),
                          );
                          // The old row unmounts when its provider changes.
                          requestAnimationFrame(() =>
                            document.getElementById(controlId)?.focus(),
                          );
                        }}
                      />
                    ),
                    detail: (rowError || hint) && (
                      <p
                        id={`${controlId}-status`}
                        role={rowError ? "alert" : undefined}
                        className={styles.webBackendError}
                      >
                        {message}
                      </p>
                    ),
                    removeDisabled:
                      useNative &&
                      hostRequired &&
                      hostBackends.length === 1 &&
                      !!provider &&
                      catalogReady &&
                      !issue,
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
            </>
          )}
          {(!readOnly || can("write")) && (
            <div className={styles.webProviderActions}>
              {!readOnly &&
                (providersPending ? (
                  <InlineLoading width="9rem" />
                ) : (
                  <ChoiceField
                    hideLabel
                    label={addLabel}
                    placeholder={addLabel}
                    className={styles.webPicker}
                    data-field-layout="stacked"
                    popupClassName={styles.webProviderChoices}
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
                  {t("Manage Web Providers")}
                </a>
              )}
            </div>
          )}
          {providerError && (
            <ErrorNotice
              description={t("Could not load Web Providers.")}
              error={providerError}
              retry={retryProviders}
            />
          )}
        </div>
      </div>
      <details className={styles.webAdvanced}>
        <summary>{t("Advanced")}</summary>
        <div className={styles.webAdvancedFields}>
          {operation === "search" ? (
            <FormField readOnly={readOnly} label={t("Maximum results")}>
              <Input
                type="number"
                min={1}
                max={10}
                value={Number(config.max_results ?? 5)}
                onChange={(event) =>
                  onChange({
                    ...config,
                    max_results: Number(event.target.value),
                  })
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

          <DomainSettings
            config={config}
            onChange={onChange}
            readOnly={readOnly}
          />
          {useNative && (
            <>
              <h5 className={styles.webSubLabel}>{t("Native options")}</h5>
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
            </>
          )}
        </div>
      </details>
    </>
  );
}

function providerIssueLabel(
  t: TFunction,
  issue: NonNullable<ReturnType<typeof webProviderIssue>>,
  operation: WebOperation,
) {
  switch (issue) {
    case "disabled":
      return t("Disabled");
    case "missing-credential":
      return t("Missing credentials");
    case "unsupported-operation":
      return operation === "search"
        ? t("Search not supported")
        : t("Scrape not supported");
    case "unsupported-restricted-scrape":
      return t("Restricted scrape not supported");
    case "unknown-type":
      return t("Provider type is not in the catalog.");
  }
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
