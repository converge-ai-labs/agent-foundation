import { createHash } from "node:crypto";
import { mkdir, readFile, rename, rm, writeFile } from "node:fs/promises";

function sha256(content) {
  return createHash("sha256").update(content).digest("hex");
}

export async function readOutput(path) {
  try {
    return await readFile(path);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
    return null;
  }
}

export async function generationCache(directory, generator, input) {
  // Updating the generator or any pinned generation dependency invalidates the result.
  const inputs = await Promise.all(
    [
      generator,
      import.meta.url,
      new URL("./pnpm-lock.yaml", import.meta.url),
    ].map((file) => readFile(new URL(file))),
  );
  const inputSha256 = sha256([input, ...inputs].map(sha256).join(""));
  const stamp = new URL("stamp.json", directory);
  return {
    async matches(output) {
      if (process.argv.includes("--force") || output === null) return false;
      try {
        const cached = JSON.parse(await readFile(stamp, "utf8"));
        return (
          cached?.inputSha256 === inputSha256 &&
          cached.outputSha256 === sha256(output)
        );
      } catch (error) {
        if (error.code === "ENOENT" || error instanceof SyntaxError)
          return false;
        throw error;
      }
    },
    async save(output) {
      const temporary = new URL(`stamp-${process.pid}.tmp`, directory);
      await mkdir(directory, { recursive: true });
      try {
        await writeFile(
          temporary,
          JSON.stringify({ inputSha256, outputSha256: sha256(output) }) + "\n",
        );
        await rename(temporary, stamp);
      } finally {
        await rm(temporary, { force: true });
      }
    },
  };
}
