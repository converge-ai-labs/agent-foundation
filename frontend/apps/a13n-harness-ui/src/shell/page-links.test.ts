import { expect, it } from "vitest";
import {
  linkedHostFile,
  localFileLink,
  nativeLink,
  pageLink,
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
  ["file:///tmp/report.md#L0", "/tmp/report.md", undefined],
  ["file:///tmp/report.md#L9007199254740993", "/tmp/report.md", undefined],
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
  "file:relative.md",
  "file:/tmp/report.md",
  "file://relative.md",
  "file:///C:relative.md",
  "file:////other-host/share/report.md",
  "file:///%5Cother-host/share/report.md",
  "file:///bad%2.md",
  "file:///bad%ZZ.md",
  "file:///bad%FF.md",
  "file:///bad%00.md",
  "vscode://localhost/tmp/report.md",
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

it("recognizes the background section resource links", () => {
  expect(nativeLink("?native=subagents").background).toBe("subagents");
  expect(nativeLink("?native=tools").background).toBe("tools");
  expect(nativeLink("?native=files").background).toBeNull();
});
