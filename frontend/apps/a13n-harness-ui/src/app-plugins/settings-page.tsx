import { Link } from "react-router";
import { StatusPill } from "a13n-ui";
import { SourceDocument } from "../configuration/sources";
import { useSources } from "../transport/context";
import { useTranslation } from "../i18n";
import { SettingsSection } from "../shell/settings";
import { PageHeader } from "../shell/ui";
import { useAppRegistry } from "./registry";
import styles from "./settings.module.css";

export function AppPluginsSettings() {
  const { t } = useTranslation();
  const { inventory, inventoryError, records, issues } = useAppRegistry();
  const sources = useSources();
  const source = sources.data?.sources.find(
    ({ resource_kind }) => resource_kind === "root",
  );
  const diagnostics = inventory?.diagnostics ?? [];
  const statusLabel = (state: string) =>
    ({
      ready: t("Ready"),
      failed: t("Failed"),
      disabled: t("Disabled"),
      absent: t("Not provided"),
      starting: t("Starting"),
      loading: t("Loading"),
      degraded: t("Needs attention"),
    })[state] ?? t("Unavailable");
  return (
    <>
      <PageHeader
        title={t("App Plugins")}
        description={t(
          "Review installed Apps and choose who presents exclusive surfaces.",
        )}
      />
      <SettingsSection title={t("Installed Apps")} variant="grouped">
        {inventoryError && (
          <p role="status">{t("App inventory unavailable")}</p>
        )}
        {!inventory && !inventoryError && (
          <p role="status">{t("Loading Apps…")}</p>
        )}
        {inventory?.apps.length === 0 && (
          <p>{t("No App Plugins are installed.")}</p>
        )}
        {inventory?.apps.map((app) => {
          const appDiagnostics = diagnostics.filter(
            ({ app_id }) => app_id === app.app_id,
          );
          const browserIssues = issues.filter(
            ({ appId }) => appId === app.app_id,
          );
          const frontend =
            records.get(app.app_id)?.state ??
            (appDiagnostics.some(({ layer }) => layer === "frontend")
              ? "failed"
              : !app.enabled
                ? "disabled"
                : (app.themes?.length ?? 0) > 0
                  ? "ready"
                  : "absent");
          const runtime =
            !app.enabled || !app.harness_plugin
              ? "disabled"
              : app.native_attachments > 0
                ? "ready"
                : appDiagnostics.some(({ layer }) => layer === "harness")
                  ? "failed"
                  : "absent";
          return (
            <div key={app.app_id} className={styles.app}>
              <header className={styles.appSummary}>
                <div>
                  <h4>{app.name}</h4>
                  <p>{`${app.app_id} · ${app.version} · ${app.source === "local" ? t("Local") : t("Package")}`}</p>
                </div>
                <dl className={styles.states}>
                  {(
                    [
                      [t("Runtime"), runtime],
                      [t("Backend"), app.backend],
                      [
                        t("Frontend"),
                        browserIssues.length && frontend === "ready"
                          ? "degraded"
                          : frontend,
                      ],
                    ] as const
                  ).map(([label, state]) => (
                    <div key={label}>
                      <dt>{label}</dt>
                      <dd>
                        <StatusPill
                          variant={
                            state === "ready"
                              ? "success"
                              : state === "failed"
                                ? "danger"
                                : state === "degraded"
                                  ? "warning"
                                  : "neutral"
                          }
                        >
                          {statusLabel(state)}
                        </StatusPill>
                      </dd>
                    </div>
                  ))}
                </dl>
              </header>
              <details
                open={appDiagnostics.length > 0 || browserIssues.length > 0}
              >
                <summary>{t("App details")}</summary>
                <dl className={styles.origin}>
                  <dt>{t("Source")}</dt>
                  <dd>{app.origin}</dd>
                </dl>
                {appDiagnostics.map(({ layer, code, message }) => (
                  <p className={styles.diagnostic} key={`${layer}:${code}`}>
                    {message}
                    <code>{code}</code>
                  </p>
                ))}
                {browserIssues.map(({ slot }) => (
                  <p className={styles.diagnostic} key={slot}>
                    {t("The App failed in this browser surface.")}
                    <code>{slot}</code>
                  </p>
                ))}
              </details>
            </div>
          );
        })}
        {diagnostics
          .filter(
            ({ app_id }) =>
              !inventory?.apps.some(({ app_id: id }) => id === app_id),
          )
          .map(({ origin, code, message }) => (
            <p className={styles.diagnostic} key={`${origin}:${code}`}>
              {message}
              <code>{code}</code>
            </p>
          ))}
      </SettingsSection>
      {source ? (
        <SourceDocument
          key={source.relative_path}
          path={source.relative_path}
          group="apps"
          title={null}
          embedded
        />
      ) : (
        !sources.isPending && (
          <Link to="/setup">{t("Set up your workspace")}</Link>
        )
      )}
    </>
  );
}
