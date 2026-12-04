import { useId, useState } from "react";
import { Textarea } from "a13n-ui";
import { readDocument, updateDocument } from "../configuration/documents";
import { useTranslation } from "../i18n";
import { SettingsSection } from "../shell/settings";
import { ErrorNotice } from "../shell/ui";
import type { Schema } from "../transport/client";
import { useProjects } from "../transport/context";
import { useAppRegistry } from "./registry";
import {
  AgentPicker,
  ModelPicker,
  useAgents,
  useModels,
} from "./resource-pickers";
import styles from "./settings.module.css";

type SourceProps = { source: string; onChange(source: string): void };

function ModelProfileFields({
  app,
  source,
  onChange,
}: SourceProps & { app: Schema<"AppInventoryEntry"> }) {
  const { t } = useTranslation();
  const instructionsId = useId();
  const agents = useAgents();
  const models = useModels();
  const projects = useProjects();
  const document = readDocument(source);
  const path = ["app_plugins", "apps", app.app_id];
  const get = (key: string) => document?.getIn([...path, key]);
  const set = (key: string, value: string | null) =>
    onChange(updateDocument(source, [...path, key], value || undefined));
  const agentId = String(get("agent") ?? "");
  const modelId = String(get("model") ?? "");
  const instructions = String(get("instructions") ?? "");
  const [expanded, setExpanded] = useState(!!instructions);
  const agent = agents.data?.find(({ agent_id }) => agent_id === agentId);
  const workspaceProject = projects.data?.find(
    ({ project_id }) => project_id === document?.getIn(["defaults", "project"]),
  );
  const workspaceAgentId =
    workspaceProject?.defaults?.agent ?? document?.getIn(["defaults", "agent"]);
  const workspaceAgent = agents.data?.find(
    ({ agent_id }) => agent_id === workspaceAgentId,
  );
  const inheritedModel = models.data?.find(
    ({ model_id }) =>
      model_id === (agent?.model_id ?? workspaceAgent?.model_id),
  );

  return (
    <SettingsSection
      variant="grouped"
      title={
        app.model_profile?.label ??
        t("{{app}} model profile", { app: app.name })
      }
    >
      {app.model_profile?.description && (
        <p className={styles.profileNote}>{app.model_profile.description}</p>
      )}
      <AgentPicker
        row
        value={agentId || null}
        onValueChange={(value) => set("agent", value)}
        description={t("Use an Agent for its tools and execution settings.")}
      />
      <ModelPicker
        row
        value={modelId || null}
        onValueChange={(value) => set("model", value)}
        inheritLabel={
          agent?.model_id
            ? t("From {{agent}}", { agent: agent.name })
            : t("Workspace default")
        }
        inheritedModel={inheritedModel}
        description={
          inheritedModel && !modelId ? inheritedModel.name : undefined
        }
      />
      <details
        className={styles.instructions}
        open={expanded}
        onToggle={(event) => setExpanded(event.currentTarget.open)}
      >
        <summary>{t("Custom instructions")}</summary>
        <p id={`${instructionsId}-hint`}>
          {t(
            "Appends to the App's default instructions and applies to the next run.",
          )}
        </p>
        <Textarea
          aria-label={t("Custom instructions")}
          aria-describedby={`${instructionsId}-hint`}
          rows={3}
          value={instructions}
          onChange={(event) => set("instructions", event.target.value)}
        />
      </details>
      <ErrorNotice
        error={agents.error ?? models.error}
        retry={() => void models.refetch()}
      />
    </SettingsSection>
  );
}

export function AppModelProfiles(props: SourceProps) {
  const { inventory } = useAppRegistry();
  return inventory?.apps
    .filter((app) => app.model_profile)
    .map((app) => <ModelProfileFields key={app.app_id} app={app} {...props} />);
}
