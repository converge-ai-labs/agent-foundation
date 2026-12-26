import { ArrowsClockwiseIcon, TerminalWindowIcon } from "@phosphor-icons/react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import {
  CollectionFooter,
  Empty,
  Pagination,
  ResourceTable,
  useCursor,
} from "../../shared/collection";
import {
  ErrorNotice,
  Loading,
  StatePill,
  Timestamp,
} from "../../shared/feedback";
import { CopyableId } from "../../shared/identity";
import shared from "../../shared/shared.module.css";
import { Section } from "../../shared/page";
import { CredentialSync } from "./credential-sync";
import { ApplicationSummary } from "./application-summary";
import {
  credentialQueries,
  type SessionCredential,
  type Credential,
} from "./api";
import styles from "./credentials.module.css";

export function applicationLabel(row: SessionCredential) {
  if (row.status === "applied")
    return row.credential_state === "revoked" ||
      row.applied_credential_version === null
      ? "Removal confirmed"
      : "Applied";
  return {
    pending: "Awaiting synchronization",
    retry: "Retry pending",
    on_next_use: "On next use",
    on_create: "On creation",
    unknown: "Not confirmed",
  }[row.status];
}

export function CredentialSessions(
  props: { credential: Credential } | { environmentId: string },
) {
  const credential = "credential" in props ? props.credential : undefined;
  const target =
    "credential" in props ? { credentialId: props.credential.id } : props;
  const client = useClient(),
    { workspace, can } = useWorkspace(),
    { t } = useTranslation();
  const page = useCursor(target);
  const query = useQuery({
    ...credentialQueries(client, workspace.id).sessions(target, page.cursor),
    enabled: can("read"),
    refetchInterval: 10_000,
  });
  const total =
    query.data &&
    Object.values(query.data.summary).reduce((sum, count) => sum + count, 0);
  return (
    <Section
      className={credential ? styles.syncSection : undefined}
      title={
        credential ? t("Credential synchronization") : t("Session application")
      }
      titleActions={
        credential && (
          <span
            className={styles.version}
            aria-label={t("Credential version {{version}}", {
              version: credential.credential_version,
            })}
          >
            v{credential.credential_version}
          </span>
        )
      }
      description={t(
        credential
          ? credential.state === "revoked"
            ? "Revoked in Service. Idle Sessions may retain the old token until next use or expiry. Revoke it upstream for immediate invalidation."
            : "Active Sessions update asynchronously. Idle Sessions update before their next command."
          : "Last confirmed application, not a live connection check. Idle Sessions wait until next use.",
      )}
      actions={
        <>
          <Button
            type="button"
            size="sm"
            variant={credential ? "ghost" : "outline"}
            loading={query.isFetching}
            onClick={() => void query.refetch()}
          >
            {credential && <ArrowsClockwiseIcon aria-hidden="true" />}
            {t("Refresh")}
          </Button>
          {credential && can("write") && (
            <CredentialSync
              credential={credential}
              disabled={!query.isSuccess || total === 0}
            />
          )}
        </>
      }
    >
      {query.isPending ? (
        <Loading variant="table" columns={4} />
      ) : query.error ? (
        <ErrorNotice error={query.error} retry={() => void query.refetch()} />
      ) : (
        <div className={credential ? styles.syncLayout : shared.stack}>
          <ApplicationSummary
            summary={query.data.summary}
            total={credential ? total : undefined}
          />
          <div className={credential ? styles.references : shared.stack}>
            {credential && <h3>{t("Session references")}</h3>}
            {query.data.items.length ? (
              <ResourceTable
                caption={t("Session application")}
                items={query.data.items.map((row) => ({
                  ...row,
                  id: JSON.stringify([
                    row.thread_id,
                    row.environment_id,
                    row.binding_name,
                    row.session_version,
                    row.env,
                  ]),
                }))}
                columns={[
                  {
                    label: t("Environment / Thread"),
                    tone: "primary",
                    render: (row) => (
                      <div className={styles.summary}>
                        <strong>{row.environment_name}</strong>
                        <CopyableId value={row.thread_id} />
                        <span>
                          {t("Binding {{name}} · version {{version}}", {
                            name: row.binding_name,
                            version: row.session_version,
                          })}
                        </span>
                      </div>
                    ),
                  },
                  {
                    label: credential
                      ? t("Variable / domains")
                      : t("Credential / variable"),
                    render: (row) => (
                      <div className={styles.summary}>
                        {!credential && <span>{row.credential_name}</span>}
                        <code>{row.env}</code>
                        <span className={styles.domains}>
                          {row.inject_hosts.join(", ")}
                        </span>
                      </div>
                    ),
                  },
                  {
                    label: t("Application status"),
                    render: (row) => (
                      <div className={styles.summary}>
                        <StatePill
                          state={
                            row.status === "retry"
                              ? "failed"
                              : row.status === "applied"
                                ? "completed"
                                : row.status
                          }
                          label={t(applicationLabel(row))}
                        />
                        {row.error_code && <code>{row.error_code}</code>}
                        {row.retry_at && (
                          <span>
                            {t("Next retry")}:{" "}
                            <Timestamp value={row.retry_at} />
                          </span>
                        )}
                      </div>
                    ),
                  },
                  {
                    label: t("Applied / current version"),
                    render: (row) => (
                      <div className={styles.summary}>
                        <span>
                          {row.applied_credential_version ?? "—"} /{" "}
                          {row.credential_version}
                        </span>
                        {row.applied_at ? (
                          <Timestamp value={row.applied_at} />
                        ) : row.status !== "applied" ? (
                          <span>{t("No confirmed application")}</span>
                        ) : null}
                      </div>
                    ),
                  },
                ]}
              />
            ) : (
              <Empty
                icon={
                  credential ? (
                    <TerminalWindowIcon aria-hidden="true" />
                  ) : undefined
                }
                title={
                  page.previous
                    ? t("No references on this page")
                    : t("No Session references")
                }
                description={
                  page.previous
                    ? t("Return to the previous page to see other references.")
                    : t(
                        "References appear when executions select credentials and disappear after confirmed Session retirement.",
                      )
                }
              />
            )}
            {(query.data.items.length > 0 ||
              page.previous ||
              query.data.next_cursor) && (
              <CollectionFooter
                count={t("{{count}} credential references on this page", {
                  count: query.data.items.length,
                })}
              >
                <Pagination page={page} next={query.data.next_cursor} />
              </CollectionFooter>
            )}
          </div>
        </div>
      )}
    </Section>
  );
}
