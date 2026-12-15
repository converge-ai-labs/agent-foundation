import { useId, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Button,
  FormField,
  Input,
  ModalFrame,
  Switch,
  Textarea,
} from "a13n-ui";
import { useTranslation } from "../i18n";
import {
  SettingsChoice,
  SettingsRow,
  SettingsSection,
} from "../shell/settings";
import { ErrorNotice } from "../shell/ui";
import { result } from "../transport/client";
import { useTransport } from "../transport/context";
import { useComputerStatus } from "../computer-status";
import { readDocument, updateDocument } from "./documents";

export function updateComputerDraft(
  source: string,
  key: string,
  value: unknown,
) {
  const updated = updateDocument(source, ["webui", "computer", key], value);
  return key === "enabled" && value === true
    ? updateDocument(updated, ["envd", "computer_use"], true)
    : updated;
}

export function ComputerFields({
  source,
  onChange,
}: {
  source: string;
  onChange: (source: string, key: string, value: unknown) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const computer = useComputerStatus();
  const { client } = useTransport();
  const queries = useQueryClient();
  const [showKey, setShowKey] = useState(false);
  const [key, setKey] = useState("");
  const document = readDocument(source);
  const get = (field: string) => document?.getIn(["webui", "computer", field]);
  const set = (field: string, value: unknown) =>
    onChange(updateComputerDraft(source, field, value), field, value);
  const quick = useMutation({
    mutationFn: (apiKey?: string) =>
      result(
        client.POST("/api/computer/quick-model", {
          body: apiKey ? { api_key: apiKey } : {},
        }),
      ),
    onSuccess: (model) => {
      setShowKey(false);
      set("model", model.id);
      void queries.invalidateQueries({ queryKey: ["computer"] });
      void queries.invalidateQueries({ queryKey: ["selectors"] });
    },
  });
  const selected = String(get("model") ?? "");
  const enabled = get("enabled") === true;
  const runtimeUnavailable = computer.data?.harness_available === false;
  const models = computer.data?.models ?? [];
  const detected = computer.data?.google_key_source;
  const quickAvailable =
    detected || models.some((model) => model.provider === "google");
  const quickTitle = t("Quick add Gemini Live (gemini-4-live)");
  return (
    <>
      <SettingsSection variant="grouped" title={t("Live Computer")}>
        <SettingsRow
          controlId={`${id}-enabled`}
          label={t("Enable Live Computer")}
          description={
            runtimeUnavailable
              ? t("Live Computer requires an updated a13n-harness runtime.")
              : t(
                  "Adds Computer to the workbench and enables desktop sharing in the same draft.",
                )
          }
        >
          <Switch
            id={`${id}-enabled`}
            checked={enabled}
            disabled={runtimeUnavailable && !enabled}
            onCheckedChange={(value) => set("enabled", value)}
          />
        </SettingsRow>
        <SettingsChoice
          label={t("Realtime model")}
          value={selected}
          options={[
            { value: "", label: t("Choose a model") },
            ...(selected && !models.some((model) => model.id === selected)
              ? [{ value: selected, label: selected }]
              : []),
            ...models.map((model) => ({ value: model.id, label: model.name })),
          ]}
          onValueChange={(value) => set("model", value || null)}
        />
        <SettingsRow
          label={quickTitle}
          description={
            detected
              ? t("Uses the host credential {{credential}}.", {
                  credential: detected,
                })
              : t("Use a saved Google credential or enter a Gemini API key.")
          }
        >
          <Button
            size="sm"
            variant="outline"
            disabled={quick.isPending || computer.isPending}
            onClick={() => {
              if (quickAvailable) quick.mutate(undefined);
              else setShowKey(true);
            }}
          >
            {t("Quick add")}
          </Button>
        </SettingsRow>
        <ErrorNotice error={computer.error || (!showKey && quick.error)} />
        {!showKey && quick.isError && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              quick.reset();
              setShowKey(true);
            }}
          >
            {t("Enter an API key")}
          </Button>
        )}
        <SettingsChoice
          label={t("Thinking level")}
          value={String(get("thinking") ?? "low")}
          options={[
            { value: "minimal", label: t("Minimal") },
            { value: "low", label: t("Low") },
            { value: "medium", label: t("Medium") },
            { value: "high", label: t("High") },
          ]}
          onValueChange={(value) => set("thinking", value)}
        />
        <SettingsRow label={t("Voice")} controlId={`${id}-voice`}>
          <Input
            id={`${id}-voice`}
            value={String(get("voice") ?? "")}
            placeholder={t("Provider default")}
            onChange={(event) => set("voice", event.target.value || null)}
          />
        </SettingsRow>
      </SettingsSection>
      <SettingsSection variant="grouped" title={t("Desktop controls")}>
        <SettingsChoice
          label={t("Default mode")}
          value={String(get("default_mode") ?? "guide")}
          options={[
            { value: "guide", label: t("Guide") },
            { value: "control", label: t("Control") },
          ]}
          onValueChange={(value) => set("default_mode", value)}
        />
        <SettingsChoice
          label={t("Native overlay")}
          description={t(
            "Shows guidance on the host desktop in a local Mac session.",
          )}
          value={String(get("native_overlay") ?? "auto")}
          options={[
            { value: "auto", label: t("Auto") },
            { value: "off", label: t("Off") },
          ]}
          onValueChange={(value) => set("native_overlay", value)}
        />
        <SettingsRow
          controlId={`${id}-files`}
          label={t("Workspace files")}
          description={t(
            "Expose file tools in the dedicated Computer workspace.",
          )}
        >
          <Switch
            id={`${id}-files`}
            checked={get("files_enabled") !== false}
            onCheckedChange={(value) => set("files_enabled", value)}
          />
        </SettingsRow>
        <SettingsRow
          controlId={`${id}-shell`}
          label={t("Shell")}
          description={t(
            "Commands run with host-account access. Guide and yielding only restrict desktop input, not shell commands.",
          )}
        >
          <Switch
            id={`${id}-shell`}
            checked={get("shell_enabled") !== false}
            onCheckedChange={(value) => set("shell_enabled", value)}
          />
        </SettingsRow>
        <FormField label={t("Instructions")}>
          <Textarea
            variant="soft"
            rows={3}
            value={String(get("instructions") ?? "")}
            onChange={(event) => set("instructions", event.target.value)}
          />
        </FormField>
      </SettingsSection>
      <ModalFrame
        open={showKey}
        onOpenChange={(open) => {
          if (!open) {
            setKey("");
            setShowKey(false);
            quick.reset();
          }
        }}
        title={quickTitle}
        closeLabel={t("Close")}
        footer={
          <Button
            disabled={!key.trim() || quick.isPending}
            onClick={() => {
              quick.mutate(key.trim());
              setKey("");
            }}
          >
            {t("Save API key and add model")}
          </Button>
        }
      >
        <FormField label={t("Gemini API key")}>
          <Input
            type="password"
            value={key}
            autoComplete="off"
            onChange={(event) => setKey(event.target.value)}
          />
        </FormField>
        <ErrorNotice error={quick.error} />
      </ModalFrame>
    </>
  );
}
