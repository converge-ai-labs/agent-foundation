import { useMutation } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { useEffect, type ReactNode } from "react";
import { XIcon } from "@phosphor-icons/react";
import { useTransport } from "../transport/context";
import { result } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import { useTranslation } from "../i18n";
import {
  SettingsChoice as ChoiceField,
  SettingsRow,
  UnavailableSettingsRow,
} from "../shell/settings";
import styles from "./environments.module.css";

import type { Schema } from "../transport/client";
import {
  BindingSummary,
  DefaultWorkingDirectory,
  EnvironmentBindings,
} from "./environment-bindings";
import { ProjectFolders } from "./project-folders";

import {
  changeLocalRoots,
  directoryCount,
  FULL_CONTROL_PROFILE_ID,
  selectedWorkingDirectory,
  localAliases,
  type EnvironmentSelection,
} from "./environment-selection";
export {
  invalidEnvironments,
  type EnvironmentSelection,
} from "./environment-selection";

type EnvironmentProfile =
  Schema<"ThreadSelectorCatalog">["environments"][number];

function profileLabel(
  profile: EnvironmentProfile,
  t: ReturnType<typeof useTranslation>["t"],
) {
  switch (profile.profile_id) {
    case "environment-native":
      return t("Full Control");
    case "environment-sandbox":
      return t("Sandbox");
    case "environment-envd":
      return t("Full Control · envd");
    case "environment-desktop":
      return t("Full Control · envd + Computer Use");
    default:
      return profile.name;
  }
}

/** Controlled draft only: the enclosing Project, Thread or Composer owns saving. */
export function EnvironmentsEditor({
  value,
  profiles = [],
  inheritedProfile,
  inheritLabel,
  allowUnsetDefault = false,
  requireWorkspace = false,
  checkLocalReadiness = false,
  localAcp = false,
  defaultDirectoryActions,
  directoriesUnavailable = false,
  onChange,
}: {
  value: EnvironmentSelection;
  profiles?: Schema<"ThreadSelectorCatalog">["environments"];
  inheritedProfile?: string;
  inheritLabel?: string;
  allowUnsetDefault?: boolean;
  requireWorkspace?: boolean;
  checkLocalReadiness?: boolean;
  localAcp?: boolean;
  defaultDirectoryActions?: ReactNode;
  directoriesUnavailable?: boolean;
  onChange: (patch: EnvironmentSelection) => void;
}) {
  const { t } = useTranslation();
  const roots = value.local_roots ?? [];
  const profileId = value.environment_profile_id ?? inheritedProfile;
  const profile = profiles.find((item) => item.profile_id === profileId);
  const inherited = profiles.find(
    (item) => item.profile_id === inheritedProfile,
  );
  const selected = selectedWorkingDirectory(value);
  const bindings = value.environment_bindings ?? [];
  const isFullControl = profileId === FULL_CONTROL_PROFILE_ID;
  const readiness: LocalReadinessTarget | null =
    checkLocalReadiness &&
    roots[0]?.trim() &&
    (profileId === "environment-native" || profileId === "environment-sandbox")
      ? { profileId, path: roots[0] }
      : null;
  return (
    <div className={styles.editor}>
      {directoriesUnavailable && (
        <p role="status" className="text-sm text-muted-foreground">
          {t("Working directories unavailable")}
        </p>
      )}
      <section
        className={styles.localEnvironment}
        aria-label={t("Local environment")}
      >
        <LocalFolders
          roots={roots}
          allowEmpty={!requireWorkspace || !!bindings.length}
          defaultIndex={localAliases(
            roots,
            bindings.map((item) => item.alias),
          ).indexOf(selected)}
          readiness={readiness}
          onChange={(next) => onChange(changeLocalRoots(value, next))}
        />
        {localAcp ? (
          <SettingsRow
            label={t("Local mode")}
            description={t(
              "Local ACP agents require Full Control, which runs as the server account without a sandbox.",
            )}
          >
            <span className="text-muted-foreground">
              {isFullControl
                ? t("Full Control")
                : t("{{name}} - Unavailable", {
                    name: profile
                      ? profileLabel(profile, t)
                      : (profileId ?? t("Default mode")),
                  })}
            </span>
          </SettingsRow>
        ) : (
          <ChoiceField
            label={t("Local mode")}
            description={
              profile?.mode === "full-control"
                ? t("Runs as the server account without a sandbox.")
                : profile?.description
            }
            value={value.environment_profile_id ?? ""}
            onValueChange={(environment_profile_id) =>
              onChange({
                environment_profile_id: environment_profile_id || undefined,
              })
            }
            options={[
              {
                value: "",
                label:
                  inheritLabel ??
                  (inherited
                    ? t("Use default ({{name}})", {
                        name: profileLabel(inherited, t),
                      })
                    : t("Use default")),
              },
              ...profiles.map((item) => ({
                value: item.profile_id,
                label: profileLabel(item, t),
              })),
              ...(value.environment_profile_id &&
              !profiles.some(
                (item) => item.profile_id === value.environment_profile_id,
              )
                ? [
                    {
                      value: value.environment_profile_id,
                      label: t("{{name}} - Unavailable", {
                        name: value.environment_profile_id,
                      }),
                      disabled: true,
                    },
                  ]
                : []),
            ]}
          />
        )}
        {localAcp && !isFullControl && !bindings.length && (
          <div className="pb-3">
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() =>
                onChange({ environment_profile_id: FULL_CONTROL_PROFILE_ID })
              }
            >
              {t("Use Full Control")}
            </Button>
          </div>
        )}
      </section>
      {localAcp ? (
        <section
          className={styles.localEnvironment}
          aria-label={t("Remote environments")}
        >
          <UnavailableSettingsRow
            label={t("Remote environments")}
            description={t(
              "Local ACP agents run on the Harness server without remote Devices.",
            )}
          />
          <BindingSummary bindings={bindings} defaultEnvironment={selected} />
        </section>
      ) : (
        <EnvironmentBindings
          bindings={bindings}
          localRoots={roots}
          defaultEnvironment={value.default_environment}
          allowEmpty={!requireWorkspace || roots.length > 0}
          onChange={(environment_bindings, default_environment) =>
            onChange({ environment_bindings, default_environment })
          }
        />
      )}
      {localAcp && bindings.length > 0 && (
        <div className={styles.remoteHeading}>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() =>
              onChange({
                ...(!isFullControl
                  ? { environment_profile_id: FULL_CONTROL_PROFILE_ID }
                  : {}),
                environment_bindings: [],
                ...(bindings.some((binding) => binding.alias === selected)
                  ? { default_environment: null }
                  : {}),
              })
            }
          >
            {isFullControl
              ? t("Remove remote environments")
              : t("Use Full Control and remove remote environments")}
          </Button>
        </div>
      )}
      {(!localAcp || !bindings.length) && (
        <DefaultWorkingDirectory
          value={value}
          allowUnsetDefault={allowUnsetDefault}
          onChange={(default_environment) => onChange({ default_environment })}
        >
          {defaultDirectoryActions}
        </DefaultWorkingDirectory>
      )}
    </div>
  );
}

