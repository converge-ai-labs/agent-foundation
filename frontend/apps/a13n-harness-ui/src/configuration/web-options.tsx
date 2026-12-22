import { StringList } from "./option-fields";
import { SettingsDisclosure } from "../shell/settings";
import { Link } from "react-router";
import {
  Article,
  DownloadSimple,
  Globe,
  GlobeSimple,
  MagnifyingGlass,
  Sparkle,
} from "@phosphor-icons/react";
import { OrderedList } from "a13n-ui";
import { useTranslation } from "../i18n";
import { useWebProviders } from "../transport/context";
import { ErrorNotice } from "../shell/ui";
import {
  SettingsChoice,
  SettingsTextField,
  SettingsToggle,
} from "../shell/settings";
import { readDocument } from "./documents";
import { WebProviderIdentity } from "./web-providers";
import webStyles from "./web-providers.module.css";

const operations = ["search", "scrape"] as const;
type OperationConfig = {
  backends?: string[] | null;
  native?: Record<string, unknown>;
  allow_domains?: string[];
  deny_domains?: string[];
};
const local = "default";
const native = "native";

export function WebOptions({
  source,
  index,
  onChange,
}: {
  source: string;
  index: number;
  onChange: (source: string) => void;
}) {
  const { t } = useTranslation();
  const catalog = useWebProviders();
  const document = readDocument(source)!;
  const selections = document.toJS().capabilities;
  const config = selections[index].configuration ?? {};
  const permissions = selections.find(
    (item: { capability: string }) =>
      item.capability === "ToolPermissionsCapability",
  )?.configuration;
  const patch = (operation: string, values: Record<string, unknown>) => {
    for (const [key, value] of Object.entries(values)) {
      const path = ["capabilities", index, "configuration", operation, key];
      if (value === undefined) document.deleteIn(path);
      else document.setIn(path, value);
    }
    onChange(document.toString());
  };
  const accounts = catalog.data?.accounts ?? [];
  const nameOf = (id: string) =>
    id === native
      ? t("Native")
      : id === local
        ? t("Local default")
        : (accounts.find((item) => item.id === id)?.name ?? id);
  return (
    <SettingsDisclosure
      label={t("Web options")}
      customized={!!Object.keys(config).length}
    >
      <div className={webStyles.webOptions}>
        {operations.map((operation) => {
          const current: OperationConfig = config[operation] ?? {};
          const backends =
            current.backends ??
            (operation === "scrape" ? [local] : [native, local]);
          const enabled = backends.length > 0;
          const useNative = backends[0] === native;
          const hostBackends = backends.filter((id) => id !== native);
          const restricted = !!(
            current.allow_domains?.length || current.deny_domains?.length
          );
          const mode =
            permissions?.rules?.[`web.${operation}`] ??
            permissions?.rules?.["web.*"] ??
            permissions?.rules?.["*"] ??
            permissions?.default ??
            "inherit";
          const hostRequired =
            restricted || (mode !== "allow" && mode !== "inherit");
          const route = hostRequired ? hostBackends : backends;
          const setBackends = (next: string[]) =>
            patch(operation, {
              backends: next,
              ...(next[0] !== native ? { native: undefined } : {}),
            });
          const setHostBackends = (next: string[]) =>
            setBackends([...(useNative ? [native] : []), ...next]);
          const eligible = accounts.filter((account) =>
            catalog.data?.types.some(
              (type) =>
                type.type === account.type &&
                type.operations.includes(operation) &&
                (!restricted ||
                  operation !== "scrape" ||
                  type.supports_restricted_scrape),
            ),
          );
          const choices = [
            { value: local, label: nameOf(local), icon: <Globe size={16} /> },
            ...eligible.map((account) => ({
              value: account.id,
              label: account.name,
              icon: <WebProviderIdentity type={account.type} name="" />,
            })),
          ].filter((item) => !hostBackends.includes(item.value));
          const label = t(operation === "search" ? "Search" : "Scrape");
          const OperationIcon =
            operation === "search" ? MagnifyingGlass : Article;
          const options = current.native ?? {};
          const changeOption = (key: string, value: unknown) => {
            const next = { ...options, [key]: value };
            if (value === undefined) delete next[key];
            patch(operation, {
              native: Object.keys(next).length ? next : undefined,
            });
          };
          return (
            <section
              key={operation}
              aria-label={label}
              className={webStyles.webOperation}
            >
              <SettingsToggle
                label={
                  <span className={webStyles.operationLabel}>
                    <OperationIcon size={16} aria-hidden="true" />
                    <span>{label}</span>
                  </span>
                }
                description={
                  enabled ? route.map(nameOf).join(" → ") : undefined
                }
                checked={enabled}
                onCheckedChange={(checked) =>
                  setBackends(checked ? [local] : [])
                }
              />
              {enabled && (
                <div className={webStyles.operationBranch}>
                  <SettingsToggle
                    label={
                      <span className={webStyles.operationLabel}>
                        <Sparkle size={15} aria-hidden="true" />
                        <span>{t("Native")}</span>
                        <span
                          className={webStyles.priorityBadge}
                          aria-hidden="true"
                        >
                          {t("Priority 1")}
                        </span>
                      </span>
                    }
                    description={
                      hostRequired
                        ? t(
                            "Domain restrictions or tool permissions require a Host backend.",
                          )
                        : t(
                            "Model provider built-in. Used first when supported and unrestricted; otherwise falls back to Host backends below.",
                          )
                    }
                    checked={useNative}
                    disabled={!useNative && hostRequired}
                    onCheckedChange={(checked) =>
                      setBackends(
                        checked ? [native, ...hostBackends] : hostBackends,
                      )
                    }
                  />
                  {useNative && (
                    <SettingsDisclosure label={t("Native options")}>
                      <div className={webStyles.nativeOptionsBody}>
                        {operation === "search" ? (
                          <>
                            <SettingsChoice
                              label={t("Search context size")}
                              value={String(
                                options.search_context_size ?? "medium",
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
                            />
                            <SettingsToggle
                              label={t("Live web access")}
                              description={t(
                                "Fetch live web pages during search. Turn off for cached results only (OpenAI Responses).",
                              )}
                              checked={options.external_web_access !== false}
                              onCheckedChange={(checked) =>
                                changeOption(
                                  "external_web_access",
                                  checked ? undefined : false,
                                )
                              }
                            />
                          </>
                        ) : (
                          <SettingsTextField
                            label={t("Maximum uses")}
                            type="number"
                            value={String(options.max_uses ?? "")}
                            onChange={(value) =>
                              changeOption(
                                "max_uses",
                                value ? Number(value) : undefined,
                              )
                            }
                          />
                        )}
                      </div>
                    </SettingsDisclosure>
                  )}
                  <div className={webStyles.hostSection}>
                    <h4 className={webStyles.subLabel}>
                      {useNative ? t("Fallback order") : t("Host backends")}
                    </h4>
                    {hostBackends.length > 0 ? (
                      <OrderedList
                        items={hostBackends.map((id) => {
                          const account = accounts.find(
                            (item) => item.id === id,
                          );
                          return {
                            id,
                            label: nameOf(id),
                            removeDisabled:
                              useNative &&
                              hostRequired &&
                              hostBackends.length === 1,
                            identity: account ? (
                              <WebProviderIdentity
                                type={account.type}
                                name={account.name}
                              />
                            ) : id === local ? (
                              <span className={webStyles.operationLabel}>
                                <Globe size={16} aria-hidden="true" />
                                <span>{nameOf(id)}</span>
                              </span>
                            ) : undefined,
                          };
                        })}
                        onChange={setHostBackends}
                        labels={{
                          up: (name) => t("Move {{name}} up", { name }),
                          down: (name) => t("Move {{name}} down", { name }),
                          remove: (name) => t("Remove {{name}}", { name }),
                        }}
                      />
                    ) : (
                      <p className={webStyles.mutedHint}>
                        {t("No Host fallback configured.")}
                      </p>
                    )}
                    <div className={webStyles.backendActions}>
                      <SettingsChoice
                        label={t("Add backend")}
                        placeholder={t("Add backend")}
                        hideLabel
                        disabled={!choices.length}
                        options={choices}
                        onValueChange={(value) =>
                          setHostBackends([...hostBackends, value])
                        }
                      />
                      <Link
                        className={webStyles.manageLink}
                        to="/settings/connections?tab=web-providers"
                      >
                        {t("Manage")}
                      </Link>
                    </div>
                  </div>
                  <StringList
                    label={t("Allowed domains")}
                    values={current.allow_domains}
                    onChange={(values) =>
                      patch(operation, {
                        allow_domains: values.length ? values : undefined,
                      })
                    }
                  />
                  <StringList
                    label={t("Blocked domains")}
                    values={current.deny_domains}
                    onChange={(values) =>
                      patch(operation, {
                        deny_domains: values.length ? values : undefined,
                      })
                    }
                  />
                </div>
              )}
            </section>
          );
        })}
        <div className={webStyles.webOperation}>
          <SettingsToggle
            label={
              <span className={webStyles.operationLabel}>
                <GlobeSimple size={16} aria-hidden="true" />
                <span>{t("Fetch web resources")}</span>
              </span>
            }
            checked={config.fetch?.enabled ?? true}
            onCheckedChange={(enabled) => patch("fetch", { enabled })}
          />
        </div>
        <div className={webStyles.webOperation}>
          <SettingsToggle
            label={
              <span className={webStyles.operationLabel}>
                <DownloadSimple size={16} aria-hidden="true" />
                <span>{t("Download web resources")}</span>
              </span>
            }
            checked={config.download?.enabled ?? true}
            onCheckedChange={(enabled) => patch("download", { enabled })}
          />
        </div>
        <ErrorNotice error={catalog.error} />
      </div>
    </SettingsDisclosure>
  );
}
