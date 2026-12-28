import { createReadStream } from "node:fs";
import { glob, readFile, stat } from "node:fs/promises";
import { join, posix } from "node:path";
import { fileURLToPath } from "node:url";
import { parse } from "parse5";
import { parseSitemap } from "sitemap";
import { ORIGIN } from "../blog/identity.ts";
import { loadSitePages } from "../page-manifest.ts";

function readPage(html) {
  const ids = new Set();
  const links = new Set();
  function visit(node) {
    for (const { name, value } of node.attrs ?? []) {
      if (name === "id") ids.add(value);
      if (name === "href") links.add(value);
    }
    for (const child of node.childNodes ?? []) visit(child);
  }
  visit(parse(html));
  return { ids, links };
}

function publicPath(file) {
  return `/${file.replace(/(^|\/)index\.html$/, "$1").replace(/\.html$/, "")}`;
}

/** Validate hrefs across the assembled site and docs export without making network requests. */
export async function checkLinks(out, publishedPaths) {
  const pages = new Map();
  const targets = new Map();
  const errors = [];
  for await (const file of glob("**/*.html", { cwd: out })) {
    const page = readPage(await readFile(join(out, file), "utf8"));
    pages.set(file, page);
    const path = publicPath(file);
    targets.set(`/${file}`, page);
    targets.set(path, page);
    if (path.endsWith("/")) targets.set(path.slice(0, -1), page);
  }

  const missing = new Set();
  for (const [file, page] of pages) {
    const base = `${ORIGIN}${publicPath(file)}`;
    for (const href of page.links) {
      const url = URL.parse(href, base);
      if (url && url.origin !== ORIGIN) continue;
      try {
        if (!url) throw new URIError();
        const path = decodeURIComponent(url.pathname);
        const fragment = decodeURIComponent(url.hash.slice(1));
        if (!targets.has(path) && !missing.has(path)) {
          // Encoded path separators and dot segments must not resolve outside dist.
          const file = posix.normalize(path).slice(1);
          const asset =
            file &&
            path === `/${file}` &&
            (await stat(join(out, file)).catch((error) => {
              if (error.code !== "ENOENT" && error.code !== "ENOTDIR")
                throw error;
            }));
          if (asset?.isFile()) targets.set(path, null);
          else missing.add(path);
        }
        if (missing.has(path))
          errors.push(`${file} -> ${href}: missing target`);
        else if (
          fragment &&
          targets.get(path) &&
          !targets.get(path).ids.has(fragment)
        )
          errors.push(`${file} -> ${href}: missing id ${fragment}`);
      } catch (error) {
        if (!(error instanceof URIError)) throw error;
        errors.push(`${file} -> ${href}: invalid URL or percent encoding`);
      }
    }
  }

  const sitemap = join(out, "sitemap.xml");
  const urls = new Set(
    (await parseSitemap(createReadStream(sitemap))).map(({ url }) => url),
  );
  for (const path of publishedPaths) {
    if (!pages.has(`${path.slice(1)}index.html`))
      errors.push(`Page manifest -> ${path}: missing built page`);
    if (!urls.has(`${ORIGIN}${path}`))
      errors.push(`Page manifest -> ${path}: missing from sitemap.xml`);
  }
  return { count: pages.size, errors: errors.sort() };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const out = fileURLToPath(new URL("../dist/", import.meta.url));
  const { count, errors } = await checkLinks(
    out,
    (await loadSitePages()).map(({ path }) => path),
  );
  if (errors.length) {
    console.error(
      `${errors.join("\n")}\n\n${errors.length} cross-site link or publication errors`,
    );
    process.exitCode = 1;
  } else
    console.log(
      `Checked cross-site links in ${count} pages and all manifest routes in /sitemap.xml`,
    );
}
