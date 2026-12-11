# a13n site

The private landing page and blog at `https://a13n.dev/`. They are Vite and TypeScript pages without a UI framework. The documentation from `apps/a13n-docs` is published under the `/docs/` path.

Blog text uses Helvetica Neue, Helvetica, or Arial from the reader's device, with a generic sans-serif fallback. Article titles and display type use self-hosted Space Grotesk; code and metadata use JetBrains Mono.

## Local development

From the repository root:

```bash
make site-serve
make site-build
```

`make site-serve` serves the landing page and the blog. `make site-build` builds the documentation and the landing page, and assembles the public site in `frontend/apps/a13n-site/dist`; `pnpm --dir frontend --filter a13n-site preview` serves it.

## Structure

- `index.html` holds the page copy; `404.html` is the site-wide not-found page.
- `src/content.ts` holds the data the scenes show: agents, calls, and the provider stack. Provider and product icons come from the `a13n-ui` brand registry.
- `src/hero.ts` folds and unfolds the hero name.
- `src/stars.ts` shows the repository's GitHub star count beside the nav's GitHub link. It reads the count from Shields, which caches GitHub, so visitors never meet GitHub's per-address API limit.
- `src/scene/` holds the Service scene in three acts: `build.ts`, `call.ts`, and `run.ts`. `stage.ts` maps the scroll position to the acts and their transitions.
- `src/main.ts` shows the hero once the display face loads, then loads `src/page.ts`, which mounts everything below the hero. One frame loop drives both.
- `posts/` holds the blog posts, one folder per post, written as [Blog Posts](../../../CONTRIBUTING.md#blog-posts) describes.
- `blog/` renders the posts. `posts.ts` reads and checks each post, `markdown.ts` renders its body with the documentation site's code palette from `a13n-ui/code-theme` and extracts section headings, `pages.ts` writes the index and post pages with section navigation, and `plugin.ts` adds them to the build as HTML entries and renders them on each request in development. `src/blog.ts` runs on those pages: copy buttons, heading links, active-section tracking, plate labels, the cover crop, and the reading progress line.

`index.html` preloads the two faces above the fold, and `public/_headers` lets browsers cache hashed assets for a year. Reduced-motion preferences stop the loops and make transitions instant. The `Site` workflow checks, tests, builds, and deploys the site to the `a13n-site` Cloudflare Pages project.

## Blog editions

English is published at `/blog/`; Simplified Chinese is published at `/blog/zh-CN/`. Each post has a required `index.md`, an optional `index.zh-CN.md`, and a single set of artwork. Chinese lists and feeds include only translated posts. Both editions share the English post’s section IDs and reference images under `/blog/<slug>/`.

Every page has its own canonical URL. Posts with translations and the two indexes advertise each other with `hreflang`. On English pages with a Chinese counterpart, the browser can follow its preferred language on first visit. The header toggle saves an explicit preference and keeps the section fragment. The deployed English URLs always return English HTML.

## Social previews and RSS

The build renders 1200 × 630 PNG previews at `/blog/og.png` and `/blog/<slug>/og.png`. Post cards use the title, date, reading time, authors, and optional `cover.svg`. Vite serves them on demand in development. Chinese previews use the same paths under `/blog/zh-CN/`. The renderer loads the site's Latin fonts and the static Noto Sans SC WOFF2 subsets used by each Chinese card. These subsets are build-time assets and stay out of the browser bundles. To refresh the landing page and documentation preview, run `pnpm --dir frontend --filter a13n-site run generate:social-preview`.

The RSS 2.0 feeds at `/blog/rss.xml` and `/blog/zh-CN/rss.xml` list posts of their respective editions newest first. Blog pages advertise their own feed in the HTML head; the landing page advertises the English feed.

## Sitemaps

`https://a13n.dev/sitemap.xml` lists every indexable page across the landing application, and the English and Chinese editions of the blog and documentation. `public/robots.txt` declares this single entry point. After assembling both applications, `make site-build` reads canonical URLs from their HTML with [`parse5`](https://github.com/inikulin/parse5) and generates XML with the MIT-licensed [`sitemap`](https://github.com/ekalinin/sitemap.js) package. No URL lists or XML files are maintained by hand. Pages marked `noindex` and HTML redirects are excluded. Modification dates are omitted because the build does not track each page's content modification time.

The build rejects missing or mismatched canonical URLs, duplicate entries, incomplete documentation exports, and sitemaps exceeding 50,000 URLs or 50 MB. It parses the generated XML to verify coverage and checks the root declaration in `robots.txt`. Next.js continues to publish `/docs/sitemap.xml` for existing consumers; the build verifies that it matches the documentation subset of the root sitemap. To check an existing build without regenerating it, run `pnpm --dir frontend --filter a13n-site run check:sitemap`.

Local previews serve the deployment artifact, so sitemap URLs retain the production domain `https://a13n.dev`. Inspect the full local inventory at `/sitemap.xml`; following a listed URL opens the production page. A browser's message that the XML has no style information is normal.

## Documentation entry redirects

`public/_redirects` restores documentation URLs that omit `/docs/` with permanent redirects. Crawlers read such paths from the navigation data embedded in every documentation page, so each documentation section has a rule that adds the prefix; a path that names no page still ends at the documentation's not-found response. The mappings listed first name a concrete destination and reach the canonical trailing-slash page in one step. Retired pages redirect to the page that replaced them, and a Service API operation whose summary changed keeps its old reference URL when the HTTP method and path are unchanged. Paths are case-sensitive, so lowercase `/docs/zh-cn/` and `/blog/zh-cn/` URLs redirect to their canonical `zh-CN` spellings. Add a section rule when the documentation gains a top-level section. Cloudflare Pages applies these rules after deployment; the Vite preview does not emulate them. Check redirect destinations against the assembled `dist/docs/` export when changing a mapping.

`public/robots.txt` disallows `/api/`: the API paths quoted in the documentation are examples, and no page is published under that path.
