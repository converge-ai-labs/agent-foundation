import { mkdir, mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, test } from "vitest";
import { render } from "../blog/markdown";
import { blogPath, postPath, rssPath } from "../blog/identity";
import { rssFeed } from "../blog/rss";
import { locales, localeInfo } from "../src/locales";
import { indexPage, postPage } from "../blog/pages";
import { blogIndexLocales, loadPosts } from "../blog/posts";
import { landingPage } from "../landing/page";

const FRONT = {
  title: "Sessions that outlive their workers",
  description: "Losing a worker costs seconds.",
  date: "2026-10-14",
  authors: "[Ada]",
};

const REPORT = {
  title: "Original evaluation",
  url: "https://example.com/report",
  author: {
    name: "Researcher & collaborator",
    url: "https://example.com/researcher",
    avatar: "https://example.com/avatar.png?size=80&v=1",
  },
};

/** A blog directory holding one post per entry: slug -> front matter overrides and files. */
async function blogDir(
  posts: Record<
    string,
    { front?: object; body?: string; files?: Record<string, string> }
  >,
) {
  const dir = await mkdtemp(join(tmpdir(), "a13n-blog-"));
  for (const [
    slug,
    { front = {}, body = "Text.", files = {} },
  ] of Object.entries(posts)) {
    await mkdir(join(dir, slug));
    const yaml = Object.entries({ ...FRONT, ...front })
      .map(([key, value]) => `${key}: ${value}`)
      .join("\n");
    await writeFile(
      join(dir, slug, "index.md"),
      `---\n${yaml}\n---\n\n${body}\n`,
    );
    for (const [name, content] of Object.entries(files))
      await writeFile(join(dir, slug, name), content);
  }
  return dir;
}

describe("posts", () => {
  test("list newest first with reading time, cover and served files", async () => {
    const dir = await blogDir({
      older: { front: { date: "2026-09-01" } },
      newer: {
        body: "word ".repeat(690),
        files: { "cover.svg": "<svg></svg>", "shot.png": "png" },
      },
    });
    const { en: posts } = await loadPosts(dir);
    expect(posts.map((p) => p.slug)).toEqual(["newer", "older"]);
    expect(posts[0]).toMatchObject({
      minutes: 3,
      wordCount: 690,
      cover: "<svg></svg>",
      files: ["shot.png"],
    });
    expect(posts[1]).toMatchObject({
      minutes: 1,
      cover: null,
      authors: ["Ada"],
    });
  });

  test.each([
    [{ title: '""' }, '"title" must be a non-empty string'],
    [{ date: "Oct 14" }, '"date" must be a YYYY-MM-DD date'],
    [{ authors: "[]" }, '"authors" must list at least one name'],
  ])("reject front matter %o", async (front, message) => {
    const dir = await blogDir({ post: { front } });
    await expect(loadPosts(dir)).rejects.toThrow(
      `posts/post/index.md: ${message}`,
    );
  });

  test.each([
    [" ", '"authors[0]" must be a non-empty string'],
    [null, '"authors[0].name" must be a non-empty string'],
    [
      { ...REPORT.author, name: "" },
      '"authors[0].name" must be a non-empty string',
    ],
    [
      { ...REPORT.author, url: "/profile" },
      '"authors[0].url" must be an absolute URL',
    ],
    [
      { ...REPORT.author, url: "javascript:alert(1)" },
      '"authors[0].url" must use HTTPS',
    ],
    [
      { ...REPORT.author, avatar: "http://example.com/a.png" },
      '"authors[0].avatar" must use HTTPS',
    ],
    [
      { name: "Ada", url: "https://example.com/ada" },
      '"authors[0].avatar" must be a non-empty string',
    ],
  ])("reject incomplete or unsafe author profiles", async (author, message) => {
    const dir = await blogDir({
      post: { front: { authors: JSON.stringify([author]) } },
    });
    await expect(loadPosts(dir)).rejects.toThrow(message);
  });

  test("reserve og.png for the generated preview", async () => {
    const dir = await blogDir({
      post: { files: { "og.png": "not a preview" } },
    });
    await expect(loadPosts(dir)).rejects.toThrow("og.png is reserved");
  });

  test("reject a folder that is not a slug", async () => {
    const dir = await blogDir({ "Draft Post": {} });
    await expect(loadPosts(dir)).rejects.toThrow(
      "folder name must be a lowercase slug",
    );
  });

  test.each([
    [{ ...REPORT, title: "" }, '"report.title" must be a non-empty string'],
    [{ ...REPORT, url: "/report" }, '"report.url" must be an absolute URL'],
    [
      {
        ...REPORT,
        author: { ...REPORT.author, avatar: "javascript:alert(1)" },
      },
      '"report.author.avatar" must use HTTPS',
    ],
  ])(
    "reject incomplete or unsafe source attribution",
    async (report, message) => {
      const dir = await blogDir({
        post: { front: { report: JSON.stringify(report) } },
      });
      await expect(loadPosts(dir)).rejects.toThrow(message);
    },
  );
});

