import { createQueries, recoverQueries } from "./transport/query-recovery";
import {
  verifyListenerStatus,
  IncompatibleStatusError,
} from "./listener-status";
import { AppearanceProvider } from "./appearance/react";
import { LanguageProvider, LanguageChoice } from "./i18n/language";
import { useTranslation } from "./i18n";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { BrowserRouter } from "react-router";
import {
  AppPluginsProvider,
  clearAppSession,
  inventoryKey,
} from "./app-plugins/registry";
import { AppSkinProvider } from "./app-plugins/skins";
import { GuestApp } from "./guest-app";
import { DebugProvider } from "./shell/debug";
import { getConfirmCloseInAppWindow } from "./shell/exit-confirmation";
import { isStandalone, reloadDocument } from "./page-lifecycle";
import { QueryClientProvider } from "@tanstack/react-query";
import { Button, Logo } from "a13n-ui";
import {
  ApiError,
  NetworkError,
  createTransport,
  result,
  type Schema,
} from "./transport/client";
import {
  ConnectionNotice,
  ConnectivityContext,
  useConnectivity,
} from "./shell/connection";
import { Startup } from "./shell/startup";
import { VoiceProvider } from "./voice";
import { TransportContext } from "./transport/context";
import {
  DraftContext,
  DraftStore,
  hasAnyDirtyDrafts,
} from "./configuration/drafts";
import { Workbench } from "./shell/workbench";
import { NotificationsProvider } from "./shell/notifications";
import { disablePush } from "./shell/push";
import { ComposerDrafts } from "./conversations/composer";
import { NewConversationDrafts } from "./conversations/new-conversation";
import { NewDraftStore } from "./conversations/new-draft";
import { ChildControlsProvider } from "./conversations/child-controls";
import { FileBuffers, type FileBuffer } from "./native/buffer";
import type { ThreadDraft } from "./conversations/draft";
import { TextField } from "./shell/ui";
import styles from "./shell/workbench.module.css";

const KEY_STORAGE = "a13n-harness-ui.api-key";
const PUSH_CLEANUP_WARNING =
  "Couldn't turn off background alerts. Task previews may still arrive. Block this site's notifications in your browser settings.";
export function initialKey(): string {
  const fragment = new URLSearchParams(window.location.hash.slice(1));
  const key = fragment.get("api_key");
  if (key !== null) {
    fragment.delete("api_key");
    const rest = fragment.toString();
    window.history.replaceState(
      null,
      "",
      window.location.pathname +
        window.location.search +
        (rest ? `#${rest}` : ""),
    );
    return key;
  }
  try {
    return window.localStorage.getItem(KEY_STORAGE) ?? "";
  } catch {
    return "";
  }
}
function retainKey(key: string) {
  try {
    if (key) localStorage.setItem(KEY_STORAGE, key);
    else localStorage.removeItem(KEY_STORAGE);
  } catch {
    /* Authentication does not require browser storage. */
  }
}
export function BrowserApp() {
  return (
    <AppearanceProvider>
      <LanguageProvider>
        <BrowserContent />
      </LanguageProvider>
    </AppearanceProvider>
  );
}
function BrowserContent() {
  const shareId = /^\/share\/([^/]+)(?:\/|$)/.exec(
    window.location.pathname,
  )?.[1];
  return (
    <DebugProvider>
      {shareId ? <GuestApp shareId={shareId} /> : <OwnerApp />}
    </DebugProvider>
  );
}

