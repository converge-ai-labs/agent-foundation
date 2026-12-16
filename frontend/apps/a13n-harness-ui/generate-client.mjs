import { readFile, writeFile, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";
import { generationCache, readOutput } from "../../generation-cache.mjs";

// HTTP and interactive frame types share the App-owned OpenAPI components.
const check = process.argv.includes("--check");
const directory = await mkdtemp(join(tmpdir(), "a13n-harness-ui-contract-"));
const exported = join(directory, "openapi.json");
const pathFor = (file) => new URL(`./src/${file}`, import.meta.url);
const drift = (file) =>
  new Error(`Generated contract drift: ${file}. Run pnpm run generate.`);
try {
  execFileSync(
    "uv",
    [
      "run",
      "--locked",
      "--package",
      "a13n-harness-ui",
      "--no-default-groups",
      "python",
      fileURLToPath(
        new URL(
          "../../../scripts/export-a13n-harness-ui-openapi.py",
          import.meta.url,
        ),
      ),
      "--output",
      exported,
    ],
    { stdio: "inherit", cwd: fileURLToPath(new URL(".", import.meta.url)) },
  );
  const input = await readFile(exported);
  const sameSchema = (await readOutput(pathFor("openapi.json")))?.equals(input);
  if (check && !sameSchema) throw drift("openapi.json");

  const target = pathFor("api.generated.ts");
  const current = await readOutput(target);
  const cache = await generationCache(
    new URL("./node_modules/.cache/a13n-harness-ui-client/", import.meta.url),
    import.meta.url,
    input,
  );
  if (!sameSchema || !(await cache.matches(current))) {
    const { default: openapiTS, astToString } =
      await import("openapi-typescript");
    const output = Buffer.from(
      astToString(
        await openapiTS(JSON.parse(input), { defaultNonNullable: false }),
      ),
    );
    if (!current?.equals(output)) {
      if (check) throw drift("api.generated.ts");
      await writeFile(target, output);
    }
    if (!sameSchema) await writeFile(pathFor("openapi.json"), input);
    await cache.save(output);
  }
} finally {
  await rm(directory, { recursive: true, force: true });
}
