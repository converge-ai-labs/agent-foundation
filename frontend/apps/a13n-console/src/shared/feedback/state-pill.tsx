import { StatusPill, type StatusPillVariant } from "a13n-ui";
import { useTranslation } from "react-i18next";

const variants: Record<string, StatusPillVariant> = {
  active: "success",
  completed: "success",
  delivered: "success",
  deploying: "info",
  dead: "danger",
  enabled: "success",
  error: "danger",
  exceeded: "danger",
  failed: "danger",
  interrupted: "danger",
  normal: "success",
  online: "success",
  connecting: "info",
  pending: "warning",
  needs_attention: "warning",
  revoked: "danger",
  retiring: "info",
  queued: "warning",
  ready: "success",
  reauthorization_required: "warning",
  running: "info",
  succeeded: "success",
  upgrading: "info",
  waiting: "warning",
  warning: "warning",
};

/** Maps a domain state to a semantic pill; the label always names the state. */
export function StatePill({ state, label }: { state: string; label?: string }) {
  const { t } = useTranslation();
  const fallback = state.replaceAll("_", " ");
  return (
    <StatusPill variant={variants[state] ?? "neutral"} data-state={state}>
      {label ??
        t(`state.${state}`, {
          defaultValue: fallback.charAt(0).toUpperCase() + fallback.slice(1),
        })}
    </StatusPill>
  );
}
