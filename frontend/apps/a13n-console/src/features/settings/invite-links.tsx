import { LinkIcon, ProhibitIcon } from "@phosphor-icons/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  AlertDescription,
  Button,
  ChoiceField,
  MenuItem,
  ModalFrame,
} from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useClient } from "../../auth/context";
import { data, ifMatch, rowTag, type Schema } from "../../shared/api";
import {
  CollectionFooter,
  Pagination,
  ResourceTable,
  useCursor,
} from "../../shared/collection";
import { Confirm } from "../../shared/dialogs";
import {
  ErrorNotice,
  Loading,
  StatePill,
  Timestamp,
} from "../../shared/feedback";
import { FormActions, SecretReveal } from "../../shared/forms";
import { Section } from "../../shared/page";
import styles from "../../shared/shared.module.css";
import { roles, type MembershipScope, type Role } from "./roles";
import settings from "./settings.module.css";

function linkState(item: Schema["InviteLink"]) {
  if (item.revoked_at) return "revoked";
  return new Date(item.expires_at).getTime() <= Date.now()
    ? "expired"
    : "active";
}

export function InviteLinks({
  scope,
  canCreate,
}: {
  scope: MembershipScope;
  canCreate: boolean;
}) {
  const client = useClient();
  const cache = useQueryClient();
  const { t } = useTranslation();
  const page = useCursor();
  const key = ["invite-links", scope.kind, scope.id];
  const refresh = () => void cache.invalidateQueries({ queryKey: key });
  const query = useQuery({
    queryKey: [...key, page.cursor],
    queryFn: ({ signal }) => {
      const params = { query: { cursor: page.cursor, limit: 30 } };
      return scope.kind === "workspace"
        ? client.http
            .GET("/api/v1/workspaces/{workspace_id}/invite-links", {
              signal,
              params: { ...params, path: { workspace_id: scope.id } },
            })
            .then(data)
        : client.http
            .GET("/api/v1/organizations/{organization_id}/invite-links", {
              signal,
              params: { ...params, path: { organization_id: scope.id } },
            })
            .then(data);
    },
  });
  const items = query.data?.items ?? [];
  const empty = query.isSuccess && !items.length && !page.previous;
  const create = canCreate ? (
    <CreateLink scope={scope} onCreated={refresh} />
  ) : undefined;
  const description = t(
    "Invite people with a reusable link that expires automatically.",
  );
  return (
    <Section
      title={t("Shareable links")}
      description={description}
      actions={create}
    >
      {query.isPending ? (
        <Loading variant="table" columns={4} rows={3} />
      ) : query.error ? (
        <ErrorNotice error={query.error} retry={() => void query.refetch()} />
      ) : empty ? (
        <p className={settings.note}>{t("No shareable links")}</p>
      ) : (
        <>
          <ResourceTable
            items={items}
            caption={t("Shareable links")}
            rowMenuLabel={t("Invite link actions")}
            rowMenu={(item) =>
              item.revoked_at ? null : (
                <Confirm
                  subject={item.id}
                  title={t("Revoke invite link")}
                  description={t("The invitation link will stop working.")}
                  triggerNativeButton={false}
                  triggerElement={
                    <MenuItem closeOnClick={false} variant="destructive">
                      <ProhibitIcon size={14} />
                      {t("Revoke")}
                    </MenuItem>
                  }
                  danger
                  onSuccess={refresh}
                  retry={refresh}
                  action={() => {
                    const headers = ifMatch(rowTag(item));
                    return scope.kind === "workspace"
                      ? client.http.POST(
                          "/api/v1/workspaces/{workspace_id}/invite-links/{link_id}/revoke",
                          {
                            params: {
                              path: {
                                workspace_id: scope.id,
                                link_id: item.id,
                              },
                            },
                            headers,
                          },
                        )
                      : client.http.POST(
                          "/api/v1/organizations/{organization_id}/invite-links/{link_id}/revoke",
                          {
                            params: {
                              path: {
                                organization_id: scope.id,
                                link_id: item.id,
                              },
                            },
                            headers,
                          },
                        );
                  }}
                />
              )
            }
            columns={[
              {
                label: t("Role"),
                tone: "primary",
                render: (item) =>
                  t(`role.${item.role}`, { defaultValue: item.role }),
              },
              {
                label: t("Status"),
                render: (item) => <StatePill state={linkState(item)} />,
              },
              {
                label: t("Created"),
                tone: "muted",
                render: (item) => (
                  <Timestamp value={item.created_at} relative />
                ),
              },
              {
                label: t("Expires"),
                tone: "muted",
                render: (item) =>
                  item.revoked_at ? (
                    "—"
                  ) : (
                    <Timestamp value={item.expires_at} relative />
                  ),
              },
            ]}
          />
          <CollectionFooter
            count={t("{{count}} links on this page", { count: items.length })}
          >
            <Pagination page={page} next={query.data.next_cursor} />
          </CollectionFooter>
        </>
      )}
    </Section>
  );
}

