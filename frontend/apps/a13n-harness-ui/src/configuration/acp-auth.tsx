import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { useEffect, useRef, useState } from "react";
import { AcpInstallHint, type AcpPreset } from "./acp-presets";
import { Link, useNavigate, useSearchParams } from "react-router";
import { ErrorNotice } from "../shell/ui";
import {
  SettingsChoice,
  SettingsRow,
  SettingsSection,
} from "../shell/settings";
import { useTranslation } from "../i18n";
import { useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import { McpInput } from "../conversations/mcp-inputs";

export type AcpConnectionStatus =
  Schema<"AcpAuthStatus">["state"] | "checking" | "unavailable";

type AcpAuthTarget = { preset?: AcpPreset } & (
  | {
      agentId: string;
      candidate?: never;
      revision?: string;
      onStatus?: (status: AcpConnectionStatus) => void;
    }
  | {
      agentId?: never;
      candidate: Schema<"AcpAgentCandidate">;
      onReady: (ready: boolean, needsSignIn: boolean) => void;
    }
);

export function AcpAuth(target: AcpAuthTarget) {
  const { agentId, candidate, preset } = target;
  const { t } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const navigate = useNavigate();
  const [search] = useSearchParams();
  const returnThread = search.get("returnThread");
  const [methodId, setMethod] = useState("");
  const [reauth, setReauth] = useState(false);
  const [stopped, setStopped] = useState(false);
  const [skipAutoCheck, setSkipAutoCheck] = useState(false);
  const params = { path: { agent_id: agentId ?? "" } };
  const loginRequest = useRef<AbortController>(null);
  const explicitProbe = useRef(false);
  useEffect(() => () => loginRequest.current?.abort(), []);
  const request = (body: Schema<"AcpAuthRequest">, signal?: AbortSignal) =>
    candidate
      ? result(
          client.POST("/api/acp-agents/preset-auth", {
            body: { ...candidate, ...body },
            signal,
          }),
        )
      : result(
          client.POST("/api/acp-agents/{agent_id}/auth", {
            params,
            body,
            signal,
          }),
        );
  const probeKey = [
    "acp-auth",
    agentId ?? candidate,
    target.candidate ? undefined : target.revision,
  ] as const;
  const forgetStatus = () =>
    queries.setQueryData<Schema<"AcpAuthStatus">>(probeKey, {
      state: "cancelled",
    });
  const probe = useQuery({
    queryKey: probeKey,
    queryFn: ({ signal }) => {
      const installedOnly = !explicitProbe.current;
      explicitProbe.current = false;
      return request(
        { action: "probe", installed_only: installedOnly },
        signal,
      );
    },
    enabled: preset?.availability === "installed" && !skipAutoCheck,
    staleTime: (query) =>
      query.state.data?.state === "cancelled" ? 0 : Infinity,
    refetchOnReconnect: false,
    refetchOnWindowFocus: false,
    retry: false,
  });
  const auth = useMutation({
    mutationFn: (body: Schema<"AcpAuthRequest">) => {
      forgetStatus();
      if (agentId) {
        // Account changes can invalidate an opted-in project catalog and quota snapshot.
        void queries.invalidateQueries({
          queryKey: ["acp-agent-options", "settings", agentId],
          refetchType: "none",
        });
        void queries.invalidateQueries({
          queryKey: ["acp-agent-usage", agentId],
          refetchType: "none",
        });
      }
      loginRequest.current = new AbortController();
      return request(body, loginRequest.current.signal);
    },
    onSuccess: (operation) => {
      if (
        loginRequest.current?.signal.aborted ||
        operation.state === "cancelled"
      ) {
        setStopped(true);
        return;
      }
      setReauth(false);
      explicitProbe.current = true;
      void probe.refetch();
      if (agentId) {
        void queries.invalidateQueries({
          queryKey: ["acp-agent-usage", agentId],
        });
      }
    },
    onSettled: () => {
      loginRequest.current = null;
    },
  });
  const check = () => {
    setStopped(false);
    auth.reset();
    forgetStatus();
    explicitProbe.current = true;
    void probe.refetch();
  };
  const cancel = () => {
    setSkipAutoCheck(true);
    setStopped(true);
    if (auth.isPending) loginRequest.current?.abort();
    else void queries.cancelQueries({ queryKey: probeKey, exact: true });
  };
  const start = useMutation({
    mutationFn: () =>
      result(
        client.POST("/api/threads", {
          body: {
            defaults: {
              agent_id: agentId!,
              environment_profile_id: "environment-native",
              environment_bindings: [],
            },
          },
        }),
      ),
    onSuccess: (thread) =>
      navigate(`/threads/${encodeURIComponent(thread.thread_id)}?compose=1`),
  });
  const status =
    probe.isError || stopped || probe.data?.state === "cancelled"
      ? undefined
      : probe.data;
  const onStatus = target.candidate ? undefined : target.onStatus;
  const checking = auth.isPending || probe.isFetching;
  const readiness = checking ? "checking" : (status?.state ?? "unavailable");
  useEffect(() => {
    onStatus?.(readiness);
  }, [onStatus, readiness]);
  const ready = status?.state === "ready" && !checking;
  const canContinue = !checking && (ready || status?.state === "auth_required");
  const onReady = target.candidate ? target.onReady : undefined;
  useEffect(() => {
    onReady?.(canContinue, canContinue && status?.state === "auth_required");
  }, [canContinue, onReady, status?.state]);
  const methods = status?.methods ?? [];
  const method = methods.find(({ id }) => id === methodId) ?? methods[0];
  const signingIn =
    !stopped && auth.isPending && auth.variables?.action === "login";
  const inputs = useQuery({
    queryKey: ["acp-auth-inputs", agentId ?? candidate],
    enabled: signingIn,
    refetchInterval: signingIn ? 800 : false,
    queryFn: ({ signal }) =>
      candidate
        ? result(client.GET("/api/acp-agents/preset-auth/inputs", { signal }))
        : result(
            client.GET("/api/acp-agents/{agent_id}/auth/inputs", {
              params,
              signal,
            }),
          ),
  });
  const terminalCommand =
    method?.terminal_command ??
    method?.argv
      ?.map((argument) => `'${argument.replaceAll("'", "'\\''")}'`)
      .join(" ") ??
    "";
  const missing =
    status?.state === "executable_missing" ||
    (!status && preset?.availability === "missing");
  const npx =
    (!status && preset?.availability === "npx_fallback") ||
    (status?.state === "executable_missing" && !!preset?.install_command);
  const message = stopped
    ? t("Stopped waiting. Check again to verify the CLI connection.")
    : signingIn
      ? t("Waiting for CLI sign-in…")
      : auth.isPending
        ? t("Logging out…")
        : probe.isFetching
          ? t("Checking whether the Agent is ready…")
          : missing
            ? t("The configured executable was not found.")
            : status?.state === "auth_required"
              ? methods.length
                ? t("Sign in to use this Agent.")
                : t(
                    "Sign in with the CLI or configure its credentials on the Host, then check again.",
                  )
              : !status && !npx && !probe.error
                ? t("Check the executable before continuing.")
                : undefined;
  const content = (
    <>
      <SettingsRow
        label={ready ? t("Ready") : t("ACP connection")}
        description={
          ready ? (
            [status.agent_name, status.agent_version, status.default_model]
              .filter(Boolean)
              .join(" · ")
          ) : (
            <>
              {message && (
                <span role={checking ? "status" : undefined}>{message}</span>
              )}
              {npx && (
                <span className="block">
                  {t(
                    "The first check may download the adapter with npx and take a few minutes.",
                  )}
                </span>
              )}
            </>
          )
        }
      >
        {probe.isFetching || signingIn ? (
          <Button variant="outline" onClick={cancel}>
            {t("Cancel")}
          </Button>
        ) : ready && !candidate ? (
          returnThread ? (
            <Button
              render={
                <Link to={`/threads/${encodeURIComponent(returnThread)}`} />
              }
            >
              {t("Back to chat")}
            </Button>
          ) : (
            <Button
              disabled={start.isPending || auth.isPending}
              onClick={() => start.mutate()}
            >
              {t("Start chat")}
            </Button>
          )
        ) : (
          <Button
            variant="outline"
            disabled={auth.isPending || probe.isFetching}
            onClick={check}
          >
            {status || stopped || missing || probe.isError
              ? t("Check again")
              : t("Check connection")}
          </Button>
        )}
      </SettingsRow>
      {candidate && preset && (missing || npx) && (
        <SettingsRow
          label={t("Install on the Host")}
          description={<AcpInstallHint preset={preset} />}
        >
          {null}
        </SettingsRow>
      )}
      {!candidate &&
        ready &&
        (methods.length > 0 || status.logout_supported) && (
          <SettingsRow label={t("Agent account")}>
            {methods.length > 0 && (
              <Button
                variant="ghost"
                disabled={auth.isPending}
                onClick={() => setReauth(!reauth)}
              >
                {t("Re-authenticate")}
              </Button>
            )}
            {status.logout_supported && (
              <Button
                variant="outline"
                disabled={auth.isPending}
                onClick={() => auth.mutate({ action: "logout" })}
              >
                {t("Log out")}
              </Button>
            )}
          </SettingsRow>
        )}
      {(status?.state === "auth_required" || reauth) && method && (
        <>
          <SettingsChoice
            label={t("Login method")}
            description={method.description ?? undefined}
            value={method.id}
            disabled={auth.isPending}
            options={methods.map(({ id, name }) => ({
              value: id,
              label: name,
            }))}
            onValueChange={setMethod}
          />
          {method.kind === "terminal" ? (
            <SettingsRow
              label={t("Terminal login")}
              description={
                <>
                  {t(
                    "Use a terminal on the Host to sign in, then check the connection again.",
                  )}{" "}
                  <code style={{ overflowWrap: "anywhere" }}>
                    {terminalCommand}
                  </code>
                  {method.id === "agy-terminal" && (
                    <span className="mt-1 block">
                      {t(
                        "Open the Google sign-in URL in a browser, then paste the callback into the same terminal.",
                      )}
                    </span>
                  )}
                  {!!method.environment_keys?.length && (
                    <code> ({method.environment_keys.join(", ")})</code>
                  )}
                </>
              }
            >
              <Button
                variant="outline"
                onClick={() =>
                  void navigator.clipboard.writeText(terminalCommand)
                }
              >
                {t("Copy command")}
              </Button>
            </SettingsRow>
          ) : (
            <SettingsRow label={t("Agent account")}>
              <Button
                disabled={auth.isPending}
                onClick={() =>
                  auth.mutate({ action: "login", method_id: method.id })
                }
              >
                {method.kind === "browser"
                  ? t("Sign in with Google")
                  : t("Log in")}
              </Button>
            </SettingsRow>
          )}
        </>
      )}
      <ErrorNotice
        error={
          (stopped ? null : auth.error || probe.error) ||
          start.error ||
          (signingIn ? inputs.error : null)
        }
      />
      {signingIn &&
        inputs.data?.map((request) => (
          <McpInput
            key={request.request_id}
            threadId={request.thread_id}
            request={request}
            reconcile={() => void inputs.refetch()}
            submitResponse={(body) =>
              candidate
                ? result(
                    client.POST(
                      "/api/acp-agents/preset-auth/inputs/{request_id}/response",
                      {
                        params: { path: { request_id: request.request_id } },
                        body,
                      },
                    ),
                  )
                : result(
                    client.POST(
                      "/api/acp-agents/{agent_id}/auth/inputs/{request_id}/response",
                      {
                        params: {
                          path: {
                            agent_id: agentId!,
                            request_id: request.request_id,
                          },
                        },
                        body,
                      },
                    ),
                  )
            }
          />
        ))}
    </>
  );
  return candidate ? (
    content
  ) : (
    <SettingsSection title={t("Authentication")}>{content}</SettingsSection>
  );
}
