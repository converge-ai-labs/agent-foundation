import { readFileSync } from "node:fs";
import { relative, resolve } from "node:path";
import { configDefaults, defineConfig } from "vitest/config";
import type { TestSpecification } from "vitest/node";
import { durationSequencer } from "../../packages/a13n-ui/tests/duration-sequencer.ts";
import durations from "./test-durations.json" with { type: "json" };

// Keep the Python App protocol suites and their fixture tests off the jsdom runners in CI.
const protocolTests = [
  "**/protocol.test.ts",
  "**/*-protocol.test.ts",
  "tests/app-fixture.test.ts",
];

const envCache = new Map<string, number>();
function environmentRank(moduleId: string): number {
  const cached = envCache.get(moduleId);
  if (cached !== undefined) return cached;
  let rank = 0; // jsdom (project default)
  try {
    const head = readFileSync(moduleId, "utf8").slice(0, 256);
    if (head.includes("@vitest-environment node")) rank = 1; // node second
  } catch {
    // Default to jsdom when unreadable.
  }
  envCache.set(moduleId, rank);
  return rank;
}

const BaseDurationSequencer = durationSequencer(durations, "protocol");

class EnvironmentGroupedSequencer extends BaseDurationSequencer {
  async sort(files: TestSpecification[]) {
    const sorted = await super.sort(files);
    if (this.ctx.config.sequence.shuffle) return sorted;
    const dur = durations as Record<string, number>;
    return [...sorted].sort((a, b) => {
      const groupDiff =
        a.project.config.sequence.groupOrder -
        b.project.config.sequence.groupOrder;
      if (groupDiff !== 0) return groupDiff;
      const envDiff = environmentRank(a.moduleId) - environmentRank(b.moduleId);
      if (envDiff !== 0) return envDiff;
      const pa = relative(this.ctx.config.root, a.moduleId).replaceAll(
        "\\",
        "/",
      );
      const pb = relative(this.ctx.config.root, b.moduleId).replaceAll(
        "\\",
        "/",
      );
      return (dur[pb] ?? 400) - (dur[pa] ?? 400);
    });
  }
}

const fastJsxRuntime = resolve(
  import.meta.dirname,
  "./tests/fast-jsx-runtime.ts",
);

export default defineConfig({
  resolve: {
    alias: {
      "react/jsx-dev-runtime": fastJsxRuntime,
      "react/jsx-runtime": fastJsxRuntime,
    },
  },
  test: {
    // Threads share one process; forks re-load every dependency per worker.
    pool: "threads",
    sequence: { sequencer: EnvironmentGroupedSequencer },
    // Bound concurrent jsdom initialization so focus/readiness checks retain
    // their normal deadlines.
    maxWorkers: 4,
    projects: [
      {
        extends: true,
        test: {
          name: "unit",
          environment: "jsdom",
          isolate: false,
          setupFiles: ["./tests/setup.ts"],
          exclude: [...configDefaults.exclude, ...protocolTests],
        },
      },
      {
        extends: true,
        test: {
          name: "protocol",
          include: protocolTests,
          environment: "node",
          globalSetup: ["./tests/protocol-global-setup.ts"],
          maxWorkers: 1,
          // An unfiltered run needs separate scheduling groups for different worker counts.
          sequence: { groupOrder: 1 },
          // Allow the 25s startup and bounded shutdown to finish before Vitest aborts a hook.
          hookTimeout: 45000,
          testTimeout: 20000,
        },
      },
    ],
    deps: {
      optimizer: {
        client: {
          enabled: true,
          // jsdom runs in Node; Yjs must retain the real Node crypto implementation.
          exclude: ["node:crypto"],
          // Bundle external UI barrels once instead of importing their full graphs per file.
          include: [
            "@base-ui/react/**",
            "a13n-ui > @daypicker/react",
            "@phosphor-icons/react",
            "@testing-library/react",
            "@testing-library/user-event",
            "react",
            "react-dom",
            "react-dom/client",
            "react-router",
            "rehype-katex",
            "remark-cjk-friendly",
            "remark-gfm",
            "remark-math",
            "@tanstack/react-query",
            "i18next",
            "react-i18next",
            "katex",
            "lowlight",
            "openapi-fetch",
            "zod",
            "@ag-ui/core",
            "@ag-ui/core/schemas",
            "yaml",
            "diff",
            // Keep the editor and its CRDT bindings in one graph for class identity.
            "codemirror",
            "@codemirror/state",
            "@codemirror/view",
            "@codemirror/commands",
            "@codemirror/autocomplete",
            "@codemirror/lang-yaml",
            "@codemirror/lang-javascript",
            "@codemirror/lang-python",
            "@codemirror/lang-json",
            "@codemirror/lang-markdown",
            "@codemirror/language",
            "@codemirror/search",
            "@lezer/highlight",
            "y-codemirror.next",
            "yjs",
            "y-protocols/awareness",
          ],
        },
      },
    },
  },
});
