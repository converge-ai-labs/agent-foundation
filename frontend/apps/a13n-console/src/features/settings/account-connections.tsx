import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Checkbox, Label } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { data } from "../../shared/api";
import { Pagination, useCursor } from "../../shared/collection";
import { ErrorNotice, Loading } from "../../shared/feedback";

const collection =
  "/api/v1/workspaces/{workspace_id}/service-accounts/{account_id}/connections";

export function AccountConnections({ accountId }: { accountId: string }) {
  const { t } = useTranslation();
  const client = useClient();
  const cache = useQueryClient();
  const { workspace } = useWorkspace();
  const page = useCursor();
  const path = { workspace_id: workspace.id, account_id: accountId };
  const key = ["service-account-connections", workspace.id, accountId];
  const query = useQuery({
    queryKey: [...key, page.cursor],
    queryFn: ({ signal }) =>
      client.http
        .GET(collection, {
          signal,
          params: { path, query: { cursor: page.cursor, limit: 30 } },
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
            <p>{t("No connections in this workspace yet.")}</p>
          )}
          {query.data.items.map((item) => (
            <Label
              key={item.connection_id}
              className="flex items-center gap-2 py-1"
            >
              <Checkbox
                checked={item.access !== "none"}
                disabled={update.isPending}
                onCheckedChange={(value) =>
                  update.mutate({
                    id: item.connection_id,
                    allowed: value === true,
                  })
                }
              />
              {item.name}
              {item.access === "limited" && (
                <span className="text-sm text-muted-foreground">
                  {t("Configured tools only")}
                </span>
              )}
            </Label>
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
