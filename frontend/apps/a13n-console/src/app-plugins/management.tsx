import { providerDiscoveryKey } from "../features/providers/discovery";
import {
  Button,
  ChoiceField,
  SettingsRow,
  SettingsSection,
  Switch,
} from "a13n-ui";
import { BUILTIN_THEMES, themeText } from "a13n-ui/themes";
import { PuzzlePieceIcon } from "@phosphor-icons/react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../auth/context";
import { useAccess } from "../layout/workspace";
import { data, rowTag } from "../shared/api";
import { Empty } from "../shared/collection";
import { ErrorNotice, ErrorPage, Loading } from "../shared/feedback";
import { catalogKey, useAppCatalog, useAppPlugins } from "./registry";

export function AppManagement() {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? "en";
  const { organization, organizationCan, workspaces } = useAccess();
  const client = useClient();
  const cache = useQueryClient();
  const catalog = useAppCatalog();
  const reloadButton = useRef<HTMLButtonElement>(null);
  const restoreReloadFocus = useRef(false);
  useEffect(() => {
    if (catalog.isFetching || !restoreReloadFocus.current) return;
    restoreReloadFocus.current = false;
    if (document.activeElement === document.body) reloadButton.current?.focus();
  }, [catalog.isFetching]);
  const { apps } = useAppPlugins();
  const update = useMutation({
    mutationFn: ({
      appId,
      enabled,
      etag,
    }: {
      appId: string;
      enabled: boolean;
      etag: string;
    }) =>
      client.http
        .PUT("/api/v1/organizations/{organization_id}/app-plugins/{app_id}", {
          params: {
            path: { organization_id: organization.id, app_id: appId },
            header: { "If-Match": etag },
          },
          body: { enabled },
        })
        .then(data),
    onSuccess: async (inventory) => {
      const queryKey = catalogKey(inventory.id);
      const discovery = { queryKey: providerDiscoveryKey(inventory.id) };
      const workspaceIds = new Set(workspaces.map((workspace) => workspace.id));
      const resources = {
        predicate: ({ queryKey }: { queryKey: readonly unknown[] }) =>
          typeof queryKey[0] === "string" &&
          (/^(model|environment|browser|web|connector|memory)-providers?$/.test(
            queryKey[0],
          ) ||
            [
              "browsers",
              "environments",
              "environment-templates",
              "environment-provider-options",
              "model-provider-models",
              "model-provider-authorization",
              "model-catalog-pricing",
            ].includes(queryKey[0])) &&
          queryKey.some(
            (part) => typeof part === "string" && workspaceIds.has(part),
          ),
      };
      await Promise.all([
        cache.cancelQueries({ queryKey, exact: true }),
        cache.cancelQueries(discovery),
        cache.cancelQueries(resources),
      ]);
      cache.setQueryData(queryKey, inventory);
      await Promise.all([
        cache.invalidateQueries(discovery),
        cache.invalidateQueries(resources),
      ]);
    },
  });
  const updateDefaultTheme = useMutation({
    mutationFn: ({
      defaultTheme,
      etag,
    }: {
      defaultTheme: string | null;
      etag: string;
    }) =>
      client.http
        .PATCH("/api/v1/organizations/{organization_id}/app-plugins", {
          params: {
            path: { organization_id: organization.id },
            header: { "If-Match": etag },
          },
          body: { default_theme: defaultTheme },
        })
        .then(data),
    onSuccess: async (inventory) => {
      const queryKey = catalogKey(inventory.id);
      await cache.cancelQueries({ queryKey, exact: true });
      cache.setQueryData(queryKey, inventory);
    },
  });

  if (catalog.isPending) return <Loading />;
  if (catalog.error && !catalog.data)
    return (
      <ErrorPage
        error={catalog.error}
        actions={
          <Button onClick={() => void catalog.refetch()}>
            {t("Try again")}
          </Button>
        }
      />
    );

  const inventory = catalog.data!;
  const busy = update.isPending || updateDefaultTheme.isPending;
  const mutationError = update.error ?? updateDefaultTheme.error;
  const themeOptions = [
    { value: "core", label: t("User preference (Follow system)") },
    { value: "system", label: t("Follow system") },
    ...BUILTIN_THEMES.map((entry) => ({
      value: entry.ref,
      label: themeText(entry.label, language),
    })),
    ...inventory.items.flatMap((app) =>
      app.enabled && app.frontend?.themes?.length
        ? app.frontend.themes.map((theme) => ({
            value: `${app.app_id}:${theme.id}`,
            label: `${themeText(theme.label, language)} (${app.name})`,
          }))
        : [],
    ),
  ];
  const currentDefaultTheme = inventory.default_theme ?? "core";
  if (!themeOptions.some((option) => option.value === currentDefaultTheme)) {
    themeOptions.push({
      value: currentDefaultTheme,
      label: t("{{app}} (unavailable)", { app: currentDefaultTheme }),
    });
  }

  return (
    <div className="space-y-6">
      <SettingsSection variant="outlined" title={t("Console appearance")}>
        <SettingsRow
          label={t("Default theme")}
          description={t(
            "Default Console theme for members of this organization who have not chosen a personal theme.",
          )}
        >
          <ChoiceField
            className="w-auto min-w-0"
            label={t("Default theme")}
            hideLabel
            disabled={!organizationCan("admin") || busy || !!mutationError}
            value={currentDefaultTheme}
            onValueChange={(value) =>
              updateDefaultTheme.mutate({
                defaultTheme: value === "core" ? null : value,
                etag: rowTag(inventory),
              })
            }
            options={themeOptions}
          />
        </SettingsRow>
      </SettingsSection>
      <ErrorNotice
        error={catalog.error ?? mutationError}
        description={t(
          catalog.error
            ? "Installed apps could not be reloaded. The last confirmed state is shown."
            : "The App change could not be confirmed. Reload installed apps before changing an App again.",
        )}
      />
      {(inventory.items.length > 0 || !!mutationError || !!catalog.error) && (
        <Button
          ref={reloadButton}
          variant="outline"
          loading={catalog.isFetching}
          disabled={catalog.isFetching || busy}
          onClick={async () => {
            restoreReloadFocus.current =
              document.activeElement === reloadButton.current;
            const fresh = await catalog.refetch();
            if (fresh.isSuccess) {
              update.reset();
              updateDefaultTheme.reset();
            }
          }}
        >
          {t("Reload installed apps")}
        </Button>
      )}
      {!inventory.items.length ? (
        <Empty
          icon={<PuzzlePieceIcon />}
          title={t("No apps installed")}
          description={t(
            "Install an App package and restart Service to make it available here.",
          )}
        />
      ) : (
        <>
          <p className="text-muted-foreground">
            {t(
              "Enable apps for everyone in this organization. New Runs use the updated selection; active Runs keep theirs.",
            )}
          </p>
          <SettingsSection variant="outlined">
            {inventory.items.map((app) => (
              <SettingsRow
                stackOnNarrow={false}
                key={app.app_id}
                controlId={`app-plugin-${app.app_id}`}
                label={app.name}
                description={
                  <span>
                    {app.distribution} · {app.version}
                    <br />
                    <span className="select-text">{app.app_id}</span>
                    {app.provider_types?.length > 0 && (
                      <span className="block select-text">
                        {app.provider_types
                          .map(({ kind, type }) => `${kind}:${type}`)
                          .join(", ")}
                      </span>
                    )}
                    {apps.find((loaded) => loaded.app.app_id === app.app_id)
                      ?.error && (
                      <span className="block text-destructive">
                        {t(
                          "Frontend unavailable. Check the installed package and reload Console.",
                        )}
                      </span>
                    )}
                  </span>
                }
              >
                <Switch
                  id={`app-plugin-${app.app_id}`}
                  aria-describedby={`app-plugin-${app.app_id}-description`}
                  aria-busy={
                    update.isPending && update.variables?.appId === app.app_id
                  }
                  checked={app.enabled}
                  disabled={
                    !organizationCan("admin") || busy || !!mutationError
                  }
                  onCheckedChange={(enabled) =>
                    update.mutate({
                      appId: app.app_id,
                      enabled,
                      etag: rowTag(inventory),
                    })
                  }
                />
              </SettingsRow>
            ))}
          </SettingsSection>
        </>
      )}
    </div>
  );
}
