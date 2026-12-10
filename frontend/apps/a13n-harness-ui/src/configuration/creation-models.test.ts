import { expect, it } from "vitest";
import { parse } from "yaml";
import { readCreationModels, updateCreationModels } from "./creation-models";
import { readDocument } from "./documents";

const legacy = `schema_version: "1"
# Keep the user's comment.
subagents:
  dynamic:
    enabled: true
    allowed_models: [primary, alternate]
    default_model: primary
custom: {keep: 42}
`;

it.each([
  ["agent_creation: {allowed_models: []}", [], "primary"],
  ["agent_creation: {default_model: null}", ["primary", "alternate"], ""],
])(
  "reads modern and legacy model settings independently: %s",
  (current, allowedModels, defaultModel) => {
    expect(readCreationModels(readDocument(`${legacy}${current}`)!)).toEqual({
      allowedModels,
      defaultModel,
    });
  },
);

it.each([
  [{ allowedModels: ["alternate"] }, { allowed_models: ["alternate"] }],
  [
    { defaultModel: "alternate" },
    { allowed_models: ["primary", "alternate"], default_model: "alternate" },
  ],
])(
  "migrates the two legacy fields on a model edit: %o",
  (edit, agent_creation) => {
    const updated = updateCreationModels(legacy, edit);
    expect(parse(updated)).toEqual({
      schema_version: "1",
      agent_creation,
      subagents: { dynamic: { enabled: true } },
      custom: { keep: 42 },
    });
    expect(updated).toContain("# Keep the user's comment.");
  },
);
