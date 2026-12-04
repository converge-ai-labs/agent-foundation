import { useEffect, useEffectEvent } from "react";
import type { Transport } from "../transport/client";
import { useTransport } from "../transport/context";
import type { HostNotificationEvent, PromptSubmitted } from "./contract";

function events<T>() {
  type Listener = (event: T) => void;
  const observers = new WeakMap<Transport, Set<Listener>>();
  return {
    subscribe(transport: Transport, listener: Listener) {
      let listeners = observers.get(transport);
      if (!listeners) observers.set(transport, (listeners = new Set()));
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    publish(transport: Transport, event: T) {
      for (const listener of observers.get(transport) ?? []) {
        try {
          listener(event);
        } catch {
          /* Observers do not own host dispatch. */
        }
      }
    },
  };
}

const prompts = events<PromptSubmitted>();
export const observePrompts = prompts.subscribe;
const submissions = new WeakMap<Transport, Set<string>>();
export function promptSubmitted(
  transport: Transport,
  event: Omit<PromptSubmitted, "type">,
) {
  if (transport.shareId) return;
  let sent = submissions.get(transport);
  if (!sent) submissions.set(transport, (sent = new Set()));
  if (sent.has(event.sourceId)) return;
  sent.add(event.sourceId);
  prompts.publish(transport, { type: "prompt_submitted", ...event });
}

const notifications = events<HostNotificationEvent>();
export const publishHostNotification = notifications.publish;
export function useHostNotifications(
  listener: (event: HostNotificationEvent) => void,
) {
  const transport = useTransport();
  const receive = useEffectEvent(listener);
  useEffect(
    () => notifications.subscribe(transport, (event) => receive(event)),
    [transport],
  );
}
