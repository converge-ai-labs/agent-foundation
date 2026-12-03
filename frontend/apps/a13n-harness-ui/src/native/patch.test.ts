import { expect, it } from "vitest";
import { hunkLabel, layoutPatch, parsePatch } from "./patch";
import { selectedPatchText, selectionDetails } from "./patch-selection";

it("omits Git preamble but retains raw coordinates, hunk context and side markers", () => {
  const parsed = parsePatch(
    "diff --git a/f b/f\nindex a1..b2 100644\n--- a/f\n+++ b/f\n@@ -10,3 +20,3 @@ function\n context\n--- deleted prefix\n\\ No newline at end of file\n+++ added prefix\n last\n",
  );
  expect(parsed).toMatchObject({
    added: 1,
    deleted: 1,
    supportsRanges: true,
    metadata: [],
  });
  const [hunk] = parsed.hunks;
  expect(hunk?.header).toEqual({
    kind: "hunk",
    rawPatchLine: 5,
    text: "@@ -10,3 +20,3 @@ function",
  });
  expect(hunk?.rows).toEqual([
    {
      kind: "context",
      rawPatchLine: 6,
      text: "context",
      oldLine: 10,
      newLine: 20,
    },
    {
      kind: "deletion",
      rawPatchLine: 7,
      text: "-- deleted prefix",
      oldLine: 11,
    },
    {
      kind: "marker",
      rawPatchLine: 8,
      text: "\\ No newline at end of file",
      side: "old",
    },
    { kind: "addition", rawPatchLine: 9, text: "++ added prefix", newLine: 21 },
    {
      kind: "context",
      rawPatchLine: 10,
      text: "last",
      oldLine: 12,
      newLine: 22,
    },
  ]);
});

it("accepts empty sides, CRLF, blank context and omitted single-line counts", () => {
  const patch = parsePatch(
    "@@ -0,0 +1,2 @@\r\n+first\r\n+second\r\n@@ -8 +10,0 @@\r\n-old\r\n@@ -10 +12 @@\n\n",
  );
  expect(patch.hunks.map((hunk) => hunk.header.rawPatchLine)).toEqual([
    1, 4, 6,
  ]);
  expect(patch.hunks[2]?.rows[0]).toEqual({
    kind: "context",
    rawPatchLine: 7,
    text: "",
    oldLine: 10,
    newLine: 12,
  });
  expect(patch.supportsRanges).toBe(true);
  for (const separator of ["\r", "\u2028", "\u0085"]) {
    const unusual = parsePatch(`@@ -0,0 +1 @@\n+first${separator}second\n`);
    expect(unusual.supportsRanges).toBe(false);
    expect(unusual.hunks[0]?.rows[0]?.newLine).toBe(1);
  }
});

it("keeps meaningful metadata when there is no source hunk", () => {
  expect(
    parsePatch("diff --git a/f b/f\nold mode 100644\nnew mode 100755\n")
      .metadata,
  ).toEqual([{ kind: "mode", from: "100644", to: "100755" }]);
  expect(
    parsePatch(
      'diff --git "a/f x" "b/f y"\nsimilarity index 100%\ncopy from f x\ncopy to f y\n',
      "f y",
      "f x",
    ).metadata,
  ).toEqual([{ kind: "copy", from: "f x", to: "f y" }]);
  const gitlink = parsePatch(
    "diff --git a/sub b/sub\nindex a1..b2 160000\n--- a/sub\n+++ b/sub\n@@ -1 +1 @@\n-Subproject commit a1\n+Subproject commit b2-dirty\n",
  );
  expect(gitlink.metadata).toEqual([
    { kind: "submodule", from: "a1", to: "b2", dirty: true },
  ]);
  expect(gitlink.hunks).toEqual([]);
});

it("omits default file modes when source hunks already describe the change", () => {
  const created = "@@ -0,0 +1 @@\n+line\n";
  const deleted = "@@ -1 +0,0 @@\n-line\n";
  expect(parsePatch(`new file mode 100644\n${created}`).metadata).toEqual([]);
  expect(parsePatch(`deleted file mode 100644\n${deleted}`).metadata).toEqual(
    [],
  );
  expect(parsePatch(`new file mode 100755\n${created}`).metadata).toEqual([
    { kind: "mode", to: "100755" },
  ]);
  expect(parsePatch(`deleted file mode 120000\n${deleted}`).metadata).toEqual([
    { kind: "mode", from: "120000" },
  ]);
  expect(parsePatch("new file mode 100644\n").metadata).toEqual([
    { kind: "mode", to: "100644" },
  ]);
});

