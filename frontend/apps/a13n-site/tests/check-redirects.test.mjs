import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test } from "vitest";
import { checkRedirects } from "../scripts/check-redirects.mjs";

async function fixture(rules, onTestFinished) {
  const out = await mkdtemp(join(tmpdir(), "a13n-redirect-check-"));
  onTestFinished(() => rm(out, { recursive: true, force: true }));
  await mkdir(join(out, "guide"));
  await Promise.all([
    writeFile(join(out, "guide/index.html"), "<h1>Guide</h1>"),
    writeFile(join(out, "guide/asset file.png"), ""),
    writeFile(join(out, "contact.html"), "<h1>Contact</h1>"),
    writeFile(join(out, "_redirects"), rules),
  ]);
  return checkRedirects(out);
}

test("validates built Pages routes and assets, preserving hashes, comments, and status defaults", async ({
  onTestFinished,
}) => {
  const rules = `# Keep the exact matches before dynamic rules.
/old /guide/?v=1#heading 301 # relocated
/old-contact /contact
/old-image /guide/asset%20file.png 308
/legacy/:section/* /docs/:section/:splat 301`;
  expect(await fixture(rules, onTestFinished)).toEqual({
    staticRules: 3,
    dynamicRules: 1,
    bytes: Buffer.byteLength(rules),
    errors: [],
  });
});

test("rejects malformed rules, repeated sources, loops, and missing built destinations", async ({
  onTestFinished,
}) => {
  const { errors } = await fixture(
    `/broken
/invalid /guide/ 404
/first /guide/ 301
/extra/../first /guide/ 301
/same /same?q=1 301
/absent /missing/ 301
/source?q=1 /guide/ 301
/unbound/* /guide/:section 301
/index-loop/* /guide/index.html 301`,
    onTestFinished,
  );
  expect(errors).toEqual([
    "_redirects:1: expected a source, a destination, and an optional status",
    "_redirects:2: invalid redirect status: 404",
    "_redirects:4: duplicate redirect source: /extra/../first",
    "_redirects:5: self-redirect: /same",
    "_redirects:5: destination is not a built page or asset: /same?q=1",
    "_redirects:6: destination is not a built page or asset: /missing/",
    "_redirects:7: invalid local source path: /source?q=1",
    "_redirects:8: destination uses an uncaptured placeholder: /guide/:section",
    "_redirects:9: destination index would trigger an HTML canonicalization loop: /guide/index.html",
  ]);
});

test("rejects dynamic redirects that reproduce the source path", async ({
  onTestFinished,
}) => {
  const { errors } = await fixture(
    `/legacy/* /legacy/:splat 301
/zh-CN/a13n-:section/* /zh-CN/a13n-:section/:splat 301
/ja/a13n-:section/* /docs/ja/a13n-:section/:splat 301`,
    onTestFinished,
  );
  expect(errors).toEqual([
    "_redirects:1: self-redirect: /legacy/*",
    "_redirects:2: self-redirect: /zh-CN/a13n-:section/*",
  ]);
});

test("counts an exact rule after a placeholder against the exhausted dynamic budget", async ({
  onTestFinished,
}) => {
  const dynamic = Array.from(
    { length: 100 },
    (_, i) => `/old-${i}/:section /docs/:section 301`,
  );
  const { staticRules, dynamicRules, errors } = await fixture(
    ["/before /guide/ 301", ...dynamic, "/after /contact 301"].join("\n"),
    onTestFinished,
  );
  expect({ staticRules, dynamicRules, errors }).toEqual({
    staticRules: 1,
    dynamicRules: 101,
    errors: [
      "_redirects:102: static source follows a dynamic rule: /after",
      "_redirects: 101 dynamic rules exceed the limit of 100",
    ],
  });
});

test("accepts exactly 2,000 static rules and rejects the next one or an oversized line", async ({
  onTestFinished,
}) => {
  const staticRules = Array.from(
    { length: 2_001 },
    (_, i) => `/old-${i} /guide/ 301`,
  );
  const { errors } = await fixture(
    [...staticRules, `/${"x".repeat(1_000)} /guide/ 301`].join("\n"),
    onTestFinished,
  );
  expect(errors).toEqual([
    "_redirects:2002: redirect exceeds 1000 characters",
    "_redirects: 2001 static rules exceed the limit of 2000",
  ]);
});
