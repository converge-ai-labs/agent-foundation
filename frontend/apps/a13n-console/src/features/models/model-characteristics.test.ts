import { expect, it } from "vitest";
import {
  characteristicsDefaults,
  characteristicsInput,
} from "./model-characteristics";

it("preserves binary, native URL and byte-budget declarations when editing", () => {
  const value = {
    capabilities: ["video_understanding", "audio_understanding"] as const,
    url_input: { video: ["youtube"] as const },
    video_input: { max_video_bytes: 10485760 },
    audio_input: { max_audio_bytes: 4194304 },
  };
  expect(
    characteristicsInput({
      ...value,
      capabilities: [...value.capabilities],
      url_input: { video: [...value.url_input.video] },
    }),
  ).toEqual(value);
});

it("keeps PDF opt-in in defaults without changing saved declarations or other facts", () => {
  const facts = {
    capabilities: ["image_understanding", "document_understanding"],
    context_window_tokens: 1050000,
  };
  expect(characteristicsDefaults(facts)).toEqual({
    ...facts,
    capabilities: ["image_understanding"],
  });
  expect(characteristicsInput(facts)).toEqual(facts);
  expect(characteristicsDefaults(null).capabilities).toBeUndefined();
});
