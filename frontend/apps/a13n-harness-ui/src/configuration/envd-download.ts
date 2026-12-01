import { formatBytes } from "a13n-ui";
import type { TFunction } from "i18next";

export function envdDownloadLabel(
  state: { downloaded_bytes?: number | null; total_bytes?: number | null },
  t: TFunction,
  locale?: string,
) {
  const downloaded = formatBytes(state.downloaded_bytes ?? 0, locale);
  return state.total_bytes == null
    ? t("Downloading envd… {{downloaded}}", { downloaded })
    : t("Downloading envd… {{downloaded}} / {{total}}", {
        downloaded,
        total: formatBytes(state.total_bytes, locale),
      });
}
