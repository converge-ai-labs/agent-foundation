import type { MermaidThemeVariables } from "./mermaid-protocol";

export const DEFAULT_DIAGRAM_FONT =
  '-apple-system, BlinkMacSystemFont, "Segoe UI Variable Text", "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif';

export type DiagramPalette = {
  background: string;
  nodeFill: string;
  nodeStroke: string;
  text: string;
  mutedText: string;
  line: string;
  clusterFill: string;
  clusterStroke: string;
  edgeLabelBg: string;
  edgeLabelBorder: string;
  dotFill: string;
  noteFill: string;
  noteStroke: string;
};

const LIGHT_PALETTE: DiagramPalette = {
  background: "#ffffff",
  nodeFill: "#ffffff",
  nodeStroke: "#d4d8df",
  text: "#1f2328",
  mutedText: "#59636e",
  line: "#9ca3af",
  clusterFill: "#f6f8fa",
  clusterStroke: "#e2e6ec",
  edgeLabelBg: "#ffffff",
  edgeLabelBorder: "#e2e6ec",
  dotFill: "#8b95a5",
  noteFill: "#f8f9fb",
  noteStroke: "#d4d8df",
};

const DARK_PALETTE: DiagramPalette = {
  background: "#242424",
  nodeFill: "#2b2d31",
  nodeStroke: "#40444d",
  text: "#eceef2",
  mutedText: "#a3a8b3",
  line: "#6e7480",
  clusterFill: "#1e2024",
  clusterStroke: "#343840",
  edgeLabelBg: "#242424",
  edgeLabelBorder: "#3a3e47",
  dotFill: "#7d8596",
  noteFill: "#282a2f",
  noteStroke: "#3e424b",
};

function cleanThemeOverrides(
  themeVariables?: MermaidThemeVariables,
): MermaidThemeVariables | undefined {
  if (!themeVariables) return undefined;
  const entries = Object.entries(themeVariables).filter(
    ([key, value]) =>
      key !== "fontFamily" &&
      typeof value === "string" &&
      value.trim().length > 0,
  );
  return entries.length > 0
    ? (Object.fromEntries(entries) as MermaidThemeVariables)
    : undefined;
}

export function resolveDiagramPalette(
  dark: boolean,
  themeVariables?: MermaidThemeVariables,
): DiagramPalette {
  const base = dark ? DARK_PALETTE : LIGHT_PALETTE;
  const overrides = cleanThemeOverrides(themeVariables);
  if (!overrides) return base;
  return {
    background: overrides.background ?? base.background,
    nodeFill: overrides.primaryColor ?? base.nodeFill,
    nodeStroke: overrides.primaryBorderColor ?? base.nodeStroke,
    text: overrides.primaryTextColor ?? base.text,
    mutedText: overrides.lineColor ?? base.mutedText,
    line: overrides.lineColor ?? base.line,
    clusterFill: overrides.tertiaryColor ?? base.clusterFill,
    clusterStroke: overrides.primaryBorderColor ?? base.clusterStroke,
    edgeLabelBg: overrides.background ?? base.edgeLabelBg,
    edgeLabelBorder: overrides.primaryBorderColor ?? base.edgeLabelBorder,
    dotFill: overrides.lineColor ?? base.dotFill,
    noteFill: overrides.secondaryColor ?? base.noteFill,
    noteStroke: overrides.primaryBorderColor ?? base.noteStroke,
  };
}

export function buildMermaidTheme(
  dark: boolean,
  themeVariables?: MermaidThemeVariables,
) {
  const overrides = cleanThemeOverrides(themeVariables);
  const palette = resolveDiagramPalette(dark, overrides);
  const fontFamily = themeVariables?.fontFamily?.trim() || DEFAULT_DIAGRAM_FONT;

  // Rendered SVGs are embedded via data:image/svg+xml in an <img>, so every
  // color inside themeCSS must be a concrete literal rather than a CSS var().
  const themeCSS = [
    ".node rect, .node polygon, .node circle, .node ellipse, .node path { stroke-width: 1px; }",
    ".node rect.basic.label-container { rx: 10px; ry: 10px; }",
    ".node .label, .nodeLabel { font-weight: 500; letter-spacing: -0.005em; line-height: 1.35; }",
    `.cluster rect { rx: 12px; ry: 12px; fill: ${palette.clusterFill}; stroke: ${palette.clusterStroke}; stroke-width: 1px; }`,
    `.cluster-label .nodeLabel, .cluster-label span, .cluster-label p { font-size: 12px; font-weight: 500; color: ${palette.mutedText}; fill: ${palette.mutedText}; letter-spacing: 0.01em; }`,
    ".flowchart-link, .edgePath .path, .relation, .transition { stroke-width: 1.35px; stroke-linecap: round; stroke-linejoin: round; }",
    ".edgeLabel { font-size: 12px; font-weight: 400; }",
    ".edgeLabel foreignObject { overflow: visible; }",
    `.edgeLabel .labelBkg { background-color: ${palette.edgeLabelBg}; border: 1px solid ${palette.edgeLabelBorder}; border-radius: 7px; padding: 1px 7px; color: ${palette.mutedText}; line-height: 1.35; white-space: nowrap; }`,
    `.edgeLabel p, .edgeLabel span { color: ${palette.mutedText}; background: transparent; margin: 0; }`,
    ".actor, .note { rx: 8px; ry: 8px; stroke-width: 1px; }",
  ].join("\n");

  return {
    fontFamily,
    palette,
    themeCSS,
    themeVariables: {
      darkMode: dark,
      fontSize: "13.5px",
      primaryColor: palette.nodeFill,
      primaryTextColor: palette.text,
      primaryBorderColor: palette.nodeStroke,
      lineColor: palette.line,
      secondaryColor: overrides?.secondaryColor ?? palette.clusterFill,
      tertiaryColor: palette.clusterFill,
      background: palette.background,
      mainBkg: palette.nodeFill,
      nodeBorder: palette.nodeStroke,
      clusterBkg: palette.clusterFill,
      clusterBorder: palette.clusterStroke,
      defaultLinkColor: palette.line,
      edgeLabelBackground: palette.edgeLabelBg,
      titleColor: palette.text,
      actorBkg: palette.nodeFill,
      actorBorder: palette.nodeStroke,
      actorTextColor: palette.text,
      actorLineColor: palette.line,
      signalColor: palette.line,
      signalTextColor: palette.text,
      labelBoxBkgColor: palette.clusterFill,
      labelBoxBorderColor: palette.clusterStroke,
      labelTextColor: palette.text,
      noteBkgColor: palette.noteFill,
      noteBorderColor: palette.noteStroke,
      noteTextColor: palette.text,
      ...overrides,
    },
  };
}

