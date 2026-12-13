import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, FormField, Input, SettingsRow } from "a13n-ui";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ErrorNotice, StatePill } from "../../shared/feedback";
import { FormActions, FormSection } from "../../shared/forms";
import { providerApi, type ProviderApiKind } from "./api";
import { CredentialsPill, type CredentialState } from "./credentials-pill";
import { ProviderFacts } from "./provider-facts";
import styles from "./providers.module.css";

/**
 * One anatomy for every provider editor: identity, configuration and credentials,
 * optional advanced settings, then the footer.
 */
export function ProviderEditor({
  onSubmit,
  children,
}: {
  onSubmit: (event: React.FormEvent) => void;
  children: ReactNode;
}) {
  return (
    <form className={styles.editor} onSubmit={onSubmit}>
      {children}
    </form>
  );
}

/** The body of an editor that stops accepting input while it saves. */
export function ProviderEditorFields({
  disabled = false,
  children,
}: {
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <fieldset disabled={disabled} className={styles.editorFields}>
      {children}
    </fieldset>
  );
}

export function ProviderName({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <FormSection title={t("Basic information")}>
      <FormField className="min-w-0 w-full" label={t("Name")}>
        <Input
          required
          maxLength={128}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      </FormField>
    </FormSection>
  );
}

/** Provider settings share one outlined group. */
export function ProviderGroup({
  children,
  title = "Configuration",
}: {
  children: ReactNode;
  title?: string;
}) {
  const { t } = useTranslation();
  return (
    <FormSection title={title ? t(title) : undefined}>{children}</FormSection>
  );
}

export function ProviderAppDisabledNotice() {
  const { t } = useTranslation();
  return (
    <p className="text-sm text-muted-foreground" role="status">
      {t(
        "The App Plugin for this provider is disabled. New use and editing are unavailable.",
      )}
    </p>
  );
}

/** The same group, stated rather than edited. */
export function ProviderReadOnly({
  enabled,
  credentials,
  configuration = {},
  schema,
  only,
  unavailable,
  disable,
  onClose,
}: {
  enabled: boolean;
  credentials: CredentialState;
  configuration?: Record<string, unknown>;
  schema?: Record<string, unknown> | null;
  only?: readonly string[];
  unavailable?: "app_disabled" | "unavailable";
  disable?: { kind: ProviderApiKind; id: string; etag?: string };
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace, can } = useWorkspace();
  const cache = useQueryClient();
  const downgrade = useMutation({
    mutationFn: async () => {
      if (!disable || !can("write")) return;
      return providerApi(client, workspace.id, disable.kind).updateProvider(
        disable.id,
        disable.etag,
        { enabled: false },
      );
    },
    onSuccess: () => {
      if (disable) {
        void cache.invalidateQueries({
          queryKey: [`${disable.kind}-providers`],
        });
        void cache.invalidateQueries({
          queryKey: [`${disable.kind}-provider`],
        });
      }
      onClose();
    },
  });
  return (
    <div className={styles.editor}>
      {unavailable === "app_disabled" && <ProviderAppDisabledNotice />}
      {unavailable === "unavailable" && (
        <p className="text-sm text-muted-foreground" role="status">
          {t("Provider unavailable")}
        </p>
      )}
      <ProviderGroup>
        <ProviderFacts
          configuration={configuration}
          schema={schema}
          only={only}
        />
        <SettingsRow stackOnNarrow={false} label={t("Status")}>
          <StatePill state={enabled ? "enabled" : "disabled"} />
        </SettingsRow>
        <SettingsRow stackOnNarrow={false} label={t("Credentials")}>
          <CredentialsPill state={credentials} />
        </SettingsRow>
      </ProviderGroup>
      <ErrorNotice error={downgrade.error} />
      <FormActions
        dismiss
        pending={downgrade.isPending}
        onCancel={onClose}
        beforeCancel={
          enabled &&
          disable &&
          can("write") && (
            <Button
              type="button"
              variant="outline"
              loading={downgrade.isPending}
              onClick={() => downgrade.mutate()}
            >
              {t("Disable")}
            </Button>
          )
        }
      />
    </div>
  );
}
