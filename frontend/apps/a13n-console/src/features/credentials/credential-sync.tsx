import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, useToast } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { data } from "../../shared/api";
import { ErrorToast } from "../../shared/feedback";
import { credentialKeys, type Credential } from "./api";

export function CredentialSync({
  credential,
  disabled,
}: {
  credential: Credential;
  disabled: boolean;
}) {
  const toast = useToast();
  const client = useClient(),
    cache = useQueryClient(),
    { workspace } = useWorkspace(),
    { t } = useTranslation();
  const sync = useMutation({
    mutationFn: () =>
      client
        .workspace(workspace.id)
        .POST("/api/v1/egress-credentials/{credential_id}/sync", {
          params: { path: { credential_id: credential.id } },
        })
        .then(data),
    onSuccess: () => {
      toast.add({
        type: "success",
        title: t(
          "Synchronization requested. Check each Session for confirmation; idle Sessions were not connected.",
        ),
      });
      void cache.invalidateQueries({
        queryKey: credentialKeys(workspace.id).root,
      });
    },
  });
  return (
    <>
      <Button
        type="button"
        size="sm"
        disabled={disabled}
        loading={sync.isPending}
        onClick={() => sync.mutate()}
      >
        {t("Sync active Sessions")}
      </Button>
      <ErrorToast error={sync.error} />
    </>
  );
}