function OwnerApp() {
  const { t } = useTranslation();
  // Consume and remove the URL credential before mounting the router or any network consumer.
  const [key, setKey] = useState(initialKey);
  const [input, setInput] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState<Schema<"ListenerStatus"> | null>(null);
  const [error, setError] = useState<{
    text: string;
    local: boolean;
    status?: number;
  }>();
  const errorText = error
    ? error.status !== undefined
      ? t("Request failed ({{status}}).", { status: error.status })
      : error.local
        ? t(error.text)
        : error.text
    : "";
  const [pushWarning, setPushWarning] = useState("");
  const [connecting, setConnecting] = useState(true);
  const hadAccess = useRef(false);
  const appModuleLoaded = useRef(false);
  const revokingAppSession = useRef(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const allowAppInventory = useCallback(() => !revokingAppSession.current, []);
  const markAppModuleLoaded = useCallback(() => {
    appModuleLoaded.current = true;
  }, []);
  const [access, setAccess] = useState<"checking" | "login" | "unavailable">(
    "checking",
  );
  const drafts = useRef(new DraftStore());
  const composers = useRef(new Map<string, ThreadDraft>());
  const [newConversations] = useState(() => {
    const store = new NewDraftStore();
    // Restore before any route mounts, including a saved Thread whose first
    // submission was interrupted by a reload.
    store.get(composers.current);
    return store;
  });
  const files = useRef(new Map<string, FileBuffer>());
  const authenticated = useRef(false);
  const reloadingForLogout = useRef(false);
  useLayoutEffect(() => {
    authenticated.current = status !== null;
  }, [status]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      const current = newConversations.current?.composer;
      const retained = new Set(composers.current.values());
      if (current) retained.add(current);
      if (
        hasAnyDirtyDrafts(drafts.current) ||
        [...files.current.values()].some(
          (entry) => entry.dirty || entry.uncertain || entry.saving,
        ) ||
        [...retained].some((draft) =>
          draft.hasUnrecoverableInput(newConversations.isSavedLocally(draft)),
        ) ||
        (authenticated.current &&
          !reloadingForLogout.current &&
          isStandalone() &&
          getConfirmCloseInAppWindow())
      )
        event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [newConversations]);
  const [queries] = useState(createQueries);
  const transportRef = useRef<ReturnType<typeof createTransport> | null>(null);
  const unauthorized = useCallback(() => {
    if (revokingAppSession.current) return;
    void disablePush().catch(() => {
      setPushWarning(PUSH_CLEANUP_WARNING);
    });
    transportRef.current?.close();
    setStatus(null);
    setAccess("login");
    setError({
      text: hadAccess.current
        ? "Access expired. Enter the API key printed by this server."
        : key
          ? "This instance key wasn't accepted. Check it and try again."
          : "",
      local: true,
    });
    setConnecting(false);
    void queries.cancelQueries();
    queries.clear();
  }, [queries, key]);
  const transport = useMemo(
    () => createTransport(key, unauthorized),
    [key, unauthorized, attempt],
  );
  transportRef.current = transport;
  const connection = useConnectivity(transport.connectivity);
  useEffect(() => {
    let bootstrapped = false;
    setStatus(null);
    setError(undefined);
    setConnecting(true);
    const stopRecovery = recoverQueries(queries, transport.connectivity);
    const stop = transport.connectivity.start(
      async (signal) => {
        const next = await result(
          transport.probeClient.GET("/api/status", { signal }),
        );
        verifyListenerStatus(next);
        return () => {
          if (bootstrapped) return;
          bootstrapped = true;
          setError(undefined);
          hadAccess.current = true;
          retainKey(key);
          queries.setQueryData(["status"], next);
          setStatus(next);
          setConnecting(false);
        };
      },
      (failure) => {
        // Authentication owns the key-entry and expired-access messages.
        if (failure instanceof ApiError && failure.status === 401) return;
        bootstrapped = false;
        setStatus(null);
        setAccess((current) => (current === "login" ? current : "unavailable"));
        setError({
          text:
            failure instanceof Error ? failure.message : "Connection failed.",
          status:
            failure instanceof ApiError && failure.localFallback
              ? failure.status
              : undefined,
          local:
            failure instanceof IncompatibleStatusError ||
            failure instanceof NetworkError ||
            !(failure instanceof Error),
        });
        setConnecting(false);
      },
    );
    return () => {
      stopRecovery();
      stop();
      transport.close();
    };
  }, [transport, key, queries]);
  const forget = async () => {
    if (revokingAppSession.current) return;
    revokingAppSession.current = true;
    setLoggingOut(true);
    setPushWarning("");
    try {
      // Stop cookie renewal before revocation, while retaining the owner transport.
      await queries.cancelQueries({ queryKey: inventoryKey });
      await Promise.all([
        disablePush(transport).catch(() =>
          setPushWarning(PUSH_CLEANUP_WARNING),
        ),
        clearAppSession(transport).catch(() => {
          /* Cookie authorization expires independently. */
        }),
      ]);
      transport.close();
      hadAccess.current = false;
      retainKey("");
      setInput("");
      setKey("");
      setAccess("login");
      queries.clear();
      setStatus(null);
      setAttempt((value) => value + 1);
      if (appModuleLoaded.current) {
        reloadingForLogout.current = true;
        try {
          reloadDocument();
        } finally {
          reloadingForLogout.current = false;
        }
      }
    } finally {
      // The browser can leave this page open after a canceled beforeunload prompt.
      revokingAppSession.current = false;
      setLoggingOut(false);
    }
  };
  return (
    <QueryClientProvider client={queries}>
      <ConnectivityContext value={transport.connectivity}>
        <TransportContext.Provider value={transport}>
          <DraftContext.Provider value={drafts.current}>
            <ComposerDrafts.Provider value={composers.current}>
              <NewConversationDrafts.Provider value={newConversations}>
                <ChildControlsProvider>
                  <FileBuffers.Provider value={files.current}>
                    {status ? (
                      <BrowserRouter>
                        <AppPluginsProvider
                          markModuleLoaded={markAppModuleLoaded}
                          enabled={!loggingOut}
                          allowInventory={allowAppInventory}
                        >
                          <AppSkinProvider>
                            <NotificationsProvider>
                              <VoiceProvider>
                                <Workbench
                                  status={status}
                                  forget={forget}
                                  unauthorized={unauthorized}
                                />
                              </VoiceProvider>
                            </NotificationsProvider>
                          </AppSkinProvider>
                        </AppPluginsProvider>
                      </BrowserRouter>
                    ) : access === "checking" &&
                      attempt === 0 &&
                      connection.notice === "hidden" ? null : access !==
                      "login" ? (
                      <Startup
                        error={errorText}
                        connecting={connecting}
                        retry={() => {
                          setError(undefined);
                          setConnecting(true);
                          connection.retryNow();
                        }}
                      />
                    ) : (
                      <main className={styles.access}>
                        <div className={styles.accessCard}>
                          <div className={styles.accessBrand}>
                            <Logo alt="" width={24} height={24} />
                            <span>Harness</span>
                          </div>
                          <LanguageChoice />
                          <ConnectionNotice />
                          <h1>{t("Log in to Harness UI")}</h1>
                          <p>
                            {t(
                              "Use the login key printed by your Harness server, not a model API key.",
                            )}
                          </p>
                          {pushWarning && <p role="alert">{t(pushWarning)}</p>}
                          <form
                            className={styles.stack}
                            onSubmit={(event) => {
                              event.preventDefault();
                              if (!input.trim() || connecting) return;
                              hadAccess.current = false;
                              setKey(input);
                              setAttempt((value) => value + 1);
                            }}
                          >
                            <TextField
                              label={t("Instance API key")}
                              type="password"
                              autoFocus
                              value={input}
                              onChange={setInput}
                            />
                            {errorText && (
                              <p role="alert" className={styles.accessError}>
                                {errorText}
                              </p>
                            )}
                            <Button
                              type="submit"
                              loading={connecting}
                              disabled={!input.trim()}
                            >
                              {t("Log in")}
                            </Button>
                          </form>
                          {drafts.current.size > 0 && (
                            <p>
                              {t(
                                "Your edits are still here. Log in without reloading to keep them.",
                              )}
                            </p>
                          )}
                        </div>
                      </main>
                    )}
                  </FileBuffers.Provider>
                </ChildControlsProvider>
              </NewConversationDrafts.Provider>
            </ComposerDrafts.Provider>
          </DraftContext.Provider>
        </TransportContext.Provider>
      </ConnectivityContext>
    </QueryClientProvider>
  );
}
