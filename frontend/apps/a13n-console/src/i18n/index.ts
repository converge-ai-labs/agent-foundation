import { createInstance, type i18n as I18n } from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./locales/en.json";
import { catalogBackend } from "./backend";
import { fallbackLanguage, supportedLanguages } from "./locales";

import { readLanguage } from "./preferences";

export const i18n: I18n = createInstance();

await i18n
  .use(catalogBackend)
  .use(initReactI18next)
  .init({
    lng: readLanguage(),
    fallbackLng: fallbackLanguage,
    partialBundledLanguages: true,
    load: "currentOnly",
    keySeparator: false,
    supportedLngs: supportedLanguages,
    resources: {
      en: { translation: en },
    },
    interpolation: { escapeValue: false },
  });
