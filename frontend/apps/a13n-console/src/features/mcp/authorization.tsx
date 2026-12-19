import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { MCPCredentialFields } from "./credentials";
import { MCPOAuthSetup } from "./oauth-setup";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { ApiError } from "../../service-client";
import { data, ifMatch, rowTag, type Schema } from "../../shared/api";
import { ErrorNotice } from "../../shared/feedback";
import { FormActions } from "../../shared/forms";
import { requireTestSuccess, testConnection } from "../connections/api";
import styles from "../../shared/shared.module.css";
import mcp from "./mcp.module.css";

export function MCPAuthorization({
  connection,
  readLatest,
}: {
  connection: Schema["Connection"];
  readLatest: () => Promise<Schema["Connection"]>;
}) {
  const client = useClient(),
    cache = useQueryClient(),
    { t } = useTranslation(),
    [basis, setBasis] = useState(connection),
    [bearer, setBearer] = useState(""),
    [headers, setHeaders] = useState<Record<string, string>>({}),
    [saving, setSaving] = useState(false),
    [saveError, setSaveError] = useState<unknown>(null);
  const mode = basis.auth;
  const names = "url" in basis.config ? (basis.config.headers ?? []) : [];
  const complete =
    mode === "bearer"
      ? !!bearer.trim()
      : names.every((name) => !!headers[name]);
  const reload = useMutation({
    mutationFn: readLatest,
    onSuccess: (latest) => {
      setBasis(latest);
      setSaveError(null);
      reconnect.reset();
      setBearer("");
      setHeaders({});
    },
  });
  const stale = saveError instanceof ApiError && saveError.status === 412;
  const blocked = saving || reload.isPending || stale;
  async function saveCredentials() {
    if (blocked || !complete) return;
    const credential = mode === "bearer" ? { token: bearer } : { headers };
    setBearer("");
    setHeaders({});
    setSaveError(null);
    setSaving(true);
    try {
      // Send write-only values directly; neither variables nor mutation closures retain them.
      const updated = data(
        await client
          .workspace(basis.workspace_id)
          .PATCH("/api/v1/connections/{connection_id}", {
            params: { path: { connection_id: basis.id } },
            headers: ifMatch(rowTag(basis)),
            body: { credential },
          }),
      );
      setBasis(updated);
      void cache.invalidateQueries({ queryKey: ["connections"] });
    } catch (error) {
      setSaveError(error);
    } finally {
      setSaving(false);
    }
  }
  const reconnect = useMutation({
    mutationFn: () =>
      testConnection(client, connection).then(requireTestSuccess),
    onSuccess: () => {
      void cache.invalidateQueries({ queryKey: ["connections"] });
    },
  });
  const check = (
    <Button
      variant="outline"
      loading={reconnect.isPending}
      onClick={() => reconnect.mutate()}
      type="button"
    >
      {t(connection.status === "pending" ? "Retry check" : "Check connection")}
    </Button>
  );
  return (
    <div className={mcp.authorization}>
      <div>
        <h3 className={mcp.authorizationTitle}>{t(`auth.${mode}`)}</h3>
        <p className={mcp.hint}>
          {t(
            mode === "none"
              ? "This server does not require credentials. Verify the connection to refresh its available tools."
              : mode === "oauth"
                ? "Manage the credentials used to access this server."
                : "Existing credentials are never displayed. Supply a complete replacement.",
          )}
        </p>
      </div>
      {mode === "oauth" ? (
        <MCPOAuthSetup
          connection={connection}
          editConnection={connection.auth === "oauth" ? connection : basis}
          readLatest={async () => {
            const latest = await readLatest();
            setBasis(latest);
            return latest;
          }}
        />
      ) : mode === "none" ? (
        <div className={mcp.authorizationActions}>{check}</div>
      ) : (
        <form
          className={styles.form}
          onSubmit={(event) => {
            event.preventDefault();
            void saveCredentials();
          }}
        >
          <MCPCredentialFields
            mode={mode}
            replace
            disabled={blocked}
            names={names}
            bearer={bearer}
            onBearer={setBearer}
            headers={headers}
            onHeaders={setHeaders}
          />
          <FormActions
            pending={saving}
            disabled={blocked || !complete}
            leading={check}
            label={t("Save credentials")}
          />
        </form>
      )}
      <ErrorNotice
        error={reload.error ?? saveError ?? reconnect.error}
        description={
          stale && !reload.error
            ? t(
                "Reload the latest version and re-enter any credentials you supplied before saving again.",
              )
            : undefined
        }
        retry={() => {
          if (!saving && !reload.isPending) reload.mutate();
        }}
      />
    </div>
  );
}
