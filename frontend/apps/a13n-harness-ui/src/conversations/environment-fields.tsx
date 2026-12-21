import { SegmentedControl } from "a13n-ui";
import { useTranslation } from "../i18n";
import { useProjects, useSelectors } from "../transport/context";
import type { Schema } from "../transport/client";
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

export type FollowDirectorySource = "project" | "coordinator";
type DirectorySource = FollowDirectorySource | "custom";

export function DirectorySourceControl({
  value,
  sources,
  onChange,
}: {
  value: DirectorySource;
  sources: readonly FollowDirectorySource[];
  onChange: (source: DirectorySource) => void;
}) {
  const { t } = useTranslation();
  const labels = useDirectoryModeLabels();
  if (!sources.length) return null;
  const label = t("Working directory source");
  return (
    <div className="grid min-w-0 justify-items-start gap-1.5 pb-3">
      <span aria-hidden="true" className="text-sm font-medium">
        {label}
      </span>
      <SegmentedControl
        label={label}
        value={value}
        onValueChange={(next) => {
          if (next === "custom" || next === "project" || next === "coordinator")
            onChange(next);
        }}
        options={[...sources, "custom" as const].map((source) => ({
          value: source,
          label: labels[source],
        }))}
        className="max-w-full flex-wrap max-sm:[&>[data-slot=toggle]]:px-1.5"
      />
      {value === "custom" && (
        <p className="text-xs text-muted-foreground">
          {t(
            "Custom directories stay fixed. Choose Follow to inherit updates.",
          )}
        </p>
      )}
    </div>
  );
}

export function withoutDirectories(patch: Patch) {
  const next = { ...patch };
  delete next.local_roots;
  delete next.environment_bindings;
  delete next.default_environment;
  delete next.browser_bindings;
  return next;
}

export function directoryBundle(
  value?: Pick<
    Patch,
    | "local_roots"
    | "environment_bindings"
    | "default_environment"
    | "browser_bindings"
  >,
) {
  return {
    local_roots: value?.local_roots ?? [],
    environment_bindings: value?.environment_bindings ?? [],
    default_environment: value?.default_environment ?? null,
    ...(value?.browser_bindings == null
      ? {}
      : { browser_bindings: value.browser_bindings }),
  };
}

function customDirectories(
  value?: Parameters<typeof directoryBundle>[0],
): Patch {
  return { working_directory_mode: "custom", ...directoryBundle(value) };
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
    "default_environment" in patch ||
    "browser_bindings" in patch;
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
    browser_bindings: project?.defaults?.browser_bindings,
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
    browser_bindings: undefined,
    ...directoryBundle(unavailable ? undefined : directories),
    ...patch,
    environment_profile_id:
      patch.environment_profile_id ?? configuration.environment_profile_id,
  };
  const chooseMode = (nextMode: DirectorySource) => {
    const next = withoutDirectories(patch);
    if (nextMode === "custom") {
      if (mode === "custom") return;
      onChange({
        ...next,
        ...customDirectories(unavailable ? undefined : environments),
      });
      return;
    }
    if (nextMode === currentMode && projectId === latest.project_id)
      delete next.working_directory_mode;
    else next.working_directory_mode = nextMode;
    onChange(next);
  };
  return {
    projectId,
    invalid:
      unavailable ||
      invalidEnvironments(environments) ||
      (acp && incompatibleAcpEnvironment(environments)),
    fields: (
      <>
        <DirectorySourceControl
          value={mode}
          onChange={chooseMode}
          sources={[
            ...(coordinatorThreadId ? ["coordinator" as const] : []),
            ...(projectId ? ["project" as const] : []),
          ]}
        />
        <EnvironmentsEditor
          value={environments}
          localAcp={acp}
          directoriesUnavailable={unavailable}
          profiles={selectors?.environments}
          inheritedProfile={configuration.environment_profile_id}
          inheritLabel={t("Keep chat local mode")}
          onChange={(value) => {
            const editsDirectories =
              "local_roots" in value ||
              "environment_bindings" in value ||
              "default_environment" in value ||
              "browser_bindings" in value;
            const next = {
              ...patch,
              ...(mode !== "custom" && editsDirectories
                ? customDirectories(unavailable ? undefined : environments)
                : {}),
              ...value,
            };
            if (
              next.environment_profile_id === undefined ||
              next.environment_profile_id ===
                configuration.environment_profile_id
            )
              delete next.environment_profile_id;
            onChange(next);
          }}
        />
      </>
    ),
  };
}