describe("markdown", () => {
  test("code blocks show their file name or language and a copy button", async () => {
    const { html } = await render(
      '```python title="worker.py"\nasync def run(): pass\n```\n\n```bash\nmake site-build\n```',
      "",
    );
    expect(html).toContain(
      '<div class="cb-head"><span>worker.py</span><button class="cb-copy" type="button">Copy</button></div>',
    );
    expect(html).toContain("<span>Terminal</span>");
  });

  test("navigation uses plain heading text and the rendered IDs, excluding code and notes", async () => {
    const { html, headings } = await render(
      "## Work & **state**\n\n### A `run`\n\n## Work & **state**\n\n```text\n## Not a heading\n```\n\nA note.[^1]\n\n[^1]: Supporting text.",
      "",
    );
    expect(headings).toEqual([
      { id: "work--state", title: "Work & state", depth: 2 },
      { id: "a-run", title: "A run", depth: 3 },
      { id: "work--state-1", title: "Work & state", depth: 2 },
    ]);
    expect(html).toContain('href="#work--state" aria-label="Section link"');
    for (const heading of headings)
      expect(html).toContain(`id="${heading.id}"`);
    expect(html).toContain('id="footnote-label"');
  });

  test("a lone SVG image becomes an inline figure with its caption", async () => {
    const dir = await mkdtemp(join(tmpdir(), "a13n-figure-"));
    await writeFile(
      join(dir, "f.svg"),
      '<?xml version="1.0"?>\n<svg viewBox="0 0 760 270"><line class="pa"/></svg>',
    );
    const { html, words } = await render(
      '![A timeline](f.svg "Figure 1. Worker A stops.")\n\nInline ![shot](s.png).',
      dir,
    );
    expect(html).toContain(
      '<figure class="fig"><div class="fig-scroll" role="img" aria-label="A timeline" style="--w: 760px"><svg viewBox="0 0 760 270"><line class="pa"/></svg></div><figcaption><b>Figure 1.</b> Worker A stops.</figcaption></figure>',
    );
    expect(html).toContain('<img src="s.png" alt="shot" vite-ignore="">');
    expect(words).toBe(1);
  });

  test.each([
    ["en", "Figure 12.", "Worker A stops."],
    ["zh-CN", "图 12.", "进程结束。"],
    ["ja", "図12.", "プロセスが終了します。"],
    ["ja", "図 12.", "プロセスが終了します。"],
    ["ko", "그림 12.", "프로세스가 종료됩니다."],
    ["es", "Figura 12.", "El proceso termina."],
    ["pt-BR", "Figura 12.", "O processo é encerrado."],
    ["de", "Abbildung 12.", "Der Prozess endet."],
    ["fr", "Figure 12.", "Le processus s’arrête."],
  ])(
    "formats the %s figure label %s separately from the caption",
    async (_, label, caption) => {
      const { html } = await render(
        `![Timeline](timeline.png "${label} ${caption}")`,
        "",
      );
      expect(html).toContain(
        `<figcaption><b>${label}</b> ${caption}</figcaption>`,
      );
    },
  );

  test("supporting Markdown stays inside a native disclosure with a scrollable table", async () => {
    const { html } = await render(
      "<details>\n<summary>Conditions</summary>\n\n| Task | Outcome |\n| --- | --- |\n| First | **Passed** |\n\n</details>",
      "",
    );
    expect(html).toMatch(
      /<details>\s*<summary>Conditions<\/summary>\s*<div class="table-scroll"><table>[\s\S]*<strong>Passed<\/strong>[\s\S]*<\/table><\/div>\s*<\/details>/,
    );
  });
});

