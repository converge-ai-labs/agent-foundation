import {
  createContext,
  useContext,
  useEffect,
  useEffectEvent,
  useRef,
  useSyncExternalStore,
} from "react";
import { Button } from "a13n-ui";
import { CheckCircleIcon, WifiSlashIcon } from "@phosphor-icons/react";
import { useTranslation } from "../i18n";
import type { ConnectivityStore } from "../transport/connectivity";
import styles from "./workbench.module.css";

export const ConnectivityContext = createContext<ConnectivityStore | null>(
  null,
);
const subscribe = () => () => {};
const noop = () => {};
const local = {
  phase: "reachable",
  notice: "hidden",
  recoveryEpoch: 0,
  verification: 0,
} as const;
const localSnapshot = () => local;
const showLocal = () => false;

export function useConnectivity(explicit?: ConnectivityStore) {
  const store = useContext(ConnectivityContext);
  const connection = explicit ?? store;
  const state = useSyncExternalStore(
    connection?.subscribe ?? subscribe,
    connection?.getSnapshot ?? localSnapshot,
  );
  return {
    ...state,
    canSubmit: state.phase === "reachable",
    canSubmitNow: connection?.canSubmit ?? (() => true),
    owns: connection?.owns ?? showLocal,
    verified: connection?.verified ?? showLocal,
    release: connection?.release ?? noop,
    retryNow: connection?.retryNow ?? noop,
  };
}

/** Give a failed imperative read the same bounded recovery as a cached query. */
export function useReadRecovery(
  error: unknown,
  retry: () => void,
  scope: unknown,
) {
  const { canSubmit, verified, verification, recoveryEpoch, release } =
    useConnectivity();
  const attempted = useRef<{ epoch: number; scope: unknown } | undefined>(
    undefined,
  );
  const retryRead = useEffectEvent(retry);
  useEffect(() => {
    if (error == null) return;
    if (!canSubmit || !verified(error)) return;
    if (
      attempted.current?.epoch === recoveryEpoch &&
      attempted.current.scope === scope
    ) {
      release(error);
      return;
    }
    attempted.current = { epoch: recoveryEpoch, scope };
    retryRead();
  }, [canSubmit, error, recoveryEpoch, scope, verification, verified, release]);
}

export function ConnectionNotice() {
  const { t } = useTranslation();
  const { notice, retryNow } = useConnectivity();
  if (notice === "hidden") return null;
  const connected = notice === "reconnected";
  const Icon = connected ? CheckCircleIcon : WifiSlashIcon;
  return (
    <div
      role="status"
      aria-label={t("Server connection")}
      className={styles.connectionNotice}
    >
      <Icon size={18} aria-hidden="true" />
      <div className={styles.connectionMessage}>
        <strong>
          {t(
            connected
              ? "Reconnected"
              : notice === "offline"
                ? "You’re offline"
                : "Connection interrupted",
          )}
        </strong>
        {!connected && <span>{t("Reconnecting automatically…")}</span>}
      </div>
      {notice === "reconnecting" && (
        <Button variant="ghost" size="sm" onClick={retryNow}>
          {t("Retry now")}
        </Button>
      )}
    </div>
  );
}
