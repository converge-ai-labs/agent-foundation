import type { Schema } from "../transport/client";
import { isCodexRoute } from "../model-route";

export type ModelControlValues = Pick<
  Schema<"SubmitRequest">,
  "thinking" | "fast" | "reasoning_mode"
>;

/** Copy before asynchronous preparation; null means inherit, false is explicit. */
export function modelControlRequest(
  values: ModelControlValues,
  route?: string,
): ModelControlValues {
  return Object.fromEntries(
    Object.entries(values).filter(
      ([key, value]) =>
        value != null && (key !== "reasoning_mode" || !isCodexRoute(route)),
    ),
  );
}
