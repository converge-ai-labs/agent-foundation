import { useTranslation } from "../i18n";
import { useProjects, useSelectors } from "../transport/context";
import type { Schema } from "../transport/client";
import { SettingsChoice } from "../shell/settings";
import layout from "../shell/workbench.module.css";
import {
  EnvironmentsEditor,
  invalidEnvironments,
} from "../configuration/environments";
import { incompatibleAcpEnvironment } from "../configuration/environment-selection";
import { useThread } from "./queries";

type Configuration =
  Schema<"ThreadConfigurationView"> | Schema<"ResolvedThreadConfiguration">;
type Patch = Schema<"ThreadConfigurationPatch">;

export function useDirectoryModeLabels() {
  const { t } = useTranslation();
  return {
    custom: t("Custom"),
    project: t("Follow Project"),
    coordinator: t("Follow Coordinator"),
  };
}

export function withoutDirectories(patch: Patch) {
  const next = { ...patch };
  delete next.local_roots;
  delete next.environment_bindings;
  delete next.default_environment;
  return next;
}

export function customDirectories(
  value:
    | Pick<
        Patch,
        "local_roots" | "environment_bindings" | "default_environment"
      >
    | undefined,
): Patch {
  return {
    working_directory_mode: "custom",
    local_roots: value?.local_roots ?? [],
    environment_bindings: value?.environment_bindings ?? [],
    default_environment: value?.default_environment ?? null,
  };
}

export function rebaseDirectoryEdits(
  base: Configuration,
  latest: Configuration,
  patch: Patch,
): Patch {
  const following =
    latest.working_directory_mode === "project" ||
    latest.working_directory_mode === "coordinator";
  const editsDirectories =
    patch.working_directory_mode === "custom" ||
    "local_roots" in patch ||
    "environment_bindings" in patch ||
    "default_environment" in patch;
  if (!following || !editsDirectories) return patch;
  return { ...patch, ...customDirectories({ ...base, ...patch }) };
}

export function useEnvironmentFields({
  configuration,
  latest,
  patch,
  coordinatorThreadId,
  directoriesAvailable = true,
  acp,
  onChange,
}: {
  configuration: Configuration;
  latest: Configuration;
  patch: Patch;
  coordinatorThreadId?: string | null;
  directoriesAvailable?: boolean;
  acp: boolean;
  onChange: (patch: Patch) => void;
}) {
  const { t } = useTranslation();
  const modes = useDirectoryModeLabels();
  const { data: selectors } = useSelectors();
  const { data: projects } = useProjects();
  const projectId =
    patch.project_id === undefined
      ? configuration.project_id
      : patch.project_id;
  const clearingProject =
    patch.project_id === null &&
    configuration.working_directory_mode === "project";
  const mode =
    patch.working_directory_mode ??
    (clearingProject ? "custom" : configuration.working_directory_mode) ??
    "custom";
  const currentMode = latest.working_directory_mode ?? "custom";
  const project = projects?.find((item) => item.project_id === projectId);
  const owner = useThread(
    mode === "coordinator" && currentMode !== "coordinator"
      ? (coordinatorThreadId ?? "")
      : "",
  );
  const ownerConfiguration = owner.data?.thread.configuration;
  const projectDirectories = {
    local_roots: project?.roots ?? [],
    environment_bindings: project?.defaults?.environment_bindings ?? [],
    default_environment: project?.defaults?.default_environment ?? null,
  };
  const followsCurrent =
    mode === currentMode && projectId === latest.project_id;
  const directories =
    mode === "custom"
      ? clearingProject
        ? projectDirectories
        : configuration
      : followsCurrent
        ? latest
        : mode === "project"
          ? projectDirectories
          : ownerConfiguration;
  const unavailable =
    mode !== "custom" &&
    (followsCurrent
      ? !directoriesAvailable
      : mode === "project"
        ? !project
        : !ownerConfiguration ||
          ownerConfiguration.working_directories_available === false);
  const environments = {
    ...configuration,
    ...directories,
    ...patch,
    environment_profile_id:
      patch.environment_profile_id ?? configuration.environment_profile_id,
  };
  const chooseMode = (nextMode: string) => {
    const next = withoutDirectories(patch);
    if (nextMode === "custom") {
      if (mode === "custom") return;
      onChange({
        ...next,
        ...customDirectories(unavailable ? undefined : environments),
      });
      return;
    }
    if (nextMode === "project" || nextMode === "coordinator") {
      if (nextMode === currentMode && projectId === latest.project_id)
        delete next.working_directory_mode;
      else next.working_directory_mode = nextMode;
      onChange(next);
    }
  };
  return {
    projectId,
    invalid:
      unavailable ||
      invalidEnvironments(environments) ||
      (acp && incompatibleAcpEnvironment(environments)),
    fields: (
      <>
        <SettingsChoice
          label={t("Working directory source")}
          value={mode}
          onValueChange={chooseMode}
          options={[
            ...(projectId ? [{ value: "project", label: modes.project }] : []),
            ...(coordinatorThreadId
              ? [{ value: "coordinator", label: modes.coordinator }]
              : []),
            { value: "custom", label: modes.custom },
          ]}
        />
        <div className={layout.fieldGroup}>
          <EnvironmentsEditor
            value={environments}
            localAcp={acp}
            readOnlyDirectories={mode !== "custom"}
            directoriesUnavailable={unavailable}
            profiles={selectors?.environments}
            inheritedProfile={configuration.environment_profile_id}
            inheritLabel={t("Keep chat local mode")}
            onChange={(value) => {
              const next = { ...patch, ...value };
              if (
                next.environment_profile_id ===
                configuration.environment_profile_id
              )
                delete next.environment_profile_id;
              onChange(next);
            }}
          />
          {acp &&
            mode !== "custom" &&
            !!environments.environment_bindings?.length && (
              <p className={layout.hint}>
                {t(
                  "ACP agents cannot use remote working directories. Choose Custom to edit them.",
                )}
              </p>
            )}
        </div>
      </>
    ),
  };
}
