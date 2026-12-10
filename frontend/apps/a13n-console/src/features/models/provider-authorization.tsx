import { FormSection } from "../../shared/forms";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, FormField, Input } from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { type Schema } from "../../shared/api";
import { AuthorizationLink } from "../../shared/authorization-link";
import { ErrorNotice } from "../../shared/feedback";
import { discoveryKey, modelApi } from "./api";

/** Provider-wide authorization; callback material lives only in this mounted editor. */
export function ProviderAuthorization({
  provider,
  configurationDirty = false,
}: {
  provider: Schema["Provider"];
  configurationDirty?: boolean;
}) {
  const { t } = useTranslation(),
    client = useClient(),
    cache = useQueryClient(),
    { can } = useWorkspace(),
    api = modelApi(client, provider.workspace_id),
    [attempt, setAttempt] = useState<Schema["AuthorizationStart"]>(),
    [callback, setCallback] = useState(""),
    [tokensCleared, setTokensCleared] = useState(false);
  const queryKey = [
    "model-provider-authorization",
    provider.workspace_id,
    provider.id,
  ];
  const status = useQuery({
    queryKey,
    queryFn: ({ signal }) => api.authorization(provider.id, signal),
  });
  const refresh = () => cache.invalidateQueries({ queryKey });
  const clearModels = async () => {
    const key = discoveryKey(provider.workspace_id, provider.id);
    await cache.cancelQueries({ queryKey: key });
    cache.setQueryData(key, []);
    await cache.invalidateQueries({ queryKey: key, refetchType: "none" });
  };
  const pauseDiscovery = async () => {
    await cache.cancelQueries({ queryKey });
    cache.setQueryData<Schema["AuthorizationStatus"]>(queryKey, (current) =>
      current ? { ...current, pending: true } : current,
    );
    await clearModels();
  };
  const start = useMutation({
    gcTime: 0,
    mutationFn: (newRegistration: boolean) =>
      api.authorize(provider.id, newRegistration),
    onMutate: async () => {
      setCallback("");
      setAttempt(undefined);
      setTokensCleared(false);
      await pauseDiscovery();
    },
    onError: () => {
      void refresh();
    },
    onSuccess: (value) => {
      setAttempt(value);
      void refresh();
    },
  });
  const complete = useMutation({
    gcTime: 0,
    mutationFn: () => {
      if (!attempt) throw new Error(t("Start authorization first."));
      const callback_url = callback;
      // Clear before dispatch: mutation variables and cache never retain the pasted secret.
      setCallback("");
      return api.completeAuthorization(provider.id, {
        attempt_id: attempt.attempt_id,
        callback_url,
      });
    },
    onSuccess: async (value) => {
      await clearModels();
      setAttempt(undefined);
      start.reset();
      cache.setQueryData(queryKey, value);
      void refresh();
      void cache.invalidateQueries({
        queryKey: discoveryKey(provider.workspace_id, provider.id),
      });
    },
    onError: () => {
      void refresh();
    },
  });
  const disconnect = useMutation({
    gcTime: 0,
    mutationFn: () => api.disconnect(provider.id),
    onMutate: async () => {
      setCallback("");
      setAttempt(undefined);
      start.reset();
      complete.reset();
      await pauseDiscovery();
    },
    onError: () => {
      void refresh();
    },
    onSuccess: (value) => {
      cache.setQueryData<Schema["AuthorizationStatus"]>(queryKey, (current) =>
        current
          ? { ...current, state: "disconnected", pending: false }
          : current,
      );
      setTokensCleared(value.local_tokens_cleared === true);
      void refresh();
    },
  });
  const writable = can("write") && !configurationDirty,
    busy = start.isPending || complete.isPending || disconnect.isPending,
    connected = status.data?.state === "connected",
    reauthenticate = status.data?.state === "reauthentication_required",
    chatgpt = provider.type === "openai_chatgpt",
    google = provider.type === "google_ai_plan";
  const message = status.data?.message;
  const guidance =
    google && reauthenticate
      ? message ===
        "Sign in again on this machine. Google AI Ultra requires reconnecting every 7 days."
        ? t(
            "Sign in again on this machine. Google AI Ultra requires reconnecting every 7 days.",
          )
        : message ===
            "Google did not grant full access. Sign in again and approve the Gemini permission."
          ? t(
              "Google did not grant full access. Sign in again and approve the Gemini permission.",
            )
          : t("Sign in again to restore Google AI Plan access.")
      : message;
  return (
    <FormSection
      title={
        chatgpt
          ? t("ChatGPT authorization")
          : google
            ? t("Google AI Plan authorization")
            : t("Authorization")
      }
      description={t("Shared by this workspace, not a personal connection.")}
    >
      {configurationDirty && (
        <p className="text-xs leading-relaxed text-muted-foreground">
          {t(
            "Save configuration changes before starting or completing sign-in.",
          )}
        </p>
      )}
      <p role="status" className="text-sm">
        {attempt
          ? t("Waiting for sign-in")
          : status.isPending
            ? t("Checking authorization…")
            : (status.data?.email ??
              t(
                connected
                  ? "Connected"
                  : reauthenticate
                    ? "Sign-in required"
                    : "Not connected",
              ))}
      </p>
      {guidance && (
        <p className="text-xs leading-relaxed text-muted-foreground">
          {guidance}
        </p>
      )}
      {google && !connected && !attempt && !reauthenticate && (
        <p className="text-xs leading-relaxed text-muted-foreground">
          {t(
            "Google requires an approved app, a personal Gmail account that pays for Ultra, a verified age of 18 or older, and a supported region. Eligible apps and models share a separate monthly allowance.",
          )}{" "}
          <a
            className="underline"
            href="https://aistudio.google.com/docs/terms#unpaid-services"
            target="_blank"
            rel="noreferrer"
          >
            {t("Google’s Unpaid Services terms")}
          </a>{" "}
          {t(
            "Prompts, code context, tool calls, and responses may be logged and used to improve Google products and models. Avoid confidential or regulated code.",
          )}
        </p>
      )}
      {attempt && (
        <>
          <AuthorizationLink
            url={attempt.authorization_url}
            expiresAt={attempt.expires_at}
          />
          <FormField
            label={t("Complete callback URL")}
            description={t(
              "After signing in, copy the entire URL from the browser address bar, even if the loopback page cannot be reached.",
            )}
          >
            <Input
              type="password"
              autoComplete="off"
              spellCheck={false}
              maxLength={16384}
              placeholder={
                chatgpt
                  ? "http://127.0.0.1:1456/auth/callback?code=…&state=…"
                  : undefined
              }
              value={callback}
              disabled={busy || !writable}
              onChange={(event) => setCallback(event.target.value)}
              onKeyDown={(event) => {
                if (event.key !== "Enter") return;
                event.preventDefault();
                if (callback.trim() && !busy && writable) complete.mutate();
              }}
            />
          </FormField>
        </>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {attempt && (
          <Button
            type="button"
            variant="outline"
            disabled={!callback.trim() || busy || !writable}
            loading={complete.isPending}
            onClick={() => complete.mutate()}
          >
            {t("Complete sign-in")}
          </Button>
        )}
        <Button
          type="button"
          variant={attempt ? "ghost" : "outline"}
          disabled={busy || !writable}
          loading={start.isPending}
          onClick={() => {
            complete.reset();
            start.mutate(false);
          }}
        >
          {t(
            connected || attempt
              ? "Restart authorization"
              : reauthenticate && google
                ? "Sign in again"
                : chatgpt
                  ? "Continue with ChatGPT"
                  : "Authorize",
          )}
        </Button>
        {chatgpt && status.data?.client_id && (
          <Button
            type="button"
            variant="ghost"
            disabled={busy || !writable}
            onClick={() => {
              complete.reset();
              start.mutate(true);
            }}
          >
            {t("Use another ChatGPT account")}
          </Button>
        )}
        {(connected ||
          attempt ||
          status.data?.state === "reauthentication_required") && (
          <Button
            type="button"
            variant="ghost"
            disabled={busy || !writable}
            loading={disconnect.isPending}
            onClick={() => disconnect.mutate()}
          >
            {t(attempt && !connected ? "Cancel authorization" : "Disconnect")}
          </Button>
        )}
      </div>
      {chatgpt && tokensCleared && (
        <p role="status" className="text-sm">
          {t(
            "Local tokens were cleared. Manage remote access in ChatGPT settings.",
          )}
        </p>
      )}
      <ErrorNotice
        error={
          status.error ?? start.error ?? complete.error ?? disconnect.error
        }
      />
    </FormSection>
  );
}
