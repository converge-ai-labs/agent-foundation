import tailwindcss from "@tailwindcss/vite";
import { cossLicense, mermaidFrame } from "a13n-ui/vite";
import { defineConfig, normalizePath, type Plugin } from "vite";
import { resolve } from "node:path";
import { novncLicense } from "./novnc-license.ts";
import { pdfResources } from "./pdf-resources.ts";

const bridgeEntry = resolve(import.meta.dirname, "src/app-plugins/bridge.ts");
const bridgeModuleId = normalizePath(bridgeEntry);
const importMap = (path: string) =>
  JSON.stringify({ imports: { "@a13n/harness-ui": path } });
function appBridge(): Plugin[] {
  return [
    {
      name: "harness-app-bridge-dev",
      apply: "serve",
      transformIndexHtml: {
        order: "pre",
        handler: () => [
          {
            tag: "script",
            attrs: { type: "importmap" },
            children: importMap("/src/app-plugins/bridge.ts"),
            injectTo: "head-prepend",
          },
        ],
      },
    },
    {
      name: "harness-app-importmap",
      apply: "build",
      generateBundle(_options, bundle) {
        const bridge = Object.values(bundle).find(
          (output) =>
            output.type === "chunk" &&
            output.isEntry &&
            output.facadeModuleId !== null &&
            normalizePath(output.facadeModuleId) === bridgeModuleId,
        );
        if (!bridge)
          this.error("Harness UI build did not emit its App bridge.");
        this.emitFile({
          type: "asset",
          fileName: "app-importmap.json",
          source: importMap(`/${bridge.fileName}`),
        });
      },
    },
  ];
}

export default defineConfig({
  worker: { format: "es" },
  plugins: [
    tailwindcss(),
    cossLicense(),
    mermaidFrame(),
    novncLicense(),
    pdfResources(),
    ...appBridge(),
  ],
  server: {
    host: "127.0.0.1",
    port: 5174,
    strictPort: true,
    proxy: {
      "/api": {
        target: process.env.A13N_HARNESS_UI_URL ?? "http://127.0.0.1:8765",
        changeOrigin: false,
        ws: true,
      },
    },
  },
  build: {
    license: { fileName: "third-party-licenses.txt" },
    outDir: "dist",
    emptyOutDir: true,
    rolldownOptions: {
      input: {
        index: resolve(import.meta.dirname, "index.html"),
        "app-bridge-v1": bridgeEntry,
      },
      preserveEntrySignatures: "strict",
      output: { entryFileNames: "assets/[name]-[hash].js" },
    },
  },
});
