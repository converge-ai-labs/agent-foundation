export const ORIGIN = "https://a13n.dev";
export const BLOG_PATH = "/blog/";
export const BLOG = "a13n blog";
export const BLOG_DESCRIPTION =
  "Notes from the team building a13n, the open-source managed agent service.";
export const RSS_PATH = `${BLOG_PATH}rss.xml`;
export const OG_WIDTH = 1200;
export const OG_HEIGHT = 630;
export const SOCIAL_IMAGE = `${ORIGIN}/social-preview.png`;

export const postPath = (post: { slug: string }) => `${BLOG_PATH}${post.slug}/`;
export const ogPath = (pagePath: string) => `${pagePath}og.png`;

export const esc = (value: string) =>
  value.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

export const day = (date: string, month: "short" | "long" = "short") =>
  new Date(`${date}T00:00:00Z`).toLocaleDateString("en-US", {
    year: "numeric",
    month,
    day: "numeric",
    timeZone: "UTC",
  });
