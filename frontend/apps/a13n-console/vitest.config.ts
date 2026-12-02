import { defineConfig } from "vitest/config";
import { durationSequencer } from "../../packages/a13n-ui/tests/duration-sequencer.ts";
import durations from "./test-durations.json" with { type: "json" };
export default defineConfig({
  // PromQL publishes both formats without exports; use its ESM entry like Vite.
  resolve: {
    alias: {
      "@prometheus-io/codemirror-promql":
        "@prometheus-io/codemirror-promql/dist/esm/index.js",
    },
  },
  test: {
    // Threads share one process; forks re-load every dependency per worker.
    pool: "threads",
    sequence: { sequencer: durationSequencer(durations) },
    deps: {
      optimizer: {
        client: {
          enabled: true,
          // jsdom runs in Node; lru-cache's Node entry uses the real diagnostics channel.
          exclude: ["node:diagnostics_channel"],
          // The design-system barrel reaches these external UI module graphs in every isolated test file.
          include: [
            "@base-ui/react/**",
            "@daypicker/react",
            "@daypicker/react/locale",
            "@phosphor-icons/react",
            // Keep editor languages, merge and PromQL extensions in one graph for class identity.
            "codemirror",
            "@codemirror/state",
            "@codemirror/view",
            "@codemirror/language",
            "@codemirror/lang-json",
            "@codemirror/lang-markdown",
            "@codemirror/lang-yaml",
            "@codemirror/merge",
            "@codemirror/search",
            "@lezer/highlight",
            "@prometheus-io/codemirror-promql",
          ],
        },
      },
    },
    projects: [
      {
        extends: true,
        test: {
          name: "unit",
          include: ["src/**/*.test.ts", "src/service-client/**/*.test.mjs"],
          exclude: ["src/**/*.dom.test.ts"],
          environment: "node",
        },
      },
      {
        extends: true,
        test: {
          name: "dom",
          include: ["src/**/*.test.tsx", "src/**/*.dom.test.ts"],
          environment: "jsdom",
          setupFiles: ["./tests/setup.ts"],
        },
      },
    ],
  },
});