type LocalReadinessTarget = {
  profileId: "environment-native" | "environment-sandbox";
  path: string;
};

function LocalFolders({
  roots,
  defaultIndex,
  allowEmpty,
  readiness,
  onChange,
}: {
  roots: readonly string[];
  defaultIndex: number;
  allowEmpty: boolean;
  readiness: LocalReadinessTarget | null;
  onChange: (paths: string[]) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const check = useMutation({
    mutationFn: (target: NonNullable<typeof readiness>) =>
      result(
        client.POST("/api/environments/preflight", {
          body: { profile_id: target.profileId, project_path: target.path },
        }),
      ),
  });
  const reset = check.reset;
  const profile = readiness?.profileId;
  const path = readiness?.path;
  useEffect(() => reset(), [profile, path, reset]);
  const current =
    readiness &&
    check.variables?.profileId === profile &&
    check.variables?.path === path;
  return (
    <ProjectFolders
      roots={roots.map((path) => ({ path }))}
      defaultIndex={defaultIndex}
      allowEmpty={allowEmpty}
      onChange={(next) => onChange(next.map(({ path }) => path))}
      headerAction={
        readiness && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            loading={!!current && check.isPending}
            onClick={() => check.mutate(readiness)}
          >
            {t("Check readiness")}
          </Button>
        )
      }
      resultNotice={
        readiness &&
        current && (
          <>
            <ErrorNotice error={check.error} />
            {check.data && (
              <div className={styles.readiness}>
                <div role="status">
                  <strong>
                    {check.data.ready
                      ? readiness.profileId === "environment-native"
                        ? t("Full Control mode")
                        : t("Sandbox check passed")
                      : t("Action required")}
                  </strong>
                  {readiness.profileId === "environment-native" ? (
                    <p>
                      {t("Directory access was not checked: {{path}}", {
                        path: readiness.path,
                      })}
                    </p>
                  ) : (
                    <p>
                      {t("Checked directory: {{path}}", {
                        path: readiness.path,
                      })}
                    </p>
                  )}
                  <p>{check.data.message}</p>
                  {check.data.instructions?.map((instruction) => (
                    <p key={instruction}>{instruction}</p>
                  ))}
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  aria-label={t("Dismiss")}
                  onClick={reset}
                >
                  <XIcon aria-hidden />
                </Button>
              </div>
            )}
          </>
        )
      }
    />
  );
}

export function EnvironmentsSummary({
  value,
  profiles = [],
}: {
  value: EnvironmentSelection;
  profiles?: Schema<"ThreadSelectorCatalog">["environments"];
}) {
  const { t } = useTranslation();
  const profile = profiles.find(
    (item) => item.profile_id === value.environment_profile_id,
  );
  const selected = selectedWorkingDirectory(value);
  const aliases = localAliases(
    value.local_roots ?? [],
    value.environment_bindings?.map((item) => item.alias),
  );
  return (
    <div className={styles.summary}>
      <section className={styles.summaryEnvironment}>
        <p className="font-medium">{t("Local - Harness server")}</p>
        <p className="text-muted-foreground">
          {`${profile ? profileLabel(profile, t) : (value.environment_profile_id ?? t("Default mode"))} - `}
          {value.local_roots?.length
            ? directoryCount(value.local_roots.length)
            : t("Chat files only")}
        </p>
        {(value.local_roots ?? []).map((path, index) => (
          <p key={path} className={styles.summaryPath}>
            {path}
            {aliases[index] === selected && (
              <span className="ml-2 text-muted-foreground">{t("Default")}</span>
            )}
          </p>
        ))}
        {selected === "thread-files" && <p>{t("Chat files - Default")}</p>}
      </section>
      <BindingSummary
        bindings={value.environment_bindings ?? []}
        defaultEnvironment={selected}
      />
    </div>
  );
}
