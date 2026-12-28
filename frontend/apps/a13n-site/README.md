# a13n site

The landing page, blog, use cases, and [MCP integrations directory](integrations/README.md) at `https://a13n.dev/`. They are Vite and TypeScript pages without a UI framework. The documentation from `apps/a13n-docs` is published under the `/docs/` path.

Blog text uses Helvetica Neue, Helvetica, or Arial from the reader's device, with a generic sans-serif fallback. Article titles and display type use self-hosted Space Grotesk; code and metadata use JetBrains Mono.

## Local development

From the repository root:

```bash
make site-serve
make site-build
```

`make site-serve` serves the landing page, blog, use cases, and integrations directory. `make site-build` builds the documentation and the landing page, and assembles the public site in `frontend/apps/a13n-site/dist`; `pnpm --dir frontend --filter a13n-site preview` serves it.

## Structure

- `index.html` is the shared landing template; `landing/copy.ts` holds each locale’s copy and `src/landing-ui.ts` holds the interactive demo labels. `404.html` is the site-wide not-found page.
- `src/content.ts` holds the data the scenes show: agents, calls, and the provider stack. Provider and product icons come from the `a13n-ui` brand registry.
- `src/hero.ts` folds and unfolds the hero name.
- `src/stars.ts` shows the repository's GitHub star count beside the nav's GitHub link. It reads the count from Shields, which caches GitHub, so visitors never meet GitHub's per-address API limit.
- `src/scene/` holds the Service scene in three acts: `build.ts`, `call.ts`, and `run.ts`. `stage.ts` maps the scroll position to the acts and their transitions.
- `src/main.ts` shows the hero once the display face loads, then loads `src/page.ts`, which mounts everything below the hero. One frame loop drives both.
- `posts/` holds the blog posts, one folder per post, written as [Blog Posts](../../../CONTRIBUTING.md#blog-posts) describes.
- `blog/` renders the posts. `posts.ts` reads and checks each post, `markdown.ts` renders its body with the documentation site's code palette from `a13n-ui/code-theme` and extracts section headings, `pages.ts` writes the index and post pages with section navigation, and `plugin.ts` adds blog, landing, and manifest pages as build entries and renders them on request in development. `src/blog.ts` runs on those pages: copy buttons, heading links, active-section tracking, plate labels, the cover crop, and the reading progress line.
- `page-manifest.ts` registers the English use-case and integration pages for build, dev, social cards, and redirects. `use-cases/content.ts` owns use-case copy; `integrations/guides.ts` joins verified setup guides to the built-in MCP catalog. `scripts/check-links.mjs` checks the assembled site and docs links and confirms every manifest page is in the sitemap.

`index.html` preloads the two faces above the fold, and `public/_headers` lets browsers cache hashed assets for a year. Reduced-motion preferences stop the loops and make transitions instant. The `Site` workflow checks, tests, builds, and deploys the site to the `a13n-site` Cloudflare Pages project.

## Landing pages and blog editions

`src/locales.ts` defines English (`en`), Simplified Chinese (`zh-CN`), Japanese (`ja`), Korean (`ko`), Spanish (`es`), Brazilian Portuguese (`pt-BR`), German (`de`), and French (`fr`). The landing pages publish at `/` and `/<locale>/`. All eight share the same template, styles, and animations; each ships server-rendered copy, structured data, and a social preview. Their canonicals and reciprocal `hreflang` links point to the deployed paths. `docsPath()` selects the available documentation edition.

Each post has a required `index.md`, optional `index.<locale>.md` translations, and one set of artwork. Translations must preserve the English heading order and depth: all editions share the English section IDs and load artwork from `/blog/<slug>/`. The English blog lives at `/blog/`. An edition at `/blog/<locale>/` and its feed and index preview publish when it has at least one post. Article alternates include only the translations for that article.

The language menu works without JavaScript. On blog pages it also preserves queries and section fragments, and saves an explicit choice. On a first visit to an English blog URL, the browser can follow its preferred language when that exact page has an alternate; the deployed English URL always returns English HTML.

## Social previews and RSS

The build renders 1200 × 630 PNG previews at `/blog/og.png`, `/blog/<slug>/og.png`, and the equivalent paths for each available edition. Post cards use the title, date, reading time, authors, and optional `cover.svg`. Localized landing cards publish at `/<locale>/social-preview.png`. Vite serves these PNGs on demand during development. The renderer loads matching `unicode-range` WOFF2 subsets of Inter Latin Extended and Noto Sans SC, JP, and KR at build time. The new subsets are not bundled into browser assets. To refresh the checked-in English landing and documentation card, run `pnpm --dir frontend --filter a13n-site run generate:social-preview`.

The RSS 2.0 feeds at `/blog/rss.xml` and `/blog/<locale>/rss.xml` list posts from their respective editions newest first. Blog pages advertise their own feeds; landing pages advertise a localized feed when one exists, and otherwise link to the English feed.

## Sitemaps

`https://a13n.dev/sitemap.xml` lists every indexable page across all eight landing pages, the published blog editions, `/integrations/`, and the documentation. `public/robots.txt` declares this single entry point. After assembling both applications, `make site-build` reads canonical URLs from their HTML with [`parse5`](https://github.com/inikulin/parse5) and generates XML with the MIT-licensed [`sitemap`](https://github.com/ekalinin/sitemap.js) package. No URL lists or XML files are maintained by hand. Pages marked `noindex` and HTML redirects are excluded. Modification dates are omitted because the build does not track each page's content modification time.

The build rejects missing or mismatched canonical URLs, duplicate entries, missing or nonreciprocal site alternates, incomplete documentation exports, and sitemaps exceeding 50,000 URLs or 50 MB. It parses the generated XML to verify coverage and checks the root declaration in `robots.txt`. Next.js continues to publish `/docs/sitemap.xml` for existing consumers; the build verifies that it matches the documentation subset of the root sitemap. To check an existing build without regenerating it, run `pnpm --dir frontend --filter a13n-site run check:sitemap`.

Local previews serve the deployment artifact, so sitemap URLs retain the production domain `https://a13n.dev`. Inspect the full local inventory at `/sitemap.xml`; following a listed URL opens the production page. A browser's message that the XML has no style information is normal.

## Documentation entry redirects

`public/_redirects` restores documentation URLs that omit `/docs/`. Exact mappings go directly to the canonical page or asset. Old API reference URLs remain aliases when the Service operation keeps the same HTTP method and path. A request for an absent page in a documentation section still ends at the documentation's not-found response.

The build generates trailing-slash redirects and lowercase and uppercase aliases for localized landing and documentation roots and published blog editions. For each locale it redirects legacy section roots and subpaths only within the documentation namespaces. Cloudflare Pages applies redirects before serving matching assets, so keep the locale fallbacks scoped away from landing and social preview paths. Update the section rules when documentation gains a new top-level section.

Keep every exact redirect above the first wildcard or placeholder. Cloudflare Pages counts all rules after that point against its dynamic budget, even exact paths. `make site-build` checks the final `dist/_redirects` for rule syntax, duplicates, self-redirects, ordering, the 2,000 static and 100 dynamic rule limits, and missing exact destinations. Run `pnpm --dir frontend --filter a13n-site run check:redirects` to recheck an assembled build. Vite preview does not apply Pages redirects.

`public/robots.txt` disallows `/api/`: the API paths quoted in the documentation are examples, and no page is published under that path.
