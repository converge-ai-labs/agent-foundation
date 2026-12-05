import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { rollup } from "rollup";
import { dts } from "rollup-plugin-dts";
import ts from "typescript";

// App projects resolve these as development dependencies, not bundled runtimes.
const typeDependencies = new Set([
  "@tanstack/react-query",
  "class-variance-authority",
  "class-variance-authority/types",
  "react",
  "react-i18next",
  "react-router",
]);
function isTypeDependency(id) {
  return typeDependencies.has(id) || id.startsWith("@base-ui/react/");
}

function emitDeclarations(configPath, outDir) {
  const read = ts.readConfigFile(configPath, ts.sys.readFile);
  if (read.error) {
    throw new Error(
      ts.formatDiagnosticsWithColorAndContext([read.error], {
        getCanonicalFileName: (f) => f,
        getCurrentDirectory: ts.sys.getCurrentDirectory,
        getNewLine: () => "\n",
      }),
    );
  }
  const parsed = ts.parseJsonConfigFileContent(
    read.config,
    ts.sys,
    dirname(configPath),
    { outDir },
  );
  const host = ts.createCompilerHost(parsed.options);
  const getSourceFile = host.getSourceFile.bind(host);
  host.getSourceFile = (fileName, languageVersion, onError, shouldCreate) => {
    // Collapse Phosphor's ~1,500 per-icon re-export files into one declaration
    // file; the SDK forbids exporting Phosphor types, so checking icon names
    // against Icon is equivalent and avoids loading ~3,000 declaration files.
    if (fileName.endsWith("/@phosphor-icons/react/dist/index.d.ts")) {
      const text = host.readFile(fileName);
      if (text) {
        const synthesized = text
          .replace(/^export \* as SSR from .+$/m, "")
          .replace(
            /^export \* from '\.\/csr\/([A-Za-z0-9_]+)';$/gm,
            "export declare const $1: Icon, $1Icon: Icon;",
          );
        return ts.createSourceFile(fileName, synthesized, languageVersion);
      }
    }
    return getSourceFile(fileName, languageVersion, onError, shouldCreate);
  };
  const program = ts.createProgram({
    rootNames: parsed.fileNames,
    options: parsed.options,
    host,
  });
  const emitResult = program.emit();
  const diagnostics = ts
    .getPreEmitDiagnostics(program)
    .concat(emitResult.diagnostics);
  if (diagnostics.length > 0) {
    throw new Error(
      ts.formatDiagnosticsWithColorAndContext(diagnostics, {
        getCanonicalFileName: (f) => f,
        getCurrentDirectory: ts.sys.getCurrentDirectory,
        getNewLine: () => "\n",
      }),
    );
  }
}

export async function buildAppSdk(outFile = "dist/console-sdk/index.d.ts") {
  const rootDir = dirname(fileURLToPath(import.meta.url));
  const declarations = await mkdtemp(join(tmpdir(), "a13n-console-sdk-"));
  try {
    emitDeclarations(join(rootDir, "tsconfig.sdk.json"), declarations);
    const bundle = await rollup({
      input: join(
        declarations,
        "frontend/apps/a13n-console/src/app-plugins/bridge.d.ts",
      ),
      external: (id) =>
        id.endsWith(".css") ||
        (!id.startsWith(".") && !id.startsWith("/") && id !== "a13n-ui"),
      plugins: [
        {
          name: "workspace-ui-declarations",
          resolveId(id) {
            if (id === "a13n-ui")
              return join(
                declarations,
                "frontend/packages/a13n-ui/src/index.d.ts",
              );
          },
        },
        dts({ respectExternal: true }),
        {
          name: "standalone-console-sdk",
          generateBundle(_options, output) {
            for (const chunk of Object.values(output)) {
              if (chunk.type !== "chunk") continue;
              for (const { fileName } of ts.preProcessFile(
                chunk.code,
                true,
                true,
              ).importedFiles) {
                if (!isTypeDependency(fileName)) {
                  this.error(
                    `Console SDK references '${fileName}' outside its public type dependencies`,
                  );
                }
              }
            }
          },
        },
      ],
    });
    try {
      await bundle.write({
        file: outFile,
        format: "es",
      });
    } finally {
      await bundle.close();
    }
  } finally {
    await rm(declarations, { recursive: true, force: true });
  }
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(resolve(process.argv[1])).href
) {
  await buildAppSdk(process.argv[2] ?? "dist/console-sdk/index.d.ts");
}
