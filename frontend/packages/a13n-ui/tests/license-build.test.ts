import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { build, normalizePath } from "vite";
import { expect, it } from "vitest";

const uiRoot = new URL("../", import.meta.url);
const bridgeEntries = new Set(
  ["a13n-console", "a13n-harness-ui"].map((app) =>
    normalizePath(
      fileURLToPath(
        new URL(
          `../../../apps/${app}/src/app-plugins/bridge.ts`,
          import.meta.url,
        ),
      ),
    ),
  ),
);

it("preserves Coss notices across package and consumer Vite configs", async () => {
  const configs = [
    "../../../apps/a13n-console/vite.config.ts",
    "../../../apps/a13n-harness-ui/vite.config.ts",
    "../vite.config.ts",
  ];
  const [themeCss, license] = await Promise.all([
    readFile(new URL("src/styles/theme.css", uiRoot)),
    readFile(new URL("LICENSE.coss", uiRoot), "utf8"),
  ]);
  const root = await mkdtemp(join(tmpdir(), "a13n-ui-license-"));
  try {
    await Promise.all([
      writeFile(
        join(root, "index.html"),
        '<link rel="stylesheet" href="/theme.css"><script type="module" src="/main.js"></script>',
      ),
      writeFile(join(root, "main.js"), 'console.log("license fixture");'),
      writeFile(join(root, "theme.css"), themeCss),
    ]);
    await Promise.all(
      configs.map(async (configuration) => {
        const result = await build({
          configFile: fileURLToPath(new URL(configuration, import.meta.url)),
          root,
          publicDir: false,
          logLevel: "silent",
          plugins: [
            {
              name: "stub-app-bridge-entry",
              enforce: "pre",
              load(id) {
                // Keep the real application's extra entry and import map, but do not
                // compile the Apps' runtimes to test license emission on their chunks.
                if (bridgeEntries.has(id))
                  return "export const fixture = true;";
              },
            },
          ],
          build: {
            write: false,
            rolldownOptions: { input: { index: join(root, "index.html") } },
          },
        });
        if (!("output" in result))
          throw new Error("Expected one browser build");
        const notice = result.output.find(
          (file) => file.fileName === "assets/LICENSE.coss",
        );
        expect(notice?.type).toBe("asset");
        if (notice?.type === "asset") expect(notice.source).toBe(license);
        const javascript = result.output.filter(
          (file) => file.type === "chunk",
        );
        expect(javascript.length).toBeGreaterThan(0);
        for (const chunk of javascript)
          expect(chunk.code).toContain(license.trim());
        const stylesheets = result.output
          .filter((file) => file.type === "asset")
          .filter((file) => file.fileName.endsWith(".css"));
        expect(stylesheets.length).toBeGreaterThan(0);
        for (const stylesheet of stylesheets) {
          expect(String(stylesheet.source)).toContain(license.trim());
        }
      }),
    );
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
