import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Button,
  ChoiceField,
  FormField,
  Input,
  ModalFrame,
  SegmentedControl,
} from "a13n-ui";
import { useMemo, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ApiError } from "../../service-client";
import { data, ifMatch, rowTag, type Schema } from "../../shared/api";
import { ConflictNotice } from "../../shared/dialogs";
import { ErrorNotice, Loading } from "../../shared/feedback";
import {
  FormActions,
  FormSection,
  SchemaFields,
  SwitchField,
  TextAreaField,
} from "../../shared/forms";
import shared from "../../shared/shared.module.css";
import { hasFields } from "../providers/schemas";
import { credentialKeys } from "./api";
import styles from "./credentials.module.css";
import {
  configurationChanged,
  rebaseConnectionConfiguration,
  sameConfiguration,
  storeConnection,
  storeMetadata,
  workspaceConfigurationSchema,
  workspaceCredentialSchema,
  type StoreDraft,
} from "./secret-store-draft";
import {
  secretStoreQueries,
  storeTypeName,
  type SecretStore,
  type SecretStoreType,
} from "./secret-stores-api";

export function SecretStoreEditor({
  store,
  onClose,
  onPendingChange,
}: {
  store: SecretStore | null;
  onClose: () => void;
  onPendingChange: (pending: boolean) => void;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace } = useWorkspace();
  const types = useQuery(secretStoreQueries(client, workspace.id).types());
  return (
    <ModalFrame
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={t(store ? "Edit secret store" : "Add secret store")}
      description={t(
        "Connect a workspace secret store or use an operator profile.",
      )}
      closeLabel={t("Close")}
      size="lg"
    >
      {!store && !types.data ? (
        types.isPending ? (
          <Loading />
        ) : (
          <ErrorNotice error={types.error} retry={() => void types.refetch()} />
        )
      ) : (
        <>
          {store?.profile === null && types.error && (
            <ErrorNotice
              error={types.error}
              retry={() => void types.refetch()}
            />
          )}
          <SecretStoreForm
            initial={store}
            types={types.data ?? []}
            onClose={onClose}
            onPendingChange={onPendingChange}
          />
        </>
      )}
    </ModalFrame>
  );
}

