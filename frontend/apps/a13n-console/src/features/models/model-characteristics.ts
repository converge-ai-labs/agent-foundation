import type { Schema } from "../../shared/api";

export type Characteristics = Schema["HarnessModelCharacteristics-Input"];
export const declaredCapabilities = [
  "image_understanding",
  "audio_understanding",
  "video_understanding",
  "document_understanding",
] as const;

/** Characteristics as read back, in the shape a model accepts: capabilities it knows only. */
export function characteristicsInput(
  value?: Schema["HarnessModelCharacteristics-Output"],
): Characteristics {
  return {
    ...value,
    url_input: value?.url_input
      ? {
          ...value.url_input,
          video: value.url_input.video?.flatMap((item) =>
            item === "youtube" ? ["youtube" as const] : [],
          ),
        }
      : undefined,
    capabilities: value?.capabilities?.flatMap((item) =>
      declaredCapabilities.flatMap((capability) =>
        capability === item ? [capability] : [],
      ),
    ),
  };
}

/** Seed new choices only. Saved declarations and manual PDF opt-in are untouched. */
export function characteristicsDefaults(
  value?: Schema["HarnessModelCharacteristics-Output"] | null,
): Characteristics {
  const defaults = characteristicsInput(value ?? undefined);
  return {
    ...defaults,
    capabilities: defaults.capabilities?.filter(
      (capability) => capability !== "document_understanding",
    ),
  };
}
