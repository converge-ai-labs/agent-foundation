import { readFile, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import type { Plugin } from "vite";
import { CATALOG, COMMUNITY } from "../integrations/catalog.ts";
import {
  isSitePageSection,
  loadSitePages,
  sitePageRedirects,
  sitePageRequest,
} from "../page-manifest.ts";
import { BLOG_PATH, blogPath, ogPath, postPath, rssPath } from "./identity.ts";
import { homePath, locales, matchingLocale } from "../src/locales.ts";
import { landingOgPath, landingPage } from "../landing/page.ts";
import { localeRedirects } from "../landing/redirects.ts";
import { blogOg, homeOg, postOg } from "./og.ts";
import { indexPage, postPage } from "./pages.ts";
import { rssFeed } from "./rss.ts";
import { blogIndexLocales, loadPosts, POSTS_DIR, type Posts } from "./posts.ts";

// The image types a post may serve beside its page.
const TYPES: Record<string, string> = {
  gif: "image/gif",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  png: "image/png",
  svg: "image/svg+xml",
  webp: "image/webp",
};

/** Builds localized pages as Vite entries and renders them on demand in development. */
export function site(): Plugin {
  let root = process.cwd();
  let posts: Posts;
  let sitePages: Awaited<ReturnType<typeof loadSitePages>>;
  const built = new Map<string, string>();

  return {
    name: "a13n:site",
    async config(config, { command }) {
      root = resolve(config.root ?? root);
      if (command !== "build") return;
      posts = await loadPosts();
      sitePages = await loadSitePages();
      for (const page of sitePages)
        built.set(`${page.path.slice(1)}index.html`, await page.render());
      const template = await readFile(join(root, "index.html"), "utf8");
      for (const locale of locales) {
        if (locale !== "en")
          built.set(
            `${homePath(locale).slice(1)}index.html`,
            landingPage(template, locale, posts),
          );
      }
      for (const locale of blogIndexLocales(posts)) {
        const list = posts[locale];
        built.set(
          `${blogPath(locale).slice(1)}index.html`,
          indexPage(list, locale, blogIndexLocales(posts)),
        );
        for (const post of list)
          built.set(
            `${postPath(post).slice(1)}index.html`,
            postPage(post, list),
          );
      }
      // Vite appends these to the configured entries.
      const input = [...built.keys()].map((path) => resolve(root, path));
      return { build: { rolldownOptions: { input } } };
    },
    resolveId(id) {
      if (built.has(id.slice(root.length + 1))) return id;
    },
    load(id) {
      return built.get(id.slice(root.length + 1));
    },
    transformIndexHtml: {
      order: "pre",
      async handler(html, ctx) {
        return ctx.path === "/index.html" && html.includes("{{head}}")
          ? landingPage(html, "en", posts ?? (await loadPosts()))
          : html;
      },
    },
    async generateBundle() {
      const emit = (path: string, source: string | Uint8Array) =>
        this.emitFile({ type: "asset", fileName: path.slice(1), source });
      for (const page of sitePages) emit(ogPath(page.path), await page.og());
      for (const locale of locales) {
        if (locale !== "en") emit(landingOgPath(locale), await homeOg(locale));
      }
      for (const locale of blogIndexLocales(posts)) {
        const list = posts[locale];
        emit(rssPath(locale), rssFeed(list, locale));
        emit(ogPath(blogPath(locale)), await blogOg(locale));
        for (const post of list) {
          const path = postPath(post);
          emit(ogPath(path), await postOg(post));
          // All editions point to one copy of the artwork under the English slug.
          if (locale === "en")
            for (const name of post.files)
              emit(
                `${path}${name}`,
                await readFile(join(POSTS_DIR, post.slug, name)),
              );
        }
      }
    },
    async writeBundle(output) {
      const path = resolve(output.dir!, "_redirects");
      const redirects = await readFile(join(root, "public/_redirects"), "utf8");
      const { exact, dynamic } = localeRedirects(blogIndexLocales(posts));
      await writeFile(
        path,
        redirects
          .replace("# @site-page-redirects", sitePageRedirects(sitePages))
          .replace("# @locale-static-redirects", exact.join("\n"))
          .replace("# @locale-dynamic-redirects", dynamic.join("\n")),
      );
    },
    configureServer(server) {
      server.watcher.add(CATALOG);
      server.watcher.on("all", (_event, path) => {
        if (
          path.startsWith(POSTS_DIR) ||
          path.startsWith(COMMUNITY) ||
          path === CATALOG
        )
          server.ws.send({ type: "full-reload" });
      });
      server.middlewares.use(async (req, res, next) => {
        const { pathname: path, search } = new URL(
          req.url ?? "/",
          "http://localhost",
        );
        try {
          if (isSitePageSection(path)) {
            const entry = sitePageRequest(await loadSitePages(), path);
            if (!entry) return next();
            const { page, kind } = entry;
            if (kind === "redirect") {
              res.writeHead(301, { Location: page.path + search }).end();
            } else if (kind === "og") {
              res.setHeader("Content-Type", TYPES.png);
              res.end(await page.og());
            } else {
              res.setHeader("Content-Type", "text/html; charset=utf-8");
              res.end(
                await server.transformIndexHtml(path, await page.render()),
              );
            }
            return;
          }
          const [, prefix, tail] = path.split("/");
          const landing = matchingLocale(prefix);
          if (
            landing &&
            landing !== "en" &&
            (tail === undefined ||
              path === `/${prefix}/` ||
              path === `/${prefix}/social-preview.png` ||
              path === `/${prefix}/index.html`)
          ) {
            const preview = tail === "social-preview.png";
            const canonical = preview
              ? landingOgPath(landing)
              : homePath(landing);
            if (path !== canonical) {
              res.writeHead(301, { Location: canonical + search }).end();
            } else if (preview) {
              res.setHeader("Content-Type", TYPES.png);
              res.end(await homeOg(landing));
            } else {
              const template = await readFile(join(root, "index.html"), "utf8");
              res.setHeader("Content-Type", "text/html; charset=utf-8");
              res.end(
                await server.transformIndexHtml(
                  path,
                  landingPage(template, landing, await loadPosts()),
                ),
              );
            }
            return;
          }
          if (path !== "/blog" && !path.startsWith(BLOG_PATH)) return next();
          const posts = await loadPosts();
          const first = path.slice(BLOG_PATH.length).split("/")[0];
          const edition = matchingLocale(first);
          const locale = edition && edition !== "en" ? edition : "en";
          const index = blogPath(locale);
          const fresh = posts[locale];
          if (!fresh.length) return next();
          let canonical =
            locale === "en"
              ? path
              : `${index.slice(0, -1)}${path.slice(BLOG_PATH.length + first.length)}`;
          if (!canonical.endsWith("/") && !/\.[a-z0-9]+$/i.test(canonical))
            canonical += "/";
          if (canonical !== path) {
            res.writeHead(301, { Location: canonical + search }).end();
            return;
          }
          if (path === ogPath(index)) {
            res.setHeader("Content-Type", TYPES.png);
            res.end(await blogOg(locale));
            return;
          }
          if (path === rssPath(locale)) {
            res.setHeader("Content-Type", "application/rss+xml; charset=utf-8");
            res.end(rssFeed(fresh, locale));
            return;
          }
          const [slug, name] = path.slice(index.length).split("/");
          const post = fresh.find((post) => post.slug === slug);
          if (post && path === ogPath(postPath(post))) {
            res.setHeader("Content-Type", TYPES.png);
            res.end(await postOg(post));
            return;
          }
          if (
            locale === "en" &&
            post?.files.includes(name) &&
            path === `${postPath(post)}${name}`
          ) {
            const type = TYPES[name.split(".").pop()!.toLowerCase()];
            if (type) res.setHeader("Content-Type", type);
            res.end(await readFile(join(POSTS_DIR, post.slug, name)));
            return;
          }
          const html =
            path === index
              ? indexPage(fresh, locale, blogIndexLocales(posts))
              : post && path === postPath(post)
                ? postPage(post, fresh)
                : null;
          if (!html) return next();
          res.setHeader("Content-Type", "text/html");
          res.end(await server.transformIndexHtml(path, html));
        } catch (error) {
          next(error);
        }
      });
    },
  };
}
