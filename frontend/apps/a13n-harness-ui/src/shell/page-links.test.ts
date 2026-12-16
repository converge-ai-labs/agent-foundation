import { expect, it } from "vitest";
import {
  isWorkbenchPath,
  linkedHostChanges,
  linkedHostFile,
  linkedWorkbenchPanel,
  localFileLink,
  nativeLink,
  pageLink,
  relativeFileLink,
  sameInstanceAppLink,
} from "./page-links";
import type { Schema } from "../transport/client";

it("round-trips exact native paths, Git axes and terminal identity without keys or navigation commands", () => {
  const file: Schema<"PageFocus"> = {
    root_thread_id: "thread-a",
    target: { kind: "file", path: "C:\\code\\a + ?#界.txt" },
  };
  const url = new URL(pageLink(file)!, "https://example.invalid");
  expect(url.pathname).toBe("/threads/thread-a");
  expect(nativeLink(url.search)).toMatchObject({
    pane: "files",
    path: file.target.kind === "file" && file.target.path,
  });
  for (const comparison of [
    "staged",
    "unstaged",
    "untracked",
    "branch",
  ] as const) {
    const diff = new URL(
      pageLink({
        target: {
          kind: "changes",
          repository_root: "/code/repo",
          path: "src/with # space.ts",
          comparison,
        },
      })!,
      "https://example.invalid",
    );
    expect(nativeLink(diff.search)).toMatchObject({
      pane: "changes",
      path: "/code/repo",
      diffPath: "src/with # space.ts",
      comparison,
    });
  }
  expect(nativeLink("?terminal=terminal-live").terminal).toBe("terminal-live");
  expect(nativeLink("?native=execute&comparison=discard")).toMatchObject({
    pane: null,
    comparison: null,
  });
  expect(
    pageLink({
      target: {
        kind: "resource",
        resource_kind: "agent",
        resource_id: "missing",
      },
    }),
  ).toBeNull();
});

it("recognizes only same-instance Host file views as in-page file links", () => {
  const current = "https://harness.example/threads/thread-a";
  expect(
    linkedHostFile(
      "/threads/thread-a?native=files&native_path=%2Ftmp%2Freport.md",
      current,
    ),
  ).toMatchObject({ path: "/tmp/report.md", line: undefined });
  expect(
    linkedHostFile(
      "https://harness.example/?native=files&native_path=C%3A%5Ccode%5Cnotes.md",
      current,
    ),
  ).toMatchObject({ path: "C:\\code\\notes.md", line: undefined });
  expect(
    linkedHostFile(
      "https://other.example/threads/thread-a?native=files&native_path=%2Ftmp%2Freport.md",
      current,
    ),
  ).toBeNull();
  expect(
    linkedHostFile(
      "/settings?native=files&native_path=%2Ftmp%2Freport.md",
      current,
    ),
  ).toBeNull();
  expect(
    linkedHostFile(
      "/threads/thread-a?native=changes&native_path=%2Ftmp%2Frepo",
      current,
    ),
  ).toBeNull();
  expect(
    linkedHostFile(
      "/threads/thread-a?native=files&native_path=relative.md",
      current,
    ),
  ).toBeNull();
});

it.each([
  [
    "file:///tmp/a%20%E7%95%8C%23%3F%25.txt?ignored=yes#l10-L20",
    "/tmp/a 界#?%.txt",
    10,
  ],
  ["FILE://LOCALHOST/C:/code/a%20b.txt#L42", "C:\\code\\a b.txt", 42],
  ["file:///tmp/report.md?line=42#heading", "/tmp/report.md", undefined],
])(
  "converts %s to a workbench link with a decoded Host path",
  (href, path, line) => {
    for (const [current, base] of [
      ["/threads/thread-a", "/threads/thread-a"],
      ["/", "/"],
      ["/settings", "/"],
    ]) {
      expect(localFileLink(href, current)).toBe(
        `${base}?native=files&native_path=${encodeURIComponent(path)}${line ? `&line=${line}` : ""}`,
      );
    }
  },
);

it.each([
  "file://other-host/tmp/report.md",
  "file://localhost.example/tmp/report.md",
  "file://user@localhost/tmp/report.md",
  "file://localhost:123/tmp/report.md",
  "file://%6Cocalhost/tmp/report.md",
  "file:/tmp/report.md",
  "file:///C:relative.md",
  "file:////other-host/share/report.md",
  "file:///%5Cother-host/share/report.md",
  "file:///bad%FF.md",
  "file:///bad%00.md",
])("does not normalize %s as a local file URI", (href) => {
  expect(localFileLink(href, "/threads/thread-a")).toBeNull();
});

