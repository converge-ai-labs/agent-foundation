import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";
import { parse } from "yaml";
import { locales, postPath, type Locale } from "./identity.ts";
import { matchingLocale } from "../src/locales.ts";
import { render, type Heading } from "./markdown.ts";

/** The site's posts/ directory: one folder per post, named by its slug. */
export const POSTS_DIR = join(import.meta.dirname, "../posts");

export interface AuthorProfile {
  name: string;
  url: string;
  avatar: string;
}

export interface SourceReport {
  title: string;
  url: string;
  author: AuthorProfile;
}

export interface Post {
  slug: string;
  locale: Locale;
  availableLocales: Locale[];
  title: string;
  description: string;
  /** ISO date, YYYY-MM-DD */
  date: string;
  authors: (string | AuthorProfile)[];
  /** Original report credited separately from the adapted article's authors. */
  report?: SourceReport;
  minutes: number;
  wordCount: number;
  html: string;
  headings: Heading[];
  /** The cover drawing's SVG markup, from cover.svg beside the post. */
  cover: string | null;
  /** Files beside the post that its pages serve, such as images. */
  files: string[];
}

const SLUG = /^[a-z0-9]+(-[a-z0-9]+)*$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const FRONT_MATTER = /^---\n([\s\S]*?)\n---\n/;

export type Posts = Record<Locale, Post[]>;

export const blogIndexLocales = (posts: Posts) =>
  locales.filter((locale) => posts[locale].length > 0);

const editionFile = (locale: Locale) =>
  locale === "en" ? "index.md" : `index.${locale}.md`;

/** Published posts by language, newest first. A translation is optional. */
export async function loadPosts(dir = POSTS_DIR): Promise<Posts> {
  const entries = await readdir(dir, { withFileTypes: true });
  const posts = (
    await Promise.all(
      entries
        .filter((entry) => entry.isDirectory())
        .map((entry) => loadPost(join(dir, entry.name), entry.name)),
    )
  )
    .flat()
    .sort(
      (a, b) => b.date.localeCompare(a.date) || a.slug.localeCompare(b.slug),
    );
  return Object.fromEntries(
    locales.map((locale) => [
      locale,
      posts.filter((post) => post.locale === locale),
    ]),
  ) as Posts;
}

async function loadPost(dir: string, slug: string): Promise<Post[]> {
  const source = `posts/${slug}/index.md`;
  if (!SLUG.test(slug))
    throw new Error(`${source}: the folder name must be a lowercase slug`);
  if (matchingLocale(slug) && slug !== "en")
    throw new Error(
      `${source}: the folder name is reserved for a localized blog index`,
    );
  const names = (await readdir(dir, { withFileTypes: true }))
    .filter((entry) => entry.isFile())
    .map(({ name }) => name);
  if (names.includes("og.png"))
    throw new Error(
      `${source}: og.png is reserved for the generated social preview`,
    );
  const availableLocales = locales.filter((locale) =>
    names.includes(editionFile(locale)),
  );
  const cover = names.includes("cover.svg")
    ? await readFile(join(dir, "cover.svg"), "utf8")
    : null;
  const files = names.filter(
    (name) => name !== "cover.svg" && !/^index(?:\..+)?\.md$/.test(name),
  );

  async function edition(
    locale: Locale,
    canonicalHeadings?: Heading[],
  ): Promise<Post> {
    const filename = editionFile(locale);
    const source = `posts/${slug}/${filename}`;
    const text = await readFile(join(dir, filename), "utf8");
    const match = FRONT_MATTER.exec(text);
    if (!match) throw new Error(`${source}: missing front matter`);
    const meta = frontMatter(parse(match[1]), source);
    const { html, words, han, headings } = await render(
      text.slice(match[0].length),
      dir,
      {
        locale,
        assetPath: postPath({ slug, locale: "en" }),
        canonicalHeadings,
      },
    );
    if (
      canonicalHeadings &&
      (headings.length !== canonicalHeadings.length ||
        headings.some(
          (heading, index) => heading.depth !== canonicalHeadings[index].depth,
        ))
    )
      throw new Error(
        `${source}: section headings must match the order and levels in index.md`,
      );
    return {
      slug,
      locale,
      availableLocales,
      cover,
      files,
      ...meta,
      minutes: Math.max(1, Math.round(words / 230 + han / 400)),
      wordCount: words + han,
      html,
      headings,
    };
  }

  const en = await edition("en");
  return [
    en,
    ...(await Promise.all(
      availableLocales.slice(1).map((locale) => edition(locale, en.headings)),
    )),
  ];
}

function frontMatter(data: unknown, source: string) {
  const meta = (data ?? {}) as Record<string, unknown>;
  const text = (key: string) => {
    const value = meta[key];
    if (typeof value !== "string" || !value.trim())
      throw new Error(`${source}: "${key}" must be a non-empty string`);
    return value.trim();
  };
  const date = text("date");
  if (!DATE.test(date) || Number.isNaN(Date.parse(date)))
    throw new Error(`${source}: "date" must be a YYYY-MM-DD date`);
  const authors = meta.authors;
  if (!Array.isArray(authors) || !authors.length)
    throw new Error(`${source}: "authors" must list at least one name`);
  return {
    title: text("title"),
    description: text("description"),
    date,
    authors: authors.map((author: unknown, index: number) =>
      typeof author === "string"
        ? required(author, source, `authors[${index}]`)
        : authorProfile(author, source, `authors[${index}]`),
    ),
    ...(meta.report === undefined
      ? {}
      : { report: sourceReport(meta.report, source) }),
  };
}

function required(value: unknown, source: string, key: string, url = false) {
  if (typeof value !== "string" || !value.trim())
    throw new Error(`${source}: "${key}" must be a non-empty string`);
  const text = value.trim();
  if (url && !URL.canParse(text))
    throw new Error(`${source}: "${key}" must be an absolute URL`);
  if (url && new URL(text).protocol !== "https:")
    throw new Error(`${source}: "${key}" must use HTTPS`);
  return text;
}

function authorProfile(
  value: unknown,
  source: string,
  key: string,
): AuthorProfile {
  const author = (value ?? {}) as Record<string, unknown>;
  return {
    name: required(author.name, source, `${key}.name`),
    url: required(author.url, source, `${key}.url`, true),
    avatar: required(author.avatar, source, `${key}.avatar`, true),
  };
}

function sourceReport(value: unknown, source: string): SourceReport {
  const report = (value ?? {}) as Record<string, unknown>;
  return {
    title: required(report.title, source, "report.title"),
    url: required(report.url, source, "report.url", true),
    author: authorProfile(report.author, source, "report.author"),
  };
}
