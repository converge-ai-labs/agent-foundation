import { EnvironmentRuntimeCatalog } from "./runtime-catalog";
import { useTranslation } from "react-i18next";
import { KindProviders, providerStyles, useProviderTypes } from "../providers";

export function useEnvironmentTypes(enabled = true) {
  return useProviderTypes("environment", enabled);
}

export function EnvironmentProviders({
  embedded = false,
}: {
  embedded?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <KindProviders
      kind="environment"
      embeddedTitle={embedded ? t("Environment providers") : undefined}
      renderCatalog={(definitions, onChoose) => (
        <EnvironmentRuntimeCatalog
          searchable
          definitions={definitions}
          onChoose={onChoose}
        />
      )}
      addDescription="Choose where your environments run."
      testDescription="Reads from the provider without creating or starting anything."
      notice={
        <p className={providerStyles.notice}>
          {t(
            "Local directories run on the worker. Docker uses the administrator’s engine and network settings. Cloud providers run in their own accounts, including Cloudflare Containers.",
          )}
        </p>
      }
    />
  );
}
