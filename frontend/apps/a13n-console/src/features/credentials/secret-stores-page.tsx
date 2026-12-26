import {
  DatabaseIcon,
  PencilSimpleIcon,
  PlugsIcon,
  PlusIcon,
  TrashIcon,
} from "@phosphor-icons/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Button,
  ChoiceField,
  MenuItem,
  MenuSeparator,
  ModalFrame,
  useToast,
} from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ApiError } from "../../service-client";
import { ifMatch, rowTag } from "../../shared/api";
import {
  CollectionFooter,
  Empty,
  Pagination,
  ResourceIdentity,
  ResourceTable,
  Toolbar,
  useCursor,
} from "../../shared/collection";
import {
  ErrorNotice,
  Loading,
  StatePill,
  Timestamp,
} from "../../shared/feedback";
import { Page, PageActions } from "../../shared/page";
import { SecretStoreEditor } from "./secret-store-editor";
import {
  secretStoreQueries,
  storeTypeName,
  type SecretStore,
} from "./secret-stores-api";

type Dialog =
  { kind: "create" } | { kind: "edit" | "delete"; store: SecretStore };

export function SecretStoresPage() {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace, can } = useWorkspace();
  const cache = useQueryClient();
  const toast = useToast();
  const queries = secretStoreQueries(client, workspace.id);
  const [params] = useSearchParams();
  const [search, setSearch] = useState(() => params.get("store") ?? "");
  const [status, setStatus] = useState("all");
  const [type, setType] = useState("all");
  const [dialog, setDialog] = useState<Dialog>();
  const [saving, setSaving] = useState(false);
  const write = can("write"),
    run = can("run"),
    read = can("read");
  const term = search.trim().toLocaleLowerCase();
  const filtered = !!term || status !== "all" || type !== "all";
  const page = useCursor({ term, status, type });
  const types = useQuery({ ...queries.types(), enabled: read });
  const query = useQuery({
    ...queries.list(page.cursor, term, status, type),
    enabled: read,
  });
  const rows = query.data?.items ?? [];
  const create = write && (
    <Button
      type="button"
      disabled={saving}
      onClick={() => setDialog({ kind: "create" })}
    >
      <PlusIcon size={14} aria-hidden="true" />
      {t("Add secret store")}
    </Button>
  );
  const test = useMutation({
    mutationFn: (storeId: string) =>
      client
        .workspace(workspace.id)
        .POST("/api/v1/secret-stores/{store_id}/test", {
          params: { path: { store_id: storeId } },
        }),
    onSuccess: () =>
      toast.add({
        type: "success",
        title: t("Secret store connection succeeded"),
      }),
    onError: (error) => {
      const code = testCode(error);
      toast.add({
        type: "error",
        title: t("Secret store connection failed"),
        description: code,
      });
    },
  });
  function closeDialog() {
    setDialog((current) => (current === dialog ? undefined : current));
  }
  return (
    <Page
      title={t("Secret stores")}
      description={t(
        "Connect external secret managers for egress credentials.",
      )}
      toolbar={
        <Toolbar
          search={search}
          onSearchChange={setSearch}
          searchLabel={t("Search secret stores")}
          filters={
            <>
              <ChoiceField
                label={t("Status")}
                variant="filter"
                value={status}
                onValueChange={setStatus}
                options={[
                  { value: "all", label: t("All statuses") },
                  { value: "enabled", label: t("state.enabled") },
                  { value: "disabled", label: t("state.disabled") },
                ]}
              />
              <ChoiceField
                label={t("Type")}
                variant="filter"
                value={type}
                onValueChange={setType}
                options={[
                  { value: "all", label: t("All types") },
                  ...(types.data ?? []).map((item) => ({
                    value: item.type,
                    label: storeTypeName(item.type),
                  })),
                ]}
              />
            </>
          }
        />
      }
    >
      <PageActions>{create}</PageActions>
      {query.isPending ? (
        <Loading variant="table" columns={6} />
      ) : query.error ? (
        <ErrorNotice error={query.error} retry={() => void query.refetch()} />
      ) : rows.length ? (
        <>
          <ResourceTable
            items={rows}
            caption={t("Secret stores")}
            columns={[
              {
                label: t("Secret store"),
                tone: "primary",
                render: (row) => (
                  <ResourceIdentity
                    name={row.name}
                    description={row.description}
                    resourceId={row.id}
                    icon={<DatabaseIcon size={16} aria-hidden="true" />}
                  />
                ),
              },
              { label: t("Type"), render: (row) => storeTypeName(row.type) },
              {
                label: t("Authentication"),
                render: (row) =>
                  row.profile !== null
                    ? t("Profile: {{name}}", { name: row.profile })
                    : t("Credential"),
              },
              {
                label: t("Status"),
                render: (row) => (
                  <StatePill state={row.enabled ? "enabled" : "disabled"} />
                ),
              },
              {
                label: t("Version"),
                align: "right",
                render: (row) => row.version,
              },
              {
                label: t("Updated"),
                tone: "muted",
                render: (row) => <Timestamp value={row.updated_at} relative />,
              },
            ]}
            rowMenu={
              write || run
                ? (store) => (
                    <>
                      {write && (
                        <MenuItem
                          disabled={saving}
                          onClick={() => setDialog({ kind: "edit", store })}
                        >
                          <PencilSimpleIcon size={14} />
                          {t("Edit secret store")}
                        </MenuItem>
                      )}
                      {run && (
                        <MenuItem
                          disabled={!store.enabled || test.isPending}
                          onClick={() => test.mutate(store.id)}
                        >
                          <PlugsIcon size={14} />
                          {t(
                            test.isPending && test.variables === store.id
                              ? "Testing connection…"
                              : "Test connection",
                          )}
                        </MenuItem>
                      )}
                      {write && (
                        <>
                          <MenuSeparator />
                          <MenuItem
                            variant="destructive"
                            onClick={() => setDialog({ kind: "delete", store })}
                          >
                            <TrashIcon size={14} />
                            {t("Delete secret store")}
                          </MenuItem>
                        </>
                      )}
                    </>
                  )
                : undefined
            }
          />
          <CollectionFooter
            count={t("{{count}} secret stores on this page", {
              count: rows.length,
            })}
          >
            <Pagination page={page} next={query.data?.next_cursor} />
          </CollectionFooter>
        </>
      ) : (
        <Empty
          icon={<DatabaseIcon aria-hidden="true" />}
          title={t(
            filtered ? "No matching secret stores" : "No secret stores yet",
          )}
          description={t(
            filtered
              ? "Change or clear the search and filters."
              : "Add a store to reference secrets from egress credentials.",
          )}
          action={!filtered && create}
        />
      )}
      {write &&
        (dialog?.kind === "delete" ? (
          <DeleteStore
            store={dialog.store}
            onClose={closeDialog}
            onChanged={() =>
              void cache.invalidateQueries({ queryKey: queries.root })
            }
          />
        ) : (
          dialog && (
            <SecretStoreEditor
              store={dialog.kind === "edit" ? dialog.store : null}
              onClose={closeDialog}
              onPendingChange={setSaving}
            />
          )
        ))}
    </Page>
  );
}