describe("pages", () => {
  test("section navigation nests subsections and safely links to repeated and Unicode headings", async () => {
    const dir = await blogDir({
      post: {
        body: "### First\n\n## Work & state\n\n### Résumé\n\n## Work & state",
      },
    });
    const { en: posts } = await loadPosts(dir);
    const page = postPage(posts[0], posts);
    expect(page.match(/aria-label="On this page"/g)).toHaveLength(2);
    expect(page.match(/class="toc-list"/g)).toHaveLength(2);
    expect(page).toContain(
      '<li><a href="#first">First</a></li><li><a href="#work--state">Work &#38; state</a><ol><li><a href="#r%C3%A9sum%C3%A9">Résumé</a></li></ol></li><li><a href="#work--state-1">Work &#38; state</a></li>',
    );
    expect(page).toContain('<h3 id="résumé">');
    expect(indexPage(posts)).not.toContain("data-toc");
  });

  test("posts without section headings have no empty navigation", async () => {
    const dir = await blogDir({ post: {} });
    const { en: posts } = await loadPosts(dir);
    expect(postPage(posts[0], posts)).not.toContain("data-toc");
  });

  test("render linked author profiles alongside plain names without a source report", async () => {
    const dir = await blogDir({
      post: {
        front: { authors: JSON.stringify([REPORT.author, "Ada & team"]) },
      },
    });
    const { en: posts } = await loadPosts(dir);
    expect(posts[0].authors).toEqual([REPORT.author, "Ada & team"]);
    const page = postPage(posts[0], posts);
    expect(page).toContain(
      'class="author-link" href="https://example.com/researcher"',
    );
    expect(page).toContain(
      'src="https://example.com/avatar.png?size=80&#38;v=1" alt=""',
    );
    expect(page).toContain(
      "Researcher &#38; collaborator</span></a>, <span>Ada &#38; team</span>",
    );
    expect(page).not.toContain("Original report by");
    expect(page).not.toContain("Read original report");
    const [, data] =
      /<script type="application\/ld\+json">(.+?)<\/script>/.exec(page)!;
    const [structured] = JSON.parse(data)["@graph"];
    expect(structured.author).toEqual([
      {
        "@type": "Person",
        name: REPORT.author.name,
        url: REPORT.author.url,
        image: REPORT.author.avatar,
      },
      { "@type": "Person", name: "Ada & team" },
    ]);
    expect(structured).not.toHaveProperty("citation");
  });

  test("credit the source author without replacing the adapted article's author", async () => {
    const dir = await blogDir({
      post: {
        front: { authors: "[a13n team]", report: JSON.stringify(REPORT) },
      },
    });
    const { en: posts } = await loadPosts(dir);
    const page = postPage(posts[0], posts);
    expect(page).toContain(
      'class="author-link" href="https://example.com/researcher"',
    );
    expect(page).toContain(
      'src="https://example.com/avatar.png?size=80&#38;v=1" alt=""',
    );
    expect(page).toContain(
      "Original report by</span> Researcher &#38; collaborator",
    );
    expect(page).toContain(
      'href="https://example.com/report">Read original report',
    );
    const [, data] =
      /<script type="application\/ld\+json">(.+?)<\/script>/.exec(page)!;
    expect(data).not.toContain("DiscussionForumPosting");
    expect(JSON.parse(data)["@graph"][0]).toMatchObject({
      "@type": "BlogPosting",
      author: [{ "@type": "Organization", name: "a13n team" }],
      citation: {
        "@type": "CreativeWork",
        name: REPORT.title,
        url: REPORT.url,
        author: {
          "@type": "Person",
          name: REPORT.author.name,
          url: REPORT.author.url,
        },
      },
    });
  });

  test("every post is linked from another post", async () => {
    const dir = await blogDir(
      Object.fromEntries(["a", "b", "c", "d", "e"].map((slug) => [slug, {}])),
    );
    const { en: posts } = await loadPosts(dir);
    const linked = (page: string) =>
      [...page.split("Keep reading")[1].matchAll(/href="\/blog\/(\w+)\/"/g)]
        .map((match) => match[1])
        .join("");
    expect(posts.map((post) => linked(postPage(post, posts)))).toEqual([
      "bcd",
      "cde",
      "dea",
      "eab",
      "abc",
    ]);
  });

  test("each page has its canonical URL and escaped structured data", async () => {
    const dir = await blogDir({
      post: { front: { title: '"A </script> <b>title</b>"' } },
    });
    const { en: posts } = await loadPosts(dir);
    const page = postPage(posts[0], posts);
    expect(page.match(/rel="canonical"/g)).toHaveLength(1);
    expect(page).toContain(
      '<link rel="canonical" href="https://a13n.dev/blog/post/" />',
    );
    expect(page).toContain(
      "<title>A &#60;/script&#62; &#60;b&#62;title&#60;/b&#62; — a13n</title>",
    );
    const [, data] =
      /<script type="application\/ld\+json">(.+?)<\/script>/.exec(page)!;
    expect(JSON.parse(data)["@graph"][0]).toMatchObject({
      "@type": "BlogPosting",
      headline: "A </script> <b>title</b>",
      datePublished: "2026-10-14",
    });
    expect(indexPage(posts)).toContain(
      '<link rel="canonical" href="https://a13n.dev/blog/" />',
    );
  });
});

