import { i18n } from "../i18n";

const translatedDocs = new Set([
  "zh-CN",
  "ja",
  "ko",
  "es",
  "pt-BR",
  "de",
  "fr",
]);

export function docsUrl(path: string, language = i18n.language) {
  const prefix = translatedDocs.has(language) ? `${language}/` : "";
  return `https://a13n.dev/docs/${prefix}${path}`;
}
