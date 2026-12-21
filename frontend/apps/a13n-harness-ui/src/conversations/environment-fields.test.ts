// @vitest-environment node
import { expect, it } from "vitest";
import type { Schema } from "../transport/client";
import {
  directoryBundle,
  rebaseDirectoryEdits,
  withoutDirectories,
} from "./environment-fields";

const followed: Schema<"ThreadConfigurationView"> = {
  version: 3,
  environment_profile_id: "environment-native",
  agent_source: { kind: "agent", id: "agent-native" },
  working_directory_mode: "project",
  local_roots: ["/before"],
  environment_bindings: [],
  default_environment: "workspace",
  browser_bindings: ["device-workshop", "host"],
};

it("keeps omitted, disabled and explicit Host browser lists distinct", () => {
  expect(directoryBundle({ local_roots: ["/work"] })).not.toHaveProperty(
    "browser_bindings",
  );
  expect(directoryBundle({ browser_bindings: [] }).browser_bindings).toEqual(
    [],
  );
  expect(
    directoryBundle({ browser_bindings: ["host"] }).browser_bindings,
  ).toEqual(["host"]);
  expect(
    withoutDirectories({
      ...directoryBundle(followed),
      environment_profile_id: "environment-native",
    }),
  ).toEqual({ environment_profile_id: "environment-native" });
});

it("rebases followed directory or browser edits as one reviewed custom bundle", () => {
  const latest = {
    ...followed,
    version: 4,
    local_roots: ["/new"],
    browser_bindings: [],
  };
  expect(
    rebaseDirectoryEdits(followed, latest, { browser_bindings: [] }),
  ).toEqual({
    ...directoryBundle(followed),
    browser_bindings: [],
    working_directory_mode: "custom",
  });
  expect(
    rebaseDirectoryEdits(followed, latest, { local_roots: ["/edited"] }),
  ).toEqual({
    ...directoryBundle(followed),
    local_roots: ["/edited"],
    working_directory_mode: "custom",
  });
});
