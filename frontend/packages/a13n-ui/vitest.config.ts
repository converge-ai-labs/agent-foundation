import { defineConfig } from "vitest/config";
import { durationSequencer } from "./tests/duration-sequencer.ts";

// Start the heaviest suites first so a small thread pool finishes evenly without extra jsdom workers.
const durations: Record<string, number> = {
  "tests/selection.test.tsx": 500,
  "tests/license-build.test.ts": 250,
  "tests/quantity-input.test.tsx": 200,
  "tests/modal-exit.test.tsx": 150,
  "tests/components.test.tsx": 110,
};

export default defineConfig({
  test: {
    pool: "threads",
    isolate: false,
    maxWorkers: 4,
    sequence: { sequencer: durationSequencer(durations) },
    deps: {
      optimizer: {
        client: {
          enabled: true,
          // The package barrel loads these external UI module graphs in every isolated test file.
          include: [
            "@base-ui/react/**",
            "@daypicker/react",
            "@phosphor-icons/react",
          ],
        },
      },
    },
    projects: [
      {
        extends: true,
        test: {
          name: "unit",
          include: ["tests/**/*.test.ts"],
          exclude: ["tests/**/*.dom.test.ts"],
          environment: "node",
        },
      },
      {
        extends: true,
        test: {
          name: "dom",
          include: ["tests/**/*.test.tsx", "tests/**/*.dom.test.ts"],
          environment: "jsdom",
          setupFiles: ["./tests/setup.ts"],
        },
      },
    ],
  },
});
