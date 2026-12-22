import { useId, useState, type ComponentProps } from "react";
import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowSquareOut, Plus } from "@phosphor-icons/react";
import {
  Button,
  FormField,
  Input,
  ModalFrame,
  SearchPicker,
  Switch,
  Textarea,
} from "a13n-ui";
import { useTranslation } from "../i18n";
import { ModelIcon } from "../shell/model-identity";
import {
  SettingsChoice,
  SettingsRow,
  SettingsSection,
} from "../shell/settings";
import { ErrorNotice } from "../shell/ui";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { useComputerStatus } from "../computer-status";
import { readDocument, updateDocument } from "./documents";
import styles from "./computer-fields.module.css";

type SearchGroup = ComponentProps<typeof SearchPicker>["groups"][number];
type SearchOption = SearchGroup["options"][number];
type Preset = Schema<"ComputerQuickModelPreset">;
type PresetId = Preset["id"];
type QuickAddPayload = {
  preset: PresetId;
  api_key?: string;
  credential_ref?: string;
};

const QUICK_ADD_PREFIX = "__quick_add__:";
const NEW_KEY_SOURCE = "__new_key__";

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
  const [pickerOpen, setPickerOpen] = useState(false);
  const [activePreset, setActivePreset] = useState<Preset | null>(null);
  const [keySource, setKeySource] = useState(NEW_KEY_SOURCE);
  const [key, setKey] = useState("");
  const document = readDocument(source);
  const get = (field: string) => document?.getIn(["webui", "computer", field]);
  const set = (field: string, value: unknown) =>
    onChange(updateComputerDraft(source, field, value), field, value);

  const savedKeys = useQuery({
    queryKey: ["keys"],
    enabled: activePreset !== null,
    queryFn: ({ signal }) => result(client.GET("/api/auth/keys", { signal })),
  });

  const quick = useMutation({
    mutationFn: (payload: QuickAddPayload) =>
      result(
        client.POST("/api/computer/quick-model", {
          body: payload,
        }),
      ),
    onSuccess: (model) => {
      setActivePreset(null);
      setKey("");
      setKeySource(NEW_KEY_SOURCE);
      set("model", model.id);
      void queries.invalidateQueries({ queryKey: ["computer"] });
      void queries.invalidateQueries({ queryKey: ["selectors"] });
    },
  });

  const selected = String(get("model") ?? "");
  const enabled = get("enabled") === true;
  const runtimeUnavailable = computer.data?.harness_available === false;
  const models = computer.data?.models ?? [];
  const presets = computer.data?.presets ?? [];
  const selectedModel = models.find((model) => model.id === selected);

  const configuredOptions: SearchOption[] = [
    ...(selected && !selectedModel
      ? [
          {
            value: selected,
            label: selected,
            description: t("Saved model reference"),
          },
        ]
      : []),
    ...models.map((model) => ({
      value: model.id,
      label: model.name,
      icon: <ModelIcon modelIdentity={model.route} />,
      badge: model.supports_live_screen
        ? t("Live video")
        : t("On-demand screenshots"),
      keywords: [model.id, model.route, model.provider],
    })),
    ...(selected
      ? [
          {
            value: "",
            label: t("No model selected"),
          },
        ]
      : []),
  ];

  const availablePresets = presets.filter(
    (preset) => !preset.existing_model_id,
  );
  const quickOptions: SearchOption[] = availablePresets.map((preset) => {
    const badge = preset.recommended
      ? t("Recommended · Live video")
      : preset.supports_live_screen
        ? t("Live video")
        : preset.supports_thinking
          ? t("Thinking · Screenshots")
          : t("On-demand screenshots");
    const description =
      preset.credential_source === "env" && preset.credential_hint
        ? t("Quick add using {{credential}}", {
            credential: preset.credential_hint,
          })
        : preset.credential_source === "existing_model" &&
            preset.credential_hint
          ? t("Quick add using key from {{model}}", {
              model: preset.credential_hint,
            })
          : preset.provider === "google"
            ? t("Quick add · enter Gemini API key")
            : t("Quick add · enter OpenAI API key");
    return {
      value: `${QUICK_ADD_PREFIX}${preset.id}`,
      label: preset.name,
      icon: <ModelIcon modelIdentity={preset.route} />,
      badge,
      description,
      keywords: [preset.id, preset.route, preset.provider, "quick add"],
    };
  });

  const groups: SearchGroup[] = [
    ...(configuredOptions.length
      ? [{ label: t("Configured"), options: configuredOptions }]
      : []),
    ...(quickOptions.length
      ? [{ label: t("Quick add"), options: quickOptions }]
      : []),
  ];

  const openPresetModal = (preset: Preset) => {
    quick.reset();
    setKey("");
    setKeySource(NEW_KEY_SOURCE);
    setActivePreset(preset);
  };

  const handleModelSelection = (value: string) => {
    if (value.startsWith(QUICK_ADD_PREFIX)) {
      const presetId = value.slice(QUICK_ADD_PREFIX.length);
      const preset = presets.find((item) => item.id === presetId);
      setPickerOpen(false);
      if (!preset) return;
      if (preset.existing_model_id) {
        set("model", preset.existing_model_id);
        return;
      }
      if (preset.credential_source !== "none") {
        quick.mutate({ preset: preset.id });
      } else {
        openPresetModal(preset);
      }
      return;
    }
    set("model", value || null);
  };

  const showThinking = !selectedModel || selectedModel.supports_thinking;
  const showVoice = !selectedModel || selectedModel.supports_audio_output;
  const modelDescription =
    selectedModel && !selectedModel.supports_live_screen
      ? t(
          "Inspects the desktop with on-demand screenshots instead of continuous video.",
        )
      : undefined;

  const modalTitle = activePreset
    ? t("Quick add {{model}}", { model: activePreset.name })
    : "";
  const modalKeyLabel =
    activePreset?.provider === "openai"
      ? t("OpenAI API key")
      : t("Gemini API key");
  const keyChoices = [
    { value: NEW_KEY_SOURCE, label: t("Save a new API key") },
    ...(savedKeys.data ?? []).map((item) => ({
      value: item.credential_ref,
      label: item.credential_ref,
    })),
  ];
  const canSubmitModal =
    activePreset !== null &&
    !quick.isPending &&
    (keySource === NEW_KEY_SOURCE ? Boolean(key.trim()) : Boolean(keySource));

  const submitModal = () => {
    if (!activePreset || !canSubmitModal) return;
    if (keySource === NEW_KEY_SOURCE) {
      const trimmed = key.trim();
      setKey("");
      quick.mutate({ preset: activePreset.id, api_key: trimmed });
    } else {
      quick.mutate({ preset: activePreset.id, credential_ref: keySource });
    }
  };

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
        <SettingsRow
          controlId={`${id}-model`}
          label={t("Realtime model")}
          description={modelDescription}
        >
          <SearchPicker
            id={`${id}-model`}
            label={t("Realtime model")}
            placeholder={
              quick.isPending ? t("Adding model…") : t("Choose a model")
            }
            emptyMessage={t("No realtime models available.")}
            groups={groups}
            value={selected || undefined}
            open={pickerOpen}
            onOpenChange={setPickerOpen}
            disabled={quick.isPending || computer.isPending}
            searchThreshold={10}
            popupClassName={styles.modelPopup}
            aria-describedby={
              modelDescription ? `${id}-model-description` : undefined
            }
            onValueChange={handleModelSelection}
            footer={
              <div className={styles.pickerFooter}>
                <Link
                  to="/settings/models"
                  className={styles.footerLink}
                  onClick={() => setPickerOpen(false)}
                >
                  <Plus size={14} aria-hidden="true" />
                  <span>{t("Configure other models…")}</span>
                  <ArrowSquareOut
                    size={14}
                    aria-hidden="true"
                    className="ms-auto"
                  />
                </Link>
              </div>
            }
          />
        </SettingsRow>
        {(computer.error || (!activePreset && quick.error)) && (
          <div className={styles.noticeRow}>
            <ErrorNotice
              error={computer.error || (!activePreset && quick.error)}
            />
            {!activePreset && quick.isError && quick.variables?.preset && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  const failed = presets.find(
                    (item) => item.id === quick.variables?.preset,
                  );
                  if (failed) openPresetModal(failed);
                }}
              >
                {t("Enter an API key")}
              </Button>
            )}
          </div>
        )}
        {showThinking && (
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
        )}
        {showVoice && (
          <SettingsRow label={t("Voice")} controlId={`${id}-voice`}>
            <Input
              id={`${id}-voice`}
              value={String(get("voice") ?? "")}
              placeholder={t("Provider default")}
              onChange={(event) => set("voice", event.target.value || null)}
            />
          </SettingsRow>
        )}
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
        open={activePreset !== null}
        onOpenChange={(open) => {
          if (!open) {
            setKey("");
            setKeySource(NEW_KEY_SOURCE);
            setActivePreset(null);
            quick.reset();
          }
        }}
        title={modalTitle}
        closeLabel={t("Close")}
        footer={
          <div className={styles.modalFooter}>
            <Button
              variant="outline"
              onClick={() => {
                setKey("");
                setKeySource(NEW_KEY_SOURCE);
                setActivePreset(null);
                quick.reset();
              }}
            >
              {t("Cancel")}
            </Button>
            <Button
              disabled={!canSubmitModal}
              loading={quick.isPending}
              onClick={submitModal}
            >
              {keySource === NEW_KEY_SOURCE
                ? t("Save API key and add model")
                : t("Add model")}
            </Button>
          </div>
        }
      >
        <div className={styles.modalFields}>
          {activePreset && !activePreset.supports_live_screen && (
            <p className={styles.modalHint}>
              {t(
                "This model inspects the desktop with on-demand screenshots instead of continuous video.",
              )}
            </p>
          )}
          {(savedKeys.data?.length ?? 0) > 0 && (
            <SettingsChoice
              layout="stacked"
              label={t("Credential source")}
              value={keySource}
              options={keyChoices}
              onValueChange={(value) => {
                setKeySource(value);
                if (value !== NEW_KEY_SOURCE) setKey("");
              }}
            />
          )}
          {keySource === NEW_KEY_SOURCE && (
            <FormField label={modalKeyLabel}>
              <Input
                type="password"
                value={key}
                autoComplete="off"
                onChange={(event) => setKey(event.target.value)}
              />
            </FormField>
          )}
          <ErrorNotice error={quick.error || savedKeys.error} />
        </div>
      </ModalFrame>
    </>
  );
}
