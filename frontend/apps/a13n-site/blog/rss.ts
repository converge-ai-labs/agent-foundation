import {
  BLOG,
  BLOG_DESCRIPTION,
  BLOG_PATH,
  esc,
  ORIGIN,
  postPath,
  RSS_PATH,
} from "./identity.ts";
import type { Post } from "./posts.ts";

/** loadPosts supplies newest-first posts. Keep feed order the same as the blog index. */
export function rssFeed(posts: Post[]) {
  return `<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>${BLOG}</title>
    <link>${ORIGIN}${BLOG_PATH}</link>
    <description>${esc(BLOG_DESCRIPTION)}</description>
    <language>en-US</language>
    <atom:link href="${ORIGIN}${RSS_PATH}" rel="self" type="application/rss+xml" />${posts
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
