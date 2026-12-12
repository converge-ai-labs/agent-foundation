import {
  Button,
  DisclosureSection,
  FormField,
  Input,
  SettingsRow,
} from "a13n-ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { allPages, data, ifMatch, rowTag, type Schema } from "../../shared/api";
import { Confirm } from "../../shared/dialogs";
import { ErrorNotice, StatePill } from "../../shared/feedback";
import { FormActions, FormSection } from "../../shared/forms";
import { IconTile, ProviderIcon, CopyButton } from "../../shared/identity";
import { EnvironmentConnectionDelete } from "./environment-connection-delete";
import { ProviderEditor, ProviderName } from "./provider-editor";
import styles from "./providers.module.css";

type Deployment = Schema["Deployment"];
type UpgradeTarget = Schema["DeploymentUpgrade"]["target"];
const collection = "/api/v1/cloudflare-deployments";
const running = (item: Deployment) =>
  ["deploying", "upgrading", "retiring"].includes(item.status);
export const activeDeployment = (item: Deployment) =>
  running(item) || item.status === "needs_attention";
const header = (item: Deployment) => ifMatch(rowTag(item));

export function useCloudflareDeployments(enabled: boolean) {
  const client = useClient();
  const cache = useQueryClient();
  const { workspace, can } = useWorkspace();
  const key = ["cloudflare-deployments", workspace.id];
  const http = client.workspace(workspace.id);
  const query = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) => {
      const read = (cursor?: string) =>
        http
          .GET(collection, { params: { query: { cursor } }, signal })
          .then(data);
      const first = await read();
      const items = await allPages((cursor) =>
        cursor ? read(cursor) : Promise.resolve(first),
      );
      return { available: first.available, items };
    },
    enabled: enabled && can("admin"),
    refetchInterval: (state) =>
      state.state.data?.items.some(running) ? 2000 : false,
  });
  // A durable transition can happen after a dialog closes or another replica acts.
  const published = query.data?.items
    .filter((item) => item.status === "ready")
    .map((item) => item.provider_id)
    .sort()
    .join();
  useEffect(() => {
    if (!enabled || published === undefined) return;
    void cache.invalidateQueries({
      queryKey: ["environment-providers", workspace.id],
    });
    void cache.invalidateQueries({
      queryKey: ["environment-provider-options", workspace.id],
    });
  }, [cache, enabled, published, workspace.id]);
  function refresh() {
    return Promise.all([
      cache.invalidateQueries({ queryKey: key }),
      cache.invalidateQueries({
        queryKey: ["environment-providers", workspace.id],
      }),
      cache.invalidateQueries({
        queryKey: ["environment-provider-options", workspace.id],
      }),
    ]);
  }
  return { query, http, refresh };
}

export function CloudflareDeploymentForm({ close }: { close: () => void }) {
  const { t } = useTranslation();
  const { http, refresh } = useCloudflareDeployments(false);
  const [name, setName] = useState("");
  const [account, setAccount] = useState("");
  const [token, setToken] = useState("");
  const [request, setRequest] = useState(() => crypto.randomUUID());
  const deploy = useMutation({
    mutationFn: (body: Schema["DeploymentCreate"]) =>
      http.POST(collection, { body }).then(data),
    gcTime: 0,
    onSuccess: () => {
      setToken("");
      void refresh();
      close();
    },
  });
  return (
    <ProviderEditor
      onSubmit={(event) => {
        event.preventDefault();
        if (
          !name.trim() ||
          !account.trim() ||
          !token.trim() ||
          deploy.isPending
        )
          return;
        deploy.mutate({
          name: name.trim(),
          account_id: account.trim().toLowerCase(),
          api_token: token.trim(),
          request_id: request,
        });
      }}
    >
      <ProviderName
        value={name}
        onChange={(value) => {
          setName(value);
          setRequest(crypto.randomUUID());
        }}
      />
      <FormSection title={t("Cloudflare account")}>
        <FormField
          label={t("Account ID")}
          description={t(
            "Find the 32-character ID in your Cloudflare dashboard.",
          )}
        >
          <Input
            value={account}
            onChange={(event) => {
              setAccount(event.target.value);
              setRequest(crypto.randomUUID());
            }}
            required
            pattern="[A-Fa-f0-9]{32}"
            spellCheck={false}
          />
        </FormField>
        <FormField
          label={t("Cloudflare API token")}
          description={t(
            "Use an account-scoped token with Workers Scripts and Containers write access. Service stores it encrypted for retries and cleanup.",
          )}
        >
          <Input
            type="password"
            autoComplete="new-password"
            maxLength={512}
            required
            value={token}
            onChange={(event) => setToken(event.target.value)}
          />
        </FormField>
      </FormSection>
      <ErrorNotice error={deploy.error} />
      <FormActions
        label={t("Deploy provider")}
        pending={deploy.isPending}
        disabled={!name.trim() || !account.trim() || !token.trim()}
        onCancel={close}
      />
    </ProviderEditor>
  );
}

