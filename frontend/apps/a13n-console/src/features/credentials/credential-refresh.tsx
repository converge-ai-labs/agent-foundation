import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, useToast } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { data } from "../../shared/api";
import { ErrorToast } from "../../shared/feedback";
import { credentialKeys, type Credential } from "./api";

export function CredentialRefresh({ credential }: { credential: Credential }) {
  const { t } = useTranslation();
  const toast = useToast();
  const client = useClient();
  const cache = useQueryClient();
  const { workspace } = useWorkspace();
  const keys = credentialKeys(workspace.id);
  const refresh = useMutation({
    mutationFn: () =>
      client
        .workspace(workspace.id)
        .POST("/api/v1/egress-credentials/{credential_id}/refresh", {
          params: { path: { credential_id: credential.id } },
        })
        .then(data),
    onSuccess: (refreshed) => {
      cache.setQueryData<Credential>(keys.item(refreshed.id), (current) =>
        current && current.version > refreshed.version ? current : refreshed,
      );
      void cache.invalidateQueries({ queryKey: keys.root });
      toast.add({
        type: "success",
        title: t("Refresh completed. Credential version: {{version}}.", {
          version: refreshed.credential_version,
        }),
      });
    },
  });
  return (
    <>
      <Button
        type="button"
        variant="outline"
        loading={refresh.isPending}
        onClick={() => refresh.mutate()}
      >
        {t("Refresh external secret")}
      </Button>
      <ErrorToast error={refresh.error} />
    </>
  );
}