it("formats hunk labels by side without changing their raw text", () => {
  const text = "@@ -88,14 +104,31 @@ export function DiffView({";
  expect(hunkLabel(text, "unified")).toEqual({
    range: "@@ -88,14 +104,31 @@",
    context: " export function DiffView({",
  });
  expect(hunkLabel(text, "old")).toEqual({
    range: "@@ -88,14 @@",
    context: "",
  });
  expect(hunkLabel(text, "new")).toEqual({
    range: "@@ +104,31 @@",
    context: " export function DiffView({",
  });
  expect(hunkLabel("@@ unexpected @@", "old")).toEqual({
    range: "@@ unexpected @@",
    context: "",
  });
});

it("recognizes combined/unmerged and degrades unknown and very dense patches cleanly", () => {
  for (const text of [
    "diff --cc f\n@@@ -1,1 -1,1 +1,1 @@@\n++combined\n",
    "* Unmerged path f\n",
  ]) {
    const patch = parsePatch(text);
    expect(patch.fallback).toBe("conflict");
    expect(
      patch.raw?.every((row) => row.oldLine == null && row.newLine == null),
    ).toBe(true);
    const layout = layoutPatch(patch);
    expect(layout.split).toBe(layout.unified);
  }
  expect(parsePatch("unexpected output").fallback).toBe("unrecognized");
  const dense = parsePatch("@@ -0,0 +1,61000 @@\n" + "+\n".repeat(61_000));
  expect(dense.fallback).toBe("large");
  expect(dense.raw).toHaveLength(300);
});

it("zips unmatched gaps and tails without adding word emphasis to unrelated rows", () => {
  const { split } = layoutPatch(
    parsePatch(
      "@@ -1,4 +1,5 @@\n-XXX\n-const timeout = 100;\n-YYY\n-ZZZ\n+AAA\n+const timeout = 200;\n+BBB\n+CCC\n+DDD\n",
    ),
  );
  expect(
    split.rows.slice(1).map(({ old, new: newer }) => [old?.text, newer?.text]),
  ).toEqual([
    ["XXX", "AAA"],
    ["const timeout = 100;", "const timeout = 200;"],
    ["YYY", "BBB"],
    ["ZZZ", "CCC"],
    [undefined, "DDD"],
  ]);
  expect([...split.emphasis.keys()]).toEqual([3, 7]);

  const dissimilar = layoutPatch(
    parsePatch("@@ -1,2 +1,2 @@\n-XXX\n-YYY\n+AAA\n+BBB\n"),
  ).split;
  expect(dissimilar.rows).toHaveLength(3);
  expect(dissimilar.emphasis.size).toBe(0);
});

it("pairs similar edits in order and keeps captured patch ranges distinct from copied source", () => {
  const patch = parsePatch(
    "@@ -7,4 +7,4 @@ label\n same 1\n-obsolete\n-const message = 'open';\n+const message = 'closed';\n+replacement\n same 2\n",
  );
  const { split, unified } = layoutPatch(patch);
  expect(split.rows[2]).toMatchObject({ old: { text: "obsolete" } });
  expect(split.rows[2]?.new).toBeUndefined();
  expect(split.rows[3]).toMatchObject({
    old: { oldLine: 9 },
    new: { newLine: 8 },
  });
  expect([...split.emphasis]).toEqual([
    [4, [[17, 21]]],
    [5, [[17, 23]]],
  ]);
  const selection = {
    side: "new",
    start: 1,
    end: 3,
    from: 0,
    to: 0,
    kind: "gutter",
  } as const;
  expect(selectionDetails(split, unified, selection)).toEqual({
    range: { start_line: 2, end_line: 5 },
    newLine: 7,
    includesPaired: true,
  });
  expect(selectedPatchText(split, selection)).toBe(
    "same 1\nconst message = 'closed';",
  );
});
