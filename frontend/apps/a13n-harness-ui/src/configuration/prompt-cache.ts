export const autoPromptCacheModes = ["all", "anthropic", "off"] as const;
export type AutoPromptCache = (typeof autoPromptCacheModes)[number];

export function readAutoPromptCache(value: unknown): AutoPromptCache {
  if (value === false || value === "off") return "off";
  if (value === "anthropic") return "anthropic";
  return "all";
}

const blockKeys = [
  "anthropic_cache_instructions",
  "anthropic_cache_tool_definitions",
  "anthropic_cache_messages",
] as const;
export const promptCacheKeys = new Set([
  "cache",
  "anthropic_cache",
  ...blockKeys,
  "openrouter_cache_instructions",
  "openrouter_cache_messages",
  "openrouter_cache_tool_definitions",
  "openai_prompt_cache_options",
  "openai_cache_instructions",
]);

export type ModelPromptCache = "automatic" | "5m" | "1h" | "disabled";

export function modelPromptCacheMode(
  settings: Record<string, unknown> = {},
  anthropic: boolean,
): ModelPromptCache | "custom" {
  const keys = Object.keys(settings).filter((key) => promptCacheKeys.has(key));
  if (!keys.length) return "automatic";
  if (keys.length === 1 && settings.cache === false) return "disabled";
  if (anthropic && keys.length === blockKeys.length) {
    if (blockKeys.every((key) => settings[key] === "1h")) return "1h";
    if (
      blockKeys.every((key) => settings[key] === true || settings[key] === "5m")
    )
      return "5m";
  }
  return "custom";
}

export function withModelPromptCache(
  settings: Record<string, unknown> | undefined,
  mode: ModelPromptCache,
): Record<string, unknown> {
  const next = Object.fromEntries(
    Object.entries(settings ?? {}).filter(([key]) => !promptCacheKeys.has(key)),
  );
  if (mode === "disabled") next.cache = false;
  if (mode === "5m" || mode === "1h") {
    for (const key of blockKeys) next[key] = mode;
  }
  return next;
}
