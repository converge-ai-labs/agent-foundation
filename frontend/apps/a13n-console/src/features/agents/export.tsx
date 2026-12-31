import { DownloadSimpleIcon } from "@phosphor-icons/react";
import { Button, ModalFrame, SegmentedControl } from "a13n-ui";
import { useState, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import type { Schema } from "../../shared/api";
import { CopyButton } from "../../shared/identity";
import { downloadBlob } from "../../shared/download";
import { ErrorToast } from "../../shared/feedback";
import { ModelKeyLabel } from "../models/model-icon";
import { agentFile, serializeAgentFile, type AgentFile } from "./transfer";
import type { AgentConfig } from "./configuration";
import styles from "./agents.module.css";

export function AgentFilePreview({ file }: { file: AgentFile }) {
  const { t } = useTranslation();
  const [view, setView] = useState("rendered");
  const yaml = serializeAgentFile(file);
  return (
    <div className={styles.preview}>
      <div className={styles.previewToolbar}>
        <SegmentedControl
          label={t("Agent config")}
          value={view}
          onValueChange={setView}
          options={[
            { value: "rendered", label: t("Rendered") },
            { value: "raw", label: t("Raw") },
          ]}
        />
        <CopyButton value={yaml} copyLabel={t("Copy YAML")} />
      </div>
      {view === "rendered" ? (
        <div className={styles.previewBody}>
          <div className={styles.previewIdentity}>
            <h3>{file.name}</h3>
            {file.description && <p>{file.description}</p>}
          </div>
          <dl className={styles.previewFacts}>
            <div>
              <dt>{t("Model")}</dt>
              <dd>
                <ModelKeyLabel
                  modelKey={file.config.model}
                  size={16}
                  className={styles.modelName}
                />
              </dd>
            </div>
            <div>
              <dt>{t("Capabilities")}</dt>
              <dd>
                {t("{{skills}} skills · {{connections}} connections", {
                  skills:
                    (file.config.skills?.length ?? 0) +
                    (file.config.builtin_skills?.length ?? 0),
                  connections: file.config.connection_tools?.length ?? 0,
                })}
              </dd>
            </div>
          </dl>
          <div className={styles.previewInstructions}>
            <h4>{t("Instructions")}</h4>
            <p className="a13n-scrollbar">{file.config.instructions || "—"}</p>
          </div>
          <p className={styles.previewNote}>
            {t(
              "Raw YAML includes the complete configuration and dependency references.",
            )}
          </p>
        </div>
      ) : (
        <pre
          aria-label={t("Agent YAML")}
          className={`${styles.rawYaml} a13n-scrollbar`}
        >
          <code>{yaml}</code>
        </pre>
      )}
    </div>
  );
}

export function ExportAgent({
  agent,
  config,
  version,
  builtinInstructions,
  trigger,
  triggerNativeButton,
}: {
  agent: Schema["Agent"];
  config: AgentConfig;
  version: number;
  builtinInstructions?: string | null;
  trigger?: ReactElement;
  triggerNativeButton?: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<Error>();
  const file = agentFile(agent, config, builtinInstructions);
  return (
    <ModalFrame
      open={open}
      onOpenChange={setOpen}
      triggerNativeButton={triggerNativeButton}
      trigger={
        trigger ?? (
          <Button variant="ghost">
            <DownloadSimpleIcon aria-hidden="true" />
            {t("Export agent")}
          </Button>
        )
      }
      title={t("Export agent")}
      description={t(
        "Export the saved version as YAML to back up or import into another workspace.",
      )}
      closeLabel={t("Close")}
      size="lg"
      footer={
        <div className={styles.exportActions}>
          <Button variant="ghost" onClick={() => setOpen(false)}>
            {t("Close")}
          </Button>
          <Button
            onClick={() => {
              try {
                downloadBlob(
                  new Blob([serializeAgentFile(file)], {
                    type: "application/yaml;charset=utf-8",
                  }),
                  `${agent.id}.yaml`,
                );
                setError(undefined);
              } catch {
                setError(new Error(t("Agent download failed. Try again.")));
              }
            }}
          >
            <DownloadSimpleIcon aria-hidden="true" />
            {t("Download YAML")}
          </Button>
        </div>
      }
    >
      <div className={styles.exportBody}>
        <p className={styles.previewNote}>
          {t(
            "Saved version {{version}} · Credentials and dependent resources are not included.",
            { version },
          )}
        </p>
        <AgentFilePreview file={file} />
        <ErrorToast error={error} />
      </div>
    </ModalFrame>
  );
}
