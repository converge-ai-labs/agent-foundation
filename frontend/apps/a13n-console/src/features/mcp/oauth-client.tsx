import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, ChoiceField, FormField, Input, ReadOnlyField } from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { ApiError } from "../../service-client";
import { data, ifMatch, rowTag, type Schema } from "../../shared/api";
import { ErrorNotice } from "../../shared/feedback";
import { FormActions, formSectionStyles } from "../../shared/forms";
import styles from "../../shared/shared.module.css";
import { CallbackUrlField } from "../connections/callback-url";

type AuthMethod = Schema["ClientAuthentication"];
type GrantType = Schema["OAuthGrant"];

const grants = ["authorization_code", "client_credentials"] as const;
const authLabels = {
  none: "Public client (no secret)",
  client_secret_basic: "Client secret in Basic header",
  client_secret_post: "Client secret in request body",
} as const;
/** A machine account always authenticates its client with a secret. */
const methodsFor = (grant: GrantType) =>
  (["none", "client_secret_basic", "client_secret_post"] as const).filter(
    (method) => grant === "authorization_code" || method !== "none",
  );

export function MCPOAuthClientEditor({
  connection,
  config: initialConfig,
  readLatest,
  onSaved,
  onCancel,
}: {
  connection: Schema["Connection"];
  config: Schema["McpConfig"];
  readLatest: () => Promise<Schema["Connection"]>;
  onSaved: (connection: Schema["Connection"], grant: GrantType) => void;
  onCancel?: () => void;
}) {
  const client = useClient(),
    cache = useQueryClient(),
    { t } = useTranslation(),
    [basis, setBasis] = useState({ connection, config: initialConfig }),
    saved = basis.config.oauth,
    initialGrant = saved?.grant_type ?? "authorization_code";
  const [grant, setGrant] = useState<GrantType>(initialGrant),
    [clientId, setClientId] = useState(saved?.client_id ?? ""),
    [secret, setSecret] = useState(""),
    [method, setMethod] = useState<AuthMethod>(
      saved?.token_endpoint_auth_method ?? methodsFor(initialGrant)[0],
    ),
    [saving, setSaving] = useState(false),
    [saveError, setSaveError] = useState<unknown>(null);
  const methods = methodsFor(grant);
  // The Service keeps a stored secret while the server and client ID stay the same.
  const keepsSecret =
    basis.connection.client_secret_configured && clientId === saved?.client_id;
  const reload = useMutation({
    mutationFn: readLatest,
    onSuccess: (latest) => {
      if (!("url" in latest.config)) return;
      const oauth = latest.config.oauth;
      const grant = oauth?.grant_type ?? "authorization_code";
      setBasis({ connection: latest, config: latest.config });
      setClientId(oauth?.client_id ?? "");
      setGrant(grant);
      setMethod(oauth?.token_endpoint_auth_method ?? methodsFor(grant)[0]);
      setSecret("");
      setSaveError(null);
    },
  });
  const stale = saveError instanceof ApiError && saveError.status === 412;
  const blocked = saving || reload.isPending || stale;
  async function save(remove: boolean) {
    if (blocked) return;
    setSecret("");
    setSaveError(null);
    setSaving(true);
    try {
      // Keep the write-only secret out of both the query and mutation caches.
      const updated = data(
        await client
          .workspace(basis.connection.workspace_id)
          .PATCH("/api/v1/connections/{connection_id}", {
            params: { path: { connection_id: basis.connection.id } },
            headers: ifMatch(rowTag(basis.connection)),
            body: {
              config: {
                ...basis.config,
                // Without a client ID the Service registers a client itself.
                oauth: remove
                  ? { scopes: saved?.scopes ?? [] }
                  : {
                      ...saved,
                      client_id: clientId,
                      token_endpoint_auth_method: method,
                      grant_type: grant,
                    },
              },
              ...(!remove && method !== "none" && secret
                ? { client_secret: secret }
                : {}),
            },
          }),
      );
      void cache.invalidateQueries({ queryKey: ["connections"] });
      onSaved(updated, remove ? "authorization_code" : grant);
    } catch (error) {
      setSaveError(error);
    } finally {
      setSaving(false);
    }
  }
  const chooseGrant = (value: string | null) => {
    if (value !== "authorization_code" && value !== "client_credentials")
      return;
    setGrant(value);
    const compatible = methodsFor(value);
    if (!compatible.includes(method)) setMethod(compatible[0]);
    setSecret("");
  };
  return (
    <form
      className={`${styles.form} ${formSectionStyles.fieldRows}`}
      autoComplete="off"
      onSubmit={(event) => {
        event.preventDefault();
        void save(false);
      }}
    >
      <div className="grid gap-1">
        <p className="text-xs leading-relaxed text-muted-foreground">
          {t(
            grant === "authorization_code"
              ? "Register an OAuth app with the provider, then enter its client credentials."
              : "Use a machine account that supports the OAuth client credentials grant.",
          )}
        </p>
      </div>
      <ChoiceField
        label={t("OAuth grant")}
        placeholder={t("Select OAuth grant")}
        value={grant}
        options={grants.map((value) => ({
          value,
          label: t(
            value === "authorization_code"
              ? "User authorization"
              : "Machine account",
          ),
        }))}
        disabled={saving || reload.isPending}
        onValueChange={chooseGrant}
      />
      {grant === "authorization_code" && (
        <CallbackUrlField
          description={t(
            "Add this exact callback URL to the OAuth app at the provider.",
          )}
        />
      )}
      <FormField label={t("Client ID")}>
        <Input
          autoFocus
          autoComplete="off"
          required
          maxLength={512}
          value={clientId}
          readOnly={saving || reload.isPending}
          onChange={(event) => setClientId(event.target.value)}
        />
      </FormField>
      {methods.length === 1 ? (
        <ReadOnlyField label={t("Client authentication")}>
          {t(authLabels[methods[0]])}
        </ReadOnlyField>
      ) : (
        <ChoiceField
          label={t("Client authentication")}
          placeholder={t("Select authentication")}
          value={method}
          disabled={saving || reload.isPending}
          options={methods.map((value) => ({
            value,
            label: t(authLabels[value]),
          }))}
          onValueChange={(value) => {
            if (
              value === "none" ||
              value === "client_secret_basic" ||
              value === "client_secret_post"
            ) {
              setMethod(value);
              setSecret("");
            }
          }}
        />
      )}
      {method !== "none" && (
        <FormField
          label={t("Client secret")}
          description={t(
            "Existing secrets are never displayed. Supply the complete secret.",
          )}
        >
          <Input
            required={!keepsSecret}
            type="password"
            autoComplete="new-password"
            maxLength={4096}
            value={secret}
            disabled={blocked}
            onChange={(event) => setSecret(event.target.value)}
          />
        </FormField>
      )}
      <ErrorNotice
        error={saveError && (reload.error ?? saveError)}
        description={
          stale && !reload.error
            ? t(
                "Reload the latest version and re-enter any credentials you supplied before saving again.",
              )
            : undefined
        }
        retry={
          stale
            ? () => {
                if (!reload.isPending) reload.mutate();
              }
            : undefined
        }
      />
      <FormActions
        pending={saving}
        disabled={blocked}
        onCancel={onCancel}
        label={t(
          grant === "client_credentials"
            ? "Save and connect"
            : "Save and authorize",
        )}
        leading={
          saved?.client_id && (
            <Button
              type="button"
              variant="outline"
              disabled={blocked}
              onClick={() => void save(true)}
            >
              {t("Use automatic setup")}
            </Button>
          )
        }
      />
    </form>
  );
}
