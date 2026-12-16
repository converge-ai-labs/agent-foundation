import { readFile, writeFile } from "node:fs/promises";
import { generationCache, readOutput } from "../../generation-cache.mjs";

const source = new URL(
  "../../../proto/a13n-service/openapi.json",
  import.meta.url,
);
const target = new URL("./src/service-client/schema.ts", import.meta.url);
const input = await readFile(source);
const current = await readOutput(target);
const cache = await generationCache(
  new URL("./node_modules/.cache/a13n-service-client/", import.meta.url),
  import.meta.url,
  input,
);

if (!(await cache.matches(current))) {
  const [
    { default: openapiTS, astToString },
    { default: prettier },
    { default: ts },
  ] = await Promise.all([
    import("openapi-typescript"),
    import("prettier"),
    import("typescript"),
  ]);
  const ast = await openapiTS(source, {
    defaultNonNullable: false,
    transform(schema) {
      if (
        schema.format === "binary" ||
        schema.contentMediaType === "application/octet-stream"
      )
        return ts.factory.createTypeReferenceNode("Binary");
    },
  });
  const output = Buffer.from(
    await prettier.format(
      astToString(ast) +
        "\nexport type Binary = Blob | ReadableStream<Uint8Array>;\n",
      { parser: "typescript" },
    ),
  );
  if (!current?.equals(output)) {
    if (process.argv.includes("--check")) {
      throw new Error(
        "Console Service types changed. Run make service-contract-generate.",
      );
    }
    await writeFile(target, output);
  }
  await cache.save(output);
}
