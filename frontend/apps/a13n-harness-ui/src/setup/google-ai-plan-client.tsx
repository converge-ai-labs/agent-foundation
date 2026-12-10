import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, DisclosureSection, FormField, Input, Textarea } from "a13n-ui";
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
          "Google requires an approved app, a personal Gmail account that pays for Ultra, a verified age of 18 or older, and a supported region. Eligible apps and models share a separate monthly allowance.",
        )}{" "}
        {t(
          "Prompts, code context, tool calls, and responses may be logged and used to improve Google products and models. Avoid confidential or regulated code.",
        )}{" "}
        <a
          href="https://aistudio.google.com/docs/terms#unpaid-services"
          target="_blank"
          rel="noreferrer"
          className="underline underline-offset-2"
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
      <DisclosureSection title={t("Inference settings")}>
        <GoogleAIPlanInferenceSettings />
      </DisclosureSection>
    </section>
  );
}

const inferencePath = "/api/auth/google-ai-plan/inference";
const inferenceQuery = ["google-ai-plan-inference"];

function GoogleAIPlanInferenceSettings() {
  const { t } = useTranslation();
  const { client } = useTransport();
  const query = useQuery({
    queryKey: inferenceQuery,
    queryFn: ({ signal }) => result(client.GET(inferencePath, { signal })),
  });
  if (query.isPending)
    return <p className={accountStyles.help}>{t("Loading…")}</p>;
  if (query.error) return <ErrorNotice inline error={query.error} />;
  return query.data && <InferenceForm status={query.data} />;
}

function InferenceForm({
  status,
}: {
  status: Schema<"GoogleAIPlanInferenceStatus">;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const cache = useQueryClient();
  const [userAgent, setUserAgent] = useState(status.user_agent ?? "");
  const [headers, setHeaders] = useState("");
  const [error, setError] = useState<string>();
  const save = useMutation({
    gcTime: 0,
    mutationFn: (body: Schema<"GoogleAIPlanInference"> | null) =>
      body === null
        ? result(client.DELETE(inferencePath))
        : result(client.PUT(inferencePath, { body })),
    onSuccess(next) {
      cache.setQueryData(inferenceQuery, next);
      setUserAgent(next.user_agent ?? "");
      setHeaders("");
      setError(undefined);
    },
  });
  function submit() {
    const body: Schema<"GoogleAIPlanInference"> = {
      user_agent: userAgent || null,
    };
    if (userAgent && !/^[!-~](?:[ -~]*[!-~])?$/.test(userAgent)) {
      setError(t("Enter printable ASCII without leading or trailing spaces."));
      return;
    }
    if (headers.trim()) {
      try {
        const value: unknown = JSON.parse(headers);
        if (
          !value ||
          typeof value !== "object" ||
          Array.isArray(value) ||
          Object.values(value).some((header) => typeof header !== "string")
        ) {
          throw new Error();
        }
        body.extra_headers = value as Record<string, string>;
      } catch {
        setError(t("Enter a JSON object with header names and string values."));
        return;
      }
    }
    setError(undefined);
    save.mutate(body);
  }
  return (
    <>
      <FormField
        label={t("Inference User-Agent")}
        description={t(
          "Optional application identity sent only to Google AI Plan inference.",
        )}
      >
        <Input
          autoComplete="off"
          spellCheck={false}
          maxLength={256}
          value={userAgent}
          disabled={save.isPending}
          onChange={(event) => setUserAgent(event.target.value)}
        />
      </FormField>
      <FormField
        label={t("Extra inference headers")}
        description={t(
          "Enter a JSON object to replace saved headers. Leave blank to keep them, or enter {} to clear them.",
        )}
      >
        <Textarea
          autoComplete="off"
          spellCheck={false}
          rows={3}
          value={headers}
          disabled={save.isPending}
          onChange={(event) => setHeaders(event.target.value)}
        />
      </FormField>
      {!!status.header_names?.length && (
        <p className={accountStyles.help}>
          {t("Saved header names: {{names}}", {
            names: status.header_names.join(", "),
          })}
        </p>
      )}
      <div className={styles.actions}>
        <Button
          type="button"
          loading={save.isPending}
          disabled={
            save.isPending ||
            (!headers.trim() && userAgent === (status.user_agent ?? ""))
          }
          onClick={submit}
        >
          {t("Save settings")}
        </Button>
        {status.saved && (
          <Button
            type="button"
            variant="ghost"
            disabled={save.isPending}
            onClick={() => save.mutate(null)}
          >
            {t("Use deployment defaults")}
          </Button>
        )}
      </div>
      <ErrorNotice inline error={error || save.error} />
    </>
  );
}
