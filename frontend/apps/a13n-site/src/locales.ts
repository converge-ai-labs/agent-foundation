export const locales = [
  "en",
  "zh-CN",
  "ja",
  "ko",
  "es",
  "pt-BR",
  "de",
  "fr",
] as const;
export type Locale = (typeof locales)[number];

export const localeInfo = {
  en: {
    name: "English",
    short: "EN",
    label: "Language",
    hreflang: "en",
    og: "en_US",
  },
  "zh-CN": {
    name: "简体中文",
    short: "中文",
    label: "语言",
    hreflang: "zh-Hans",
    og: "zh_CN",
  },
  ja: {
    name: "日本語",
    short: "日本語",
    label: "言語",
    hreflang: "ja",
    og: "ja_JP",
  },
  ko: {
    name: "한국어",
    short: "한국어",
    label: "언어",
    hreflang: "ko",
    og: "ko_KR",
  },
  es: {
    name: "Español",
    short: "ES",
    label: "Idioma",
    hreflang: "es",
    og: "es_ES",
  },
  "pt-BR": {
    name: "Português (Brasil)",
    short: "PT-BR",
    label: "Idioma",
    hreflang: "pt-BR",
    og: "pt_BR",
  },
  de: {
    name: "Deutsch",
    short: "DE",
    label: "Sprache",
    hreflang: "de",
    og: "de_DE",
  },
  fr: {
    name: "Français",
    short: "FR",
    label: "Langue",
    hreflang: "fr",
    og: "fr_FR",
  },
} satisfies Record<
  Locale,
  { name: string; short: string; label: string; hreflang: string; og: string }
>;

export const matchingLocale = (tag: string) =>
  locales.find((locale) => locale.toLowerCase() === tag.toLowerCase());

export const homePath = (locale: Locale) =>
  locale === "en" ? "/" : `/${locale}/`;
export const docsPath = (locale: Locale) =>
  locale === "zh-CN" ? "/docs/zh-CN/" : "/docs/";
