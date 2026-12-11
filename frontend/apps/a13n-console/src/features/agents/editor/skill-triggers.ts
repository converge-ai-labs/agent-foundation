import type { Schema } from "../../../shared/api";
import { displayName } from "../connections";
import {
  TOOL_SEARCH_GROUP_NAME_ERROR,
  validToolSearchGroupName,
} from "../tool-search";

export type SkillPolicy = Schema["SkillPolicy"];
export type SkillSelection = Schema["SkillSelection"];
export type SkillOverride = Schema["SkillOverride"];
export type SkillTrigger = Schema["SkillTrigger"];
export type SkillTriggerOverride = Schema["SkillTriggerOverride"];
export type TriggerOverrideMode = NonNullable<SkillTriggerOverride["mode"]>;
export type InstructionCatalogMode = NonNullable<
  SkillPolicy["instruction_catalog"]
>;
export type GateMode = NonNullable<SkillPolicy["gate_mode"]>;

export const MAX_SKILL_TRIGGERS = 128;
export const DEFAULT_MAX_INLINE_BYTES = 8192;
export const MAX_INLINE_BYTES = 20_000;
const DEFAULT_MAX_BLOCKS_PER_SKILL = 4;
const DEFAULT_MAX_SKILLS_PER_CHECKPOINT = 8;

const SHELL_WRAPPERS = new Set([
  "sh",
  "bash",
  "zsh",
  "dash",
  "ash",
  "fish",
  "ksh",
  "csh",
  "tcsh",
  "cmd",
  "cmd.exe",
  "powershell",
  "powershell.exe",
  "pwsh",
  "pwsh.exe",
  "env",
  "command",
  "sudo",
  "npx",
  "uv",
]);
const SHELL_TOKEN = /^[A-Za-z0-9_.:-]{1,64}$/;
const TOOL_ID = /^[A-Za-z0-9_%:/.-]{1,1024}$/;

export function triggerKey(trigger: SkillTrigger): string {
  switch (trigger.kind) {
    case "shell_command":
      return `shell:${trigger.executable}:${(trigger.subcommands ?? []).join("\0")}`;
    case "file_path":
      return `path:${trigger.path}`;
    case "tool":
      return `tool:${trigger.tool_id}`;
    case "tool_group":
      return `group:${trigger.group}`;
  }
}

export function dedupeTriggers(rules: readonly SkillTrigger[]): SkillTrigger[] {
  const seen = new Set<string>();
  const unique: SkillTrigger[] = [];
  for (const rule of rules) {
    const key = triggerKey(rule);
    if (!seen.has(key)) {
      seen.add(key);
      unique.push(rule);
    }
  }
  return unique;
}

export function validateShellTrigger(
  executableInput: string,
  subcommandsInput: string,
):
  | { ok: true; trigger: Extract<SkillTrigger, { kind: "shell_command" }> }
  | { ok: false; error: string } {
  const executable = executableInput.trim();
  if (
    !executable ||
    !SHELL_TOKEN.test(executable) ||
    executable.startsWith("-") ||
    executable.startsWith(".") ||
    SHELL_WRAPPERS.has(executable.toLowerCase())
  ) {
    return {
      ok: false,
      error: "Use a literal command name, not a shell or wrapper.",
    };
  }
  const subcommands = subcommandsInput.trim().split(/\s+/).filter(Boolean);
  if (subcommands.length > 4) {
    return { ok: false, error: "Enter at most four subcommand tokens." };
  }
  if (subcommands.some((token) => !SHELL_TOKEN.test(token))) {
    return {
      ok: false,
      error: "Use literal subcommand tokens without spaces or shell operators.",
    };
  }
  return {
    ok: true,
    trigger: subcommands.length
      ? { kind: "shell_command", executable, subcommands }
      : { kind: "shell_command", executable },
  };
}