function SecretStoreForm({
  initial,
  types,
  onClose,
  onPendingChange,
}: {
  initial: SecretStore | null;
  types: SecretStoreType[];
  onClose: () => void;
  onPendingChange: (pending: boolean) => void;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace } = useWorkspace();
  const http = client.workspace(workspace.id);
  const cache = useQueryClient();
  const queries = secretStoreQueries(client, workspace.id);
  const [basis, setBasis] = useState(initial ?? undefined);
  const [draft, setDraft] = useState<StoreDraft>({
    name: basis?.name ?? "",
    description: basis?.description ?? "",
    enabled: basis?.enabled ?? true,
  });
  const [type, setType] = useState(basis?.type ?? "");
  const [mode, setMode] = useState("credential");
  const [profile, setProfile] = useState("");
  const [config, setConfig] = useState<Record<string, unknown>>(
    basis?.config ?? {},
  );
  const [credential, setCredential] = useState<Record<string, unknown>>({});
  const [replacing, setReplacing] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>();
  const [validationError, setValidationError] = useState<string>();
  const [reloadError, setReloadError] = useState<unknown>();
  const [connectionReset, setConnectionReset] = useState(false);
  const definition = types.find((item) => item.type === type);
  const configurationSchema = useMemo(
    () => definition && workspaceConfigurationSchema(definition),
    [definition],
  );
  const credentialSchema = useMemo(
    () => definition && workspaceCredentialSchema(definition),
    [definition],
  );
  const profileMode = basis ? basis.profile !== null : mode === "profile";
  const configChanged = configurationChanged(definition, config, basis);
  const needsConnection =
    !profileMode && (!basis || configChanged || replacing);
  const stale = error instanceof ApiError && error.status === 412;
  const unconfirmed =
    !!error && (!(error instanceof ApiError) || error.status >= 500);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      pending ||
      stale ||
      unconfirmed ||
      !draft.name.trim() ||
      (!basis && (!definition || (profileMode && !profile)))
    )
      return;
    let connection: ReturnType<typeof storeConnection> | undefined;
    setValidationError(undefined);
    if (needsConnection) {
      if (!definition) return;
      try {
        connection = storeConnection(definition, config, credential);
      } catch (failure) {
        setValidationError(
          failure instanceof Error
            ? failure.message
            : t("Enter a JSON object."),
        );
        return;
      }
    }
    const metadata = storeMetadata(draft, basis);
    const affectsCredentials =
      basis && (connection || metadata.enabled !== undefined);
    setPending(true);
    onPendingChange(true);
    setError(undefined);
    try {
      let saved: SecretStore;
      if (basis) {
        const body: Schema["SecretStoreUpdate"] = {
          ...metadata,
          ...(connection &&
            (configChanged
              ? connection
              : { credential: connection.credential })),
        };
        saved = data(
          await http.PATCH("/api/v1/secret-stores/{store_id}", {
            params: { path: { store_id: basis.id } },
            headers: ifMatch(rowTag(basis)),
            body,
          }),
        );
      } else {
        saved = data(
          await http.POST("/api/v1/secret-stores", {
            body: {
              ...metadata,
              name: draft.name.trim(),
              type,
              ...(profileMode ? { profile } : connection),
            },
          }),
        );
      }
      setCredential({});
      cache.setQueryData(queries.item(saved.id).queryKey, saved);
      void cache.invalidateQueries({ queryKey: queries.root });
      if (affectsCredentials)
        void cache.invalidateQueries({
          queryKey: credentialKeys(workspace.id).root,
        });
      onClose();
    } catch (failure) {
      if (!(failure instanceof ApiError) || failure.status >= 500) {
        await Promise.all([
          cache.invalidateQueries({ queryKey: queries.root }),
          affectsCredentials &&
            cache.invalidateQueries({
              queryKey: credentialKeys(workspace.id).root,
            }),
        ]);
      }
      setError(failure);
    } finally {
      onPendingChange(false);
      setPending(false);
    }
  }

  async function reload(reviewed: SecretStore) {
    setPending(true);
    setReloadError(undefined);
    try {
      const latest = data(
        await http.GET("/api/v1/secret-stores/{store_id}", {
          params: { path: { store_id: reviewed.id } },
        }),
      );
      setDraft({
        name: latest.name,
        description: latest.description,
        enabled: latest.enabled,
        ...storeMetadata(draft, reviewed),
      });
      if (!profileMode && !sameConfiguration(latest.config, reviewed.config)) {
        // Draft authentication belongs to the previous connection.
        setConfig(
          rebaseConnectionConfiguration(config, reviewed.config, latest.config),
        );
        setCredential({});
        setReplacing(needsConnection);
        setConnectionReset(needsConnection);
      }
      setValidationError(undefined);
      setBasis(latest);
      setError(undefined);
    } catch (failure) {
      setReloadError(failure);
    } finally {
      setPending(false);
    }
  }

  return (
    <form className={shared.form} onSubmit={(event) => void submit(event)}>
      <fieldset className={styles.fields} disabled={pending || stale}>
        <FormSection title={t("Basic information")}>
          <FormField label={t("Name")}>
            <Input
              autoFocus
              required
              maxLength={128}
              value={draft.name}
              onChange={(event) =>
                setDraft({ ...draft, name: event.target.value })
              }
            />
          </FormField>
          <TextAreaField
            label={t("Description (optional)")}
            rows={2}
            maxLength={2048}
            value={draft.description}
            onChange={(value) => setDraft({ ...draft, description: value })}
          />
          {basis ? (
            <FormField label={t("Type")}>
              <span>{storeTypeName(basis.type)}</span>
            </FormField>
          ) : (
            <ChoiceField
              label={t("Type")}
              placeholder={t("Select a secret store type")}
              value={type}
              options={types.map((item) => ({
                value: item.type,
                label: storeTypeName(item.type),
              }))}
              onValueChange={(next) => {
                setType(next);
                setMode("credential");
                setProfile("");
                setConfig({});
                setCredential({});
                setValidationError(undefined);
              }}
            />
          )}
        </FormSection>
        {(definition || basis) && (
          <FormSection title={t("Authentication")}>
            {basis ? (
              <FormField label={t("Authentication mode")}>
                <span>
                  {basis.profile !== null
                    ? t("Profile: {{name}}", { name: basis.profile })
                    : t("Workspace credential")}
                </span>
              </FormField>
            ) : (
              definition &&
              definition.profiles.length > 0 && (
                <SegmentedControl
                  label={t("Authentication mode")}
                  value={mode}
                  onValueChange={(next) => {
                    setMode(next);
                    setCredential({});
                    setValidationError(undefined);
                  }}
                  options={[
                    { value: "credential", label: t("Workspace credential") },
                    { value: "profile", label: t("Operator profile") },
                  ]}
                />
              )
            )}
            {!basis && profileMode && definition && (
              <ChoiceField
                label={t("Operator profile")}
                placeholder={t("Select an operator profile")}
                value={profile}
                onValueChange={setProfile}
                options={definition.profiles.map((name) => ({
                  value: name,
                  label: name,
                }))}
              />
            )}
            {profileMode && (
              <p className={styles.note}>
                {t(
                  "The operator profile supplies read-only configuration and authentication.",
                )}
              </p>
            )}
            {!profileMode && basis && !needsConnection && definition && (
              <div className={styles.storeReplace}>
                <span>{t("Saved")}</span>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => setReplacing(true)}
                >
                  {t("Replace credential")}
                </Button>
              </div>
            )}
            {needsConnection && credentialSchema && (
              <>
                {connectionReset && (
                  <p className={styles.note}>
                    {t(
                      "The saved configuration changed. Review it and re-enter the credential.",
                    )}
                  </p>
                )}
                {basis && (
                  <p className={styles.note}>
                    {t(
                      configChanged
                        ? "Changing configuration requires a complete replacement credential."
                        : "Enter the complete replacement credential.",
                    )}
                  </p>
                )}
                <SchemaFields
                  key={`${type}-credential`}
                  schema={credentialSchema}
                  value={credential}
                  onChange={setCredential}
                  secret
                />
                {basis && replacing && !configChanged && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setReplacing(false);
                      setCredential({});
                      setConnectionReset(false);
                      setValidationError(undefined);
                    }}
                  >
                    {t("Keep saved credential")}
                  </Button>
                )}
              </>
            )}
          </FormSection>
        )}
        {!profileMode &&
          configurationSchema &&
          hasFields(configurationSchema) && (
            <FormSection title={t("Configuration")}>
              <SchemaFields
                key={type}
                schema={configurationSchema}
                value={config}
                onChange={setConfig}
              />
            </FormSection>
          )}
      </fieldset>
      {validationError && (
        <p role="alert" className={styles.error}>
          {validationError}
        </p>
      )}
      <ErrorNotice error={reloadError} />
      {stale || unconfirmed ? (
        <ConflictNotice
          title={t(
            stale ? "This secret store changed" : "Save could not be confirmed",
          )}
          description={t(
            basis
              ? "Your input is preserved. Load and review the current version before saving again."
              : "Check the secret store list before creating another store.",
          )}
          recover={
            basis
              ? {
                  label: t("Load current version"),
                  pending,
                  onClick: () => void reload(basis),
                }
              : { label: t("Return to secret stores"), onClick: onClose }
          }
        />
      ) : (
        <ErrorNotice error={error} />
      )}
      <FormActions
        pending={pending}
        onCancel={onClose}
        disabled={
          stale ||
          unconfirmed ||
          (!basis && (!definition || (profileMode && !profile)))
        }
        label={t(basis ? "Save changes" : "Create secret store")}
        leading={
          <SwitchField
            label={t("Enabled")}
            checked={draft.enabled}
            disabled={pending || stale}
            onCheckedChange={(enabled) => setDraft({ ...draft, enabled })}
          />
        }
      />
    </form>
  );
}
