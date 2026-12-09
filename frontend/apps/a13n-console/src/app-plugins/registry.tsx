import { useQuery } from "@tanstack/react-query";
import { useContext, useEffect, useState, type ReactNode } from "react";
import { getI18n } from "react-i18next";
import type { ThemeEntry } from "a13n-ui/themes";
import { useClient } from "../auth/context";
import { useRegisterPluginThemes } from "../layout/appearance";
import { useAccess } from "../layout/workspace";
import { data } from "../shared/api";
import { Registry } from "./context";
import {
  validateContribution,
  type AppContribution,
  type InstalledApp,
  type LoadedApp,
} from "./types";

export const catalogKey = (organizationId: string) =>
  ["app-plugins", organizationId] as const;

export function useAppCatalog() {
  const client = useClient();
  const { organization } = useAccess();
  return useQuery({
    queryKey: catalogKey(organization.id),
    queryFn: ({ signal }) =>
      client.http
        .GET("/api/v1/organizations/{organization_id}/app-plugins", {
          params: { path: { organization_id: organization.id } },
          signal,
        })
        .then(data),
  });
}

function checkedPluginAsset(app: InstalledApp, url: string): string | null {
  const prefix = `/api/v1/app-plugins/${app.app_id}/assets/${encodeURIComponent(app.version)}/`;
  try {
    const parsed = new URL(url, window.location.origin);
    if (
      parsed.origin !== window.location.origin ||
      !parsed.pathname.startsWith(prefix)
    ) {
      return null;
    }
    return `${parsed.pathname}${parsed.search}`;
  } catch {
    return null;
  }
}

export function collectPluginThemes(
  items: readonly InstalledApp[],
): ThemeEntry[] {
  const list: ThemeEntry[] = [];
  for (const app of items) {
    if (!app.enabled || !app.frontend?.themes?.length) continue;
    for (const theme of app.frontend.themes) {
      const stylesheetUrl = checkedPluginAsset(app, theme.stylesheet_url);
      if (!stylesheetUrl) continue;
      const logoUrl = theme.logo_url
        ? checkedPluginAsset(app, theme.logo_url)
        : undefined;
      if (theme.logo_url && !logoUrl) continue;
      const faviconUrl = theme.favicon_url
        ? checkedPluginAsset(app, theme.favicon_url)
        : undefined;
      if (theme.favicon_url && !faviconUrl) continue;
      list.push({
        ref: `${app.app_id}:${theme.id}`,
        appId: app.app_id,
        appName: app.name,
        id: theme.id,
        label: theme.label,
        description: theme.description ?? undefined,
        appearance: theme.appearance ?? "both",
        preview: theme.preview ?? [],
        stylesheetUrl,
        title: theme.title ?? undefined,
        logoUrl: logoUrl ?? undefined,
        faviconUrl: faviconUrl ?? undefined,
      });
    }
  }
  return list;
}

export async function loadApp(
  app: InstalledApp,
  styles: HTMLLinkElement[],
): Promise<LoadedApp> {
  try {
    const frontend = app.frontend!;
    if (frontend.bridge !== 1)
      throw new Error(
        getI18n().t("This App requires an unsupported Console bridge."),
      );
    if (!frontend.entry) {
      return { app };
    }
    await Promise.all(
      frontend.styles.map(
        (href) =>
          new Promise<void>((resolve, reject) => {
            const link = document.createElement("link");
            link.rel = "stylesheet";
            link.href = href;
            link.onload = () => resolve();
            link.onerror = () =>
              reject(
                new Error(
                  getI18n().t("Could not load App stylesheet: {{href}}", {
                    href,
                  }),
                ),
              );
            styles.push(link);
            document.head.append(link);
          }),
      ),
    );
    const module = (await import(/* @vite-ignore */ frontend.entry)) as {
      default: AppContribution;
    };
    return { app, contribution: validateContribution(module.default) };
  } catch (error) {
    return {
      app,
      error: error instanceof Error ? error : new Error(String(error)),
    };
  }
}

export function AppPluginsProvider({ children }: { children: ReactNode }) {
  const { organization } = useAccess();
  const setPluginThemes = useRegisterPluginThemes();
  const catalog = useAppCatalog();
  const [loaded, setLoaded] = useState<{
    inventory: typeof catalog.data;
    apps: LoadedApp[];
  }>();

  useEffect(() => {
    const inventory = catalog.data;
    if (!inventory) return;
    let active = true;
    const styles: HTMLLinkElement[] = [];
    const jsApps = inventory.items.filter(
      (app) => app.enabled && app.frontend?.entry,
    );
    void Promise.all(jsApps.map((app) => loadApp(app, styles))).then((apps) => {
      if (active) setLoaded({ inventory, apps });
    });
    return () => {
      active = false;
      styles.forEach((link) => link.remove());
    };
  }, [catalog.data, organization.id]);

  useEffect(() => {
    if (!setPluginThemes) return;
    const inventory = catalog.data;
    if (!inventory) {
      setPluginThemes([], null);
      return;
    }
    setPluginThemes(
      collectPluginThemes(inventory.items),
      inventory.default_theme ?? null,
    );
  }, [catalog.data, organization.id, setPluginThemes]);

  useEffect(
    () => () => {
      setPluginThemes?.([], null);
    },
    [setPluginThemes],
  );

  // Never expose a previous organization's contributions while its replacement loads.
  const current = loaded?.inventory === catalog.data;
  return (
    <Registry.Provider
      value={{
        apps: current ? (loaded?.apps ?? []) : [],
        catalog: catalog.data?.items ?? [],
        pending: catalog.isPending || (!!catalog.data && !current),
        error: catalog.data ? null : catalog.error,
      }}
    >
      {children}
    </Registry.Provider>
  );
}

export function useAppPlugins() {
  return useContext(Registry);
}
