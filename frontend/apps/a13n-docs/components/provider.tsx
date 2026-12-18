"use client";
import { RootProvider } from "fumadocs-ui/provider/next";
import { i18nProvider } from "fumadocs-ui/i18n";
import { useI18n } from "fumadocs-ui/contexts/i18n";
import type { ReactNode } from "react";
import { defaultLocale, isLocale, type Locale } from "@/lib/i18n";
import { translations } from "@/lib/ui-translations";
import SearchDialog from "./search";

export function useLocale(): Locale {
  const { locale } = useI18n();
  return locale && isLocale(locale) ? locale : defaultLocale;
}

export function Provider({
  children,
  locale,
}: {
  children: ReactNode;
  locale: Locale;
}) {
  return (
    <RootProvider
      i18n={{
        ...(locale !== defaultLocale ? i18nProvider(translations(locale)) : {}),
        locale,
      }}
      search={{ SearchDialog }}
    >
      {children}
    </RootProvider>
  );
}
