import type { Schema } from "../../shared/api";

export function idleDraft(value?: Schema["IdlePolicy"]) {
  return {
    stop: value?.stop_after_seconds?.toString() ?? "",
    destroy: value?.delete_after_seconds?.toString() ?? "",
  };
}

export function idlePolicy(
  draft: ReturnType<typeof idleDraft>,
): Schema["IdlePolicy"] {
  return {
    stop_after_seconds: draft.stop === "" ? null : Number(draft.stop),
    delete_after_seconds: draft.destroy === "" ? null : Number(draft.destroy),
  };
}

export function reclamationDraft(value?: Schema["Reclamation"]) {
  return {
    idleDelete: value ? (value.idle_delete_seconds?.toString() ?? "") : "1800",
    preparation: String(value?.preparation_seconds ?? 600),
    failedRetention: String(value?.failed_retention_seconds ?? 3600),
  };
}

export function reclamationPolicy(
  draft: ReturnType<typeof reclamationDraft>,
): Schema["Reclamation"] {
  return {
    idle_delete_seconds:
      draft.idleDelete === "" ? null : Number(draft.idleDelete),
    preparation_seconds: Number(draft.preparation),
    failed_retention_seconds: Number(draft.failedRetention),
  };
}
