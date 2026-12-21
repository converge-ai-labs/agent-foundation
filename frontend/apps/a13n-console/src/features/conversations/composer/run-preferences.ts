import { isRecord } from "../../../service-client";
import { validateRunOptions } from "../../../shared/forms/validation";
import {
  type AllowedHostsDraft,
  allowedHostsMode,
  parseAllowedHosts,
} from "../run-configuration";
import type { buildRunOptions } from "./option-values";

/** Save only applied Run fields, excluding inactive inputs and conversation setup. */
export function saveRunPreferences(
  key: string,
  { agent_revision_id: revision, options }: ReturnType<typeof buildRunOptions>,
  environmentLabel?: string,
) {
  try {
    if (!revision && !options) {
      localStorage.removeItem(key);
      return;
    }
    localStorage.setItem(
      key,
      JSON.stringify({
        revision,
        options: options ?? {},
        environmentLabel: options?.environment ? environmentLabel : undefined,
      }),
    );
  } catch {
    // Storage may be blocked or full. The current panel keeps its choices.
  }
}

export function readRunPreferences(key: string) {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return;
    const saved: unknown = JSON.parse(raw);
    if (
      !isRecord(saved) ||
      !validateRunOptions(saved.options) ||
      (saved.revision !== undefined && typeof saved.revision !== "string")
    )
      return;

    const { overrides, environment, execution, configuration } = saved.options;
    const { model, instructions, media_understanding, ...advanced } =
      overrides ?? {};
    const hosts = configuration?.allowed_hosts;
    const allowedHosts: AllowedHostsDraft = {
      mode: allowedHostsMode(hosts),
      text: hosts?.join("\n") ?? "",
    };
    if ("error" in parseAllowedHosts(allowedHosts)) return;
    return {
      revision: saved.revision,
      model,
      instructions,
      overrideInstructions: instructions != null,
      mediaUnderstanding: media_understanding,
      advanced: JSON.stringify(advanced, null, 2),
      execution,
      allowedHosts,
      runEnvironment:
        environment?.mode === "fresh"
          ? `template:${environment.template_id}`
          : environment?.mode === "existing"
            ? `instance:${environment.environment_id}`
            : environment?.mode,
      runWorkingDirectory:
        environment?.mode === "existing"
          ? environment.working_directory
          : undefined,
      labels: {
        runEnvironment:
          typeof saved.environmentLabel === "string"
            ? saved.environmentLabel
            : undefined,
      },
    };
  } catch {
    // Unavailable storage and malformed entries must not block Composer.
    return;
  }
}