it("reads Files query lines and fragments without changing the path or Changes links", () => {
  const search = "?native=files&native_path=%2Ftmp%2Freport%23draft.md";
  const current = "https://harness.example/threads/thread-a";
  expect(linkedHostFile(`${search}#l42-L50`, current)).toMatchObject({
    path: "/tmp/report#draft.md",
    line: 42,
  });
  expect(nativeLink(`${search}&line=7`, "#L42").line).toBe(7);
  expect(nativeLink(`${search}&line=0`, "#L42").line).toBe(42);
  expect(nativeLink(`${search}#L42`).line).toBeUndefined();
  for (const invalid of ["0", "-1", "1e2", "2.5", "%2B1", "9007199254740993"])
    expect(
      nativeLink(`${search}&line=${invalid}`, "#heading").line,
    ).toBeUndefined();
  expect(nativeLink("?native=changes&line=7", "#L42").line).toBeUndefined();
});

const current = "https://harness.example/threads/thread-a";

it.each([
  "/",
  "/new",
  "/bot",
  "/threads/thread-a",
  "/drafts/draft-a",
  "/schedules/schedule-a/runs/run-a",
])("accepts %s as a native workbench route", (path) => {
  expect(isWorkbenchPath(path)).toBe(true);
  expect(
    linkedHostChanges(`${path}?native=changes&native_path=%2Fcode`, current),
  ).toEqual({ path: "/code" });
  expect(localFileLink("file:///code/README.md", path)).toBe(
    `${path}?native=files&native_path=%2Fcode%2FREADME.md`,
  );
});

it.each([
  "/settings",
  "/inbox",
  "/memory",
  "/projects/one",
  "/api/status",
  "/share/a",
  "/threads/",
  "/threads/a/",
  "/threads//a",
  "/threads/a\\b",
  "/threads/a%5Cb",
  "/threads/a%2Fb",
  "/threads/.",
  "/threads/%2e%2e",
  "/schedules/s/runs/",
  "/schedules/s/runs/r/extra",
])("does not recognize %s as a native workbench", (path) => {
  expect(isWorkbenchPath(path)).toBe(false);
  expect(
    linkedHostChanges(`${path}?native=changes&native_path=%2Fcode`, current),
  ).toBeNull();
});

it("reads Changes links with optional paired diff selection and native absolute paths", () => {
  for (const path of [
    "/code/my repo",
    "C:\\code\\repo",
    "\\\\host\\share\\repo",
  ]) {
    const href = pageLink({
      root_thread_id: "thread-a",
      target: {
        kind: "changes",
        repository_root: path,
        path: "src/with # space.ts",
        comparison: "unstaged",
      },
    })!;
    expect(linkedHostChanges(href, current)).toEqual({
      path,
      diffPath: "src/with # space.ts",
      comparison: "unstaged",
    });
    expect(linkedHostFile(href, current)).toBeNull();
    expect(
      linkedHostChanges(href.replace(/&comparison=.*/, ""), current),
    ).toEqual({ path });
  }
  for (const href of [
    "#heading",
    "?native=changes&native_path=%2Fcode#heading",
    "https://elsewhere.example/?native=changes&native_path=%2Fcode",
    "https://user:password@harness.example/?native=changes&native_path=%2Fcode",
    "/elsewhere/../threads/thread-a?native=changes&native_path=%2Fcode",
    "?native=changes&native_path=relative/path",
    "?native=changes&native_path=%2Fbad%00path",
    "?native=changes&native_path=%2Fcode&diff_path=bad%00path&comparison=staged",
  ])
    expect(
      linkedHostChanges(href, `${current}?native=changes&native_path=%2Fcode`),
    ).toBeNull();
});

it("classifies owner SPA routes without admitting API, share, external, or fragment links", () => {
  for (const path of [
    "/",
    "/new",
    "/bot",
    "/memory",
    "/inbox",
    "/usage",
    "/archived",
    "/setup",
    "/drafts",
    "/drafts/draft-a",
    "/threads/thread-a",
    "/projects",
    "/projects/p",
    "/schedules",
    "/schedules/s",
    "/schedules/s/runs/r",
    "/settings",
    "/settings/apps/a/s",
    "/apps/a/page",
    "/apps/a/page/child",
  ])
    expect(sameInstanceAppLink(`${path}?test=1`, current)?.pathname).toBe(path);
  for (const href of [
    "/api",
    "/api/status",
    "/share/a",
    "/projects/p/extra",
    "/settings//secret",
    "/settings/../inbox",
    "/threads/a#section",
    "https://different.example/inbox",
    "https://user@harness.example/inbox",
    "#heading",
  ])
    expect(sameInstanceAppLink(href, current)).toBeNull();
});

