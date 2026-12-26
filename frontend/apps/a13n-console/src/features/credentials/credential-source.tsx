import { useQuery } from "@tanstack/react-query";
import { ChoiceField, FormField, Input } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ErrorNotice, Loading } from "../../shared/feedback";
import type { Credential } from "./api";
import type { SecretReferenceDraft } from "./draft";
import styles from "./credentials.module.css";
import { secretStoreQueries, type SecretStore } from "./secret-stores-api";

export function useCredentialStores(enabled: boolean) {
  const client = useClient();
  const { workspace, can } = useWorkspace();
  return useQuery({
    ...secretStoreQueries(client, workspace.id).directory(),
    enabled: enabled && can("read"),
  });
}

export function CredentialSource({
  credential,
  stores,
  link,
}: {
  credential: Credential;
  stores: SecretStore[] | undefined;
  link?: boolean;
}) {
  const { t } = useTranslation();
  const { basePath } = useWorkspace();
  const { source, secret_store_id: storeId } = credential;
  if (source === "inline") return <span>{t("Inline")}</span>;
  const name = stores?.find((store) => store.id === storeId)?.name ?? storeId;
  return (
    <span className={styles.source}>
      <span>{t("External")}</span>
      {name &&
        (link && storeId ? (
          <Link
            className={styles.sourceLink}
            to={`${basePath}/credentials?tab=secret-stores&store=${encodeURIComponent(storeId)}`}
          >
            {name}
          </Link>
        ) : (
          <small title={name}>{name}</small>
        ))}
    </span>
  );
}

export function SecretReferenceFields({
  draft,
  onChange,
  stores,
  requiresField,
  pending,
  error,
  retry,
  invalid,
}: {
  draft: SecretReferenceDraft;
  onChange: (value: SecretReferenceDraft) => void;
  stores: SecretStore[];
  requiresField: boolean;
  pending: boolean;
  error: unknown;
  retry: () => void;
  invalid: boolean;
}) {
  const { t } = useTranslation();
  if (pending) return <Loading />;
  if (error) return <ErrorNotice error={error} retry={retry} />;
  if (!stores.length)
    return (
      <p className={styles.note}>
        {t("Add or enable a secret store before selecting an external secret.")}
      </p>
    );
  const storeSelected = stores.some((store) => store.id === draft.storeId);
  return (
    <>
      <ChoiceField
        label={t("Secret store")}
        placeholder={t("Select an enabled secret store")}
        value={storeSelected ? draft.storeId : ""}
        onValueChange={(storeId) =>
          onChange({ storeId, key: "", field: "", version: "" })
        }
        options={stores.map((store) => ({
          value: store.id,
          label: store.name,
          hint: store.id,
        }))}
      />
      {!storeSelected && invalid && (
        <p role="alert" className={styles.error}>
          {t("Select an enabled secret store")}
        </p>
      )}
      {storeSelected && (
        <>
          <FormField label={t("Secret key")}>
            <Input
              required
              maxLength={2048}
              value={draft.key}
              onChange={(event) =>
                onChange({ ...draft, key: event.target.value })
              }
            />
          </FormField>
          <FormField
            label={t(
              requiresField ? "Secret field" : "Secret field (optional)",
            )}
          >
            <Input
              required={requiresField}
              maxLength={2048}
              value={draft.field}
              onChange={(event) =>
                onChange({ ...draft, field: event.target.value })
              }
            />
          </FormField>
          <FormField label={t("Secret version (optional)")}>
            <Input
              maxLength={256}
              value={draft.version}
              onChange={(event) =>
                onChange({ ...draft, version: event.target.value })
              }
            />
          </FormField>
          {invalid && (
            <p role="alert" className={styles.error}>
              {t("Enter a key and any required field for this secret store.")}
            </p>
          )}
        </>
      )}
    </>
  );
}
