import type { Schema } from "../api";

export type ExecutionOverride = Schema["ExecutionOverride"];

/** Inherited leaves stay absent in Agent defaults and single-Run options. */
export function executionOverride(
  value: ExecutionOverride,
  t: (key: string) => string,
): ExecutionOverride | undefined {
  const mode = value.tools?.mode;
  const wait = value.tools?.foreground_wait_seconds;
  const steering = value.steering;
  const environment = value.environment;
  if (
    environment &&
    Object.entries(environment).some(
      ([name, value]) =>
        !/^[A-Za-z_][A-Za-z0-9_]*$/.test(name) || value.includes("\0"),
    )
  )
    throw new Error(
      t("Environment variables require portable names and values without NUL."),
    );
  if (wait != null && (!Number.isFinite(wait) || wait < 0 || wait > 300))
    throw new Error(t("Foreground wait must be between 0 and 300 seconds."));
  const tools = {
    ...(mode ? { mode } : {}),
    ...(wait != null ? { foreground_wait_seconds: wait } : {}),
  };
  return Object.keys(tools).length ||
    steering ||
    (environment && Object.keys(environment).length)
    ? {
        ...(Object.keys(tools).length ? { tools } : {}),
        ...(steering ? { steering } : {}),
        ...(environment && Object.keys(environment).length
          ? { environment }
          : {}),
      }
    : undefined;
}

/** Thread PATCH uses explicit nulls to reset previously overridden leaves. */
export function executionPatch(
  value: ExecutionOverride,
  t: (key: string) => string,
): ExecutionOverride | null {
  const override = executionOverride(value, t);
  return override
    ? {
        tools: {
          mode: override.tools?.mode ?? null,
          foreground_wait_seconds:
            override.tools?.foreground_wait_seconds ?? null,
        },
        steering: override.steering ?? null,
        environment: override.environment ?? null,
      }
    : null;
}