test("load a translation beside its English edition, with shared artwork and section IDs", async () => {
  const units = "执行环境".repeat(200);
  const dir = await blogDir({
    paired: {
      body: "## Run the process\n\n### Stdout\n\nSee ![shot](shot.png).",
      files: {
        "shot.png": "png",
        "figure.svg": '<svg viewBox="0 0 24 24"><path d="M0 0L24 24"/></svg>',
        "index.zh-CN.md": [
          "---",
          "title: 运行进程",
          "description: 执行和输出",
          'date: "2026-10-14"',
          "authors: [Ada]",
          "---",
          "",
          "## 启动进程",
          "",
          "### 标准输出",
          "",
          units,
          "",
          '![执行图](figure.svg "图 1. 进程。")',
          "",
          "参见 ![截图](shot.png)。",
          "",
          '<img src="./shot.png" alt="截图">',
        ].join("\n"),
      },
    },
    untranslated: {},
  });
  const posts = await loadPosts(dir);
  const [english, untranslated] = posts.en;
  const [chinese] = posts["zh-CN"];
  expect(posts["zh-CN"]).toHaveLength(1);
  expect(chinese).toMatchObject({
    slug: english.slug,
    title: "运行进程",
    locale: "zh-CN",
    minutes: 2,
    availableLocales: ["en", "zh-CN"],
  });
  expect(chinese.files).toEqual(english.files);
  expect(chinese.files).not.toContain("index.zh-CN.md");
  expect(chinese.headings).toEqual([
    { id: "run-the-process", title: "启动进程", depth: 2 },
    { id: "stdout", title: "标准输出", depth: 3 },
  ]);
  expect(chinese.html).toContain('aria-label="执行图"');
  expect(chinese.html).toContain(
    "<figcaption><b>图 1.</b> 进程。</figcaption>",
  );
  expect(chinese.html.match(/src="\/blog\/paired\/shot\.png"/g)).toHaveLength(
    2,
  );
  expect(postPage(english, posts.en)).toContain(
    'href="/blog/zh-CN/paired/" lang="zh-CN"',
  );
  const onlyEnglish = postPage(untranslated, posts.en);
  expect(onlyEnglish).not.toContain("data-blog-locale");
  expect(onlyEnglish).not.toContain("hreflang");
  expect(onlyEnglish).not.toContain('property="og:locale:alternate"');
  expect(indexPage(posts["zh-CN"], "zh-CN")).not.toContain("untranslated");
});

