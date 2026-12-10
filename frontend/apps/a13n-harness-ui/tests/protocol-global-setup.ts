import type { TestProject } from "vitest/node";
import { startApp } from "./app-fixture";

export default async function setup(project: TestProject) {
  // Only the process owner time-bounds readiness and collects Python stderr.
  const app = await startApp("--native");
  project.provide("protocolApp", {
    origin: app.origin,
    native_root: app.native_root,
    fixture_root: app.fixture_root,
  });
  return () => app.close();
}
