import {
  blogPath,
  messages,
  type Locale,
  esc,
  ORIGIN,
  postPath,
  rssPath,
} from "./identity.ts";
import type { Post } from "./posts.ts";

/** loadPosts supplies newest-first posts. Keep feed order the same as the blog index. */
export function rssFeed(posts: Post[], locale: Locale = "en") {
  const m = messages[locale];
  return `<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>${esc(m.name)}</title>
    <link>${ORIGIN}${blogPath(locale)}</link>
    <description>${esc(m.description)}</description>
    <language>${locale === "en" ? "en-US" : locale}</language>
    <atom:link href="${ORIGIN}${rssPath(locale)}" rel="self" type="application/rss+xml" />${posts
      .map((post) => {
        const url = esc(`${ORIGIN}${postPath(post)}`);
        return `
    <item>
      <title>${esc(post.title)}</title>
      <link>${url}</link>
      <guid isPermaLink="true">${url}</guid>
      <pubDate>${new Date(`${post.date}T00:00:00Z`).toUTCString()}</pubDate>
      <description>${esc(post.description)}</description>
    </item>`;
      })
      .join("")}
  </channel>
</rss>
`;
}