test("a first translation activates its edition without advertising empty blog routes", async () => {
  const translation = [
    "---\ntitle: Localized article\ndescription: Localized description\ndate: '2026-12-01'\nauthors: [team]\n---\n",
    "## Localized heading\n",
  ].join("\n");
  const dir = await blogDir({
    active: {
      body: "## English heading",
      files: { "index.ja.md": translation, "index.pt-BR.md": translation },
    },
    other: {},
  });
  const posts = await loadPosts(dir);
  const active = blogIndexLocales(posts);
  expect(active).toEqual(["en", "ja", "pt-BR"]);
  for (const locale of locales) {
    if (!active.includes(locale)) {
      expect(posts[locale]).toEqual([]);
      continue;
    }
    const localized = posts[locale].find(({ slug }) => slug === "active")!;
    expect(localized.availableLocales).toEqual(active);
    expect(localized.headings[0].id).toBe("english-heading");
    const index = indexPage(posts[locale], locale, active);
    const article = postPage(localized, posts[locale]);
    const docs = locale === "en" ? "/docs/" : `/docs/${locale}/`;
    expect(index).toContain(`<a href="${docs}">`);
    expect(article).toContain(`<a href="${docs}">`);
    const feed = rssFeed(posts[locale], locale);
    for (const edition of active) {
      const lang = localeInfo[edition].hreflang;
      expect(index).toContain(
        `hreflang="${lang}" href="https://a13n.dev${blogPath(edition)}"`,
      );
      expect(article).toContain(
        `hreflang="${lang}" href="https://a13n.dev${postPath({ slug: "active", locale: edition })}"`,
      );
    }
    expect(index.match(/<link rel="alternate" hreflang=/g)).toHaveLength(
      active.length + 1,
    );
    expect(article.match(/<link rel="alternate" hreflang=/g)).toHaveLength(
      active.length + 1,
    );
    expect(feed).toContain(`href="https://a13n.dev${rssPath(locale)}"`);
    expect(feed).toContain(
      `<link>https://a13n.dev${postPath(localized)}</link>`,
    );
  }
});

test("landing resources follow the published blog edition or the English fallback", async () => {
  const dir = await blogDir({
    one: {
      files: {
        "index.zh-CN.md": `---\ntitle: 中文文章\ndescription: 简介\ndate: '2026-10-14'\nauthors: [Ada]\n---\n\n正文。`,
      },
    },
  });
  const posts = await loadPosts(dir);
  const template = '<nav><a href="{{blogPath}}">Blog</a></nav>{{resources}}';
  const chinese = landingPage(template, "zh-CN", posts);
  expect(chinese).toContain('<nav><a href="/blog/zh-CN/">');
  expect(chinese).toContain('<a href="/blog/zh-CN/" hreflang="zh-Hans">');
  const japanese = landingPage(template, "ja", posts);
  expect(japanese).toContain('<nav><a href="/blog/">');
  expect(japanese).toMatch(
    /<a href="\/blog\/" hreflang="en">[^<]+<span aria-hidden="true">→<\/span> <span class="resource-language" lang="en"/,
  );
});

test("localized landings, blog indexes, and posts share the canonical project and publisher", async () => {
  const posts = await loadPosts(await blogDir({ one: {} }));
  const graphs = [
    landingPage("{{head}}", "en", posts),
    landingPage("{{head}}", "zh-CN", posts),
    indexPage(posts.en),
    postPage(posts.en[0], posts.en),
  ].map((html) => {
    const [, data] = html.match(
      /<script type="application\/ld\+json">(.+?)<\/script>/,
    )!;
    return JSON.parse(data)["@graph"];
  });
  const projectId = "https://a13n.dev/#project";
  const organizationId = "https://a13n.dev/#organization";
  for (const [page, ...nodes] of graphs) {
    expect(page.about).toEqual({ "@id": projectId });
    expect(page.publisher).toEqual({ "@id": organizationId });
    const project = nodes.find(
      (node: { "@id"?: string }) => node["@id"] === projectId,
    );
    expect(project).toMatchObject({
      "@type": "SoftwareSourceCode",
      url: "https://a13n.dev/",
      codeRepository: "https://github.com/converge-ai-labs/agent-foundation",
      creator: { "@id": organizationId },
    });
    expect(project).not.toHaveProperty("sameAs");
    expect(nodes).toContainEqual({
      "@type": "Organization",
      "@id": organizationId,
      name: "Converge AI Labs",
      url: "https://github.com/converge-ai-labs",
    });
  }
  expect(graphs[3][0].isPartOf["@id"]).toBe(graphs[2][0]["@id"]);
});
