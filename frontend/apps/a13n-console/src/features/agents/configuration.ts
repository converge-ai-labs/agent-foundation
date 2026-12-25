import type { Schema } from "../../shared/api";
import {
  jsonObject,
  schemaErrors,
  validateAgentConfig,
} from "../../shared/forms/validation";

export type AgentConfig = Schema["AgentConfig-Input"];
export type EnvironmentPreparation = Exclude<
  AgentConfig["lazy_environment"],
  boolean | undefined
>;

export function preparationMode(
  value: AgentConfig["lazy_environment"],
): EnvironmentPreparation {
  if (value === false) return "eager";
  if (value === true || value === undefined) return "on_demand";
  return value;
}
/** The fields each editor section shows; the advanced JSON holds the rest. */
const sectionFields = {
  model: ["model", "model_settings", "media_understanding"],
  instructions: ["instructions"],
  skills: ["skills", "builtin_skills", "skill_policy"],
  connections: ["connection_tools"],
  plugins: ["plugins"],
  subagents: ["subagents"],
  toolSearch: ["tool_search"],
  memory: ["memory_mounts", "memory"],
  toolsets: ["toolsets"],
  reviewer: ["reviewer"],
  environment: [
    "lazy_environment",
    "default_environment_template_id",
    "default_environment_id",
    "default_session_configuration",
  ],
  execution: ["execution"],
  compaction: ["background_compaction", "compaction_model"],
  summarize: ["summarize"],
  imageInput: ["reference_duplicate_images"],
} as const;
export type EditorSection = keyof typeof sectionFields | "advanced";
const commonFields = new Set<string>([...Object.values(sectionFields).flat()]);
export function initialConfig(): AgentConfig {
  return {
    model: "",
    instructions: "",
    subagents: { mode: "async" },
    tool_search: { mode: "native", sources: {} },
  };
}
/** Configuration not represented by a dedicated editor section. */
export function advancedConfig(config: AgentConfig) {
  return JSON.stringify(
    Object.fromEntries(
      Object.entries(config).filter(([key]) => !commonFields.has(key)),
    ),
    null,
    2,
  );
}
/** The editor sections that show any of these fields. */
export function sectionsOf(fields: Iterable<string>) {
  const sections = new Set<EditorSection>();
  for (const field of fields) {
    const section = (
      Object.keys(sectionFields) as (keyof typeof sectionFields)[]
    ).find((name) =>
      (sectionFields[name] as readonly string[]).includes(field),
    );
    sections.add(section ?? "advanced");
  }
  return sections;
}
export function buildConfig(
  original: AgentConfig,
  common: Pick<
    AgentConfig,
    | "model"
    | "model_settings"
    | "media_understanding"
    | "instructions"
    | "skills"
    | "builtin_skills"
    | "skill_policy"
    | "connection_tools"
    | "plugins"
    | "subagents"
    | "tool_search"
    | "memory_mounts"
    | "memory"
    | "toolsets"
    | "reviewer"
    | "default_environment_template_id"
    | "default_environment_id"
    | "default_session_configuration"
    | "lazy_environment"
    | "execution"
    | "background_compaction"
    | "compaction_model"
    | "summarize"
    | "reference_duplicate_images"
  >,
  advanced: string,
): AgentConfig {
  const extra = jsonObject(advanced);
  for (const key of Object.keys(extra))
    if (commonFields.has(key))
      throw new Error(`Edit ${key} through its dedicated field.`);
  const { skill_policy: commonSkillPolicy, ...restCommon } = common;
  const value = {
    ...extra,
    ...restCommon,
    ...(commonSkillPolicy === undefined
      ? {}
      : { skill_policy: commonSkillPolicy }),
    plugins: common.plugins ?? original.plugins,
    ...(original.lazy_environment === undefined &&
    common.lazy_environment === undefined
      ? {}
      : {
          lazy_environment:
            common.lazy_environment ?? original.lazy_environment,
        }),
  };
  if (!validateAgentConfig(value)) throw new Error(schemaErrors());
  return value;
}
