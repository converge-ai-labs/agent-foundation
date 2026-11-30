import { isMap, isNode, isScalar, type YAMLMap } from "yaml";
import { readDocument } from "./documents";

export type AnthropicRetention = "5m" | "1h";
export type OpenAIRetention = "30m" | "12h";
export type Retention = AnthropicRetention | OpenAIRetention;
export type AutoPromptCache = {
  default: boolean | Retention;
  anthropic: boolean | AnthropicRetention | null;
  openai: boolean | OpenAIRetention | null;
};

function cacheSwitch(value: unknown): unknown {
  if (value === "all") return true;
  if (value === "off") return false;
  return value;
}

export function readAutoPromptCache(value: unknown): AutoPromptCache {
  const fields =
    value && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : { default: value };
  const defaultValue = cacheSwitch(fields.default);
  const anthropic = cacheSwitch(fields.anthropic);
  const openai = cacheSwitch(fields.openai);
  return {
    default:
      typeof defaultValue === "boolean" ||
      defaultValue === "5m" ||
      defaultValue === "1h" ||
      defaultValue === "30m" ||
      defaultValue === "12h"
        ? defaultValue
        : true,
    anthropic:
      typeof anthropic === "boolean" || anthropic === "5m" || anthropic === "1h"
        ? anthropic
        : null,
    openai:
      typeof openai === "boolean" || openai === "30m" || openai === "12h"
        ? openai
        : null,
  };
}

const autoPromptCacheField = "auto_prompt_cache";

function cacheScalar(node: unknown): unknown {
  if (!isScalar(node)) return undefined;
  // The host still accepts YAML 1.1 booleans. Quoted aliases keep their string meaning.
  if (node.type === "PLAIN" && !node.tag && typeof node.value === "string") {
    if (/^(?:yes|Yes|YES|on|On|ON)$/.test(node.value)) return true;
    if (/^(?:no|No|NO|off|Off|OFF)$/.test(node.value)) return false;
  }
  return node.value;
}

function cachePolicy(node: unknown): AutoPromptCache {
  return readAutoPromptCache(
    isMap(node)
      ? {
          default: cacheScalar(node.get("default", true)),
          anthropic: cacheScalar(node.get("anthropic", true)),
          openai: cacheScalar(node.get("openai", true)),
        }
      : cacheScalar(node),
  );
}

export function readAutoPromptCacheSource(source: string): AutoPromptCache {
  return cachePolicy(readDocument(source)?.get(autoPromptCacheField, true));
}

export type AutoPromptCacheEdit =
  | { slot: "default"; value: AutoPromptCache["default"] }
  | { slot: "anthropic"; value: AutoPromptCache["anthropic"] }
  | { slot: "openai"; value: AutoPromptCache["openai"] };

function joinComments(
  ...comments: (string | null | undefined)[]
): string | undefined {
  return comments.filter(Boolean).join("\n") || undefined;
}

function nodeComments(node: unknown): string | undefined {
  if (!isNode(node)) return undefined;
  return joinComments(
    node.commentBefore,
    ...(isMap(node)
      ? node.items.flatMap(({ key, value }) => [
          nodeComments(key),
          nodeComments(value),
        ])
      : []),
    node.comment,
  );
}

function removePolicyEntry(map: YAMLMap, key: string) {
  const index = map.items.findIndex(
    (entry) => isScalar(entry.key) && entry.key.value === key,
  );
  if (index < 0) return;
  const { key: current, value } = map.items[index];
  const next = map.items[index + 1]?.key;
  const comment = joinComments(nodeComments(current), nodeComments(value));
  if (comment) {
    if (isNode(next))
      next.commentBefore = joinComments(comment, next.commentBefore);
    else map.comment = joinComments(comment, map.comment);
  }
  map.delete(key);
}

export function editAutoPromptCache(
  source: string,
  edit: AutoPromptCacheEdit,
): string {
  const doc = readDocument(source);
  if (!doc || !isMap(doc.contents))
    throw new Error("Fix the YAML syntax before editing fields.");
  const field = autoPromptCacheField;
  const existing = doc.get(field, true);
  const policy = {
    ...cachePolicy(existing),
    [edit.slot]: edit.value,
  };
  if (
    policy.anthropic === null &&
    policy.openai === null &&
    typeof policy.default === "boolean"
  ) {
    if (policy.default) removePolicyEntry(doc.contents, field);
    else if (isMap(existing)) {
      const disabled = doc.createNode(false);
      disabled.comment = nodeComments(existing);
      doc.set(field, disabled);
    } else doc.set(field, false);
  } else {
    const fields = {
      default: policy.default === true ? null : policy.default,
      anthropic: policy.anthropic,
      openai: policy.openai,
    };
    if (isMap(existing)) {
      for (const [key, value] of Object.entries(fields)) {
        if (value === null) removePolicyEntry(existing, key);
        else existing.set(key, value);
      }
    } else {
      const mapping = doc.createNode(
        Object.fromEntries(
          Object.entries(fields).filter(([, value]) => value !== null),
        ),
      );
      mapping.commentBefore = nodeComments(existing);
      doc.set(field, mapping);
    }
  }
  return doc.toString();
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

export type ModelPromptCache = "automatic" | Retention | "disabled";

export function modelCacheOptions(
  provider: string | undefined,
  model: string,
  settings: Record<string, unknown> | undefined,
): ModelPromptCache[] {
  const supported = [
    "anthropic",
    "openrouter",
    "openai",
    "openai-responses",
    "openai-chat",
  ].some((entry) => entry === provider);
  if (
    !supported &&
    !Object.keys(settings ?? {}).some((key) => promptCacheKeys.has(key))
  )
    return [];
  const options: ModelPromptCache[] = ["automatic"];
  if (
    provider === "anthropic" ||
    (provider === "openrouter" && model.startsWith("anthropic/"))
  ) {
    options.push("5m", "1h");
  } else if (provider === "openai" || provider === "openai-responses") {
    options.push("30m", "12h");
  } else if (provider === "openai-chat") {
    options.push("30m");
  }
  return [...options, "disabled"];
}

export function modelPromptCacheMode(
  settings: Record<string, unknown> = {},
  options: ModelPromptCache[],
  nativeAnthropic: boolean,
): ModelPromptCache | "custom" {
  const keys = Object.keys(settings).filter((key) => promptCacheKeys.has(key));
  if (!keys.length) return "automatic";
  if (keys.length === 1 && settings.cache === false) return "disabled";
  if (keys.length === 1 && keys[0] === "cache" && !nativeAnthropic) {
    const ttl = options.find((option) => option === settings.cache);
    if (ttl) return ttl;
  }
  if (nativeAnthropic && keys.length === blockKeys.length) {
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
  nativeAnthropic: boolean,
): Record<string, unknown> {
  const next = Object.fromEntries(
    Object.entries(settings ?? {}).filter(([key]) => !promptCacheKeys.has(key)),
  );
  if (mode === "disabled") next.cache = false;
  else if (mode !== "automatic") {
    if (nativeAnthropic) {
      for (const key of blockKeys) next[key] = mode;
    } else next.cache = mode;
  }
  return next;
}
