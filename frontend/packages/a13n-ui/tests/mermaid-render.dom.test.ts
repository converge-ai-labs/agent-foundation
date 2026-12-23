import { expect, it, vi } from "vitest";
import { parseSvgSize, renderDiagram } from "../src/mermaid-render";
import { buildMermaidTheme, refineDiagramSvg } from "../src/mermaid-style";
import type { FrameReply } from "../src/mermaid-protocol";

function reply(frame: HTMLIFrameElement, data: FrameReply, origin = "null") {
  window.dispatchEvent(
    new MessageEvent("message", { source: frame.contentWindow, origin, data }),
  );
}

it("keeps oversized diagrams and unsupported configuration out of the sandbox", async () => {
  const existingFrame = document.querySelector("iframe");
  await expect(renderDiagram("x".repeat(50_001), false)).resolves.toEqual({
    reason: "Diagram source exceeds 50,000 characters.",
  });
  for (const directive of ["---\nconfig: {}\n---", "%%{init: {}}%%"]) {
    await expect(
      renderDiagram(`${directive}\nflowchart LR\nA --> B`, false),
    ).resolves.toEqual({
      reason: "Diagram configuration directives are not supported in previews.",
    });
  }
  expect(document.querySelector("iframe")).toBe(existingFrame);
});

it("queues complete diagrams in one opaque frame, ignores unrelated replies and recovers after timeout", async () => {
  vi.useFakeTimers();
  try {
    const source =
      'flowchart LR\nA@{ shape: rect, label: "First<br/>Second" } --> B\nclassDef note fill:red';
    const first = renderDiagram(source, true);
    const second = renderDiagram("classDiagram\nclass Topic", false);
    await vi.advanceTimersByTimeAsync(0);
    const frame = document.querySelector("iframe")!;
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    const post = vi
      .spyOn(frame.contentWindow!, "postMessage")
      .mockImplementation(() => {});
    reply(frame, { kind: "mermaid-ready" }, window.location.origin);
    expect(post).not.toHaveBeenCalled();
    reply(frame, { kind: "mermaid-ready" });
    expect(post).toHaveBeenCalledExactlyOnceWith(
      { kind: "render-mermaid", id: 1, source, dark: true },
      "*",
    );
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 12"/>';
    reply(frame, { kind: "mermaid-result", id: 12, svg });
    reply(frame, { kind: "mermaid-result", id: 1, svg });
    const result = await first;
    expect(result.src).toMatch(/^data:image\/svg\+xml;charset=utf-8,/);
    expect(decodeURIComponent(result.src!)).toContain('width="16" height="12"');
    await vi.advanceTimersByTimeAsync(0);
    expect(post).toHaveBeenLastCalledWith(
      expect.objectContaining({ id: 2, dark: false }),
      "*",
    );
    await vi.advanceTimersByTimeAsync(8_000);
    await expect(second).resolves.toEqual({
      reason: "Diagram rendering timed out.",
    });
    expect(frame.isConnected).toBe(false);

    const missing = renderDiagram("flowchart LR\nA --> B", false);
    const alsoMissing = renderDiagram("pie title Work", false);
    await vi.advanceTimersByTimeAsync(8_000);
    expect(await Promise.all([missing, alsoMissing])).toEqual([
      { reason: "The Mermaid preview renderer could not start." },
      { reason: "The Mermaid preview renderer could not start." },
    ]);

    const third = renderDiagram("not a diagram", false);
    await vi.advanceTimersByTimeAsync(0);
    const replacement = document.querySelector("iframe")!;
    expect(replacement).not.toBe(frame);
    reply(replacement, { kind: "mermaid-ready" });
    reply(replacement, {
      kind: "mermaid-result",
      id: 5,
      reason: "unsupported-type",
    });
    await expect(third).resolves.toEqual({
      reason: "This Mermaid diagram type is not recognized.",
    });
  } finally {
    vi.useRealTimers();
  }
});

it("emits concrete Mermaid theme tokens without CSS variables or legacy blue edge fill", () => {
  for (const dark of [false, true]) {
    const theme = buildMermaidTheme(dark);
    expect(theme.themeCSS).not.toContain("var(--");
    expect(theme.themeVariables.secondaryColor).not.toBe("#eff6ff");
    expect(theme.themeVariables.edgeLabelBackground).toBe(
      theme.palette.edgeLabelBg,
    );
  }
  const skinned = buildMermaidTheme(false, {
    primaryColor: "#fefefe",
    primaryTextColor: "#111111",
    primaryBorderColor: "#cccccc",
    lineColor: "#666666",
    background: "#fafafa",
  });
  expect(skinned.palette.nodeFill).toBe("#fefefe");
  expect(skinned.palette.edgeLabelBg).toBe("#fafafa");
  expect(skinned.themeCSS).toContain("background-color: #fafafa");
});

it("refines rendered Mermaid SVG nodes, markers, and subgraph headers safely", () => {
  const doc = new DOMParser().parseFromString(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200">
      <defs>
        <marker id="arrow" markerWidth="12" markerHeight="12" viewBox="0 0 10 10"/>
        <marker id="small" markerWidth="8" markerHeight="8" viewBox="0 0 8 8"/>
      </defs>
      <g class="cluster">
        <rect x="20" y="10" width="220" height="120"/>
        <g class="cluster-label" transform="translate(80, 18)">
          <foreignObject width="90" height="20"><div>Runtime</div></foreignObject>
        </g>
      </g>
      <g class="cluster" id="narrow">
        <rect x="260" y="10" width="70" height="80"/>
        <g class="cluster-label" transform="translate(270, 18)">
          <foreignObject width="50" height="20"><div>Tiny</div></foreignObject>
        </g>
      </g>
      <g class="node" filter="url(#drop-shadow)">
        <rect x="40" y="50" width="100" height="40"/>
      </g>
    </svg>`,
    "image/svg+xml",
  );
  const svg = doc.documentElement;
  refineDiagramSvg(svg, "#8b95a5");

  expect(svg.querySelector(".node")?.getAttribute("filter")).toBeNull();
  expect(svg.querySelector(".node rect")?.getAttribute("rx")).toBe("10");
  expect(svg.querySelector("#arrow")?.getAttribute("markerWidth")).toBe("8.64");
  expect(svg.querySelector("#arrow")?.getAttribute("viewBox")).toBe(
    "0 0 10 10",
  );
  expect(svg.querySelector("#small")?.getAttribute("markerWidth")).toBe("8");

  const wideCluster = svg.querySelector("g.cluster")!;
  expect(wideCluster.querySelector("rect")?.getAttribute("rx")).toBe("12");
  expect(wideCluster.querySelector("circle.a13n-cluster-dot")).not.toBeNull();
  expect(
    wideCluster.querySelector("g.cluster-label")?.getAttribute("transform"),
  ).toBe("translate(44, 18)");

  const narrowCluster = svg.querySelector("#narrow")!;
  expect(narrowCluster.querySelector("circle.a13n-cluster-dot")).toBeNull();
  expect(
    narrowCluster.querySelector("g.cluster-label")?.getAttribute("transform"),
  ).toBe("translate(270, 18)");

  expect(
    parseSvgSize(
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400.2 199.4"/>',
    ),
  ).toEqual({ width: 401, height: 200 });
});
