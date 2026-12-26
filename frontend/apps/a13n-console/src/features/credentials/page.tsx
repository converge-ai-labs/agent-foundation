import { ComposerAction } from "../agents/composer-action";
import { KeyIcon } from "@phosphor-icons/react";
import { useQuery } from "@tanstack/react-query";
import { ChoiceField, Tabs, TabsList, TabsPanel, TabsTab } from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import {
  AppFilter,
  CollectionFooter,
  Empty,
  Pagination,
  ResourceIdentity,
  ResourceTable,
  Toolbar,
  useAppFilterParam,
  useCursor,
} from "../../shared/collection";
import {
  ErrorNotice,
  Loading,
  StatePill,
  Timestamp,
} from "../../shared/feedback";
import { AppBadge } from "../../shared/identity";
import { Page, PageActions, useTabParam } from "../../shared/page";
import shared from "../../shared/shared.module.css";
import { CredentialSource, useCredentialStores } from "./credential-source";
import { SecretStoresPage } from "./secret-stores-page";
import { credentialQueries } from "./api";
import { useCredentialEditor } from "./editor";
import styles from "./credentials.module.css";

export function CredentialsPage() {
  const { t } = useTranslation();
  const [tab, setTab] = useTabParam(["egress", "secret-stores"]);
  return (
    <Tabs value={tab} onValueChange={(value) => setTab(String(value))}>
      <div className={`${shared.tabStrip} ${styles.credentialTabs}`}>
        <TabsList variant="underline" aria-label={t("Credential management")}>
          <TabsTab value="egress">{t("Egress credentials")}</TabsTab>
          <TabsTab value="secret-stores">{t("Secret stores")}</TabsTab>
        </TabsList>
      </div>
      <TabsPanel value="egress">
        <EgressCredentialsPage />
      </TabsPanel>
      <TabsPanel value="secret-stores">
        <SecretStoresPage />
      </TabsPanel>
    </Tabs>
  );
}

function EgressCredentialsPage() {
  const client = useClient(),
    { workspace, basePath, can } = useWorkspace(),
    { t } = useTranslation(),
    navigate = useNavigate();
  const [appId, setAppId] = useAppFilterParam();
  const [search, setSearch] = useState(""),
    [state, setState] = useState("all");
  const term = search.trim().toLocaleLowerCase(),
    filtered = !!term || state !== "all" || !!appId;
  const page = useCursor({ term, state, appId });
  const storeDirectory = useCredentialStores(true);
  const stores = storeDirectory.data;
  const searchNeedsStores = !!term && !stores;
  const query = useQuery({
    ...credentialQueries(client, workspace.id).list(
      page.cursor,
      term,
      state,
      appId,
      stores,
    ),
    enabled: can("read") && !searchNeedsStores,
  });
  const rows = query.data?.items ?? [];
  const editor = useCredentialEditor({
    operation: { kind: "create" },
    onSaved: (saved) => void navigate(`${basePath}/credentials/${saved.id}`),
  });
  const create = can("write") && editor.button;
  return (
    <Page
      title={t("Credentials")}
      description={t(
        "Manage tokens for authenticated HTTPS requests from agent environments.",
      )}
      toolbar={
        <Toolbar
          search={search}
          onSearchChange={setSearch}
          searchLabel={t("Search credentials")}
          filters={
            <>
              <ChoiceField
                label={t("Status")}
                variant="filter"
                value={state}
                onValueChange={setState}
                options={[
                  { value: "all", label: t("All statuses") },
                  { value: "active", label: t("state.active") },
                  { value: "revoked", label: t("state.revoked") },
                ]}
              />
              <AppFilter value={appId} onChange={setAppId} />
            </>
          }
        />
      }
    >
      <PageActions>
        <ComposerAction target={{ kind: "credentials" }} />
        {create}
      </PageActions>
      {searchNeedsStores && storeDirectory.error ? (
        <ErrorNotice
          error={storeDirectory.error}
          retry={() => void storeDirectory.refetch()}
        />
      ) : searchNeedsStores || query.isPending ? (
        <Loading variant="table" columns={6} />
      ) : query.error ? (
        <ErrorNotice error={query.error} retry={() => void query.refetch()} />
      ) : rows.length ? (
        <>
          <ResourceTable
            items={rows}
            caption={t("Credentials")}
            onRowActivate={(row) =>
              navigate(`${basePath}/credentials/${row.id}`)
            }
            columns={[
              {
                label: t("Credential"),
                tone: "primary",
                render: (row) => (
                  <ResourceIdentity
                    name={row.name}
                    description={row.description}
                    resourceId={row.id}
                    badge={row.app_id && <AppBadge appId={row.app_id} />}
                    icon={<KeyIcon size={16} aria-hidden="true" />}
                    to={`${basePath}/credentials/${row.id}`}
                  />
                ),
              },
              {
                label: t("Source"),
                render: (row) => (
                  <CredentialSource credential={row} stores={stores} />
                ),
              },
              {
                label: t("Allowed domains"),
                render: (row) => (
                  <span className={styles.domains}>
                    {row.allowed_hosts.join(", ")}
                  </span>
                ),
              },
              {
                label: t("Status"),
                render: (row) => <StatePill state={row.state} />,
              },
              {
                label: t("Credential version"),
                align: "right",
                render: (row) => row.credential_version,
              },
              {
                label: t("Updated"),
                tone: "muted",
                render: (row) => <Timestamp value={row.updated_at} relative />,
              },
            ]}
          />
          <CollectionFooter
            count={t("{{count}} credentials on this page", {
              count: rows.length,
            })}
          >
            <Pagination page={page} next={query.data?.next_cursor} />
          </CollectionFooter>
        </>
      ) : (
        <Empty
          icon={<KeyIcon aria-hidden="true" />}
          title={t(filtered ? "No matching credentials" : "No credentials yet")}
          description={t(
            filtered
              ? "Change or clear the search and filters."
              : "Add a token or an external secret reference for the domains your agents need.",
          )}
          action={!filtered && create}
        />
      )}
      {editor.dialog}
    </Page>
  );
}
