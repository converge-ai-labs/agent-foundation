import type { Client } from "../../service-client";
import { data, type Schema } from "../../shared/api";

export type EventDraft = Omit<Schema["TriggerCreate"], "connection_id">;
export type SubscriptionRequest = {
  key: string;
  body: Schema["TriggerCreate"];
  state: "queued" | "failed" | "created";
  triggerId?: string;
  error?: string;
};
export type SubscriptionPlan = {
  expiresAt: number;
  items: SubscriptionRequest[];
};
const lifetime = 24 * 60 * 60 * 1000;

/** No credentials: only the exact requested subscriptions and their replay keys. */
export function subscriptionPlan(
  connectionId: string,
  drafts: EventDraft[],
): SubscriptionPlan {
  return {
    expiresAt: Date.now() + lifetime,
    items: drafts.map((draft) => ({
      key: crypto.randomUUID(),
      body: { ...draft, connection_id: connectionId },
      state: "queued",
    })),
  };
}

/** Tab-local drafts never resume under a different signed-in user or workspace. */
export function subscriptionStore(
  userId: string,
  workspaceId: string,
  connectionId: string,
  storage: Storage = sessionStorage,
) {
  const key = `a13n.connection-events.v1:${userId}:${workspaceId}:${connectionId}`;
  return {
    read(): SubscriptionPlan | null {
      try {
        const value = JSON.parse(
          storage.getItem(key) ?? "null",
        ) as SubscriptionPlan | null;
        if (!value) return null;
        if (
          !(value.expiresAt > Date.now()) ||
          !Array.isArray(value.items) ||
          !value.items.length ||
          !value.items.every(
            (item) =>
              typeof item.key === "string" &&
              !!item.key &&
              ["queued", "failed", "created"].includes(item.state) &&
              item.body?.connection_id === connectionId &&
              typeof item.body.event_type === "string" &&
              typeof item.body.name === "string" &&
              item.body.parameters &&
              typeof item.body.parameters === "object" &&
              ["store_only", "new_thread", "thread"].includes(
                item.body.target?.mode ?? "",
              ),
          )
        ) {
          storage.removeItem(key);
          return null;
        }
        return value;
      } catch {
        return null;
      }
    },
    write(plan: SubscriptionPlan) {
      storage.setItem(key, JSON.stringify(plan));
    },
    clear() {
      storage.removeItem(key);
    },
  };
}

/** Persist before sending and after each acknowledgement. Unknown outcomes reuse the same body/key. */
export async function submitSubscriptions(
  client: Client,
  workspaceId: string,
  plan: SubscriptionPlan,
  persist: (plan: SubscriptionPlan) => void,
  retry = false,
  active: () => boolean = () => true,
): Promise<void> {
  let current = plan;
  for (let index = 0; index < current.items.length; index++) {
    if (!active()) break;
    const item = current.items[index];
    if (item.state === "created" || (item.state === "failed" && !retry))
      continue;
    const update = (patch: Partial<SubscriptionRequest>) => {
      current = {
        ...current,
        items: current.items.map((entry, i) =>
          i === index ? { ...entry, ...patch } : entry,
        ),
      };
      persist(current);
    };
    update({
      state: "failed",
      error:
        "Subscription creation was interrupted. Retry to check the result.",
    });
    let trigger: Schema["ConnectorTrigger"];
    try {
      trigger = data(
        await client.workspace(workspaceId).POST("/api/v1/connector-triggers", {
          params: { header: { "Idempotency-Key": item.key } },
          body: item.body,
        }),
      );
    } catch (error) {
      update({
        error:
          error instanceof Error
            ? error.message
            : "Could not create subscription.",
      });
      continue;
    }
    update({ state: "created", triggerId: trigger.id, error: undefined });
  }
}
