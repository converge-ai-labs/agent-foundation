import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Checkbox, Label } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { data } from "../../shared/api";
import { Pagination, useCursor } from "../../shared/collection";
import { ErrorNotice, Loading, Timestamp } from "../../shared/feedback";

const collection =
  "/api/v1/workspaces/{workspace_id}/service-accounts/{account_id}/connections";

export function AccountConnections({ accountId }: { accountId: string }) {
  const { t } = useTranslation();
  const client = useClient();
  const cache = useQueryClient();
  const { workspace, basePath } = useWorkspace();
  const page = useCursor();
  const path = { workspace_id: workspace.id, account_id: accountId };
  const key = ["service-account-connections", workspace.id, accountId];
  const query = useQuery({
    queryKey: [...key, "ready", page.cursor],
    queryFn: ({ signal }) =>
      client.http
        .GET(collection, {
          signal,
          params: {
            path,
            query: { cursor: page.cursor, limit: 30, ready_only: true },
          },
        })
        .then(data),
  });
  const update = useMutation({
    mutationFn: ({ id, allowed }: { id: string; allowed: boolean }) =>
      client.http
        .PUT(`${collection}/{connection_id}`, {
          params: { path: { ...path, connection_id: id } },
          body: { allowed },
        })
        .then(data),
    onSuccess: () => cache.invalidateQueries({ queryKey: key }),
  });
  return (
    <section className="grid gap-3" aria-label={t("Connection access")}>
      <div>
        <h2 className="font-semibold">{t("Connection access")}</h2>
        <p className="text-sm text-muted-foreground">
          {t(
            "Allow this account to call all tools exposed by the selected connections.",
          )}
        </p>
      </div>
      {query.isPending && <Loading variant="detail" />}
      {query.isError && (
        <ErrorNotice error={query.error} retry={() => void query.refetch()} />
      )}
      {query.isSuccess && (
        <>
          {!query.data.items.length && (
            <p>{t("No active connections in this workspace.")}</p>
          )}
          {query.data.items.map((item) => (
            <div
              key={item.connection_id}
              className="flex items-start justify-between gap-4 py-1"
            >
              <div className="flex min-w-0 items-start gap-2">
                <Checkbox
                  id={item.connection_id}
                  className="mt-0.5"
                  checked={item.access !== "none"}
                  disabled={update.isPending}
                  aria-labelledby={`name-${item.connection_id} id-${item.connection_id}`}
                  onCheckedChange={(allowed) =>
                    update.mutate({ id: item.connection_id, allowed })
                  }
                />
                <div className="min-w-0 space-y-1">
                  <Label
                    id={`name-${item.connection_id}`}
                    htmlFor={item.connection_id}
                  >
                    {item.name}
                  </Label>
                  <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-xs text-muted-foreground">
                    <code id={`id-${item.connection_id}`} className="break-all">
                      {item.connection_id}
                    </code>
                    <span>
                      {t("Created")} <Timestamp value={item.created_at} />
                    </span>
                  </div>
                  {item.access === "limited" && (
                    <span className="text-xs text-muted-foreground">
                      {t("Configured tools only")}
                    </span>
                  )}
                </div>
              </div>
              <Link
                to={`${basePath}/connections?connection=${encodeURIComponent(item.connection_id)}`}
                aria-label={`${t("Connection details")} · ${item.name} · ${item.connection_id}`}
                className="shrink-0 text-sm underline underline-offset-4"
              >
                {t("Details")}
              </Link>
            </div>
          ))}
          <Pagination
            page={page}
            next={query.data.next_cursor}
            pending={update.isPending}
          />
        </>
      )}
      <ErrorNotice error={update.error} />
    </section>
  );
}
