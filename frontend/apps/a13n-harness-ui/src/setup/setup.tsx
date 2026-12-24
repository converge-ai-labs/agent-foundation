import { useTranslation } from "../i18n";
import { SettingsRow, SettingsSection } from "../shell/settings";
import { Link, useSearchParams } from "react-router";
import { Button } from "a13n-ui";
import { useSetup, useSources, useSelectors } from "../transport/context";
import { ErrorNotice, PageHeader } from "../shell/ui";
import { SetupWizard } from "./wizard";
import { readWizardDraft } from "./wizard-state";
import styles from "../shell/workbench.module.css";

export function SetupPage() {
  const { t } = useTranslation();
  const setup = useSetup();
  const [search] = useSearchParams();
  const guided = search.get("wizard") === "1";
  if (setup.isPending)
    return <p role="status">{t("Discovering configuration…")}</p>;
  if (setup.error)
    return (
      <ErrorNotice error={setup.error} retry={() => void setup.refetch()} />
    );
  if (
    setup.data?.defaults &&
    setup.data.draft_scope &&
    (setup.data.fresh ||
      guided ||
      readWizardDraft(setup.data.draft_scope)?.pending)
  )
    return (
      <SetupWizard
        key={setup.data.draft_scope}
        status={setup.data}
        returnTo={
          guided && !setup.data.fresh
            ? search.get("from") === "agents"
              ? "/settings/agents"
              : "/setup"
            : undefined
        }
      />
    );
  const status = setup.data;
  const defaultAgent =
    status?.agents[status.default_agent ?? ""] || status?.default_agent;
  return (
    <>
      <PageHeader
        title={t("Setup & readiness")}
        description={t("Check what you need to start chatting.")}
        actions={
          <Button render={<Link to="/" />}>{t("Open workspace")}</Button>
        }
      />
      {status?.diagnostic && (
        <div role="alert" className={styles.notice}>
          {status.diagnostic}
        </div>
      )}
      <SettingsSection variant="grouped" title={t("Configuration")}>
        <SettingsRow
          label={t("Default agent")}
          description={
            status?.needed
              ? t(
                  "Setup is incomplete. Choose a default agent or fix its configuration.",
                )
              : (defaultAgent ?? t("Not selected"))
          }
        >
          <Button
            variant="outline"
            size="sm"
            render={<Link to="/settings/defaults" />}
          >
            {t("Review defaults")}
          </Button>
        </SettingsRow>
        <SettingsRow
          label={t("Guided setup")}
          description={t("Add a subscription, API key, or local CLI agent.")}
        >
          <Button
            variant="outline"
            size="sm"
            render={<Link to="/setup?wizard=1" />}
          >
            {t("Add connection")}
          </Button>
        </SettingsRow>
        <SettingsRow
          label={t("Agent connections")}
          description={t("Review the default agent’s model and account.")}
        >
          <FixConnection agentId={status?.default_agent} />
        </SettingsRow>
        <SettingsRow
          label={t("Configuration files")}
          description={t("Edit the configuration files behind these settings.")}
        >
          <Button
            variant="outline"
            size="sm"
            render={<Link to="/settings/resources" />}
          >
            {t("Open configuration")}
          </Button>
        </SettingsRow>
      </SettingsSection>
      <SettingsSection variant="grouped" title={t("Model accounts")}>
        <SettingsRow
          label={t("Accounts & API keys")}
          description={t(
            "Accounts are shared on this server. Being signed in doesn't guarantee model access.",
          )}
        >
          <Button
            variant="outline"
            size="sm"
            render={<Link to="/settings/accounts" />}
          >
            {t("Manage accounts")}
          </Button>
        </SettingsRow>
      </SettingsSection>
      <SettingsSection variant="grouped" title={t("Execution environment")}>
        <SettingsRow
          label={t("Local runtime")}
          description={
            status?.environment_profile === "environment-native"
              ? t(
                  "Full Control runs as your host account. It is not a sandbox.",
                )
              : status?.environment_profile
          }
        >
          <Button
            variant="outline"
            size="sm"
            render={<Link to="/settings/environments?tab=runtime" />}
          >
            {t("Open local runtime")}
          </Button>
        </SettingsRow>
        <SettingsRow
          label={t("Execution defaults")}
          description={t("The environment new chats start in.")}
        >
          <Button
            variant="outline"
            size="sm"
            render={<Link to="/settings/defaults" />}
          >
            {t("Review execution")}
          </Button>
        </SettingsRow>
      </SettingsSection>
    </>
  );
}

function FixConnection({ agentId }: { agentId?: string | null }) {
  const { t } = useTranslation();
  const selectors = useSelectors();
  const sources = useSources();
  const agent = selectors.data?.agents.find(
    (item) => item.agent_id === agentId,
  );
  const target =
    sources.data?.sources.find(
      (item) =>
        item.resource_kind === "model" &&
        agent?.model_id &&
        item.resource_ids.includes(agent.model_id),
    ) ??
    sources.data?.sources.find(
      (item) =>
        ["agent", "acp_agent"].includes(item.resource_kind) &&
        agent &&
        item.resource_ids.includes(agent.agent_id),
    );
  const fixPath = target
    ? `/settings/source?path=${encodeURIComponent(target.relative_path)}`
    : agentId
      ? "/settings/models"
      : "/settings/defaults";
  return (
    <Button variant="outline" size="sm" render={<Link to={fixPath} />}>
      {t("Fix connection")}
    </Button>
  );
}
