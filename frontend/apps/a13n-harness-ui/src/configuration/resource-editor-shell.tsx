import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { ArrowLeft, Check, Copy } from "@phosphor-icons/react";
import { Button, Tabs, TabsList, TabsPanel, TabsTab } from "a13n-ui";
import { useTranslation } from "../i18n";
import styles from "./resource-editor.module.css";

export function ResourceEditorShell({
  back,
  confirmBack,
  backLabel,
  title,
  readOnly,
  actions,
  menu,
  children,
}: {
  back: string;
  confirmBack?: () => void;
  backLabel: string;
  title: string;
  readOnly?: boolean;
  actions?: ReactNode;
  menu?: ReactNode;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <div className={styles.resource} data-resource-editor="">
      <header className={styles.header}>
        <Link
          className={styles.back}
          to={back}
          onClick={
            confirmBack
              ? (event) => {
                  event.preventDefault();
                  confirmBack();
                }
              : undefined
          }
        >
          <ArrowLeft aria-hidden />
          {backLabel}
        </Link>
        <div className={styles.headerRow}>
          <div className={styles.title}>
            <h1>{title}</h1>
            {readOnly && <span>{t("Read only")}</span>}
          </div>
          <div className={styles.headerActions}>
            {actions}
            {menu}
          </div>
        </div>
      </header>
      {children}
    </div>
  );
}

type ResourceTabsState = {
  value: string;
  onValueChange: (value: string) => void;
  source: ReactNode;
};

export function ResourceEditorTabs({
  markdown,
  value,
  onValueChange,
  source,
  model,
  children,
}: ResourceTabsState & {
  markdown?: boolean;
  model?: { defaultsAvailable: boolean };
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <Tabs
      value={value}
      onValueChange={(value) => onValueChange(String(value))}
      className={styles.tabs}
    >
      <TabsList variant="underline" aria-label={t("Configuration view")}>
        {model ? (
          <>
            <TabsTab value="connection">{t("Connection")}</TabsTab>
            <TabsTab value="defaults" disabled={!model.defaultsAvailable}>
              {t("Model defaults")}
            </TabsTab>
          </>
        ) : (
          <TabsTab value="settings">{t("Settings")}</TabsTab>
        )}
        <TabsTab value="yaml">{markdown ? t("Source") : t("YAML")}</TabsTab>
      </TabsList>
      {model ? (
        children
      ) : (
        <TabsPanel value="settings" data-editor-tab="settings" keepMounted>
          {children}
        </TabsPanel>
      )}
      <TabsPanel value="yaml" data-editor-tab="yaml" keepMounted>
        {source}
      </TabsPanel>
    </Tabs>
  );
}

export function CopyableValue({
  value,
  label,
}: {
  value: string;
  label: string;
}) {
  const { t } = useTranslation();
  const [copiedValue, setCopiedValue] = useState<string>();
  return (
    <span className={styles.actions}>
      <code>{value}</code>
      <Button
        type="button"
        className={styles.copyAction}
        variant="ghost"
        size="icon-sm"
        aria-label={label}
        title={label}
        onClick={() => {
          void navigator.clipboard?.writeText(value).then(
            () => setCopiedValue(value),
            () => setCopiedValue(undefined),
          );
        }}
      >
        {copiedValue === value ? <Check aria-hidden /> : <Copy aria-hidden />}
      </Button>
      {copiedValue === value && (
        <span role="status" className="sr-only">
          {t("Copied")}
        </span>
      )}
    </span>
  );
}
