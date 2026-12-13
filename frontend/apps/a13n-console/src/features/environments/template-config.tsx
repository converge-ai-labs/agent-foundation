import { ProviderAppDisabledNotice } from "../providers/provider-editor";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, DisclosureSection, FormField, Input } from "a13n-ui";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ApiError } from "../../service-client";
import {
  allPages,
  data,
  fieldIssues,
  ifMatch,
  type representation,
  type Schema,
} from "../../shared/api";
import { CatalogStep, CatalogTile, CatalogTiles } from "../../shared/dialogs";
import { ErrorNotice, InlineLoading } from "../../shared/feedback";
import {
  FormActions,
  FormSection,
  formSectionStyles,
  jsonObject,
  SwitchField,
  validateSettings,
} from "../../shared/forms";
import { IconTile, ProviderIcon } from "../../shared/identity";
import styles from "../../shared/shared.module.css";
import { MetricsSourcePicker } from "../monitoring/environment";
import { useCloudflareDeployments } from "../providers/cloudflare-deployments";
import { createManagedEnvironment, environmentApi } from "./api";
import { IdleTimerFields, ReclamationFields } from "./idle-policy";
import {
  idleDraft,
  idlePolicy,
  reclamationDraft,
  reclamationPolicy,
} from "./idle-policy-data";
import editorStyles from "./environments.module.css";
import { ProviderConfiguration } from "./provider-configuration";
import { useEnvironmentTypes } from "./providers";
import { EnvironmentRuntimeCatalog } from "./runtime-catalog";
import {
  cloudflareEligible,
  providerForRuntime,
  recipeDraftKey,
} from "./template-selection";
import { TemplateConnection } from "./template-connection";

export interface ChosenProvider {
  provider: Schema["Provider"];
  definition?: Schema["ProviderType"];
}

/**
 * A template's configuration: the provider that runs it and the recipe that
 * provider understands. Standalone creation keeps runtime and connection
 * choices beside the recipe; editing retains the current provider catalog.
 */
