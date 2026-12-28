import { readFile, stat } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const MAX_STATIC_RULES = 2_000;
const MAX_DYNAMIC_RULES = 100;
const MAX_LINE_LENGTH = 1_000;
const REDIRECT_STATUS = new Set(["301", "302", "307", "308"]);
const PLACEHOLDER = /:[A-Za-z]\w*/g;
const LOCAL_BASE = "https://a13n.dev";

function localUrl(token) {
  // This file only redirects within the site; reject ambiguous path separators.
  if (!token.startsWith("/") || token.startsWith("//") || token.includes("\\"))
    return null;
  return URL.parse(token, LOCAL_BASE);
}

async function hasBuiltTarget(out, path) {
  // Decode each URL segment without letting encoded slashes change file boundaries.
  const segments = path.slice(1).split("/").map(decodeURIComponent);
  if (
    segments.some(
      (part) => /[/\\\0]/.test(part) || part === "." || part === "..",
    )
  )
    return false;
  const name = segments.join("/");
  const files = path.endsWith("/")
    ? [`${name}index.html`]
    : [name, `${name}.html`, `${name}/index.html`];
  for (const file of files) {
    const info = await stat(join(out, file)).catch((error) => {
      if (error.code !== "ENOENT" && error.code !== "ENOTDIR") throw error;
    });
    if (info?.isFile()) return true;
  }
  return false;
}

/** Check the assembled Cloudflare Pages file, with stricter site-local redirect policy. */
export async function checkRedirects(out) {
  const input = await readFile(join(out, "_redirects"), "utf8");
  const lines = input.split("\n");
  const seen = new Set();
  const errors = [];
  let staticRules = 0;
  let dynamicRules = 0;
  let canCreateStaticRule = true;

  for (const [i, raw] of lines.entries()) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const fail = (message) => errors.push(`_redirects:${i + 1}: ${message}`);
    if (line.length > MAX_LINE_LENGTH) {
      fail(`redirect exceeds ${MAX_LINE_LENGTH} characters`);
      continue;
    }
    const tokens = line.replace(/\s+#.*$/, "").split(/\s+/);
    if (tokens.length < 2 || tokens.length > 3) {
      fail("expected a source, a destination, and an optional status");
      continue;
    }
    const [source, destination, status = "302"] = tokens;
    const from = localUrl(source)?.pathname;
    if (!from || /[?#]/.test(source)) {
      fail(`invalid local source path: ${source}`);
      continue;
    }

    const captures = from.match(PLACEHOLDER) ?? [];
    const splats = (from.match(/\*/g) ?? []).length;
    const dynamic = splats > 0 || captures.length > 0;
    // Mirror Cloudflare's one-way budget transition, including for an exact
    // source accidentally placed in the dynamic section of the file.
    if (dynamic) canCreateStaticRule = false;
    if (canCreateStaticRule) staticRules++;
    else {
      dynamicRules++;
      if (!dynamic) fail(`static source follows a dynamic rule: ${source}`);
    }
    if (splats) captures.push(":splat");
    if (splats > 1 || new Set(captures).size !== captures.length)
      fail(`repeated splat or placeholder in source: ${source}`);

    const to = localUrl(destination);
    if (!to) {
      fail(`invalid local destination: ${destination}`);
      continue;
    }
    if (!REDIRECT_STATUS.has(status))
      fail(`invalid redirect status: ${status}`);
    if (from === to.pathname || from.replaceAll("*", ":splat") === to.pathname)
      fail(`self-redirect: ${source}`);
    if (seen.has(from)) fail(`duplicate redirect source: ${source}`);
    seen.add(from);
    if (
      (to.href.slice(LOCAL_BASE.length).match(PLACEHOLDER) ?? []).some(
        (name) => !captures.includes(name),
      )
    )
      fail(`destination uses an uncaptured placeholder: ${destination}`);
    if (from.endsWith("/") || from.endsWith("/*")) {
      if (/\/index(?:\.html)?$/.test(to.pathname))
        fail(
          `destination index would trigger an HTML canonicalization loop: ${destination}`,
        );
    }
    if (!dynamic) {
      try {
        if (!(await hasBuiltTarget(out, to.pathname)))
          fail(`destination is not a built page or asset: ${destination}`);
      } catch (error) {
        if (!(error instanceof URIError)) throw error;
        fail(`destination has invalid percent encoding: ${destination}`);
      }
    }
  }

  if (staticRules > MAX_STATIC_RULES)
    errors.push(
      `_redirects: ${staticRules} static rules exceed the limit of ${MAX_STATIC_RULES}`,
    );
  if (dynamicRules > MAX_DYNAMIC_RULES)
    errors.push(
      `_redirects: ${dynamicRules} dynamic rules exceed the limit of ${MAX_DYNAMIC_RULES}`,
    );
  return { staticRules, dynamicRules, bytes: Buffer.byteLength(input), errors };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const out = fileURLToPath(new URL("../dist/", import.meta.url));
  const { staticRules, dynamicRules, bytes, errors } =
    await checkRedirects(out);
  if (errors.length) {
    console.error(errors.join("\n"));
    process.exitCode = 1;
  } else {
    console.log(
      `Checked _redirects: ${staticRules} static rules, ${dynamicRules} dynamic rules, ${bytes} bytes`,
    );
  }
}
