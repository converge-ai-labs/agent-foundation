import { defineTranslations } from "fumadocs-core/i18n";
import { openapiTranslations } from "fumadocs-openapi/i18n";
import { uiTranslations } from "fumadocs-ui/i18n";
import type { Locale } from "./i18n";
import de from "./locales/ui.de.json" with { type: "json" };
import es from "./locales/ui.es.json" with { type: "json" };
import fr from "./locales/ui.fr.json" with { type: "json" };
import ja from "./locales/ui.ja.json" with { type: "json" };
import ko from "./locales/ui.ko.json" with { type: "json" };
import ptBR from "./locales/ui.pt-BR.json" with { type: "json" };
import zhCN from "./locales/ui.zh-CN.json" with { type: "json" };

export const catalogs = { de, es, fr, ja, ko, "pt-BR": ptBR, "zh-CN": zhCN };

// The docs site adds these two labels to the 160 upstream keys.
const docsLabels = { keys: ["Docs", "English API reference"] as const };
export function docsLabel(
  locale: Locale,
  key: (typeof docsLabels.keys)[number],
) {
  return locale === "en" ? key : catalogs[locale][key];
}

export function translations(locale: Exclude<Locale, "en">) {
  return defineTranslations()
    .extend(uiTranslations())
    .extend(openapiTranslations())
    .add(catalogs[locale]);
}
