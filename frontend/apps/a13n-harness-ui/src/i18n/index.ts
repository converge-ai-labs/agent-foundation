import { createInstance, type i18n as I18nextInstance } from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./locales/en.json";
import { catalogBackend } from "./backend";
import { fallbackLanguage, supportedLanguages } from "./locales";
import { readLanguage } from "./preferences";
export { useTranslation } from "react-i18next";

export const i18n: I18nextInstance = createInstance();
void i18n
  .use(catalogBackend)
  .use(initReactI18next)
  .init({
    initImmediate: false,
    lng: fallbackLanguage,
    fallbackLng: fallbackLanguage,
    partialBundledLanguages: true,
    load: "currentOnly",
    supportedLngs: supportedLanguages,
    keySeparator: false,
    nsSeparator: false,
    resources: {
      en: { translation: en },
    },
    interpolation: { escapeValue: false },
  });

export async function initI18n(): Promise<void> {
  await i18n.changeLanguage(readLanguage());
}
