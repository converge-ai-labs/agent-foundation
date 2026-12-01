import { defineConfig } from "vitest/config";

// These suites share expensive imports and keep mutable state local to each test.
// Keep suites that mock modules, change globals or mutate shared state isolated.
const sharedModuleTests = [
  "src/features/agents/{configuration,reviewer,transfer-dependencies,transfer}.test.ts",
  "src/features/conversations/{api,format,lifecycle,projection,request,resubmit,timeline}.test.ts",
  "src/features/conversations/transcript/{entry-language,items,thread-runs}.test.ts",
  "src/features/{credentials/session-policy,environments/creation-notice,monitoring/labels}.test.ts",
  "src/features/models/{provider-brand,provider-headers}.test.ts",
  "src/features/schedules/{invocation-draft,json-draft}.test.ts",
  "src/features/{traces/sorting,usage/values,web/credential-state}.test.ts",
  "src/shared/quantity.test.ts",
];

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
          exclude: sharedModuleTests,
          environment: "node",
        },
      },
      {
        extends: true,
        test: {
          name: "unit-shared-modules",
          include: sharedModuleTests,
          isolate: false,
          environment: "node",
        },
      },
      {
        extends: true,
        test: {
          name: "dom",
          include: ["src/**/*.test.tsx"],
          environment: "jsdom",
          setupFiles: ["./tests/setup.ts"],
        },
      },
    ],
  },
});