it("identifies existing same-pathname supporting views separately from navigation", () => {
  for (const section of [
    "subagents",
    "tools",
    "tasks",
    "notes",
    "worktrees",
    "links",
  ])
    expect(linkedWorkbenchPanel(`?native=${section}`, current)).toEqual({
      background: section,
      terminal: "",
    });
  expect(linkedWorkbenchPanel("?terminal=terminal-existing", current)).toEqual({
    background: null,
    terminal: "terminal-existing",
  });
  expect(
    linkedWorkbenchPanel("/threads/thread-b?native=notes", current),
  ).toBeNull();
  expect(
    linkedWorkbenchPanel(
      "/inbox?native=notes",
      "https://harness.example/inbox",
    ),
  ).toBeNull();
});

it("recognizes the background section resource links", () => {
  expect(nativeLink("?native=subagents").background).toBe("subagents");
  expect(nativeLink("?native=tools").background).toBe("tools");
  expect(nativeLink("?native=files").background).toBeNull();
});

it.each([
  [
    "/repo/docs/index.md",
    "../a%20%23%3F%25界.md?ignored=%#l10-L20",
    "/repo/a #?%界.md",
    10,
    undefined,
  ],
  [
    "/repo/index.md",
    "../../../%2e/development/#%E7%AB%A0%E8%8A%82",
    "/development",
    undefined,
    "章节",
  ],
  ["/index.md", "../", "/", undefined, undefined],
  [
    "C:\\code\\docs\\index.md",
    "../assets/demo.mp4",
    "C:\\code\\assets\\demo.mp4",
    undefined,
    undefined,
  ],
  ["D:\\code\\index.md", "../../", "D:\\", undefined, undefined],
  [
    "\\\\server\\share\\docs\\index.md",
    "../../../assets/demo.mp4",
    "\\\\server\\share\\assets\\demo.mp4",
    undefined,
    undefined,
  ],
  [
    "\\\\server\\share\\index.md",
    "./nested/..",
    "\\\\server\\share\\",
    undefined,
    undefined,
  ],
])(
  "resolves Markdown relative links from %s to %s",
  (base, href, path, line, anchor) => {
    const link = relativeFileLink(href, "/threads/thread-a", base)!;
    expect(link.startsWith("/threads/thread-a?native=files&native_path=")).toBe(
      true,
    );
    const url = new URL(link, "https://harness.example");
    expect(url.searchParams.get("native_path")).toBe(path);
    expect(url.hash).toBe(anchor ? `#${encodeURIComponent(anchor)}` : "");
    expect(linkedHostFile(link, url.href)).toEqual({
      path,
      line,
      ...(anchor ? { anchor } : {}),
    });
  },
);

it.each([
  "https://example.invalid/file.md",
  "file:///repo/readme.md",
  "javascript:void(0)",
  "//example.invalid/file.md",
  "/threads/thread-a",
  "?line=19",
  "#section",
  "a%E2.md",
  "a%00.md",
  "a\0.md",
  "a%2F..%2Fb.md",
  "a.md#bad%",
  "a.md#%00",
])("does not resolve %s as a relative Host file link", (href) => {
  expect(relativeFileLink(href, "/", "/repo/index.md")).toBeNull();
});

it("decodes heading fragments only on Files deep links without a line jump", () => {
  const search = "?native=files&native_path=%2Frepo%2Findex.md";
  expect(nativeLink(search, "#%E7%AB%A0%E8%8A%82").anchor).toBe("章节");
  expect(nativeLink(`${search}&line=4`, "#heading").anchor).toBeUndefined();
  expect(nativeLink(search, "#L4-L8").anchor).toBeUndefined();
  expect(nativeLink(search, "#").anchor).toBeUndefined();
  expect(nativeLink(search, "#heading%").anchor).toBeUndefined();
  expect(nativeLink("?native=changes", "#heading").anchor).toBeUndefined();
  expect(
    linkedHostFile("#heading", `https://harness.example/${search}`),
  ).toBeNull();
});
