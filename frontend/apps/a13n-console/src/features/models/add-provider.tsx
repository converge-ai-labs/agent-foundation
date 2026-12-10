import { DisclosureSection } from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { type Schema } from "../../shared/api";
import { BrandTitle, CatalogStep } from "../../shared/dialogs";
import { ErrorNotice } from "../../shared/feedback";
import {
  FormActions,
  FormSection,
  ProviderKeyLink,
  SchemaFields,
} from "../../shared/forms";
import { ProviderIcon } from "../../shared/identity";
import {
  AddProviderDialog,
  ProviderCatalog,
  ProviderName,
  credentialHint,
  providerKeyLink,
} from "../providers";
import {
  ProviderConnection,
  ordinaryConfigurationSchema,
} from "./provider-connection";
import { useModelProviderDefinitions } from "./provider-definitions";
import { ProviderAuthorization } from "./provider-authorization";
import { ProviderHeaders } from "./provider-headers";
import { credentialFieldFor, useProviderDraft } from "./provider-draft";

type Definition = Schema["ProviderType"];

/** Familiar services first; the rest keep the catalog order. */
const featured = [
  "openai",
  "openai_chatgpt",
  "anthropic",
  "google_gemini",
  "google_vertex",
  "aws_bedrock",
  "azure_openai",
  "openrouter",
  "deepseek",
  "moonshot",
  "zhipu",
  "minimax",
  "alibaba_model_studio",
  "ollama",
];
function hint(definition: Definition) {
  if (definition.oauth_scheme) return "Subscription";
  if (definition.authentication.mode === "forbidden") return "Local endpoint";
  return credentialHint(definition.credential_schema);
}

/** What the model catalog looks like wherever it appears. */
export const modelCatalog = {
  featured,
  hint,
  note: "Using a gateway or an OpenAI-compatible endpoint? Choose OpenAI and set its base URL under Advanced settings.",
};

export function connectStepTitle(
  definition: Definition,
  t: (key: string, options?: Record<string, unknown>) => string,
) {
  return (
    <BrandTitle mark={<ProviderIcon type={definition.type} />}>
      {t("Connect {{provider}}", { provider: definition.display_name })}
    </BrandTitle>
  );
}

export function connectStepDescription(
  definition: Definition,
  t: (key: string, options?: Record<string, unknown>) => string,
) {
  return t(
    definition.oauth_scheme
      ? "Create a workspace-shared provider, then authorize {{provider}}."
      : definition.authentication.mode === "forbidden"
        ? "Point the console at the endpoint that serves your models."
        : credentialFieldFor(definition).description,
    { provider: definition.display_name },
  );
}

