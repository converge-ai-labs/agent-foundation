import { Button, ChoiceField, ModalFrame } from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useWorkspace } from "../../layout/workspace";
import type { Schema } from "../../shared/api";
import { ErrorNotice, InlineLoading } from "../../shared/feedback";
import type { useCloudflareDeployments } from "../providers/cloudflare-deployments";
import { EnvironmentProviders } from "./providers";
import {
  PageActionsTarget,
  PageActionClaimed,
  PageEmptyAction,
} from "../../shared/page/page-actions";
import styles from "./environments.module.css";
import { cloudflareProvisioningStep } from "./template-selection";

/** Manage providers without discarding the surrounding template draft. */
export function TemplateConnection({
  definition,
  cloudflare,
  providers,
  pending,
  value,
  onChange,
}: {
  definition: Schema["ProviderType"];
  cloudflare?: ReturnType<typeof useCloudflareDeployments>["query"];
  providers?: readonly Schema["Provider"][];
  pending: boolean;
  value: string;
  onChange: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { can } = useWorkspace();
  const admin = can("admin");
  const [managing, setManaging] = useState(false);
  const matching = (providers ?? []).filter(
    (item) => item.type === definition.type,
  );
  const choices = matching.filter((item) => item.enabled);
  const existing = admin ? (cloudflare?.data?.items ?? []) : [];
  const canDeploy = admin && cloudflare?.data?.available === true;
  const showManage =
    !cloudflare ||
    matching.length > 0 ||
    existing.length > 0 ||
    (canDeploy && !cloudflare?.isError);

  function emptyConnection() {
    if (!cloudflare)
      return t(
        "No enabled provider for this runtime yet. Open Manage providers to add one; your template draft stays here.",
      );
    if (!admin)
      return t(
        "Only workspace administrators can deploy Cloudflare Containers in Settings → Providers.",
      );
    if (!canDeploy)
      return t(
        "Automatic Cloudflare Containers deployment is disabled on this Service. Open Manage providers to review existing providers or deployments.",
      );
    switch (cloudflareProvisioningStep(existing, matching.length > 0)) {
      case "deploying":
        return t(
          "A Cloudflare Containers deployment is in progress. Open Manage providers to view its progress.",
        );
      case "needs_attention":
        return t(
          "A Cloudflare Containers deployment needs attention. Open Manage providers to review and retry it.",
        );
      case "retiring":
        return t(
          "A Cloudflare Containers deployment is being removed. Open Manage providers to view its progress.",
        );
      case "review_providers":
        return t(
          "No enabled Cloudflare Containers provider. Open Manage providers to review existing providers.",
        );
      case "deploy":
        return t(
          "Open Manage providers to deploy Cloudflare Containers with your Cloudflare Account ID and API token.",
        );
    }
  }
  return (
    <div className={styles.connectionBlock}>
      <div className={styles.connectionRow}>
        {pending ? (
          <InlineLoading width="12rem" />
        ) : choices.length ? (
          <ChoiceField
            label={t("Provider")}
            placeholder={t("Select a provider")}
            value={
              choices.some((item) => item.id === value) ? value : undefined
            }
            onValueChange={onChange}
            options={choices.map((item) => ({
              value: item.id,
              label: item.name,
            }))}
          />
        ) : !providers ? null : admin && cloudflare?.error ? (
          <ErrorNotice
            error={cloudflare.error}
            retry={() => void cloudflare.refetch()}
          />
        ) : admin && cloudflare?.isPending ? (
          <InlineLoading width="12rem" />
        ) : (
          <p className={styles.panelNote}>{emptyConnection()}</p>
        )}
        {(showManage || managing) && (
          <ModalFrame
            open={managing}
            onOpenChange={setManaging}
            trigger={
              <Button type="button" variant="outline">
                {t("Manage providers")}
              </Button>
            }
            title={t("Manage providers")}
            description={
              cloudflare
                ? t("Your template draft stays here.")
                : t(
                    "View and edit providers, or delete unused ones. Your template draft stays here.",
                  )
            }
            closeLabel={t("Close")}
            size="lg"
          >
            {managing && (
              <PageActionsTarget value={null}>
                <PageActionClaimed value={false}>
                  <PageEmptyAction value={null}>
                    <EnvironmentProviders embedded />
                  </PageEmptyAction>
                </PageActionClaimed>
              </PageActionsTarget>
            )}
          </ModalFrame>
        )}
      </div>
    </div>
  );
}