const SVG_NS = "http://www.w3.org/2000/svg";
const TRANSLATE_RE =
  /translate\(\s*([+-]?\d*\.?\d+)(?:[\s,]+([+-]?\d*\.?\d+))?\s*\)/;

function parseNumber(value: string | null): number {
  if (!value) return Number.NaN;
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : Number.NaN;
}

/**
 * Post-process rendered Mermaid SVG for crisp B1 geometry:
 * - rounded node and subgraph rects
 * - proportionate arrowheads preserving marker viewBox
 * - left-aligned subgraph labels with a 6px semantic dot when space allows
 */
export function refineDiagramSvg(svgRoot: Element, dotFill: string): void {
  // Strip any lingering drop-shadow filter on nodes or clusters.
  for (const el of svgRoot.querySelectorAll("[filter]")) {
    if (el.getAttribute("filter")?.includes("drop-shadow")) {
      el.removeAttribute("filter");
    }
  }

  // Ensure standard rectangular flowchart nodes use soft 10px corners.
  for (const rect of svgRoot.querySelectorAll(".node rect")) {
    if (
      rect.closest(".cluster") &&
      rect.parentElement?.classList.contains("cluster")
    ) {
      continue;
    }
    const rx = parseNumber(rect.getAttribute("rx"));
    if (!Number.isFinite(rx) || rx === 0) {
      rect.setAttribute("rx", "10");
      rect.setAttribute("ry", "10");
    }
  }

  // Scale oversized arrowhead markers down while preserving viewBox coordinates.
  for (const marker of svgRoot.querySelectorAll("marker")) {
    const mw = parseNumber(marker.getAttribute("markerWidth"));
    const mh = parseNumber(marker.getAttribute("markerHeight"));
    if (Number.isFinite(mw) && Number.isFinite(mh) && mw > 10 && mh > 10) {
      if (!marker.getAttribute("viewBox")) {
        marker.setAttribute("viewBox", `0 0 ${mw} ${mh}`);
      }
      marker.setAttribute(
        "markerWidth",
        String(Number((mw * 0.72).toFixed(2))),
      );
      marker.setAttribute(
        "markerHeight",
        String(Number((mh * 0.72).toFixed(2))),
      );
    }
  }

  // Refine subgraph clusters: 12px radius + left-aligned header with 6px dot.
  for (const cluster of svgRoot.querySelectorAll("g.cluster")) {
    const children = Array.from(cluster.children);
    const rect = children.find(
      (child) => child.tagName.toLowerCase() === "rect",
    );
    if (!rect) continue;
    rect.setAttribute("rx", "12");
    rect.setAttribute("ry", "12");

    const label = children.find(
      (child) =>
        child.tagName.toLowerCase() === "g" &&
        child.classList.contains("cluster-label"),
    );
    if (!label) continue;

    const rectX = parseNumber(rect.getAttribute("x"));
    const rectY = parseNumber(rect.getAttribute("y"));
    const rectW = parseNumber(rect.getAttribute("width"));
    if (
      !Number.isFinite(rectX) ||
      !Number.isFinite(rectY) ||
      !Number.isFinite(rectW) ||
      rectW < 80
    ) {
      continue;
    }

    const transform = label.getAttribute("transform") ?? "";
    const match = TRANSLATE_RE.exec(transform);
    const ty = match ? parseNumber(match[2] ?? "0") : Number.NaN;
    const fo = label.querySelector("foreignObject");
    const foW = fo ? parseNumber(fo.getAttribute("width")) : Number.NaN;
    const foH = fo ? parseNumber(fo.getAttribute("height")) : Number.NaN;
    const dotCx = rectX + 14;
    const labelX = rectX + 24;

    if (
      Number.isFinite(ty) &&
      Number.isFinite(foW) &&
      foW > 0 &&
      labelX + foW <= rectX + rectW - 10
    ) {
      label.setAttribute("transform", `translate(${labelX}, ${ty})`);
      const dotCy = Number.isFinite(foH) && foH > 0 ? ty + foH / 2 : rectY + 16;
      const dot = svgRoot.ownerDocument.createElementNS(SVG_NS, "circle");
      dot.setAttribute("cx", String(Number(dotCx.toFixed(2))));
      dot.setAttribute("cy", String(Number(dotCy.toFixed(2))));
      dot.setAttribute("r", "3");
      dot.setAttribute("fill", dotFill);
      dot.setAttribute("class", "a13n-cluster-dot");
      cluster.insertBefore(dot, label);
    }
  }
}
