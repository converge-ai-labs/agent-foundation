import { createInstance, type i18n as I18nextInstance } from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./locales/en.json";
import hi from "./locales/hi.json";
import zhCN from "./locales/zh-CN.json";
import { readLanguage } from "./preferences";
export { useTranslation } from "react-i18next";

export const i18n: I18nextInstance = createInstance();
void i18n.use(initReactI18next).init({
  initImmediate: false,
  lng: readLanguage(),
  fallbackLng: "en",
  supportedLngs: ["en", "zh-CN", "hi"],
  keySeparator: false,
  nsSeparator: false,
  resources: {
    en: { translation: en },
    "zh-CN": { translation: zhCN },
    hi: { translation: hi },
  },
  interpolation: { escapeValue: false },
});

const enCatalog: Record<string, string> = en;
const catalogs: Record<string, Record<string, string>> = {
  en: enCatalog,
  "zh-CN": zhCN,
  hi,
};
const hasOwn = Object.prototype.hasOwnProperty;

function fastLookup(language: string | undefined, key: string): string | null {
  const table =
    language && hasOwn.call(catalogs, language)
      ? catalogs[language]
      : enCatalog;
  if (hasOwn.call(table, key)) {
    const value = table[key];
    return value.includes("{{") ? null : value;
  }
  if (table !== enCatalog && hasOwn.call(enCatalog, key)) {
    const value = enCatalog[key];
    return value.includes("{{") ? null : value;
  }
  return key.includes("{{") ? null : key;
}

const rawT = i18n.t.bind(i18n) as unknown as (...args: unknown[]) => unknown;
i18n.t = ((key: unknown, ...rest: unknown[]) => {
  if (rest.length === 0 && typeof key === "string") {
    const hit = fastLookup(i18n.language, key);
    if (hit !== null) return hit;
  }
  return rawT(key, ...rest);
}) as unknown as typeof i18n.t;

const rawGetFixedT = i18n.getFixedT.bind(i18n);
i18n.getFixedT = ((
  lng: string | readonly string[] | null,
  ns?: string | readonly string[] | null,
  keyPrefix?: string,
) => {
  const fixed = rawGetFixedT(lng as never, ns as never, keyPrefix as never);
  const defaultNs =
    !ns ||
    ns === "translation" ||
    (Array.isArray(ns) && ns.length === 1 && ns[0] === "translation");
  if (keyPrefix || !defaultNs) return fixed;
  const fixedLng = typeof lng === "string" ? lng : undefined;
  const callFixed = fixed as unknown as (...args: unknown[]) => unknown;
  return ((key: unknown, ...rest: unknown[]) => {
    if (rest.length === 0 && typeof key === "string") {
      const hit = fastLookup(fixedLng ?? i18n.language, key);
      if (hit !== null) return hit;
    }
    return callFixed(key, ...rest);
  }) as unknown as typeof fixed;
}) as typeof i18n.getFixedT;
