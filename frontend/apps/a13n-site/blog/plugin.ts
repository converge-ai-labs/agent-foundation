import { readFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import type { Plugin } from "vite";
import { BLOG_PATH, ogPath, postPath, RSS_PATH } from "./identity.ts";
import { blogOg, postOg } from "./og.ts";
import { indexPage, postPage } from "./pages.ts";
import { rssFeed } from "./rss.ts";
import { loadPosts, POSTS_DIR, type Post } from "./posts.ts";

// The image types a post may serve beside its page
const TYPES: Record<string, string> = {
  gif: "image/gif",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  png: "image/png",
  svg: "image/svg+xml",
  webp: "image/webp",
};

/** Each blog page by its path under the site root, such as blog/index.html. */
function pages(posts: Post[]) {
  return new Map([
    [`${BLOG_PATH.slice(1)}index.html`, indexPage(posts)],
    ...posts.map(
      (post) =>
        [
          `${postPath(post).slice(1)}index.html`,
          postPage(post, posts),
        ] as const,
    ),
  ]);
}

/**
 * Renders /blog/ and a page per post from the site's posts/ directory.
 * A build adds them as HTML entries; the dev server renders them on each request.
 */
export function blog(): Plugin {
  let root = process.cwd();
  let posts: Post[] = [];
  let built = new Map<string, string>();

  return {
    name: "a13n:blog",
    async config(config, { command }) {
      root = resolve(config.root ?? root);
      if (command !== "build") return;
      posts = await loadPosts();
      built = pages(posts);
      // Vite appends these to the configured entries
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
      this.emitFile({
        type: "asset",
        fileName: RSS_PATH.slice(1),
        source: rssFeed(posts),
      });
      this.emitFile({
        type: "asset",
        fileName: ogPath(BLOG_PATH).slice(1),
        source: await blogOg(),
      });
      for (const post of posts) {
        this.emitFile({
          type: "asset",
          fileName: ogPath(postPath(post)).slice(1),
          source: await postOg(post),
        });
        for (const name of post.files)
          this.emitFile({
            type: "asset",
            fileName: `blog/${post.slug}/${name}`,
            source: await readFile(join(POSTS_DIR, post.slug, name)),
          });
      }
    },
    configureServer(server) {
      server.watcher.on("all", (_event, path) => {
        if (path.startsWith(POSTS_DIR)) server.ws.send({ type: "full-reload" });
      });
      server.middlewares.use(async (req, res, next) => {
        const path = new URL(req.url ?? "/", "http://localhost").pathname;
        if (!/^\/blog(\/|$)/.test(path)) return next();
        try {
          if (!path.endsWith("/") && !/\.[a-z0-9]+$/i.test(path)) {
            res.writeHead(301, { Location: `${path}/` }).end();
            return;
          }
          if (path === ogPath(BLOG_PATH)) {
            res.setHeader("Content-Type", TYPES.png);
            res.end(await blogOg());
            return;
          }
          const fresh = await loadPosts();
          if (path === RSS_PATH) {
            res.setHeader("Content-Type", "application/rss+xml; charset=utf-8");
            res.end(rssFeed(fresh));
            return;
          }
          const file = /^\/blog\/([^/]+)\/([^/]+)$/.exec(path);
          const post = file && fresh.find((p) => p.slug === file[1]);
          if (post && path === ogPath(postPath(post))) {
            res.setHeader("Content-Type", TYPES.png);
            res.end(await postOg(post));
            return;
          }
          if (file && post?.files.includes(file[2])) {
            const type = TYPES[file[2].split(".").pop()!.toLowerCase()];
            if (type) res.setHeader("Content-Type", type);
            res.end(await readFile(join(POSTS_DIR, file[1], file[2])));
            return;
          }
          const html = pages(fresh).get(`${path.slice(1)}index.html`);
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