const stages: Record<string, string> = {
  preflight: "Checking Cloudflare account",
  image: "Copying sandbox image",
  worker: "Deploying Cloudflare resources",
  smoke: "Checking container connectivity",
  remove_smoke: "Removing the verification container",
  publish: "Adding the environment provider",
};
const upgradeStages = {
  preflight: "Checking Cloudflare resources",
  image: stages.image,
  worker: "Updating the gateway worker",
  smoke: stages.smoke,
  remove_smoke: stages.remove_smoke,
  finalize_upgrade: "Recording the verified upgrade",
};
const cleanupStages: Record<string, string> = {
  smoke: "Removing the verification container",
  application: "Removing Cloudflare compute resources",
  namespace: "Removing environment state",
  worker: "Removing Cloudflare routing",
  image: "Removing the registry tag",
  finish: "Removing the environment provider",
};
const layouts = {
  deploy: stages,
  upgrade: upgradeStages,
  retire: cleanupStages,
};
const failures: Record<string, string> = {
  smoke_container_timeout: "The sandbox did not finish starting in time.",
  smoke_container_lost:
    "Cloudflare stopped the verification container before the check finished.",
  smoke_gateway_unavailable: "Service could not reach the Cloudflare gateway.",
  smoke_envd_handshake_failed:
    "The sandbox started, but Service could not connect to Envd.",
  cloudflare_authorization_required:
    "Cloudflare rejected the API token. Replace it with a token that can manage this account.",
  workers_subdomain_required:
    "Enable a workers.dev subdomain in your Cloudflare account, then retry.",
  deployment_tool_unavailable:
    "The Service operator must install and configure the deployment tools before retrying.",
  worker_ownership_mismatch:
    "A Cloudflare resource no longer matches this deployment. Check the resource in Cloudflare before retrying.",
  image_ownership_mismatch:
    "The registry tag no longer matches this deployment. Check the resource in Cloudflare before retrying.",
};

