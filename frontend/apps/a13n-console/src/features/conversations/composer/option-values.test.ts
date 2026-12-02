import { expect, it } from "vitest";
import type { TFunction } from "i18next";
import { unrestrictedHosts } from "../run-configuration";
import { buildRunOptions, type RunOptionsDraft } from "./option-values";

const t = ((key: string, fields?: { field: string }) =>
  key.replace("{{field}}", fields?.field ?? "")) as TFunction;
const draft: RunOptionsDraft = {
  requestLimit: "",
  advanced: "{}",
  model: "",
  mediaUnderstanding: {},
  instructions: "",
  overrideInstructions: false,
  execution: {},
  allowedHosts: unrestrictedHosts,
  runEnvironment: "inherit",
  runWorkingDirectory: "",
  agent: "",
  revision: "",
  memories: [],
  environment: "inherit",
  workingDirectory: "",
};

it("bypasses host validation for realtime only", () => {
  const input = {
    ...draft,
    requestLimit: "20",
    allowedHosts: { mode: "specific" as const, text: "" },
  };
  expect(() => buildRunOptions(input, t)).toThrow(
    "Enter at least one host rule",
  );
  expect(buildRunOptions(input, t, true).options).toEqual({
    max_usage: { requests: 20 },
  });
});

it.each(["0", "10001", "1.5", "bad"])(
  "validates realtime request limit %s but ignores it for text",
  (requestLimit) => {
    const input = { ...draft, requestLimit, model: "vision" };
    expect(() => buildRunOptions(input, t, true)).toThrow(
      "Enter a model request limit",
    );
    expect(buildRunOptions(input, t).options).toEqual({
      overrides: { model: "vision" },
    });
  },
);

it.each(["model", "instructions", "media_understanding"])(
  "rejects a duplicate dedicated %s option",
  (field) => {
    expect(() =>
      buildRunOptions(
        { ...draft, advanced: JSON.stringify({ [field]: "duplicate" }) },
        t,
      ),
    ).toThrow(`The ${field} field cannot be edited`);
  },
);

it("combines model configuration and sparse execution choices only inside options", () => {
  const input: RunOptionsDraft = {
    ...draft,
    advanced: '{"skills": [], "model_settings": {"temperature": 0.2}}',
    model: "text",
    execution: {
      tools: { mode: "inline", foreground_wait_seconds: 0 },
      steering: "boundary",
      environment: { APP_MODE: "run", EMPTY: "" },
    },
  };
  const built = buildRunOptions(input, t);
  expect(built.options).toEqual({
    overrides: {
      skills: [],
      model_settings: { temperature: 0.2 },
      model: "text",
    },
    execution: input.execution,
  });
  expect(built).not.toHaveProperty("execution");
  expect(
    buildRunOptions(
      {
        ...input,
        execution: {
          tools: { mode: null, foreground_wait_seconds: null },
          steering: null,
        },
      },
      t,
    ).options,
  ).not.toHaveProperty("execution");
  expect(() =>
    buildRunOptions(
      { ...input, execution: { tools: { foreground_wait_seconds: 301 } } },
      t,
    ),
  ).toThrow("Foreground wait must be between 0 and 300 seconds.");
});
