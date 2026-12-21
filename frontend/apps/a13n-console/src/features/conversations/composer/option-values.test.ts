import { expect, it, onTestFinished, vi } from "vitest";
import type { TFunction } from "i18next";
import { readRunPreferences, saveRunPreferences } from "./run-preferences";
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

it("persists only a model key and known thinking effort, even before submission", () => {
  const storage = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storage.get(key),
    setItem: (key: string, value: string) => storage.set(key, value),
    removeItem: (key: string) => storage.delete(key),
  });
  onTestFinished(() => {
    vi.unstubAllGlobals();
  });
  const built = buildRunOptions(
    {
      ...draft,
      model: "text",
      mediaUnderstanding: { image: "vision" },
      overrideInstructions: true,
      instructions: "Private instructions",
      advanced:
        '{"model_settings":{"thinking":"high","extra_headers":{"Authorization":"private"}},"skills":[]}',
      execution: { environment: { API_KEY: "private" } },
      allowedHosts: { mode: "specific", text: "private.test" },
      runEnvironment: "template:et_0123456789abcdef0123",
      revision: "rev_0123456789abcdef0123",
    },
    t,
  );
  saveRunPreferences("panel", built);
  const expected = { model: "text", thinking: "high" };
  expect(JSON.parse(storage.get("panel")!)).toEqual(expected);
  expect(readRunPreferences("panel")).toEqual(expected);

  saveRunPreferences(
    "panel",
    buildRunOptions(
      { ...draft, advanced: '{"model_settings":{"thinking":false}}' },
      t,
    ),
  );
  expect(readRunPreferences("panel")?.thinking).toBe(false);
  saveRunPreferences(
    "panel",
    buildRunOptions(
      {
        ...draft,
        advanced: '{"model_settings":{"thinking":"arbitrary text"}}',
      },
      t,
    ),
  );
  expect(storage.has("panel")).toBe(false);
  storage.set(
    "panel",
    '{"model":"bad key","thinking":{"private":true},"instructions":"private"}',
  );
  expect(readRunPreferences("panel")).toEqual({});
  storage.set("panel", "malformed");
  expect(readRunPreferences("panel")).toBeUndefined();
});

it("keeps only safe preferences in memory when storage is blocked", () => {
  const blocked = () => {
    throw new Error("Storage blocked");
  };
  vi.stubGlobal("localStorage", {
    getItem: blocked,
    setItem: blocked,
    removeItem: blocked,
  });
  onTestFinished(() => {
    vi.unstubAllGlobals();
  });
  expect(readRunPreferences("panel")).toBeUndefined();
  expect(
    saveRunPreferences(
      "panel",
      buildRunOptions(
        {
          ...draft,
          model: "text",
          overrideInstructions: true,
          instructions: "Once",
        },
        t,
      ),
    ),
  ).toEqual({ model: "text" });
  expect(saveRunPreferences("panel", buildRunOptions(draft, t))).toEqual({});
});
