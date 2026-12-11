import { readFile } from "node:fs/promises";
import { crc32, inflateSync } from "node:zlib";
import { JSDOM } from "jsdom";
import { expect, test } from "vitest";
import { blogOg, homeOg, postOg } from "../blog/og.ts";
import { indexPage, postPage } from "../blog/pages.ts";
import { loadPosts } from "../blog/posts.ts";
import { rssFeed } from "../blog/rss.ts";

const post = {
  slug: "an-article",
  title: 'A post with <angles>, "quotes" & an apostrophe\'',
  description: 'Why "a < b" & escaped text matter.',
  date: "2026-12-11",
  authors: [
    {
      name: "Ada",
      url: "https://example.com/ada?id=1&type=author",
      avatar: "https://example.com/ada.png",
    },
    "Other & team",
  ],
  minutes: 2,
  wordCount: 420,
  html: "<p>Test post</p>",
  headings: [],
  cover: null,
  files: [],
};
const older = {
  ...post,
  slug: "older",
  title: "Older post",
  date: "2026-10-14",
};

function metadata(html) {
  const { document } = new JSDOM(html).window;
  const meta = (key, by = "property") =>
    [...document.head.querySelectorAll(`meta[${by}="${key}"]`)].map(
      (tag) => tag.content,
    );
  const feed = document.head.querySelector(
    'link[rel="alternate"][type="application/rss+xml"]',
  );
  return { meta, feed, document };
}

function expectSocial(html, { url, title, description, image, alt, type }) {
  const { meta, feed, document } = metadata(html);
  expect(document.querySelector('link[rel="canonical"]')?.href).toBe(url);
  for (const [field, value] of Object.entries({
    site_name: "a13n",
    locale: "en_US",
    type,
    url,
    title,
    description,
    image,
    "image:type": "image/png",
    "image:width": "1200",
    "image:height": "630",
    "image:alt": alt,
  }))
    expect(meta(`og:${field}`)).toEqual([value]);
  for (const [field, value] of Object.entries({
    card: "summary_large_image",
    title,
    description,
    image,
    "image:alt": alt,
  }))
    expect(meta(`twitter:${field}`, "name")).toEqual([value]);
  expect(feed?.href).toBe("https://a13n.dev/blog/rss.xml");
  expect(feed?.title).toBe("a13n blog");
  return {
    meta,
    structured: JSON.parse(
      document.head.querySelector('script[type="application/ld+json"]')
        .textContent,
    ),
  };
}

test("post metadata and JSON-LD describe its own social card and article", () => {
  const url = "https://a13n.dev/blog/an-article/";
  const image = `${url}og.png`;
  const { meta, structured } = expectSocial(postPage(post, [post, older]), {
    url,
    image,
    title: `${post.title} — a13n`,
    description: post.description,
    alt: `a13n blog: ${post.title}`,
    type: "article",
  });
  expect(meta("article:published_time")).toEqual([post.date]);
  expect(meta("article:author")).toEqual([
    post.authors[0].url,
    post.authors[1],
  ]);
  expect(structured["@context"]).toBe("https://schema.org");
  const [article, breadcrumbs] = structured["@graph"];
  expect(article).toMatchObject({
    "@type": "BlogPosting",
    headline: post.title,
    url,
    wordCount: 420,
    mainEntityOfPage: { "@type": "WebPage", "@id": url },
    publisher: {
      "@type": "Organization",
      name: "a13n",
      url: "https://a13n.dev",
      logo: {
        "@type": "ImageObject",
        url: "https://a13n.dev/social-preview.png",
      },
    },
    image: { "@type": "ImageObject", url: image, width: 1200, height: 630 },
  });
  expect(breadcrumbs).toEqual({
    "@type": "BreadcrumbList",
    itemListElement: [
      {
        "@type": "ListItem",
        position: 1,
        name: "Home",
        item: "https://a13n.dev/",
      },
      {
        "@type": "ListItem",
        position: 2,
        name: "Blog",
        item: "https://a13n.dev/blog/",
      },
      { "@type": "ListItem", position: 3, name: post.title, item: url },
    ],
  });
});

test("blog index cards point to the index PNG and list posts and breadcrumbs in JSON-LD", () => {
  const url = "https://a13n.dev/blog/";
  const image = `${url}og.png`;
  const { meta, structured } = expectSocial(indexPage([post, older]), {
    url,
    image,
    title: "Blog — a13n",
    description:
      "Notes from the team building a13n, the open-source managed agent service.",
    alt: "a13n blog: Notes from the team building a13n",
    type: "website",
  });
  expect(meta("article:published_time")).toEqual([]);
  expect(meta("article:author")).toEqual([]);
  const [blog, breadcrumbs] = structured["@graph"];
  expect(blog).toMatchObject({
    "@type": "Blog",
    url,
    image: { "@type": "ImageObject", url: image, width: 1200, height: 630 },
    blogPost: [post, older].map((item) => ({
      "@type": "BlogPosting",
      headline: item.title,
      url: `${url}${item.slug}/`,
      image: { url: `${url}${item.slug}/og.png` },
    })),
  });
  expect(
    breadcrumbs.itemListElement.map(({ name, item }) => [name, item]),
  ).toEqual([
    ["Home", "https://a13n.dev/"],
    ["Blog", url],
  ]);
});