export function TemplateConfig({
  template,
  close,
  reload,
  readOnly = false,
  onProviderChange,
  standalone = false,
  initialProviderId,
  onInstanceCreated,
  onSubmissionLockChange,
}: {
  standalone?: boolean;
  onInstanceCreated?: (value: Schema["EnvironmentView"]) => void;
  onSubmissionLockChange?: (locked: boolean) => void;
  initialProviderId?: string;
  readOnly?: boolean;
  template?: ReturnType<typeof representation<Schema["Template"]>>;
  close: () => void;
  reload?: () => Promise<void>;
  /** Lets the dialog carry the chosen provider in its title. */
  onProviderChange?: (chosen: ChosenProvider | undefined) => void;
}) {
  const client = useClient(),
    cache = useQueryClient(),
    { t } = useTranslation(),
    { workspace, can } = useWorkspace(),
    [basis] = useState(template),
    types = useEnvironmentTypes();
  const providers = useQuery({
    queryKey: ["environment-provider-options", workspace.id],
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        environmentApi(client, workspace.id).providers(signal, cursor),
      ),
  });
  const saved = template?.value;
  const inline = !!onInstanceCreated;
  const [saveAsTemplate, setSaveAsTemplate] = useState(false);
  const [templateName, setTemplateName] = useState("");
  const [metricsSource, setMetricsSource] = useState("");
  const [savedInstance, setSavedInstance] =
    useState<Schema["EnvironmentView"]>();
  const [name, setName] = useState(""),
    [description, setDescription] = useState(""),
    [providerId, setProviderId] = useState(
      saved?.provider_id ?? initialProviderId ?? "",
    ),
    [selectedRuntime, setRuntimeType] = useState<string>(),
    [choosing, setChoosing] = useState(!saved?.provider_id);
  const provider = providers.data?.find((item) => item.id === providerId);
  const cloudflareProviders = providers.data?.filter(
    (item) => item.type === "cloudflare",
  );
  const cloudflare = useCloudflareDeployments(
    standalone &&
      !!types.data?.items.some((item) => item.type === "cloudflare") &&
      !!cloudflareProviders &&
      !cloudflareProviders.some((item) => item.enabled),
  ).query;
  const showCloudflare = cloudflareEligible(
    cloudflareProviders?.length ?? 0,
    can("admin"),
    cloudflare.data,
  );
  const runtimeTypes = types.data?.items.filter(
    (item) => item.type !== "cloudflare" || showCloudflare,
  );
  const activeRuntime =
    selectedRuntime ??
    (provider?.enabled || (standalone && provider?.type === "cloudflare")
      ? provider.type
      : "");
  const runtimeType =
    activeRuntime === "cloudflare" && !showCloudflare ? "" : activeRuntime;
  const [connections, setConnections] = useState<Record<string, string>>({});
  const [savedConfiguration] = useState(() =>
    JSON.stringify(saved?.config.recipe ?? {}, null, 2),
  );
  const [configurations, setConfigurations] = useState<Record<string, string>>({
    [saved?.provider_id ?? ""]: savedConfiguration,
  });
  const [configurationError, setConfigurationError] = useState<string>();
  // Connections of the same runtime share a recipe schema. Keep the draft
  // while creating or changing a connection, but never cross runtime schemas.
  const configurationKey = recipeDraftKey(standalone, runtimeType, providerId);
  const configuration = configurations[configurationKey] ?? "{}";
  function setConfiguration(value: string) {
    setConfigurations((current) => ({ ...current, [configurationKey]: value }));
    setConfigurationError(undefined);
  }
  const [idle, setIdle] = useState(() =>
    idleDraft(
      saved?.config ?? (inline ? { stop_after_seconds: 1800 } : undefined),
    ),
  );
  const [reclamation, setReclamation] = useState(() =>
    reclamationDraft(saved?.config.reclamation ?? undefined),
  );
  const definition = types.data?.items.find(
    (item) => item.type === (standalone ? runtimeType : provider?.type),
  );
  const instancePolicy =
    definition?.type === "kubernetes" || !!saved?.config.reclamation;
  function chooseRuntime(type: string) {
    save.reset();
    setRuntimeType(type);
    setProviderId(
      providerForRuntime(providers.data ?? [], type, connections[type]),
    );
    setConfigurationError(undefined);
  }
  const configurationSchema = definition?.environment_schema ?? undefined;
  const report = useRef(onProviderChange);
  report.current = onProviderChange;
  useEffect(() => {
    report.current?.(
      choosing || !provider ? undefined : { provider, definition },
    );
  }, [choosing, provider, definition]);
  function chooseProvider(id: string) {
    setProviderId(id);
    if (standalone)
      setConnections((current) => ({ ...current, [runtimeType]: id }));
    setConfigurationError(undefined);
    setChoosing(false);
  }
  const save = useMutation({
    mutationFn: async () => {
      let parsedConfiguration;
      try {
        parsedConfiguration = jsonObject(configuration);
        if (configurationSchema)
          validateSettings(configurationSchema, parsedConfiguration);
        setConfigurationError(undefined);
      } catch (error) {
        if (!savedInstance) onSubmissionLockChange?.(false);
        setConfigurationError(
          error instanceof Error ? error.message : t("Invalid configuration"),
        );
        throw error;
      }
      const templateConfig = {
        provider_id: providerId,
        config: {
          recipe: parsedConfiguration,
          ...idlePolicy(idle),
          ...(instancePolicy
            ? { reclamation: reclamationPolicy(reclamation) }
            : {}),
        },
      };
      if (onInstanceCreated) {
        const instance =
          savedInstance ??
          (await createManagedEnvironment(client, workspace.id, {
            name: name.trim(),
            provider_id: providerId,
            recipe: parsedConfiguration,
            metrics_data_source_id: metricsSource || null,
            ...(instancePolicy
              ? { reclamation: reclamationPolicy(reclamation) }
              : { idle_policy: idlePolicy(idle) }),
          }).catch((error: unknown) => {
            onSubmissionLockChange?.(false);
            throw error;
          }));
        void cache.invalidateQueries({ queryKey: ["environments"] });
        if (saveAsTemplate) {
          setSavedInstance(instance);
          await client
            .workspace(workspace.id)
            .POST("/api/v1/environment-templates", {
              body: { ...templateConfig, name: templateName.trim() },
            })
            .then(data);
        }
        onInstanceCreated(instance);
        return;
      }
      if (basis)
        return client
          .workspace(basis.value.workspace_id)
          .PATCH("/api/v1/environment-templates/{template_id}", {
            params: {
              path: {
                template_id: basis.value.id,
              },
            },
            headers: ifMatch(basis.etag),
            body: templateConfig,
          })
          .then(data);
      return client
        .workspace(workspace.id)
        .POST("/api/v1/environment-templates", {
          body: {
            ...templateConfig,
            name,
            description: description || null,
          },
        })
        .then(data);
    },
    onSuccess: () => {
      void cache.invalidateQueries({ queryKey: ["environment-templates"] });
      void cache.invalidateQueries({
        queryKey: ["environment-template-options"],
      });
      close();
    },
  });
  // The Service refuses a recipe its provider will not run, such as a host
  // mount outside the operator's directories; the refusal reads beside it.
  const recipeRefusal =
    save.error instanceof ApiError &&
    fieldIssues(save.error).some(({ field }) =>
      /^(?:body\.)?(?:config\.)?recipe$/.test(field),
    )
      ? save.error.message
      : undefined;
  const templateOutcomeUnknown =
    !!savedInstance &&
    save.isError &&
    !(
      save.error instanceof ApiError &&
      save.error.code !== "http_error" &&
      save.error.status >= 400 &&
      save.error.status < 500 &&
      save.error.status !== 408
    );
  const loadError = providers.error ?? types.error;
  function retryProviderLookup() {
    if (providers.error) void providers.refetch();
    if (types.error) void types.refetch();
  }
  const readyToCreate =
    provider?.enabled &&
    provider.type === definition?.type &&
    !loadError &&
    !providers.isPending &&
    !types.isPending;
  // An edit saves only once something differs from the saved template.
  const changed =
    !basis ||
    providerId !== saved?.provider_id ||
    JSON.stringify(idle) !== JSON.stringify(idleDraft(saved?.config)) ||
    (instancePolicy &&
      JSON.stringify(reclamation) !==
        JSON.stringify(
          reclamationDraft(saved?.config.reclamation ?? undefined),
        )) ||
    !sameConfiguration(configuration, savedConfiguration);
  if (
    saved &&
    providers.data?.find((item) => item.id === saved.provider_id)
      ?.availability === "app_disabled"
  )
    return (
      <div className={styles.stack}>
        <ProviderAppDisabledNotice />
        <FormActions dismiss pending={false} onCancel={close} />
      </div>
    );
  if (choosing && !standalone)
    return (
      <div className={styles.stack}>
        <ErrorNotice error={loadError} retry={retryProviderLookup} />
        {(!loadError || (providers.data && types.data)) && (
          <ProviderCatalog
            providers={providers.data}
            definitions={types.data?.items}
            loading={providers.isPending || types.isPending}
            current={providerId}
            onChoose={chooseProvider}
          />
        )}
        {providerId && (
          <FormActions
            pending={false}
            dismiss
            cancelLabel={t("Cancel")}
            onCancel={() => setChoosing(false)}
          />
        )}
      </div>
    );
  const body = (
    <>
      <form
        className={`${formSectionStyles.form} ${standalone ? editorStyles.creationForm : ""}`}
        onSubmit={(event) => {
          event.preventDefault();
          if (readOnly || save.isPending || templateOutcomeUnknown) return;
          if (standalone && !readyToCreate && !savedInstance) return;
          if (inline) {
            if (!name.trim() || (saveAsTemplate && !templateName.trim()))
              return;
            onSubmissionLockChange?.(true);
          }
          save.mutate();
        }}
      >
        <ErrorNotice error={loadError} retry={retryProviderLookup} />
        <fieldset
          disabled={save.isPending || !!savedInstance}
          className={editorStyles.templateFields}
        >
          {!basis && (
            <FormSection
              title={standalone && !inline ? t("General") : undefined}
              description={
                standalone && !inline
                  ? t("Name this reusable configuration for your agents.")
                  : undefined
              }
            >
              <FormField className="min-w-0 w-full" label={t("Name")}>
                <Input
                  readOnly={readOnly}
                  required={true}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  maxLength={128}
                />
              </FormField>
              {!inline && (
                <FormField
                  className="min-w-0 w-full"
                  label={t("Description")}
                  description={t("Shown when someone picks this template.")}
                >
                  <Input
                    readOnly={readOnly}
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                    maxLength={2048}
                  />
                </FormField>
              )}
            </FormSection>
          )}
          {standalone && (
            <FormSection
              title={t("Environment runtime")}
              description={t(
                inline
                  ? "Choose where this environment will run."
                  : "Choose where new environment instances will run.",
              )}
            >
              {types.isPending ? (
                <InlineLoading width="12rem" />
              ) : runtimeTypes ? (
                <EnvironmentRuntimeCatalog
                  definitions={runtimeTypes}
                  selected={runtimeType}
                  onChoose={chooseRuntime}
                />
              ) : null}
              {definition && (
                <TemplateConnection
                  key={definition.type}
                  definition={definition}
                  cloudflare={
                    definition.type === "cloudflare" ? cloudflare : undefined
                  }
                  providers={providers.data}
                  pending={providers.isPending}
                  value={providerId}
                  onChange={chooseProvider}
                />
              )}
            </FormSection>
          )}
          {/* Creation carries the brand in the dialog title instead. */}
          {basis && (
            <div className={editorStyles.chosenProviderBlock}>
              <ChosenProviderRow
                provider={provider}
                definition={definition}
                pending={providers.isPending}
                onChange={readOnly ? undefined : () => setChoosing(true)}
              />
            </div>
          )}
          {(!standalone || definition) && (
            <ProviderConfiguration
              key={providerId || runtimeType}
              readOnly={readOnly}
              schema={configurationSchema}
              allowJson={!inline}
              text={configuration}
              onChange={setConfiguration}
              error={configurationError ?? recipeRefusal}
              note={
                ["local", "direct_local"].includes(definition?.type ?? "")
                  ? t(
                      "The root is on the Service worker machine, not your browser computer. Each environment gets a separate subdirectory under this root.",
                    )
                  : undefined
              }
              variant={
                definition?.type === "kubernetes"
                  ? "kubernetes"
                  : definition?.type === "docker"
                    ? "docker"
                    : definition?.type === "e2b"
                      ? "e2b"
                      : definition?.type === "daytona"
                        ? "daytona"
                        : definition?.type === "modal"
                          ? "modal"
                          : definition?.type === "vercel"
                            ? "vercel"
                            : definition?.type === "sprites"
                              ? "sprites"
                              : "default"
              }
            >
              <DisclosureSection
                className={editorStyles.advanced}
                title={t("Lifecycle")}
              >
                {instancePolicy ? (
                  <>
                    <p>
                      {t(
                        "Policy is copied to new instances. Idle cleanup deletes the instance. Active runs, tools and desktop use postpone idle cleanup.",
                      )}
                    </p>
                    <ReclamationFields
                      value={reclamation}
                      onChange={setReclamation}
                      readOnly={readOnly}
                    />
                  </>
                ) : (
                  <IdleTimerFields
                    value={idle}
                    onChange={setIdle}
                    readOnly={readOnly}
                    capabilities={definition}
                  />
                )}
              </DisclosureSection>
            </ProviderConfiguration>
          )}
          {inline && (
            <FormSection>
              <MetricsSourcePicker
                value={metricsSource}
                onChange={setMetricsSource}
              />
            </FormSection>
          )}
        </fieldset>
        {inline && (
          <FormSection>
            <SwitchField
              label={t("Save as template")}
              description={t("Keep a reusable copy of this configuration.")}
              disabled={save.isPending || !!savedInstance}
              checked={saveAsTemplate}
              onCheckedChange={(checked) => {
                setSaveAsTemplate(checked);
                if (checked && !templateName.trim() && name.trim())
                  setTemplateName(name.trim());
              }}
            />
            {saveAsTemplate && !templateOutcomeUnknown && (
              <FormField className="min-w-0 w-full" label={t("Template name")}>
                <Input
                  required
                  disabled={save.isPending}
                  value={templateName}
                  maxLength={128}
                  onChange={(event) => setTemplateName(event.target.value)}
                />
              </FormField>
            )}
          </FormSection>
        )}
        {standalone && !inline && (
          <p className={editorStyles.creationNote}>
            {t(
              "Saving creates a template, not a running environment. When an agent uses this template, a thread without a primary environment gets its own instance; later runs reuse it.",
            )}
          </p>
        )}
        {savedInstance && save.isError && (
          <p role="status">
            {templateOutcomeUnknown
              ? t(
                  "The environment was created. Check the Templates list to see whether the template was saved.",
                )
              : t(
                  "The environment was created. You can retry saving the template or open the environment.",
                )}
          </p>
        )}
        <ErrorNotice
          error={recipeRefusal && !savedInstance ? undefined : save.error}
          retry={reload ? () => void reload() : undefined}
        />
        {!readOnly && (
          <FormActions
            pending={save.isPending}
            dismiss={templateOutcomeUnknown}
            onCancel={() => {
              if (savedInstance) onInstanceCreated?.(savedInstance);
              close();
            }}
            cancelLabel={savedInstance ? t("View environment") : undefined}
            disabled={
              (inline &&
                (!name.trim() || (saveAsTemplate && !templateName.trim()))) ||
              (!savedInstance && ((standalone && !readyToCreate) || !changed))
            }
            label={
              savedInstance
                ? t("Retry saving template")
                : inline
                  ? t("Create environment")
                  : t(basis ? "Save changes" : "Create template")
            }
          />
        )}
      </form>
    </>
  );
  return basis || standalone ? (
    body
  ) : (
    <CatalogStep
      backLabel={t("Choose a different provider")}
      onBack={readOnly ? undefined : () => setChoosing(true)}
    >
      {body}
    </CatalogStep>
  );
}