/** The model catalog, prefilled with the model hints and ordering. */
export function ModelProviderCatalog({
  definitions,
  onChoose,
}: {
  definitions: Definition[];
  onChoose: (type: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <ProviderCatalog
      definitions={definitions}
      featured={featured}
      hint={hint}
      note={t(modelCatalog.note)}
      onChoose={onChoose}
    />
  );
}

/** Catalog-first provider creation. */
export function AddProvider({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [generation, setGeneration] = useState(0);
  const definitions = useModelProviderDefinitions();
  return (
    <AddProviderCatalogDialog
      key={generation}
      definitions={definitions.data?.items}
      error={definitions.error}
      open={open}
      onOpenChange={(value) => {
        onOpenChange(value);
        if (value) setGeneration((current) => current + 1);
      }}
    />
  );
}

function AddProviderCatalogDialog({
  definitions,
  error,
  open,
  onOpenChange,
}: {
  definitions?: Definition[];
  error: unknown;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  const draft = useProviderDraft({
    definitions: definitions ?? [],
    initialType: "",
    close: () => onOpenChange(false),
  });
  return (
    <AddProviderDialog<Definition>
      trigger={null}
      definitions={definitions}
      error={error}
      open={open}
      onOpenChange={onOpenChange}
      description={t("Choose the service that hosts your models.")}
      featured={featured}
      hint={hint}
      note={t(modelCatalog.note)}
      onChoose={draft.chooseType}
      connectTitle={(definition) => connectStepTitle(definition, t)}
      connectDescription={(definition) => connectStepDescription(definition, t)}
    >
      {(definition, back) => (
        <ProviderConnectForm
          draft={draft}
          definition={definition}
          onBack={back}
        />
      )}
    </AddProviderDialog>
  );
}

/** Credential, name, and advanced settings for the chosen provider. */
export function ProviderConnectForm({
  draft,
  definition,
  onBack,
  backLabel,
  submitLabel,
}: {
  draft: ReturnType<typeof useProviderDraft>;
  definition: Definition;
  onBack?: () => void;
  backLabel?: string;
  submitLabel?: string;
}) {
  const { t } = useTranslation();
  const { type, save } = draft;
  const google = definition.oauth_scheme === "google-ai-plan";
  const keyLink = providerKeyLink(definition);
  const credential = draft.section.mode !== "forbidden" && (
    <SchemaFields
      secret={!google}
      autoFocus
      labelAction={keyLink && <ProviderKeyLink {...keyLink} />}
      schema={draft.section.schema}
      requireFields={
        !google || Object.values(draft.section.credential).some(Boolean)
      }
      value={draft.section.credential}
      onChange={draft.section.setCredential}
    />
  );
  const configuration = (
    <SchemaFields
      schema={ordinaryConfigurationSchema(definition.configuration_schema)}
      value={draft.configuration}
      onChange={draft.setConfiguration}
    />
  );
  if (draft.createdProvider)
    return (
      <CatalogStep backLabel={t("All providers")}>
        <ProviderAuthorization provider={draft.createdProvider} />
        <FormActions
          pending={false}
          dismiss
          cancelLabel={t("Done")}
          onCancel={draft.close}
        />
      </CatalogStep>
    );
  return (
    <CatalogStep backLabel={backLabel ?? t("All providers")} onBack={onBack}>
      <form
        className="grid gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <ProviderName value={draft.name} onChange={draft.setName} />
        {google && credential && (
          <FormSection
            title={t("Google OAuth client")}
            description={t(
              "Use a Google-approved OAuth client, or leave blank for the deployment default.",
            )}
          >
            {credential}
          </FormSection>
        )}
        {!definition.oauth_scheme && credential && (
          <FormSection title={t("Credentials")}>{credential}</FormSection>
        )}
        {google ? (
          <DisclosureSection
            title={t("Request headers")}
            open={draft.advancedOpen}
            onOpenChange={draft.setAdvancedOpen}
          >
            {configuration}
            <ProviderHeaders
              rows={draft.headers}
              onChange={draft.setHeaders}
              namePlaceholder="X-Custom-Header"
            />
          </DisclosureSection>
        ) : (
          <FormSection title={t("Configuration")}>
            {definition.oauth_scheme ? (
              <DisclosureSection
                title={t("Advanced settings")}
                open={draft.advancedOpen}
                onOpenChange={draft.setAdvancedOpen}
              >
                {configuration}
                {credential}
              </DisclosureSection>
            ) : (
              <>
                {configuration}
                <ProviderConnection
                  type={type}
                  schema={definition.configuration_schema}
                  configuration={draft.configuration}
                  onChange={draft.setConfiguration}
                  headers={draft.headers}
                  onHeadersChange={draft.setHeaders}
                  open={draft.advancedOpen}
                  onOpenChange={draft.setAdvancedOpen}
                  onBaseUrlChange={draft.changeBaseUrl}
                  onSuggestedApi={draft.setSuggestedApi}
                />
              </>
            )}
          </FormSection>
        )}
        <ErrorNotice error={save.error} />
        <FormActions
          pending={save.isPending}
          label={submitLabel ?? t("Add provider")}
          onCancel={draft.close}
        />
      </form>
    </CatalogStep>
  );
}