function CreateLink({
  scope,
  onCreated,
}: {
  scope: MembershipScope;
  onCreated: () => void;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const [open, setOpen] = useState(false);
  const [role, setRole] = useState<Role>("viewer");
  const [url, setUrl] = useState<string>();
  const mutation = useMutation({
    mutationFn: async () => {
      const receipt = data(
        scope.kind === "workspace"
          ? await client.http.POST(
              "/api/v1/workspaces/{workspace_id}/invite-links",
              {
                params: { path: { workspace_id: scope.id } },
                body: { role },
              },
            )
          : await client.http.POST(
              "/api/v1/organizations/{organization_id}/invite-links",
              {
                params: { path: { organization_id: scope.id } },
                body: { role },
              },
            ),
      );
      setUrl(receipt.invite_url);
    },
    onSuccess: onCreated,
  });
  const close = () => setOpen(false);
  return (
    <ModalFrame
      open={open}
      onOpenChange={(value, details) => {
        if (mutation.isPending) {
          details.cancel();
          return;
        }
        if (value) {
          setRole("viewer");
          setUrl(undefined);
          setOpen(true);
          mutation.reset();
        } else close();
      }}
      onOpenChangeComplete={(value) => {
        if (!value) setUrl(undefined);
      }}
      trigger={
        <Button type="button" size="sm">
          <LinkIcon size={14} />
          {t("Create invite link")}
        </Button>
      }
      title={t("Create invite link")}
      description={t("Choose the role this link grants.")}
      closeLabel={t("Close")}
    >
      {url ? (
        <div className={styles.stack}>
          <SecretReveal
            value={url}
            label={t("Invitation link")}
            wrap
            caution={t("Copy the link now. It is shown only once.")}
          />
          <FormActions
            dismiss
            pending={false}
            cancelLabel={t("Done")}
            onCancel={close}
          />
        </div>
      ) : (
        <form
          className={styles.form}
          onSubmit={(event) => {
            event.preventDefault();
            if (!mutation.isPending) mutation.mutate();
          }}
        >
          <ChoiceField
            label={t("Role")}
            value={role}
            onValueChange={(value) => {
              const selected = roles.find((candidate) => candidate === value);
              if (selected) setRole(selected);
            }}
            options={roles.map((value) => ({
              value,
              label: t(`role.${value}`, { defaultValue: value }),
            }))}
          />
          {role === "admin" && (
            <Alert variant="warning">
              <AlertDescription>
                {t(
                  "Anyone with this link can join with admin access. Share it only with people you trust.",
                )}
              </AlertDescription>
            </Alert>
          )}
          <ErrorNotice error={mutation.error} />
          <FormActions
            onCancel={close}
            pending={mutation.isPending}
            label={t("Create link")}
          />
        </form>
      )}
    </ModalFrame>
  );
}