/** Two recipe drafts that parse to the same configuration. */
function sameConfiguration(text: string, saved: string) {
  try {
    return (
      JSON.stringify(jsonObject(text)) === JSON.stringify(jsonObject(saved))
    );
  } catch {
    return false;
  }
}

/** Enabled providers of a type this deployment offers, as brand tiles. */
function ProviderCatalog({
  providers,
  definitions,
  loading,
  current,
  onChoose,
}: {
  providers?: Schema["Provider"][];
  definitions?: Schema["ProviderType"][];
  loading: boolean;
  /** The provider the template runs on now, marked among the choices. */
  current?: string;
  onChoose: (id: string) => void;
}) {
  const { t } = useTranslation();
  const offered = (providers ?? []).filter(
    (provider) =>
      provider.enabled &&
      definitions?.some((definition) => definition.type === provider.type),
  );
  return (
    <CatalogTiles
      empty={
        loading
          ? t("Loading providers…")
          : t("No environment provider can host a template yet.")
      }
      note={t(
        "Templates run on an environment provider. Add one under Providers to see it here.",
      )}
    >
      {offered.length > 0
        ? offered.map((provider) => {
            const kind = definitions?.find(
              (definition) => definition.type === provider.type,
            )?.display_name;
            const detail = [
              kind === provider.name ? undefined : kind,
              provider.id === current ? t("Current") : undefined,
            ].filter(Boolean);
            return (
              <CatalogTile
                key={provider.id}
                icon={<ProviderIcon type={provider.type} />}
                name={provider.name}
                detail={detail.length ? detail.join(" · ") : undefined}
                onClick={() => onChoose(provider.id)}
              />
            );
          })
        : undefined}
    </CatalogTiles>
  );
}

/** The provider this template runs on, with a way back to the catalog. */
function ChosenProviderRow({
  provider,
  definition,
  pending,
  onChange,
}: {
  provider?: Schema["Provider"];
  definition?: Schema["ProviderType"];
  pending: boolean;
  onChange?: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className={editorStyles.chosenProvider}>
      <span className={editorStyles.chosenProviderIdentity}>
        <IconTile size={32} tone="elevated">
          <ProviderIcon type={provider?.type ?? "unknown"} />
        </IconTile>
        <span className={editorStyles.chosenProviderCopy}>
          <strong>
            {provider?.name ??
              (pending ? <InlineLoading width="7rem" /> : t("Provider"))}
          </strong>
          {definition?.display_name !== provider?.name && (
            <small>
              {definition?.display_name ??
                provider?.type ??
                t("Provider unavailable")}
            </small>
          )}
        </span>
      </span>
      {onChange && (
        <Button type="button" size="sm" variant="ghost" onClick={onChange}>
          {t("Change")}
        </Button>
      )}
    </div>
  );
}