export function CloudflareDeployments({
  controller,
}: {
  controller: ReturnType<typeof useCloudflareDeployments>;
}) {
  const { t } = useTranslation();
  const items = controller.query.data?.items.filter(activeDeployment) ?? [];
  const ticking = items.some(running);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!ticking) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [ticking]);
  return (
    <>
      <ErrorNotice
        error={controller.query.error}
        retry={() => void controller.query.refetch()}
      />
      {items.length > 0 && (
        <section
          className={styles.cloudflareDeployments}
          aria-label={t("Cloudflare deployments")}
        >
          <h2>{t("Cloudflare deployments")}</h2>
          <ul>
            {items.map((item) => (
              <DeploymentItem
                key={item.id}
                item={item}
                now={now}
                controller={controller}
              />
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

function elapsed(milliseconds: number) {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000));
  return [Math.floor(seconds / 60), seconds % 60]
    .map((part) => String(part).padStart(2, "0"))
    .join(":");
}

function DeploymentItem({
  item,
  now,
  controller,
}: {
  item: Deployment;
  now: number;
  controller: ReturnType<typeof useCloudflareDeployments>;
}) {
  const { t } = useTranslation();
  const { http, refresh, query } = controller;
  const params = { path: { deployment_id: item.id } };
  const [token, setToken] = useState("");
  const [retryOpen, setRetryOpen] = useState(false);
  const retry = useMutation({
    mutationFn: (api_token: string) =>
      http
        .POST(`${collection}/{deployment_id}/retry`, {
          params,
          headers: header(item),
          body: api_token ? { api_token } : {},
        })
        .then(data),
    gcTime: 0,
    onSuccess: () => {
      setToken("");
      setRetryOpen(false);
      void refresh();
    },
  });
  const steps = Object.entries(layouts[item.operation]).filter(
    ([stage]) => !(stage === "image" && item.upgrade_target === "worker"),
  );
  const step = steps.findIndex(([stage]) => stage === item.stage);
  const attention = item.status === "needs_attention";
  const available = query.data?.available === true && !item.cancel_requested;
  const backoff = !attention && item.attempts > 0 && !item.in_flight;
  const canRetry = available && (attention || backoff);
  const initial = item.operation === "deploy";
  const reason =
    item.error && item.error !== "smoke_waiting"
      ? t(
          failures[item.error] ??
            "This step did not complete. Retry to continue.",
        )
      : null;
  const stop = initial && !attention;
  const cancelUpgrade = item.operation === "upgrade";
  return (
    <li className={styles.cloudflareDeployment}>
      <IconTile size={32}>
        <ProviderIcon type="cloudflare" />
      </IconTile>
      <div className={styles.cloudflareDeploymentIdentity}>
        <div>
          <strong>{item.name}</strong>
          <StatePill state={item.status} />
        </div>
        <p>
          {step >= 0
            ? t("Step {{step}} of {{total}} · {{label}}", {
                step: step + 1,
                total: steps.length,
                label: t(steps[step][1]),
              })
            : t("Waiting for Service")}
        </p>
        {!attention && (
          <p className={styles.deploymentTime}>
            {t(initial ? "Elapsed {{time}}" : "Last update {{time}} ago", {
              time: elapsed(
                now - Date.parse(initial ? item.created_at : item.updated_at),
              ),
            })}
            {" · "}
            {t("Continues in the background")}
          </p>
        )}
        {reason && (attention || item.attempts > 0) && (
          <p className={styles.deploymentIssue} title={item.error ?? undefined}>
            {reason}{" "}
            {backoff &&
              t("Retry in {{time}} · attempt {{attempt}} of {{total}}", {
                time: elapsed(Date.parse(item.due_at) - now + 999),
                attempt: Math.min(item.attempts + 1, item.max_attempts),
                total: item.max_attempts,
              })}
          </p>
        )}
        {item.operation === "retire" && (
          <p>
            {t("Cleanup confirmed for {{count}} of {{total}} resources", {
              count: Object.values(item.cleanup).filter(
                (state) => state !== "pending",
              ).length,
              total: Object.keys(item.cleanup).length,
            })}
          </p>
        )}
      </div>
      <div className={styles.cloudflareDeploymentActions}>
        {canRetry && !retryOpen && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setRetryOpen(true)}
          >
            {t(attention ? "Retry" : "Retry now")}
          </Button>
        )}
        {item.cancel_requested ? (
          <Button type="button" size="sm" variant="ghost" disabled>
            {t("Stopping…")}
          </Button>
        ) : (
          ((available && initial) ||
            (query.data?.available && cancelUpgrade)) && (
            <Confirm
              title={t(
                cancelUpgrade
                  ? "Cancel upgrade"
                  : stop
                    ? "Stop and remove"
                    : "Remove deployment",
              )}
              trigger={t(
                cancelUpgrade
                  ? "Cancel upgrade"
                  : stop
                    ? "Stop and remove"
                    : "Remove deployment",
              )}
              triggerVariant="ghost"
              danger={!cancelUpgrade}
              subject={item.name}
              description={t(
                cancelUpgrade
                  ? "Stop the upgrade. Changes already sent to Cloudflare are kept, and the provider stays available."
                  : "Stop the deployment and remove the Cloudflare resources it created.",
              )}
              action={() =>
                (cancelUpgrade
                  ? http.POST(`${collection}/{deployment_id}/cancel-upgrade`, {
                      params,
                      headers: header(item),
                    })
                  : http.POST(`${collection}/{deployment_id}/retire`, {
                      params,
                      headers: header(item),
                    })
                ).then(data)
              }
              onSuccess={() => void refresh()}
              retry={() => void refresh()}
            />
          )
        )}
      </div>
      {retryOpen && available && (
        <form
          className={styles.cloudflareRetry}
          onSubmit={(event) => {
            event.preventDefault();
            if (canRetry && !retry.isPending) retry.mutate(token.trim());
          }}
        >
          <FormField label={t("New Cloudflare API token (optional)")}>
            <Input
              type="password"
              value={token}
              autoComplete="new-password"
              maxLength={512}
              onChange={(event) => setToken(event.target.value)}
            />
          </FormField>
          <ErrorNotice error={retry.error} retry={() => void refresh()} />
          <FormActions
            label={t(attention ? "Retry" : "Retry now")}
            pending={retry.isPending}
            disabled={!canRetry}
            onCancel={() => {
              setToken("");
              setRetryOpen(false);
            }}
          />
        </form>
      )}
    </li>
  );
}

export function CloudflareDeploymentDetails({
  item,
  controller,
  disabled,
  close,
}: {
  item: Deployment;
  controller: ReturnType<typeof useCloudflareDeployments>;
  disabled?: boolean;
  close: () => void;
}) {
  const { t } = useTranslation();
  const [token, setToken] = useState("");
  const { http, refresh } = controller;
  const upgrade = useMutation({
    mutationFn: (target: UpgradeTarget) =>
      http
        .POST(`${collection}/{deployment_id}/upgrade`, {
          params: { path: { deployment_id: item.id } },
          headers: header(item),
          body: {
            target,
            target_fingerprint: item.target_fingerprint,
            ...(token.trim() ? { api_token: token.trim() } : {}),
          },
        })
        .then(data),
    gcTime: 0,
    onSuccess: () => {
      setToken("");
      void refresh();
      close();
    },
  });
  const actions: [UpgradeTarget, string][] = [];
  if (item.worker_update_available && item.envd_update_available)
    actions.push(["all", "Upgrade all"]);
  if (item.worker_update_available) actions.push(["worker", "Upgrade worker"]);
  if (item.envd_update_available) actions.push(["envd", "Upgrade Envd"]);
  const version = (
    current: number | string | null,
    target: number | string | null,
    updateAvailable: boolean,
  ) =>
    updateAvailable
      ? t("{{current}} · target {{target}}", {
          current: current ?? t("Unknown"),
          target: target ?? t("Unknown"),
        })
      : (current ?? t("Unknown"));
  function fact(label: string, value: string | number, copy = false) {
    return (
      <SettingsRow label={t(label)} stackOnNarrow={false}>
        <span className={styles.fact}>
          <span
            className={copy ? styles.factMono : styles.factValue}
            title={String(value)}
          >
            {value}
          </span>
          {copy && (
            <CopyButton
              iconOnly
              value={String(value)}
              copyLabel={t("Copy endpoint")}
            />
          )}
        </span>
      </SettingsRow>
    );
  }
  return (
    <FormSection title={t("Cloudflare deployment")}>
      {fact("Account ID", item.account_id)}
      {fact("Worker name", item.worker_name)}
      {item.endpoint && fact("Endpoint", item.endpoint, true)}
      {fact(
        "Envd version",
        version(
          item.envd_version,
          item.target_envd_version,
          item.envd_update_available,
        ),
      )}
      {fact(
        "Gateway worker revision",
        version(
          item.gateway_revision,
          item.target_gateway_revision,
          item.worker_update_available,
        ),
      )}
      {item.status === "ready" && actions.length > 0 && (
        <div className={styles.deploymentUpgrade}>
          <DisclosureSection
            title={t("Replace the Cloudflare API token (optional)")}
          >
            <FormField label={t("New Cloudflare API token (optional)")}>
              <Input
                type="password"
                autoComplete="new-password"
                maxLength={512}
                value={token}
                onChange={(event) => setToken(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") event.preventDefault();
                }}
              />
            </FormField>
          </DisclosureSection>
          <div className={styles.cloudflareDeploymentActions}>
            {actions.map(([target, label]) => (
              <Button
                key={target}
                type="button"
                size="sm"
                variant="outline"
                disabled={disabled || upgrade.isPending}
                loading={upgrade.isPending && upgrade.variables === target}
                onClick={() => upgrade.mutate(target)}
              >
                {t(label)}
              </Button>
            ))}
          </div>
          <ErrorNotice error={upgrade.error} retry={() => void refresh()} />
        </div>
      )}
    </FormSection>
  );
}

export function CloudflareDeploymentRemove({
  item,
  provider,
  controller,
  disabled,
  close,
}: {
  item: Deployment;
  provider: Schema["Provider"];
  controller: ReturnType<typeof useCloudflareDeployments>;
  disabled?: boolean;
  close: () => void;
}) {
  const { http, refresh, query } = controller;
  return (
    <EnvironmentConnectionDelete
      provider={provider}
      disabled={disabled || item.status !== "ready" || !query.data?.available}
      retire={() =>
        http
          .POST(`${collection}/{deployment_id}/retire`, {
            params: { path: { deployment_id: item.id } },
            headers: header(item),
          })
          .then(data)
      }
      onDeleted={() => {
        void refresh();
        close();
      }}
    />
  );
}
