import type { TFunction } from "i18next";
import type { Schema } from "../../../shared/api";
import { executionOverride } from "../../../shared/forms/execution-values";
import { jsonObject, runOverride } from "../../../shared/forms/validation";
import {
  parseAllowedHosts,
  unrestrictedHosts,
  type AllowedHostsDraft,
} from "../run-configuration";

/**
 * The environment a new Thread mounts as its primary one: a new environment
 * reserved from a template, or an existing one. Without a choice the agent's
 * own template is reserved when its first Run is accepted.
 */
export type EnvironmentChoice =
  Schema["ManagedEnvironmentCreate"] | Omit<Schema["MountCreate"], "name">;

/** What a message chooses for the Run it starts, beside its input. */
type Options = Pick<
  Schema["NewThread"],
  "agent_revision_id" | "options" | "memories"
> & {
  agent_id?: string;
  environment?: EnvironmentChoice;
};

/** Overrides with their own controls; advanced JSON must not restate them. */
const dedicatedOverrides = ["model", "instructions", "media_understanding"];

export function hostRulesError(
  result: ReturnType<typeof parseAllowedHosts>,
  t: TFunction,
) {
  if (!("error" in result)) return;
  if (result.error === "empty")
    return t(
      "Enter at least one host rule, or choose Deny all or Unrestricted.",
    );
  const { line } = result;
  return result.error === "regex"
    ? t("Line {{line}}: Enter a valid Python pattern after regex:.", { line })
    : t(
        "Line {{line}}: Enter an exact DNS hostname or IP address, without a URL, port, path, or wildcard.",
        { line },
      );
}

export type RunOptionsDraft = {
  requestLimit: string;
  advanced: string;
  model: string;
  mediaUnderstanding: Schema["MediaUnderstandingSelection"];
  instructions: string;
  overrideInstructions: boolean;
  execution: Schema["ExecutionOverride"];
  allowedHosts: AllowedHostsDraft;
  runEnvironment: string;
  runWorkingDirectory: string;
  agent: string;
  revision: string;
  memories: Schema["MemoryMount"][];
  environment: string;
  workingDirectory: string;
};

export function buildRunOptions(
  draft: RunOptionsDraft,
  t: TFunction,
  realtime = false,
): Options {
  const {
    requestLimit,
    advanced,
    model,
    mediaUnderstanding,
    instructions,
    overrideInstructions,
    execution,
    allowedHosts,
    runEnvironment,
    runWorkingDirectory,
    agent,
    revision,
    memories,
    environment,
    workingDirectory,
  } = draft;
  const limit = realtime && requestLimit ? Number(requestLimit) : undefined;
  if (
    limit !== undefined &&
    (!Number.isInteger(limit) || limit < 1 || limit > 10000)
  )
    throw new Error(t("Enter a model request limit between 1 and 10,000."));
  const extra = jsonObject(advanced);
  for (const key of dedicatedOverrides)
    if (key in extra)
      throw new Error(
        t(
          "The {{field}} field cannot be edited in advanced run configuration.",
          { field: key },
        ),
      );
  const override = runOverride({
    ...extra,
    ...(model ? { model } : {}),
    ...(mediaUnderstanding.image ||
    mediaUnderstanding.video ||
    mediaUnderstanding.audio
      ? { media_understanding: mediaUnderstanding }
      : {}),
    ...(overrideInstructions ? { instructions } : {}),
  });
  const policy = executionOverride(execution, t);
  const hostRules = parseAllowedHosts(
    realtime ? unrestrictedHosts : allowedHosts,
  );
  if ("error" in hostRules) throw new Error(hostRulesError(hostRules, t));
  const runOptions: NonNullable<Schema["NewThread"]["options"]> = {
    ...(Object.keys(override).length ? { overrides: override } : {}),
    ...(limit ? { max_usage: { requests: limit } } : {}),
    ...(policy ? { execution: policy } : {}),
    ...(hostRules.hosts !== undefined
      ? { configuration: { allowed_hosts: hostRules.hosts } }
      : {}),
  };
  if (runEnvironment === "none") {
    runOptions.environment = { mode: "none" };
  } else if (runEnvironment.startsWith("template:")) {
    runOptions.environment = {
      mode: "fresh",
      template_id: runEnvironment.slice(9),
    };
  } else if (runEnvironment.startsWith("instance:")) {
    runOptions.environment = {
      mode: "existing",
      environment_id: runEnvironment.slice(9),
      ...(runWorkingDirectory
        ? { working_directory: runWorkingDirectory }
        : {}),
    };
  }
  return {
    agent_id: agent || undefined,
    agent_revision_id: revision || undefined,
    ...(Object.keys(runOptions).length ? { options: runOptions } : {}),
    ...(memories.length ? { memories } : {}),
    ...(environment === "inherit"
      ? {}
      : {
          environment: environment.startsWith("template:")
            ? { template_id: environment.slice(9) }
            : {
                environment_id: environment.slice(9),
                ...(workingDirectory
                  ? { working_directory: workingDirectory }
                  : {}),
              },
        }),
  };
}
