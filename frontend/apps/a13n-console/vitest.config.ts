import { availableParallelism } from "node:os";
import { defineConfig, type Plugin } from "vitest/config";
import { durationSequencer } from "../../packages/a13n-ui/tests/duration-sequencer.ts";
import durations from "./test-durations.json" with { type: "json" };

// Avoid re-transforming and re-evaluating the 1.9 MB OpenAPI JSON and large
// locale catalogs in every isolated worker test file; they are read-only data.
function cacheLargeStaticJson(): Plugin {
  const prefix = "\0a13n-cached-json:";
  return {
    name: "cache-large-static-json",
    enforce: "pre",
    async resolveId(source, importer, options) {
      if (
        !source.endsWith("/openapi.json") &&
        !/\/locales\/[^/]+\.json$/.test(source)
      ) {
        return null;
      }
      const resolved = await this.resolve(source, importer, {
        ...options,
        skipSelf: true,
      });
      if (!resolved) return null;
      const clean = resolved.id.split("?")[0];
      if (
        clean.endsWith("/proto/a13n-service/openapi.json") ||
        /\/src\/i18n\/locales\/[^/]+\.json$/.test(clean)
      ) {
        return `${prefix}${clean}.js`;
      }
      return null;
    },
    load(id) {
      if (!id.startsWith(prefix)) return null;
      const clean = id.slice(prefix.length, -3);
      if (clean.endsWith("/proto/a13n-service/openapi.json")) {
        return `import { readFileSync } from "node:fs";
const cache = (process[Symbol.for("a13n.test.json")] ??= Object.create(null));
const data = (cache[${JSON.stringify(clean)}] ??= JSON.parse(readFileSync(${JSON.stringify(clean)}, "utf8")));
export const components = data.components;
export default data;`;
      }
      return `import { readFileSync } from "node:fs";
const cache = (process[Symbol.for("a13n.test.json")] ??= Object.create(null));
const data = (cache[${JSON.stringify(clean)}] ??= JSON.parse(readFileSync(${JSON.stringify(clean)}, "utf8")));
export default data;`;
    },
  };
}

export default defineConfig({
  plugins: [cacheLargeStaticJson()],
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
    // Cap workers to avoid oversubscribing cores and inflating per-file CPU contention.
    maxWorkers: Math.min(7, availableParallelism()),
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
          exclude: ["src/**/*.dom.test.ts", "src/auth/sign-out.test.ts"],
          environment: "node",
          isolate: false,
        },
      },
      {
        extends: true,
        test: {
          name: "unit-isolated",
          include: ["src/auth/sign-out.test.ts"],
          environment: "node",
        },
      },
      {
        extends: true,
        test: {
          name: "dom",
          include: ["src/**/*.test.tsx", "src/**/*.dom.test.ts"],
          exclude: [
            "src/features/environments/creation-progress.test.tsx",
            "src/features/environments/instance-details.test.tsx",
            "src/features/traces/pages.test.tsx",
            "src/shared/identity/copy.test.tsx",
          ],
          environment: "jsdom",
          isolate: false,
          setupFiles: ["./tests/setup.ts"],
        },
      },
      {
        extends: true,
        test: {
          name: "dom-isolated",
          include: [
            "src/features/environments/creation-progress.test.tsx",
            "src/features/environments/instance-details.test.tsx",
            "src/features/traces/pages.test.tsx",
            "src/shared/identity/copy.test.tsx",
          ],
          environment: "jsdom",
          setupFiles: ["./tests/setup.ts"],
        },
      },
    ],
  },
});
