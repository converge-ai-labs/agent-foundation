import { readFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import type { Plugin } from "vite";
import {
  BLOG_PATH,
  blogPath,
  locales,
  ogPath,
  postPath,
  rssPath,
} from "./identity.ts";
import { blogOg, postOg } from "./og.ts";
import { indexPage, postPage } from "./pages.ts";
import { rssFeed } from "./rss.ts";
import { loadPosts, POSTS_DIR, type Posts } from "./posts.ts";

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
export function blog(): Plugin {
  let root = process.cwd();
  let posts: Posts;
  const built = new Map<string, string>();

  return {
    name: "a13n:blog",
    async config(config, { command }) {
      root = resolve(config.root ?? root);
      if (command !== "build") return;
      posts = await loadPosts();
      for (const locale of locales) {
        const list = posts[locale];
        built.set(
          `${blogPath(locale).slice(1)}index.html`,
          indexPage(list, locale),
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
    async generateBundle() {
      const emit = (path: string, source: string | Uint8Array) =>
        this.emitFile({ type: "asset", fileName: path.slice(1), source });
      for (const locale of locales) {
        const list = posts[locale];
        emit(rssPath(locale), rssFeed(list, locale));
        emit(ogPath(blogPath(locale)), await blogOg(locale));
        for (const post of list) {
          const path = postPath(post);
          emit(ogPath(path), await postOg(post));
          // Both editions point to one copy of the artwork under the English slug.
          if (locale === "en")
            for (const name of post.files)
              emit(
                `${path}${name}`,
                await readFile(join(POSTS_DIR, post.slug, name)),
              );
        }
      }
    },
    configureServer(server) {
      server.watcher.on("all", (_event, path) => {
        if (path.startsWith(POSTS_DIR)) server.ws.send({ type: "full-reload" });
      });
      server.middlewares.use(async (req, res, next) => {
        const { pathname: path, search } = new URL(
          req.url ?? "/",
          "http://localhost",
        );
        if (path !== "/blog" && !path.startsWith(BLOG_PATH)) return next();
        try {
          let canonical = path.replace(/^\/blog\/zh-cn(?=\/|$)/, "/blog/zh-CN");
          if (!canonical.endsWith("/") && !/\.[a-z0-9]+$/i.test(canonical))
            canonical += "/";
          if (canonical !== path) {
            res.writeHead(301, { Location: canonical + search }).end();
            return;
          }
          const locale = path.startsWith(blogPath("zh-CN")) ? "zh-CN" : "en";
          const index = blogPath(locale);
          if (path === ogPath(index)) {
            res.setHeader("Content-Type", TYPES.png);
            res.end(await blogOg(locale));
            return;
          }
          const fresh = (await loadPosts())[locale];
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
              ? indexPage(fresh, locale)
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
