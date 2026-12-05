import { mkdtempSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { TestProject } from "vitest/node";
import { startApp } from "./app-fixture";

export default async function setup(project: TestProject) {
  const dir = mkdtempSync(join(tmpdir(), "a13n-webui-protocol-ready-"));
  const readyFile = join(dir, "ready.json");
  process.env.A13N_WEBUI_PROTOCOL_READY_FILE = readyFile;

  const publish = (payload: unknown) => {
    const tmp = `${readyFile}.tmp`;
    writeFileSync(tmp, JSON.stringify(payload), "utf8");
    renameSync(tmp, readyFile);
  };

  // Start the shared Python App immediately without blocking worker boot and
  // test file transform; workers await readyFile inside beforeAll.
  const starting = startApp("--native").then(
    (app) => {
      publish({
        origin: app.origin,
        native_root: app.native_root,
        fixture_root: app.fixture_root,
      });
      return app;
    },
    (error) => {
      publish({
        error: error instanceof Error ? error.message : String(error),
      });
      return undefined;
    },
  );

  project.onTestsRerun(() => {});
  return async () => {
    delete process.env.A13N_WEBUI_PROTOCOL_READY_FILE;
    const app = await starting;
    try {
      await app?.close();
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  };
}
