import type { Schema } from "./transport/client";

export class IncompatibleStatusError extends Error {}

export function verifyListenerStatus(status: Schema<"ListenerStatus">) {
  if (
    status.api_version !== "1" ||
    typeof status.version !== "string" ||
    !status.version ||
    !status.app ||
    !status.features
  ) {
    throw new IncompatibleStatusError(
      "This server returned an incompatible status response.",
    );
  }
}
