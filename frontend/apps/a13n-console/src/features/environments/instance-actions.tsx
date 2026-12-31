import { PlayIcon, StopIcon, TrashIcon } from "@phosphor-icons/react";
import { useQueryClient } from "@tanstack/react-query";
import { MenuItem, MenuSeparator } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { data, ifMatch, type Schema } from "../../shared/api";
import { Confirm } from "../../shared/dialogs";

export function environmentLifecycleAvailability(
  environment: Schema["EnvironmentView"],
) {
  const managed = environment.kind === "managed";
  const { status } = environment;
  return {
    canStart:
      managed &&
      !!environment.supports_stop &&
      environment.provider_availability !== "app_disabled" &&
      status === "stopped",
    canStop: managed && !!environment.supports_stop && status === "ready",
    canDelete:
      (!managed || !!environment.supports_destroy) &&
      !["deleting", "deleted"].includes(status),
  };
}

/** The same confirmed lifecycle commands serve the list and inspector. */
export function EnvironmentLifecycleItems({
  environment,
  etag,
  canStart,
  canStop,
  canDelete,
}: {
  environment: Schema["EnvironmentView"];
  etag?: string;
  canStart: boolean;
  canStop: boolean;
  canDelete: boolean;
}) {
  const client = useClient(),
    cache = useQueryClient(),
    { t } = useTranslation();
  const name = environment.name;
  async function act(action: "start" | "stop" | "delete") {
    const http = client.workspace(environment.workspace_id);
    const request = {
      params: { path: { environment_id: environment.id } },
      headers: ifMatch(etag),
    };
    if (action === "start")
      await http
        .POST("/api/v1/environments/{environment_id}/start", request)
        .then(data);
    else if (action === "stop")
      await http
        .POST("/api/v1/environments/{environment_id}/stop", request)
        .then(data);
    else
      await http
        .DELETE("/api/v1/environments/{environment_id}", request)
        .then(data);
    await Promise.all([
      cache.invalidateQueries({ queryKey: ["environment", environment.id] }),
      cache.invalidateQueries({ queryKey: ["environments"] }),
      cache.invalidateQueries({ queryKey: ["run-options"] }),
    ]);
  }
  return (
    <>
      {canStart && (
        <Confirm
          subject={name}
          title={t("Start environment")}
          description={t("Resume this environment without starting a run.")}
          triggerNativeButton={false}
          triggerElement={
            <MenuItem
              closeOnClick={false}
              disabled={!!environment.failure?.permanent}
            >
              <PlayIcon aria-hidden="true" />
              {t("Start")}
            </MenuItem>
          }
          action={() => act("start")}
        />
      )}
      {canStop && (
        <Confirm
          subject={name}
          title={t("Stop environment")}
          description={t(
            "This stops the environment when no run is using it. A later run can resume it.",
          )}
          triggerNativeButton={false}
          triggerElement={
            <MenuItem
              closeOnClick={false}
              disabled={!!environment.failure?.permanent}
            >
              <StopIcon aria-hidden="true" />
              {t("Stop")}
            </MenuItem>
          }
          action={() => act("stop")}
        />
      )}
      {(canStart || canStop) && canDelete && <MenuSeparator />}
      {canDelete && (
        <Confirm
          subject={name}
          title={t("Delete environment")}
          description={t(
            "The environment is retired and cannot be used again. A managed environment is destroyed with its files; a registered device keeps running outside the Service. Environments in use by a run, or mounted by a session while still usable, cannot be deleted.",
          )}
          danger
          triggerNativeButton={false}
          triggerElement={
            <MenuItem closeOnClick={false} variant="destructive">
              <TrashIcon aria-hidden="true" />
              {t("Delete")}
            </MenuItem>
          }
          action={() => act("delete")}
        />
      )}
    </>
  );
}
