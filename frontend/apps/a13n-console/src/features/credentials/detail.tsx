import { ComposerAction } from "../agents/composer-action";
import { KeyIcon } from "@phosphor-icons/react";
import { useQuery } from "@tanstack/react-query";
import { SettingsRow, SettingsSection } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import {
  ErrorNotice,
  Loading,
  StatePill,
  Timestamp,
} from "../../shared/feedback";
import { AppBadge, IconTile } from "../../shared/identity";
import { DetailHeader, DetailPage, useTabParam } from "../../shared/page";
import shared from "../../shared/shared.module.css";
import { credentialQueries, type Credential } from "./api";
import { useCredentialEditor } from "./editor";
import { CredentialRefresh } from "./credential-refresh";
import { CredentialSource, useCredentialStores } from "./credential-source";
import { CredentialSessions } from "./sessions";
import { RevokeCredential } from "./revoke";
import styles from "./credentials.module.css";

export function CredentialDetail() {
  const { credentialId = "" } = useParams();
  const client = useClient(),
    { workspace, basePath, can } = useWorkspace(),
    { t } = useTranslation();
  const [tab, setTab] = useTabParam(["sessions", "configuration"]);
  const query = useQuery({
    ...credentialQueries(client, workspace.id).item(credentialId),
    enabled: can("read"),
  });
  if (query.isPending) return <Loading variant="detail" />;
  if (!query.data)
    return (
      <ErrorNotice error={query.error} retry={() => void query.refetch()} />
    );
  const credential = query.data;
  return (
    <DetailPage
      back={`${basePath}/credentials`}
      backLabel={t("Credentials")}
      header={
        <DetailHeader
          name={credential.name}
          description={credential.description}
          resourceKey={credential.id}
          avatar={
            <IconTile size={44}>
              <KeyIcon size={22} aria-hidden="true" />
            </IconTile>
          }
          status={
            <>
              <StatePill state={credential.state} />
              {credential.app_id && (
                <AppBadge appId={credential.app_id} managed />
              )}
            </>
          }
          actions={
            <>
              <ComposerAction
                target={{ kind: "credentials", resource_id: credential.id }}
              />
              {can("write") && !credential.app_id && (
                <CredentialActions credential={credential} />
              )}
              {can("write") &&
                credential.source === "external" &&
                credential.state === "active" && (
                  <CredentialRefresh credential={credential} />
                )}
            </>
          }
        />
      }
      tabs={[
        { value: "sessions", label: t("Session application") },
        { value: "configuration", label: t("Configuration") },
      ]}
      tab={tab}
      onTabChange={setTab}
    >
      {query.error && (
        <ErrorNotice error={query.error} retry={() => void query.refetch()} />
      )}
      {tab === "sessions" ? (
        <CredentialSessions key={credential.id} credential={credential} />
      ) : (
        <CredentialConfiguration credential={credential} />
      )}
    </DetailPage>
  );
}

function CredentialActions({ credential }: { credential: Credential }) {
  const edit = useCredentialEditor({ operation: { kind: "edit", credential } });
  const rotate = useCredentialEditor({
    operation: { kind: "rotate", credential },
  });
  return (
    <>
      {edit.button}
      {credential.state === "active" && rotate.button}
      {edit.dialog}
      {rotate.dialog}
    </>
  );
}

function CredentialConfiguration({ credential }: { credential: Credential }) {
  const { t } = useTranslation(),
    { can } = useWorkspace();
  const { data: stores } = useCredentialStores(
    credential.source === "external" && !!credential.secret_store_id,
  );
  return (
    <div className={shared.stack}>
      <SettingsSection variant="outlined" title={t("Credential configuration")}>
        <SettingsRow
          label={t("Allowed domains")}
          description={t(
            "Domains are fixed at creation. Create a new credential to change them.",
          )}
        >
          <span className={styles.domains}>
            {credential.allowed_hosts.join(", ")}
          </span>
        </SettingsRow>
        <SettingsRow label={t("Source")}>
          <CredentialSource credential={credential} stores={stores} link />
        </SettingsRow>
        {credential.source === "inline" && (
          <SettingsRow
            label={t("Token")}
            description={t(
              "Stored encrypted and never shown again. It is not included in agent context.",
            )}
          >
            <span>
              {t(
                credential.state === "revoked"
                  ? "Removed from Service"
                  : "Saved",
              )}
            </span>
          </SettingsRow>
        )}
        <SettingsRow label={t("Credential version")}>
          <span>{credential.credential_version}</span>
        </SettingsRow>
        <SettingsRow label={t("Updated")}>
          <Timestamp value={credential.updated_at} />
        </SettingsRow>
        {credential.revoked_at && (
          <SettingsRow label={t("Revoked")}>
            <Timestamp value={credential.revoked_at} />
          </SettingsRow>
        )}
      </SettingsSection>
      {can("write") && !credential.app_id && credential.state === "active" && (
        <SettingsSection variant="outlined" title={t("Revoke credential")}>
          <SettingsRow
            label={t("Revoke credential")}
            description={t(
              "Prevents new use and removes the saved token or reference. Active Sessions remove access asynchronously. This cannot be undone.",
            )}
          >
            <RevokeCredential credential={credential} />
          </SettingsRow>
        </SettingsSection>
      )}
    </div>
  );
}
