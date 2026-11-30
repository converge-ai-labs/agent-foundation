import { Link } from "react-router";
import { Globe } from "@phosphor-icons/react";
import { OrderedList } from "a13n-ui";
import { useTranslation } from "../i18n";
import { useWebProviders } from "../transport/context";
import { ErrorNotice } from "../shell/ui";
import {
  SettingsChoice,
  SettingsTextField,
  SettingsToggle,
} from "../shell/settings";
import styles from "../shell/workbench.module.css";
import { readDocument } from "./documents";
import { WebProviderIdentity } from "./web-providers";

const operations = ["search", "scrape"] as const;
type Operation = (typeof operations)[number];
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
    <details className={styles.details}>
      <summary>{t("Web options")}</summary>
      <div className="grid gap-5">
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
            { value: local, label: nameOf(local), icon: <Globe size={18} /> },
            ...eligible.map((account) => ({
              value: account.id,
              label: account.name,
              icon: <WebProviderIdentity type={account.type} name="" />,
            })),
          ].filter((item) => !hostBackends.includes(item.value));
          const label = t(operation === "search" ? "Search" : "Scrape");
          const options = current.native ?? {};
          const changeOption = (key: string, value: unknown) => {
            const next = { ...options, [key]: value };
            if (value === undefined) delete next[key];
            patch(operation, {
              native: Object.keys(next).length ? next : undefined,
            });
          };
          return (
            <section key={operation} aria-label={label} className="grid gap-2">
              <SettingsToggle
                label={label}
                description={
                  enabled ? route.map(nameOf).join(" → ") : undefined
                }
                checked={enabled}
                onCheckedChange={(checked) =>
                  setBackends(checked ? [local] : [])
                }
              />
              {enabled && (
                <>
                  <SettingsToggle
                    label={t("Native")}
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
                    <details className={styles.details}>
                      <summary>{t("Native options")}</summary>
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
                              changeOption("search_context_size", value)
                            }
                          />
                          <SettingsChoice
                            label={t("Live web access")}
                            value={
                              options.external_web_access === true
                                ? "live"
                                : options.external_web_access === false
                                  ? "cached"
                                  : "default"
                            }
                            options={[
                              { value: "default", label: t("Default") },
                              { value: "live", label: t("Live") },
                              { value: "cached", label: t("Cached") },
                            ]}
                            onValueChange={(value) =>
                              changeOption(
                                "external_web_access",
                                value === "default"
                                  ? undefined
                                  : value === "live",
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
                    </details>
                  )}
                  <div className="grid gap-1">
                    <h4 className="m-0 text-sm font-medium">{t("Backends")}</h4>
                    <OrderedList
                      items={hostBackends.map((id) => {
                        const account = accounts.find((item) => item.id === id);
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
                            <span className="flex items-center gap-2">
                              <Globe size={18} />
                              {nameOf(id)}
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
                    <div className="flex items-center gap-3">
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
                        className="text-muted-foreground text-sm underline"
                        to="/settings/connections"
                      >
                        {t("Manage")}
                      </Link>
                    </div>
                  </div>
                </>
              )}
            </section>
          );
        })}
        <SettingsToggle
          label={t("Fetch web resources")}
          checked={config.fetch?.enabled ?? true}
          onCheckedChange={(enabled) => patch("fetch", { enabled })}
        />
        <SettingsToggle
          label={t("Download web resources")}
          checked={config.download?.enabled ?? true}
          onCheckedChange={(enabled) => patch("download", { enabled })}
        />
        <ErrorNotice error={catalog.error} />
      </div>
    </details>
  );
}
