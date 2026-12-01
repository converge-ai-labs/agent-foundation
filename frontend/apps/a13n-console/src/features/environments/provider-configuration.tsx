import {
  Button,
  DisclosureSection,
  SegmentedControl,
  SettingsRow,
  Switch,
} from "a13n-ui";
import { useId, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ConfigurationGroup } from "./configuration-group";
import { EnvdSettings } from "./envd-settings";
import { KubernetesConfiguration } from "./kubernetes-configuration";
import {
  HEADLESS_INSTALL_NOTICE,
  SPRITES_DESKTOP_NOTICE,
} from "./creation-progress";
import styles from "./environments.module.css";
import { fieldSchema } from "../../shared/forms/schema-definition";
import { EnvironmentVariables } from "../../shared/forms/environment-variables";
import {
  applyDockerPreset,
  dockerMode,
  dockerPresets,
  type DockerMode,
} from "./docker-presets";
import {
  FormSection,
  jsonObject,
  SchemaFields,
  TextAreaField,
} from "../../shared/forms";

/**
 * The provider-specific part of a template. Ordinary fields lead;
 * the JSON escape hatch is one toggle away; mounts and rare settings stay in
 * disclosures.
 */
export function ProviderConfiguration({
  schema,
  text,
  onChange,
  readOnly = false,
  allowJson = true,
  error,
  note,
  variant = "default",
  children,
}: {
  schema?: Record<string, unknown>;
  text: string;
  onChange: (value: string) => void;
  readOnly?: boolean;
  allowJson?: boolean;
  error?: string;
  /** Provider-specific guidance, read as the group's description. */
  note?: string;
  variant?:
    | "default"
    | "docker"
    | "e2b"
    | "daytona"
    | "modal"
    | "vercel"
    | "sprites"
    | "kubernetes";
  /** Template settings that close the group, such as its lifecycle. */
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const desktopId = useId();
  const [mode, setMode] = useState("fields");
  const [reset, setReset] = useState(0);
  const [variablesOpen, setVariablesOpen] = useState(false);
  const [custom, setCustom] = useState(false);
  const [daytonaCustom, setDaytonaCustom] = useState(false);
  const daytonaDraft = useRef<string | undefined>(undefined);
  const [vercelCustom, setVercelCustom] = useState(false);
  const vercelDraft = useRef<string | undefined>(undefined);
  const [modalCustom, setModalCustom] = useState(false);
  const modalDraft = useRef<string | undefined>(undefined);
  const modalBaseDraft = useRef<unknown>(undefined);
  const daytonaBaseDraft = useRef<unknown>(undefined);
  const [e2bCustom, setE2bCustom] = useState(false);
  const e2bCustomDraft = useRef<string | undefined>(undefined);
  const customDraft = useRef<Record<string, unknown> | undefined>(undefined);
  const startupDraft = useRef<unknown>(undefined);
  const customPolicyDraft = useRef<unknown>("preinstalled");
  if (variant === "kubernetes")
    return (
      <KubernetesConfiguration
        schema={schema}
        text={text}
        onChange={onChange}
        readOnly={readOnly}
        allowJson={allowJson}
        error={error}
      >
        {children}
      </KubernetesConfiguration>
    );
  let value: Record<string, unknown> | undefined;
  try {
    value = jsonObject(text);
  } catch {
    // An unfinished JSON draft remains editable without losing its text.
  }
  const e2bDefaultTemplate = value?.desktop === true ? "auto" : "base";
  const e2bRequiresEnvd =
    value?.execution === "envd_http" ||
    value?.execution === "envd_ws" ||
    value?.desktop === true;
  const e2bUsesCustomTemplate =
    e2bCustom ||
    (typeof value?.template === "string" &&
      value.template !== e2bDefaultTemplate);
  const daytonaUsesCustom =
    daytonaCustom ||
    (typeof value?.snapshot === "string" && value.snapshot !== "auto");
  const vercelUsesCustom =
    vercelCustom ||
    (typeof value?.snapshot === "string" && value.snapshot !== "auto");
  const modalUsesCustom =
    modalCustom || (typeof value?.image === "string" && value.image !== "auto");
  function executionMode(next: Record<string, unknown>) {
    return (
      next.execution ??
      (next.desktop === true || variant === "modal" || variant === "daytona"
        ? "envd_http"
        : "native")
    );
  }
  function defaultEnvdPolicy(next: Record<string, unknown>) {
    const execution = executionMode(next);
    if (execution === "native") return "preinstalled";
    if (variant === "modal")
      return (next.image ?? "auto") === "auto" ? "managed" : "preinstalled";
    if (variant === "daytona" || variant === "vercel")
      return (next.snapshot ?? "auto") === "auto" ? "managed" : "preinstalled";
    if (variant === "e2b")
      return next.template === "auto" ||
        next.preparation === "headless" ||
        (next.preparation === undefined && (next.template ?? "base") === "base")
        ? "managed"
        : "preinstalled";
    if (variant === "sprites") return "managed";
    const image =
      next.image ??
      (schema?.properties as Record<string, { default?: unknown }>)?.image
        ?.default;
    return typeof image === "string" &&
      image.startsWith("ghcr.io/converge-ai-labs/a13n-sandbox:")
      ? "managed"
      : "preinstalled";
  }
  const effectivePolicy =
    value?.envd_management ?? defaultEnvdPolicy(value ?? {});
  const nativeExecution = executionMode(value ?? {}) === "native";
  const presets = variant === "docker" ? dockerPresets(schema) : undefined;
  const selected: DockerMode =
    presets && value && schema && !custom
      ? dockerMode(value, schema, presets)
      : "custom";
  const builtIn = !!presets && selected !== "custom";
  function chooseEnvironment(next: DockerMode) {
    if (!presets || next === selected) return;
    if (selected === "custom") customDraft.current = value;
    setCustom(next === "custom");
    setMode("fields");
    change(
      next === "custom"
        ? (customDraft.current ?? value ?? {})
        : applyDockerPreset(value ?? {}, presets[next]),
      true,
    );
  }
  const properties =
    schema?.properties && typeof schema.properties === "object"
      ? Object.entries(schema.properties)
      : [];
  const effectiveExecution =
    value?.execution ??
    fieldSchema(
      properties.find(([key]) => key === "execution")?.[1],
      schema ?? {},
    ).default ??
    "native";
  const primary = schema?.["x-primary-fields"];
  const image: typeof properties = [];
  const e2bTemplate = properties.find(([key]) => key === "template")?.[1];
  const desktop = properties.find(([key]) => key === "desktop")?.[1];
  const execution: typeof properties = [];
  const mounts: typeof properties = [];
  const common: typeof properties = [];
  const advanced: typeof properties = [];
  const features: typeof properties = [];
  const integration: typeof properties = [];
  const nativeFields = new Set([
    "max_file_bytes",
    "max_query_entries",
    "max_output_preview_bytes",
    "max_output_bytes_per_stream",
    "max_output_bytes",
    "max_spool_bytes",
    "max_concurrent_processes",
    "max_observation_bytes",
    "max_active_observations",
    "max_retained_output_bytes",
    "max_value_bytes",
    "max_buffer_bytes",
    "max_wall_time_seconds",
    "terminate_grace_seconds",
  ]);
  const integrationFields = new Set([
    "request_timeout_seconds",
    "python",
    "shell",
    "shell_profiles",
    "allowed_executables",
    "inherit_environment",
    "allowed_environment_keys",
    "allowed_ports",
  ]);
  for (const property of properties) {
    const key = property[0];
    if (["environment", "envd"].includes(key)) continue;
    if (nativeFields.has(key)) {
      if (
        !String(effectiveExecution).startsWith("envd_") &&
        value?.desktop !== true
      )
        integration.push(property);
      continue;
    }
    if (integrationFields.has(key)) {
      integration.push(property);
      continue;
    }
    if (["desktop_assistance", "desktop_viewer_url"].includes(key)) {
      if (value?.desktop === true) features.push(property);
      continue;
    }
    if (key === "envd_management") {
      if (!nativeExecution)
        integration.push([
          key,
          {
            ...(property[1] as Record<string, unknown>),
            default: defaultEnvdPolicy(value ?? {}),
          },
        ]);
      continue;
    }
    if (key === "startup_command") {
      if (!nativeExecution && effectivePolicy === "preinstalled")
        common.push(property);
      continue;
    }
    if (
      variant === "e2b" &&
      e2bRequiresEnvd &&
      [
        "root",
        "user",
        "python",
        "max_file_bytes",
        "max_observation_bytes",
        "max_active_observations",
        "max_retained_output_bytes",
        "max_query_entries",
      ].includes(key)
    )
      continue;
    if (variant === "e2b" && ["template", "preparation"].includes(key))
      continue;
    if (
      key === "base_image" &&
      ((variant === "modal" && modalUsesCustom) ||
        (variant === "daytona" && daytonaUsesCustom))
    )
      continue;
    if (variant === "vercel" && ["snapshot", "desktop"].includes(key)) continue;
    if (variant === "sprites" && key === "desktop") continue;
    if (variant === "modal" && ["image", "desktop"].includes(key)) continue;
    if (variant === "daytona" && ["snapshot", "desktop"].includes(key))
      continue;
    if (
      (variant === "e2b" ||
        variant === "daytona" ||
        variant === "modal" ||
        variant === "vercel" ||
        variant === "sprites") &&
      key.startsWith("desktop_") &&
      value?.desktop !== true
    )
      continue;
    if (variant === "docker" && key === "image") {
      image.push([
        key,
        {
          ...(property[1] as Record<string, unknown>),
          title: "Container image",
        },
      ]);
    } else if (key === "execution") execution.push(property);
    else if ((variant === "docker" || variant === "e2b") && key === "desktop")
      continue;
    else if (variant === "docker" && key === "mounts") mounts.push(property);
    else if (variant === "e2b" && key === "allow_internet_access")
      common.push([
        key,
        {
          ...(property[1] as Record<string, unknown>),
          description: "Allow the sandbox to connect to external services.",
        },
      ]);
    else if (
      variant === "docker" &&
      ["environment", "init_script", "disable_network"].includes(key)
    )
      advanced.push(property);
    else if (!Array.isArray(primary) || primary.includes(key))
      common.push(property);
    else advanced.push(property);
  }
  const change = (next: Record<string, unknown>, preservePolicy = false) => {
    if (
      next.execution === "native" &&
      variant === "vercel" &&
      typeof value?.snapshot === "string" &&
      value.snapshot !== "auto"
    ) {
      vercelDraft.current = value.snapshot;
      customPolicyDraft.current = effectivePolicy;
      setVercelCustom(true);
    }
    if (executionMode(next) === "native") {
      if (variant !== "default")
        next = { ...next, envd_management: "preinstalled" };
    } else if (nativeExecution && !preservePolicy)
      next = {
        ...next,
        envd_management:
          variant === "vercel" &&
          executionMode(next) !== "native" &&
          vercelUsesCustom &&
          vercelDraft.current !== undefined
            ? customPolicyDraft.current
            : defaultEnvdPolicy(next),
      };
    if (next.envd_management === "managed" || next.execution === "native") {
      if (value?.startup_command != null)
        startupDraft.current = value.startup_command;
      next = { ...next, startup_command: undefined };
    } else if (
      next.envd_management === "preinstalled" &&
      next.startup_command == null &&
      (variant === "modal" || variant === "vercel")
    ) {
      next = { ...next, startup_command: startupDraft.current };
    }
    onChange(
      JSON.stringify(
        (variant === "daytona" ||
          variant === "modal" ||
          variant === "vercel" ||
          variant === "sprites") &&
          next.desktop !== true
          ? { ...next, desktop_assistance: false }
          : next,
        null,
        2,
      ),
    );
  };
  const fieldsAvailable = !!schema && !!value;
  const jsonMode = allowJson && (mode === "json" || !fieldsAvailable);
  function desktopControls() {
    if (!value) return null;
    return (
      <>
        {variant === "sprites" && (
          <SettingsRow
            className="py-0"
            label={t("Desktop environment")}
            controlId={desktopId}
            stackOnNarrow={false}
            description={t(
              "Install Envd, desktop dependencies and human control on each new sandbox.",
            )}
          >
            <Switch
              id={desktopId}
              checked={value.desktop === true}
              disabled={readOnly}
              onCheckedChange={(enabled) =>
                change({
                  ...value,
                  desktop: enabled,
                  desktop_assistance: enabled,
                  execution: enabled
                    ? value.execution === "envd_ws"
                      ? "envd_ws"
                      : "envd_http"
                    : "native",
                })
              }
            />
          </SettingsRow>
        )}
        {variant === "modal" && (
          <SettingsRow
            className="py-0"
            label={t("Desktop environment")}
            controlId={desktopId}
            stackOnNarrow={false}
            description={t(
              "Automatically prepare Envd, desktop dependencies and human control on first creation.",
            )}
          >
            <Switch
              id={desktopId}
              checked={value.desktop === true}
              disabled={readOnly}
              onCheckedChange={(enabled) =>
                change({
                  ...value,
                  desktop: enabled,
                  desktop_assistance: enabled,
                  ...(enabled && !modalUsesCustom
                    ? {
                        image: "auto",
                        cpu: value.cpu ?? 2,
                        memory: value.memory ?? 4096,
                        timeout_seconds: value.timeout_seconds ?? 3600,
                      }
                    : {}),
                })
              }
            />
          </SettingsRow>
        )}
        {variant === "daytona" && (
          <SettingsRow
            className="py-0"
            label={t("Desktop environment")}
            controlId={desktopId}
            stackOnNarrow={false}
            description={t(
              "Automatically prepare Envd, desktop dependencies and human control on first creation.",
            )}
          >
            <Switch
              id={desktopId}
              checked={value.desktop === true}
              disabled={readOnly}
              onCheckedChange={(enabled) =>
                change({
                  ...value,
                  desktop: enabled,
                  desktop_assistance: enabled,
                  ...(enabled && !daytonaUsesCustom
                    ? {
                        snapshot: "auto",
                      }
                    : {}),
                })
              }
            />
          </SettingsRow>
        )}
        {variant === "vercel" && (
          <SettingsRow
            className="py-0"
            label={t("Desktop environment")}
            controlId={desktopId}
            stackOnNarrow={false}
            description={t(
              "Automatically prepare Envd, desktop dependencies and human control on first creation.",
            )}
          >
            <Switch
              id={desktopId}
              checked={value.desktop === true}
              disabled={readOnly}
              onCheckedChange={(enabled) =>
                change({
                  ...value,
                  desktop: enabled,
                  execution: enabled
                    ? value.execution === "envd_ws"
                      ? "envd_ws"
                      : "envd_http"
                    : "native",
                  ...(enabled && value.timeout_seconds === undefined
                    ? { timeout_seconds: 2700 }
                    : {}),
                  snapshot: enabled
                    ? (value.snapshot ??
                      (vercelUsesCustom ? vercelDraft.current : "auto"))
                    : null,
                  desktop_assistance: enabled,
                  ...(enabled && !vercelUsesCustom
                    ? {
                        snapshot: "auto",
                      }
                    : {}),
                })
              }
            />
          </SettingsRow>
        )}
        {!builtIn && variant === "docker" && desktop && (
          <SettingsRow
            className="py-0"
            label={t("Desktop capability")}
            description={t(
              "Requires a desktop image and Envd HTTP or outbound WebSocket execution. Agent tools and mount permissions are configured separately.",
            )}
            controlId={desktopId}
            stackOnNarrow={false}
          >
            <Switch
              id={desktopId}
              checked={
                (value.desktop ??
                  (desktop as Record<string, unknown>).default) === true
              }
              onCheckedChange={(enabled) =>
                change({
                  ...value,
                  desktop: enabled,
                  ...(enabled
                    ? {
                        execution:
                          value.execution === "envd_ws"
                            ? "envd_ws"
                            : "envd_http",
                      }
                    : {}),
                })
              }
              disabled={readOnly}
            />
          </SettingsRow>
        )}
        {variant === "e2b" && desktop && (
          <SettingsRow
            className="py-0"
            label={t("Desktop environment")}
            description={t(
              "Screenshots, mouse and physical keyboard input through Envd. Literal text input is not supported on Linux.",
            )}
            controlId={desktopId}
            stackOnNarrow={false}
          >
            <Switch
              id={desktopId}
              checked={value.desktop === true}
              disabled={readOnly}
              onCheckedChange={(enabled) =>
                change({
                  ...value,
                  desktop: enabled,
                  ...(enabled
                    ? {
                        execution:
                          value.execution === "envd_ws"
                            ? "envd_ws"
                            : "envd_http",
                      }
                    : { desktop_assistance: false }),
                  preparation: "preinstalled",
                  ...(enabled &&
                  (!value.template ||
                    ["base", "desktop"].includes(String(value.template)))
                    ? { template: "auto", desktop_assistance: true }
                    : !enabled && value.template === "auto"
                      ? { template: "base", execution: "native" }
                      : {}),
                })
              }
            />
          </SettingsRow>
        )}
        {variant === "sprites" &&
          (value.execution === "envd_http" ||
            value.execution === "envd_ws") && (
            <p role="note">
              {t(
                value.desktop === true
                  ? SPRITES_DESKTOP_NOTICE
                  : HEADLESS_INSTALL_NOTICE,
              )}
            </p>
          )}
      </>
    );
  }
  return (
    <FormSection
      afterFields={
        !jsonMode &&
        value &&
        schema && (
          <EnvdSettings
            schema={schema}
            recipe={value}
            onChange={change}
            readOnly={readOnly}
            checkInheritedLimits={
              variant !== "docker" || executionMode(value) !== "native"
            }
          />
        )
      }
      title={t("Configuration")}
      description={note}
      actions={
        <>
          {allowJson && (
            <SegmentedControl
              label={t("Configuration editor")}
              value={jsonMode ? "json" : "fields"}
              onValueChange={setMode}
              options={[
                {
                  value: "fields",
                  label: t("Fields"),
                  disabled: !fieldsAvailable,
                },
                { value: "json", label: "JSON" },
              ]}
            />
          )}
          {!readOnly && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => {
                onChange("{}");
                setVariablesOpen(false);
                setCustom(false);
                setE2bCustom(false);
                setDaytonaCustom(false);
                setVercelCustom(false);
                vercelDraft.current = undefined;
                daytonaDraft.current = undefined;
                setModalCustom(false);
                modalDraft.current = undefined;
                modalBaseDraft.current = undefined;
                daytonaBaseDraft.current = undefined;
                e2bCustomDraft.current = undefined;
                customDraft.current = undefined;
                startupDraft.current = undefined;
                customPolicyDraft.current = "preinstalled";
                setMode("fields");
                setReset((value) => value + 1);
              }}
            >
              {t("Reset to defaults")}
            </Button>
          )}
        </>
      }
    >
      {jsonMode || !value ? (
        <TextAreaField
          readOnly={readOnly}
          label={t("Template configuration (JSON)")}
          value={text}
          onChange={onChange}
          error={error}
          code
          rows={8}
        />
      ) : (
        <ConfigurationGroup key={reset} title={t("Provider platform settings")}>
          {presets && !jsonMode && (
            <fieldset disabled={readOnly} className={styles.environmentKinds}>
              <legend>{t("Environment type")}</legend>
              <div className={styles.environmentKindChoices}>
                {(["standard", "desktop", "custom"] as const).map((kind) => (
                  <button
                    type="button"
                    key={kind}
                    aria-pressed={selected === kind}
                    className={styles.runtimeChoice}
                    onClick={() => chooseEnvironment(kind)}
                  >
                    <span>
                      {t(
                        kind === "standard"
                          ? "Standard environment"
                          : kind === "desktop"
                            ? "Desktop environment"
                            : "Custom image",
                      )}
                    </span>
                  </button>
                ))}
              </div>
              <p className={styles.environmentKindDescription}>
                {t(
                  selected === "standard"
                    ? "Run commands and work with files. The standard image and execution method are configured automatically."
                    : selected === "desktop"
                      ? "Use a Linux desktop for screenshots, clicks and typing. The desktop image and execution method are configured automatically. Your provider must support Envd HTTP; Agent tools and mount permissions are separate."
                      : "Choose your own image and advanced settings. Switching to a built-in environment restores its default advanced settings; CPU, memory, mounts and environment variables are kept.",
                )}
              </p>
            </fieldset>
          )}

          <fieldset disabled={readOnly} className="grid min-w-0 gap-5">
            {variant === "modal" && (
              <>
                {
                  <SegmentedControl
                    label={t("Modal image")}
                    value={modalUsesCustom ? "custom" : "automatic"}
                    options={[
                      {
                        value: "automatic",
                        label: t("Automatic Envd"),
                        disabled: readOnly,
                      },
                      {
                        value: "custom",
                        label: t("Custom image"),
                        disabled: readOnly,
                      },
                    ]}
                    onValueChange={(next) => {
                      if (modalUsesCustom && typeof value.image === "string") {
                        modalDraft.current = value.image;
                        customPolicyDraft.current = effectivePolicy;
                      }
                      if (next === "custom")
                        modalBaseDraft.current = value.base_image;
                      setModalCustom(next === "custom");
                      change({
                        ...value,
                        envd_management:
                          next === "custom"
                            ? customPolicyDraft.current
                            : "managed",
                        base_image:
                          next === "custom"
                            ? undefined
                            : (modalBaseDraft.current ?? value.base_image),
                        image:
                          next === "custom"
                            ? (modalDraft.current ?? "")
                            : "auto",
                      });
                    }}
                  />
                }
                {modalUsesCustom && (
                  <SchemaFields
                    readOnly={readOnly}
                    schema={{
                      ...schema,
                      properties: {
                        image: (schema?.properties as Record<string, unknown>)
                          ?.image,
                      },
                    }}
                    value={value}
                    onChange={change}
                  />
                )}
                {!modalUsesCustom && (
                  <p role="note">
                    {t(
                      value.desktop === true
                        ? "The first Modal desktop creation builds an image and can take several minutes. Later creations reuse it. You can leave this page while creation continues."
                        : "The first headless creation builds an Envd image. Later creations reuse it. No desktop or guest Python runtime is required.",
                    )}
                  </p>
                )}
              </>
            )}
            {variant === "daytona" && (
              <>
                {
                  <SegmentedControl
                    label={t("Daytona snapshot")}
                    value={daytonaUsesCustom ? "custom" : "automatic"}
                    options={[
                      {
                        value: "automatic",
                        label: t("Automatic Envd"),
                        disabled: readOnly,
                      },
                      {
                        value: "custom",
                        label: t("Custom snapshot"),
                        disabled: readOnly,
                      },
                    ]}
                    onValueChange={(next) => {
                      if (
                        daytonaUsesCustom &&
                        typeof value.snapshot === "string"
                      ) {
                        daytonaDraft.current = value.snapshot;
                        customPolicyDraft.current = effectivePolicy;
                      }
                      if (next === "custom")
                        daytonaBaseDraft.current = value.base_image;
                      setDaytonaCustom(next === "custom");
                      change({
                        ...value,
                        envd_management:
                          next === "custom"
                            ? customPolicyDraft.current
                            : "managed",
                        base_image:
                          next === "custom"
                            ? undefined
                            : (daytonaBaseDraft.current ?? value.base_image),
                        snapshot:
                          next === "custom"
                            ? (daytonaDraft.current ?? "")
                            : "auto",
                      });
                    }}
                  />
                }
                {daytonaUsesCustom && (
                  <SchemaFields
                    readOnly={readOnly}
                    schema={{
                      ...schema,
                      properties: {
                        snapshot: (
                          schema?.properties as Record<string, unknown>
                        )?.snapshot,
                      },
                    }}
                    value={value}
                    onChange={change}
                  />
                )}
                {!daytonaUsesCustom && (
                  <p role="note">
                    {t(
                      value.desktop === true
                        ? "The first Daytona desktop creation builds a snapshot and can take several minutes. Later creations reuse it. You can leave this page while creation continues."
                        : "The first headless creation builds an Envd snapshot. Later creations reuse it. No desktop or guest Python runtime is required.",
                    )}
                  </p>
                )}
              </>
            )}
            {variant === "vercel" && (
              <>
                {(value.desktop === true ||
                  value.execution === "envd_http" ||
                  value.execution === "envd_ws") && (
                  <SegmentedControl
                    label={t("Vercel snapshot")}
                    value={vercelUsesCustom ? "custom" : "automatic"}
                    options={[
                      {
                        value: "automatic",
                        label: t("Automatic Envd"),
                        disabled: readOnly,
                      },
                      {
                        value: "custom",
                        label: t("Custom snapshot"),
                        disabled: readOnly,
                      },
                    ]}
                    onValueChange={(next) => {
                      if (
                        vercelUsesCustom &&
                        typeof value.snapshot === "string"
                      ) {
                        vercelDraft.current = value.snapshot;
                        customPolicyDraft.current = effectivePolicy;
                      }
                      setVercelCustom(next === "custom");
                      change({
                        ...value,
                        envd_management:
                          next === "custom"
                            ? customPolicyDraft.current
                            : "managed",
                        snapshot:
                          next === "custom"
                            ? (vercelDraft.current ?? "")
                            : "auto",
                      });
                    }}
                  />
                )}
                {vercelUsesCustom && !nativeExecution && (
                  <SchemaFields
                    readOnly={readOnly}
                    schema={{
                      ...schema,
                      properties: {
                        snapshot: (
                          schema?.properties as Record<string, unknown>
                        )?.snapshot,
                      },
                    }}
                    value={value}
                    onChange={change}
                  />
                )}
                {(value.desktop === true ||
                  value.execution === "envd_http" ||
                  value.execution === "envd_ws") &&
                  !vercelUsesCustom && (
                    <p role="note">
                      {t(
                        "Envd is installed directly on each persistent Vercel sandbox. Desktop mode also installs desktop dependencies. Creation can take several minutes; you can leave this page while it continues.",
                      )}
                    </p>
                  )}
              </>
            )}
            {!builtIn && image.length > 0 && (
              <SchemaFields
                readOnly={readOnly}
                schema={{ ...schema, properties: Object.fromEntries(image) }}
                value={value}
                onChange={change}
              />
            )}
            <div
              className={variant === "e2b" ? styles.e2bSettings : "contents"}
            >
              {variant === "e2b" && e2bTemplate && (
                <div className={styles.e2bTemplate}>
                  <div className={styles.e2bTemplateHeading}>
                    <span>{t("E2B template")}</span>
                    <SegmentedControl
                      label={t("E2B template")}
                      value={e2bUsesCustomTemplate ? "custom" : "official"}
                      options={[
                        {
                          value: "official",
                          label: t(
                            value.desktop === true
                              ? "Automatic desktop"
                              : "Official default",
                          ),
                          disabled: readOnly,
                        },
                        {
                          value: "custom",
                          label: t("Custom template"),
                          disabled: readOnly,
                        },
                      ]}
                      onValueChange={(next) => {
                        if (
                          next ===
                          (e2bUsesCustomTemplate ? "custom" : "official")
                        )
                          return;
                        if (next === "custom") {
                          setE2bCustom(true);
                          change({
                            ...value,
                            template: e2bCustomDraft.current ?? "",
                            preparation: "preinstalled",
                            envd_management: customPolicyDraft.current,
                          });
                        } else {
                          if (typeof value.template === "string")
                            e2bCustomDraft.current = value.template;
                          customPolicyDraft.current = effectivePolicy;
                          setE2bCustom(false);
                          setDaytonaCustom(false);
                          setVercelCustom(false);
                          vercelDraft.current = undefined;
                          daytonaDraft.current = undefined;
                          setModalCustom(false);
                          modalDraft.current = undefined;
                          change({
                            ...value,
                            template: e2bDefaultTemplate,
                            preparation:
                              value.desktop === true || !e2bRequiresEnvd
                                ? "preinstalled"
                                : "headless",
                            envd_management: e2bRequiresEnvd
                              ? "managed"
                              : "preinstalled",
                            ...(value.desktop === true
                              ? { desktop_assistance: true }
                              : {}),
                          });
                        }
                      }}
                    />
                  </div>
                  {e2bUsesCustomTemplate ? (
                    <SchemaFields
                      readOnly={readOnly}
                      schema={{
                        ...schema,
                        properties: {
                          template: {
                            ...(e2bTemplate as Record<string, unknown>),
                            description:
                              value.preparation === "headless"
                                ? "Enter a GNU/Linux template with glibc 2.39 or newer. Envd is installed on its allocated sandbox; existing SDK processes remain available."
                                : value.desktop === true
                                  ? "Enter an operator-built template with a13n-envd and desktop components preinstalled."
                                  : e2bRequiresEnvd
                                    ? "Enter an operator-built template with a13n-envd preinstalled."
                                    : "Enter an existing E2B template name or ID. Desktop processes and Computer tools will remain disabled.",
                          },
                        },
                      }}
                      value={value}
                      onChange={change}
                    />
                  ) : (
                    <div className={styles.e2bTemplateSummary}>
                      <strong>
                        {value.desktop === true
                          ? t("Automatic desktop")
                          : e2bDefaultTemplate}
                      </strong>
                      <span>
                        {t(
                          value.desktop === true
                            ? "The first desktop creation usually takes 1–2 minutes to prepare a private template; it may take longer. Later creations reuse it. You can leave this page while creation continues."
                            : "A standard sandbox for commands and files.",
                        )}
                      </span>
                    </div>
                  )}
                </div>
              )}
            </div>
            {variant === "e2b" && e2bRequiresEnvd && value.desktop !== true && (
              <>
                <SegmentedControl
                  label={t("Envd preparation")}
                  value={
                    value.preparation === "headless" ||
                    (value.preparation === undefined &&
                      (value.template ?? "base") === "base")
                      ? "headless"
                      : "preinstalled"
                  }
                  options={[
                    {
                      value: "headless",
                      label: t("Install headless Envd"),
                      disabled: readOnly,
                    },
                    {
                      value: "preinstalled",
                      label: t("Preinstalled Envd"),
                      disabled: readOnly,
                    },
                  ]}
                  onValueChange={(preparation) =>
                    change({
                      ...value,
                      preparation,
                      envd_management:
                        preparation === "headless" ? "managed" : "preinstalled",
                    })
                  }
                />
                <p role="note">
                  {t(
                    "Headless preparation installs Envd on the selected sandbox and requires glibc 2.39 or newer. Choose a compatible template; the stock base may be too old. Preinstalled mode leaves the template runtime unchanged.",
                  )}
                </p>
              </>
            )}
            {variant === "e2b" && value.desktop === true && (
              <p className={styles.e2bHelp}>
                {t(
                  "Configure Agent Computer tools and mount permissions separately.",
                )}
              </p>
            )}
            <SchemaFields
              readOnly={readOnly}
              schema={{ ...schema, properties: Object.fromEntries(common) }}
              value={value}
              onChange={change}
            />
          </fieldset>
          {mounts.length > 0 && (
            <DisclosureSection title={t("Mounts")}>
              <fieldset disabled={readOnly}>
                <SchemaFields
                  readOnly={readOnly}
                  schema={{
                    ...schema,
                    properties: Object.fromEntries(mounts),
                  }}
                  value={value}
                  onChange={change}
                />
              </fieldset>
            </DisclosureSection>
          )}
          {!builtIn && advanced.length > 0 && (
            <DisclosureSection
              title={t("Advanced platform settings")}
              {...(error ? { open: true } : {})}
            >
              <fieldset disabled={readOnly}>
                <SchemaFields
                  readOnly={readOnly}
                  schema={{
                    ...schema,
                    properties: Object.fromEntries(advanced),
                  }}
                  value={value}
                  onChange={change}
                />
              </fieldset>
            </DisclosureSection>
          )}
          {properties.some(([key]) => key === "environment") && (
            <DisclosureSection
              title={t("Environment variables")}
              keepMounted
              open={variablesOpen}
              onOpenChange={setVariablesOpen}
              onInvalidCapture={() => setVariablesOpen(true)}
            >
              <EnvironmentVariables
                hideLabel
                value={
                  value.environment &&
                  typeof value.environment === "object" &&
                  !Array.isArray(value.environment) &&
                  Object.values(value.environment).every(
                    (item) => typeof item === "string",
                  )
                    ? (value.environment as Record<string, string>)
                    : {}
                }
                readOnly={readOnly}
                onChange={(environment) => change({ ...value, environment })}
              />
            </DisclosureSection>
          )}
          {error && (
            <p role="alert" className="text-destructive-foreground text-xs">
              {error}
            </p>
          )}
        </ConfigurationGroup>
      )}
      {!jsonMode && (
        <ConfigurationGroup
          key={`runtime-${reset}`}
          title={t("Runtime settings")}
        >
          {value && (
            <>
              <fieldset disabled={readOnly} className="grid min-w-0 gap-5">
                {desktopControls()}
                {!builtIn && execution.length > 0 && (
                  <SchemaFields
                    readOnly={readOnly}
                    schema={{
                      ...schema,
                      properties: Object.fromEntries(execution),
                    }}
                    value={value}
                    onChange={(next) =>
                      change({
                        ...next,
                        ...(next.execution === "native"
                          ? { desktop: false, desktop_assistance: false }
                          : {}),
                        ...(variant === "vercel" && next.execution === "native"
                          ? { snapshot: null }
                          : {}),
                        ...(variant === "e2b" && next.execution === "native"
                          ? { preparation: "preinstalled" }
                          : {}),
                        ...(variant === "e2b" &&
                        next.desktop !== true &&
                        (next.execution === "envd_http" ||
                          next.execution === "envd_ws") &&
                        (next.template ?? "base") === "base"
                          ? { preparation: "headless" }
                          : {}),
                        ...(variant === "vercel" &&
                        (next.execution === "envd_http" ||
                          next.execution === "envd_ws")
                          ? {
                              snapshot:
                                next.snapshot ??
                                (vercelUsesCustom
                                  ? vercelDraft.current
                                  : "auto"),
                              timeout_seconds: next.timeout_seconds ?? 2700,
                            }
                          : {}),
                      })
                    }
                  />
                )}

                <SchemaFields
                  readOnly={readOnly}
                  schema={{
                    ...schema,
                    properties: Object.fromEntries(features),
                  }}
                  value={value}
                  onChange={change}
                />
              </fieldset>
              {integration.length > 0 && (
                <DisclosureSection
                  title={t("Advanced environment configuration")}
                >
                  <fieldset disabled={readOnly}>
                    <SchemaFields
                      readOnly={readOnly}
                      schema={{
                        ...schema,
                        properties: Object.fromEntries(integration),
                      }}
                      value={value}
                      onChange={change}
                    />
                  </fieldset>
                </DisclosureSection>
              )}
            </>
          )}
          {children}
        </ConfigurationGroup>
      )}
      {jsonMode && children}
    </FormSection>
  );
}
