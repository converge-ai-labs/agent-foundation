import { useQuery } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import type { TFunction } from "i18next";
import { useTranslation } from "../i18n";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";

export type AcpPreset = Schema<"AcpPresetView">;

export function useAcpPresets(enabled: boolean) {
  const { client } = useTransport();
  return useQuery({
    queryKey: ["acp-presets"],
    enabled,
    queryFn: ({ signal }) =>
      result(client.GET("/api/acp-agents/presets", { signal })),
  });
}

export function acpAvailabilityLabel(preset: AcpPreset, t: TFunction) {
  switch (preset.availability) {
    case "installed":
      return t("Installed");
    case "npx_fallback":
      return t("Can run with npx");
    case "missing":
      return t("Install required");
    default:
      return t("Enter a command");
  }
}

export function AcpInstallHint({ preset }: { preset: AcpPreset }) {
  const { t } = useTranslation();
  return (
    <>
      {preset.install_url && (
        <a href={preset.install_url} target="_blank" rel="noreferrer">
          {t("Installation instructions")}
        </a>
      )}
      {preset.install_command && (
        <span className="mt-1 flex flex-wrap items-center gap-2">
          <code className="break-all">{preset.install_command}</code>
          <Button
            variant="ghost"
            size="sm"
            onClick={() =>
              void navigator.clipboard.writeText(preset.install_command!)
            }
          >
            {t("Copy install command")}
          </Button>
        </span>
      )}
    </>
  );
}
