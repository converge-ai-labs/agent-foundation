import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, FormField, Input } from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import styles from "../shell/workbench.module.css";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import accountStyles from "./accounts.module.css";

const path = "/api/auth/google-ai-plan/client";

export function GoogleAIPlanClientSettings() {
  const { t } = useTranslation();
  const { client } = useTransport();
  const cache = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [id, setId] = useState("");
  const [secret, setSecret] = useState("");
  const queryKey = ["google-ai-plan-client"];
  const registration = useQuery({
    queryKey,
    queryFn: ({ signal }) => result(client.GET(path, { signal })),
  });
  function updated(value: Schema<"GoogleAIPlanClientStatus">) {
    setEditing(false);
    setId("");
    setSecret("");
    cache.setQueryData(queryKey, value);
    void cache.invalidateQueries({ queryKey: ["account"] });
    void cache.invalidateQueries({ queryKey: ["subscriptions"] });
  }
  const save = useMutation({
    gcTime: 0,
    mutationFn: () => {
      const client_secret = secret;
      setSecret("");
      return result(
        client.PUT(path, { body: { client_id: id, client_secret } }),
      );
    },
    onSuccess: updated,
  });
  const clear = useMutation({
    gcTime: 0,
    mutationFn: () => result(client.DELETE(path)),
    onSuccess: updated,
  });
  const pending = save.isPending || clear.isPending;
  const source = registration.data?.source;
  return (
    <section
      className={accountStyles.googleClient}
      aria-label={t("Google OAuth client")}
    >
      <div className={accountStyles.accountHeader}>
        <div className={accountStyles.identity}>
          <strong>{t("Google OAuth client")}</strong>
          <p>
            {t(
              source === "stored"
                ? "Saved on this Host"
                : source === "deployment"
                  ? "Using the deployment client"
                  : source === "unconfigured"
                    ? "No approved client configured"
                    : "Checking client configuration…",
            )}
          </p>
        </div>
        {!editing && source && (
          <div className={styles.actions}>
            <Button
              variant="outline"
              type="button"
              disabled={pending}
              onClick={() => {
                save.reset();
                clear.reset();
                setId(registration.data?.client_id ?? "");
                setEditing(true);
              }}
            >
              {t(source === "stored" ? "Replace client" : "Add client")}
            </Button>
            {source === "stored" && (
              <Button
                variant="ghost"
                type="button"
                disabled={pending}
                onClick={() => clear.mutate()}
              >
                {t("Clear saved client")}
              </Button>
            )}
          </div>
        )}
      </div>
      <p className={accountStyles.help}>
        {t(
          "Requires an active Google AI Ultra subscription. Uses shared quota without falling back to a paid API key.",
        )}{" "}
        <a
          href="https://aistudio.google.com/docs/terms#unpaid-services"
          target="_blank"
          rel="noreferrer"
        >
          {t("Google’s Unpaid Services terms")}
        </a>
      </p>
      {editing && (
        <>
          <p className={accountStyles.help}>
            {t(
              "Use an OAuth client approved by Google for AI Ultra. A saved client takes priority over deployment defaults.",
            )}
          </p>
          <FormField label={t("Client ID")}>
            <Input
              value={id}
              autoComplete="off"
              spellCheck={false}
              maxLength={256}
              disabled={pending}
              onChange={(event) => setId(event.target.value)}
            />
          </FormField>
          <FormField label={t("Client secret")}>
            <Input
              type="password"
              value={secret}
              autoComplete="new-password"
              maxLength={1024}
              disabled={pending}
              onChange={(event) => setSecret(event.target.value)}
            />
          </FormField>
          <div className={styles.actions}>
            <Button
              type="button"
              disabled={!id.trim() || !secret.trim() || pending}
              loading={save.isPending}
              onClick={() => save.mutate()}
            >
              {t("Save client")}
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={pending}
              onClick={() => {
                setEditing(false);
                setId("");
                setSecret("");
                save.reset();
              }}
            >
              {t("Cancel")}
            </Button>
          </div>
        </>
      )}
      <ErrorNotice error={registration.error || save.error || clear.error} />
    </section>
  );
}