const testReasons = new Set([
  "secret_access_denied",
  "secret_store_endpoint_denied",
  "secret_store_timeout",
  "secret_store_unavailable",
  "secret_format_invalid",
]);

function testCode(error: unknown) {
  if (!(error instanceof ApiError)) return undefined;
  const reason = error.details.reason;
  return typeof reason === "string" && testReasons.has(reason)
    ? reason
    : `HTTP ${error.status}`;
}

function DeleteStore({
  store,
  onClose,
  onChanged,
}: {
  store: SecretStore;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace } = useWorkspace();
  const deletion = useMutation({
    mutationFn: () =>
      client
        .workspace(workspace.id)
        .DELETE("/api/v1/secret-stores/{store_id}", {
          params: { path: { store_id: store.id } },
          headers: ifMatch(rowTag(store)),
        }),
    onSuccess: () => {
      onChanged();
      onClose();
    },
  });
  const { error } = deletion;
  const inUse =
    error instanceof ApiError && error.details.reason === "secret_store_in_use";
  const reload =
    !!error &&
    (!(error instanceof ApiError) ||
      error.status === 412 ||
      error.status >= 500);
  return (
    <ModalFrame
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={t("Delete secret store")}
      description={store.name}
      closeLabel={t("Close")}
      size="md"
      footer={
        <>
          <Button type="button" variant="outline" onClick={onClose}>
            {t("Cancel")}
          </Button>
          {reload ? (
            <Button
              type="button"
              onClick={() => {
                onChanged();
                onClose();
              }}
            >
              {t("Return to secret stores")}
            </Button>
          ) : (
            <Button
              type="button"
              variant="destructive"
              loading={deletion.isPending}
              onClick={() => deletion.mutate()}
            >
              {t("Delete secret store")}
            </Button>
          )}
        </>
      }
    >
      <p>
        {t(
          "Deleting this store permanently removes its workspace configuration.",
        )}
      </p>
      <ErrorNotice
        error={error}
        description={
          inUse
            ? t(
                "This store is in use. Rotate or revoke egress credentials that reference it before deleting it.",
              )
            : reload
              ? t("Reload the secret store list before trying again.")
              : undefined
        }
      />
    </ModalFrame>
  );
}