export function validateFilePathTrigger(
  pathInput: string,
):
  | { ok: true; trigger: Extract<SkillTrigger, { kind: "file_path" }> }
  | { ok: false; error: string } {
  const value = pathInput.trim();
  if (!value || value.length > 1024) {
    return { ok: false, error: "Enter a file path or glob such as docs/**." };
  }
  const unc = value.startsWith("//");
  const relative = unc
    ? value.slice(2)
    : value.replace(/^\//, "").replace(/^\.\//, "");
  const parts = relative.split("/");
  const hasControl = [...value].some((char) => {
    const code = char.charCodeAt(0);
    return code < 32 || code === 127;
  });
  const anchorParts = parts.slice(0, unc ? 2 : 1);
  if (
    value.includes("\\") ||
    hasControl ||
    parts.some(
      (part) =>
        part === "" ||
        part === "." ||
        part === ".." ||
        (part.includes("**") && part !== "**"),
    ) ||
    anchorParts.some((part) => /[*?[]/.test(part)) ||
    (unc && parts.length < 2)
  ) {
    return {
      ok: false,
      error:
        "Use a POSIX path or glob starting with a literal directory or file name.",
    };
  }
  return { ok: true, trigger: { kind: "file_path", path: value } };
}

export function validateToolTrigger(
  toolIdInput: string,
):
  | { ok: true; trigger: Extract<SkillTrigger, { kind: "tool" }> }
  | { ok: false; error: string } {
  const value = toolIdInput.trim();
  const wildcardSlash = value.endsWith("/*");
  const prefix =
    value.endsWith(".*") || wildcardSlash ? value.slice(0, -2) : value;
  if (
    !value ||
    !TOOL_ID.test(prefix) ||
    !/[A-Za-z0-9]/.test(prefix) ||
    (wildcardSlash &&
      (prefix === "mcp" || prefix === "tool" || prefix.endsWith("/")))
  ) {
    return {
      ok: false,
      error: "Choose a tool or enter a valid tool ID or namespace prefix.",
    };
  }
  return { ok: true, trigger: { kind: "tool", tool_id: value } };
}

export function validateToolGroupTrigger(
  group: string,
):
  | { ok: true; trigger: Extract<SkillTrigger, { kind: "tool_group" }> }
  | { ok: false; error: string } {
  return validToolSearchGroupName(group)
    ? { ok: true, trigger: { kind: "tool_group", group } }
    : { ok: false, error: TOOL_SEARCH_GROUP_NAME_ERROR };
}

export function connectionToolPrefix(
  connection: Pick<Schema["Connection"], "id" | "type">,
): string {
  const kind = connection.type === "mcp" ? "mcp" : "tool";
  return `${kind}/${encodeURIComponent(connection.id)}/`;
}

export function connectionToolId(
  connection: Pick<Schema["Connection"], "id" | "type">,
  toolName?: string,
): string {
  const prefix = connectionToolPrefix(connection);
  return toolName ? `${prefix}${encodeURIComponent(toolName)}` : `${prefix}*`;
}

export function toolsetNamespacePattern(
  group: Schema["ToolsetDefinition"],
): string | null {
  const prefixes = new Set<string>();
  for (const tool of group.tools) {
    const slash = tool.execution_id.lastIndexOf("/");
    const dot = tool.execution_id.lastIndexOf(".");
    if (slash > 0) {
      prefixes.add(`${tool.execution_id.slice(0, slash + 1)}*`);
    } else if (dot > 0) {
      prefixes.add(`${tool.execution_id.slice(0, dot + 1)}*`);
    } else {
      return null;
    }
  }
  if (prefixes.size !== 1) return null;
  const [pattern] = prefixes;
  return validateToolTrigger(pattern).ok ? pattern : null;
}

export interface TriggerDisplayContext {
  connections: readonly Schema["Connection"][];
  toolsets: readonly Schema["ToolsetDefinition"][];
  t: (key: string, values?: Record<string, unknown>) => string;
}

export function describeTrigger(
  trigger: SkillTrigger,
  context: TriggerDisplayContext,
): { badge: string; label: string; detail?: string } {
  const { connections, toolsets, t } = context;
  if (trigger.kind === "shell_command") {
    const command = [trigger.executable, ...(trigger.subcommands ?? [])].join(
      " ",
    );
    return {
      badge: t("Command"),
      label: command,
      detail: trigger.subcommands?.length ? undefined : t("All subcommands"),
    };
  }
  if (trigger.kind === "file_path") {
    return {
      badge: t("File"),
      label: trigger.path,
    };
  }
  if (trigger.kind === "tool_group") {
    return { badge: t("Tool group"), label: trigger.group };
  }
  const id = trigger.tool_id;
  for (const connection of connections) {
    const prefix = connectionToolPrefix(connection);
    if (id === `${prefix}*`) {
      return {
        badge: t("Tool"),
        label: `${displayName(connection)} · ${t("All tools")}`,
        detail: id,
      };
    }
    if (id.startsWith(prefix)) {
      const encodedName = id.slice(prefix.length);
      let toolName = encodedName;
      try {
        toolName = decodeURIComponent(encodedName);
      } catch {
        // Keep raw encoded name when malformed.
      }
      return {
        badge: t("Tool"),
        label: `${displayName(connection)} · ${toolName}`,
        detail: id,
      };
    }
  }
  for (const group of toolsets) {
    const pattern = toolsetNamespacePattern(group);
    if (pattern && id === pattern) {
      return {
        badge: t("Tool"),
        label: `${t(group.display_name)} · ${t("All tools")}`,
        detail: id,
      };
    }
    const found = group.tools.find((tool) => tool.execution_id === id);
    if (found) {
      return {
        badge: t("Tool"),
        label: `${t(group.display_name)} · ${t(found.display_name)}`,
        detail: id,
      };
    }
  }
  return {
    badge: t("Tool"),
    label: id,
  };
}

export function effectiveTriggers(
  declared: readonly SkillTrigger[],
  override?: SkillTriggerOverride | null,
): SkillTrigger[] {
  const mode = override?.mode ?? "inherit";
  switch (mode) {
    case "inherit":
      return dedupeTriggers(declared);
    case "none":
      return [];
    case "replace":
      return dedupeTriggers(override?.rules ?? []);
    case "append":
      return dedupeTriggers([...declared, ...(override?.rules ?? [])]);
  }
}

export function cleanSkillOverride(
  override?: SkillOverride | null,
): SkillOverride | undefined {
  if (!override) return undefined;
  const expose =
    override.expose_in_instructions === null ||
    override.expose_in_instructions === undefined
      ? undefined
      : override.expose_in_instructions;
  const trigger =
    override.trigger_override && override.trigger_override.mode !== "inherit"
      ? override.trigger_override.mode === "none"
        ? ({ mode: "none" } as SkillTriggerOverride)
        : ({
            mode: override.trigger_override.mode,
            rules: dedupeTriggers(override.trigger_override.rules ?? []),
          } as SkillTriggerOverride)
      : undefined;
  if (expose === undefined && trigger === undefined) return undefined;
  return {
    ...(expose !== undefined ? { expose_in_instructions: expose } : {}),
    ...(trigger !== undefined ? { trigger_override: trigger } : {}),
  };
}

export function normalizeSkillPolicy(
  policy: SkillPolicy | null | undefined,
  builtinSkills?: readonly string[],
): SkillPolicy | undefined {
  if (!policy) return undefined;
  const allowedBuiltins = builtinSkills ? new Set(builtinSkills) : null;
  const cleanedBuiltins: Record<string, SkillOverride> = {};
  for (const [name, override] of Object.entries(
    policy.builtin_overrides ?? {},
  )) {
    if (allowedBuiltins && !allowedBuiltins.has(name)) continue;
    const clean = cleanSkillOverride(override);
    if (clean) cleanedBuiltins[name] = clean;
  }
  const instructionCatalog = policy.instruction_catalog ?? null;
  const gateMode = policy.gate_mode ?? "reject";
  const maxInlineBytes = policy.max_inline_bytes ?? DEFAULT_MAX_INLINE_BYTES;
  const maxBlocksPerSkill =
    policy.max_blocks_per_skill ?? DEFAULT_MAX_BLOCKS_PER_SKILL;
  const maxSkillsPerCheckpoint =
    policy.max_skills_per_checkpoint ?? DEFAULT_MAX_SKILLS_PER_CHECKPOINT;
  const hasBuiltins = Object.keys(cleanedBuiltins).length > 0;
  if (
    instructionCatalog === null &&
    gateMode === "reject" &&
    maxInlineBytes === DEFAULT_MAX_INLINE_BYTES &&
    maxBlocksPerSkill === DEFAULT_MAX_BLOCKS_PER_SKILL &&
    maxSkillsPerCheckpoint === DEFAULT_MAX_SKILLS_PER_CHECKPOINT &&
    !hasBuiltins
  ) {
    return undefined;
  }
  return {
    ...(instructionCatalog !== null
      ? { instruction_catalog: instructionCatalog }
      : {}),
    ...(gateMode !== "reject" ? { gate_mode: gateMode } : {}),
    ...(maxInlineBytes !== DEFAULT_MAX_INLINE_BYTES
      ? { max_inline_bytes: maxInlineBytes }
      : {}),
    ...(maxBlocksPerSkill !== DEFAULT_MAX_BLOCKS_PER_SKILL
      ? { max_blocks_per_skill: maxBlocksPerSkill }
      : {}),
    ...(maxSkillsPerCheckpoint !== DEFAULT_MAX_SKILLS_PER_CHECKPOINT
      ? { max_skills_per_checkpoint: maxSkillsPerCheckpoint }
      : {}),
    ...(hasBuiltins ? { builtin_overrides: cleanedBuiltins } : {}),
  };
}

export function skillRowSummary({
  declaredExpose,
  declaredTriggers,
  override,
  policy,
  t,
}: {
  declaredExpose?: boolean | null;
  declaredTriggers?: readonly SkillTrigger[];
  override?: SkillOverride | null;
  policy?: SkillPolicy | null;
  t: (key: string, values?: Record<string, unknown>) => string;
}): string | null {
  const effective = effectiveTriggers(
    declaredTriggers ?? [],
    override?.trigger_override,
  );
  const parts: string[] = [];
  const exposed =
    override?.expose_in_instructions != null
      ? override.expose_in_instructions
      : policy?.instruction_catalog === "all"
        ? true
        : policy?.instruction_catalog === "none"
          ? false
          : policy?.instruction_catalog === "untriggered"
            ? effective.length === 0
            : declaredExpose !== false;
  if (!exposed) {
    parts.push(t("Hidden from prompt"));
  } else if (override?.expose_in_instructions === true) {
    parts.push(t("Always in prompt"));
  }
  if (override?.trigger_override?.mode === "none") {
    parts.push(t("Triggers disabled"));
  } else if (effective.length > 0) {
    parts.push(
      effective.length === 1
        ? t("1 trigger")
        : t("{{count}} triggers", { count: effective.length }),
    );
  }
  return parts.length ? parts.join(" · ") : null;
}
