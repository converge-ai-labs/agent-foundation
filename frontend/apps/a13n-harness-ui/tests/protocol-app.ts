import { inject } from "vitest";
import type { Address } from "./app-fixture";

declare module "vitest" {
  export interface ProvidedContext {
    protocolApp: Address;
  }
}

/** A suite owns its client lifetime; global setup owns the shared server. */
export function protocolApp() {
  const lifetime = new AbortController();
  return {
    ...inject("protocolApp"),
    signal: lifetime.signal,
    close: () => lifetime.abort(),
  };
}