test("landing page advertises the feed and the shared project card", async () => {
  const html = await readFile(
    new URL("../index.html", import.meta.url),
    "utf8",
  );
  const { meta, feed } = metadata(html);
  expect(feed?.href).toBe("https://a13n.dev/blog/rss.xml");
  expect(meta("og:locale")).toEqual(["en_US"]);
  expect(meta("twitter:title", "name")).toEqual(meta("og:title"));
  expect(meta("twitter:description", "name")).toEqual(meta("og:description"));
  expect(meta("twitter:image:alt", "name")).toEqual([
    "a13n: Open-source managed AI agents",
  ]);
  expect(meta("og:image:alt")).toEqual(meta("twitter:image:alt", "name"));
});

test("RSS is well-formed XML with a self-link, escaped fields, and newest-first posts", () => {
  const xml = rssFeed([post, older]);
  const { document } = new JSDOM(xml, { contentType: "application/xml" })
    .window;
  const root = document.documentElement;
  expect(root.tagName).toBe("rss");
  expect(root.getAttribute("version")).toBe("2.0");
  expect(root.querySelector("channel > title").textContent).toBe("a13n blog");
  expect(root.querySelector("channel > link").textContent).toBe(
    "https://a13n.dev/blog/",
  );
  expect(root.querySelector("channel > description").textContent).not.toBe("");
  const self = root.getElementsByTagNameNS(
    "http://www.w3.org/2005/Atom",
    "link",
  )[0];
  expect(self.getAttribute("href")).toBe("https://a13n.dev/blog/rss.xml");
  expect(self.getAttribute("rel")).toBe("self");
  expect(self.getAttribute("type")).toBe("application/rss+xml");
  const items = [...root.querySelectorAll("channel > item")];
  expect(items.map((item) => item.querySelector("title").textContent)).toEqual([
    post.title,
    older.title,
  ]);
  expect(
    items.map((item) => item.querySelector("pubDate").textContent),
  ).toEqual(["Fri, 11 Dec 2026 00:00:00 GMT", "Wed, 14 Oct 2026 00:00:00 GMT"]);
  for (const [index, item] of items.entries()) {
    const source = [post, older][index];
    const link = `https://a13n.dev/blog/${source.slug}/`;
    expect(item.querySelector("link").textContent).toBe(link);
    expect(item.querySelector("guid").textContent).toBe(link);
    expect(item.querySelector("guid").getAttribute("isPermaLink")).toBe("true");
    expect(item.querySelector("description").textContent).toBe(
      source.description,
    );
  }
});

function expectPng(bytes) {
  const png = Buffer.from(bytes);
  expect(png.subarray(0, 8).toString("hex")).toBe("89504e470d0a1a0a");
  expect(png.toString("ascii", 12, 16)).toBe("IHDR");
  expect([png.readUInt32BE(16), png.readUInt32BE(20)]).toEqual([1200, 630]);
  expect([...png.subarray(24, 29)]).toEqual([8, 6, 0, 0, 0]); // non-interlaced RGBA
  const data = [];
  let kind;
  for (let i = 8; i < png.length;) {
    const size = png.readUInt32BE(i);
    const end = i + 8 + size;
    kind = png.toString("ascii", i + 4, i + 8);
    expect(crc32(png.subarray(i + 4, end))).toBe(png.readUInt32BE(end));
    if (kind === "IDAT") data.push(png.subarray(i + 8, end));
    i = end + 4;
  }
  expect(kind).toBe("IEND");
  expect(inflateSync(Buffer.concat(data))).toHaveLength(630 * (1200 * 4 + 1));
}

test("blog index, regular and benchmark cover cards, and a long no-cover title rasterize to distinct 1200×630 PNGs", async () => {
  const posts = await loadPosts();
  const regular = posts.find(
    (post) => post.slug === "starting-inference-before-the-sandbox-wakes",
  );
  const benchmark = posts.find(
    (post) => post.slug === "terminal-bench-4-benchmark",
  );
  expect(regular?.cover).toContain('class="pa');
  expect(benchmark?.cover).toContain('class="benchmark-cover"');
  const noCover = {
    ...post,
    title:
      "A long title about the active work that continues when a worker falls behind and a session moves to another environment",
  };
  const images = await Promise.all([
    blogOg(),
    postOg(regular),
    postOg(benchmark),
    postOg(noCover),
  ]);
  for (const image of images) expectPng(image);
  expect(
    new Set(images.map((image) => Buffer.from(image).toString("base64"))).size,
  ).toBe(4);
  expect(
    Buffer.from(await postOg(regular)).equals(Buffer.from(images[1])),
  ).toBe(true);
});

test("the checked-in project card is the current renderer output", async () => {
  const image = await homeOg();
  expectPng(image);
  const published = await readFile(
    new URL("../public/social-preview.png", import.meta.url),
  );
  expect(published.equals(Buffer.from(image))).toBe(true);
});
