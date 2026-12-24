import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, ModalFrame } from "a13n-ui";
import { useTranslation } from "../i18n";
import { useTransport } from "../transport/context";
import { result } from "../transport/client";
import { ErrorNotice } from "../shell/ui";

export function useLogout(
  provider: string,
  nativeAccountId: string | undefined,
  onLogout: () => void,
) {
  const { client } = useTransport();
  const queries = useQueryClient();
  const logout = useMutation({
    mutationFn: () =>
      nativeAccountId
        ? result(
            client.POST("/api/subscriptions/accounts/{account_id}/logout", {
              params: { path: { account_id: nativeAccountId } },
            }),
          )
        : result(
            client.DELETE("/api/auth/accounts/{provider}", {
              params: { path: { provider } },
            }),
          ),
    onSuccess: () => {
      onLogout();
      void queries.invalidateQueries();
    },
  });
  return logout;
}

export function LogoutDialog({
  open: logoutOpen,
  setLogoutOpen,
  provider,
  managed,
  chatgpt,
  native,
  logout,
}: {
  open: boolean;
  setLogoutOpen: (open: boolean) => void;
  provider: string;
  managed: boolean;
  chatgpt?: boolean;
  native?: boolean;
  logout: ReturnType<typeof useLogout>;
}) {
  const { t } = useTranslation();
  return (
    <ModalFrame
      open={logoutOpen}
      onOpenChange={(open) => {
        if (!logout.isPending) setLogoutOpen(open);
      }}
      title={t("Log out of {{provider}}?", { provider })}
      description={
        chatgpt
          ? t(
              "Sign everyone out of ChatGPT on this server and request token revocation. Registration is kept for future sign-in. Codex stays signed in.",
            )
          : managed
            ? t(
                "Sign out of this saved account? The original CLI login and other accounts are kept.",
              )
            : native
              ? t(
                  "Sign everyone out of this account on this server. Other accounts, models and agents are kept. GitHub authorization stays active.",
                )
              : t(
                  "Sign out of this local account, including the official CLI and other servers sharing it. Other accounts, models, agents and this browser login are kept. Provider authorization stays active.",
                )
      }
      closeLabel={t("Close")}
      footer={
        <>
          <Button
            variant="outline"
            disabled={logout.isPending}
            onClick={() => setLogoutOpen(false)}
          >
            {t("Cancel")}
          </Button>
          <Button
            variant="destructive"
            loading={logout.isPending}
            onClick={() => logout.mutate()}
          >
            {t("Log out")}
          </Button>
        </>
      }
    >
      <ErrorNotice error={logout.error} />
    </ModalFrame>
  );
}
