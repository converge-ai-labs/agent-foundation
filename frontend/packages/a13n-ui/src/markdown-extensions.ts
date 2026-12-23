import type { Extension } from "mdast-util-from-markdown";
import type { Processor } from "unified";
import type {} from "remark-parse";

export { remarkCitations } from "./remark-citations";
export { remarkLatex } from "./remark-latex";

const closedDiagram: Extension = {
  enter: {
    codeFencedFence() {
      // The parser buffers code in a fragment above the code node.
      const node = this.stack.at(-2);
      // The second fence token exists only for an actual CommonMark closing
      // fence, including inside lists and block quotes. An EOF code block
      // alone is not enough to render a diagram in a growing reply.
      if (
        node?.type === "code" &&
        node.lang?.toLowerCase() === "mermaid" &&
        this.data.flowCodeInside === true
      ) {
        node.data = { ...node.data, hProperties: { dataClosedDiagram: true } };
      }
    },
  },
};

export function remarkClosedDiagram(this: Processor) {
  (this.data().fromMarkdownExtensions ??= []).push(closedDiagram);
}

// Syntax highlighting wraps text in spans; the preview needs the literal source.
type CodeNode = { type: string; value?: string; children?: CodeNode[] };
export function markdownCodeText(node?: CodeNode): string {
  return node?.type === "text"
    ? (node.value ?? "")
    : (node?.children?.map(markdownCodeText).join("") ?? "");
}

const diagramKinds: ReadonlyArray<readonly [RegExp, string]> = [
  [/^(?:flowchart|graph)\b/i, "Flowchart"],
  [/^sequenceDiagram\b/i, "Sequence"],
  [/^stateDiagram(?:-v2)?\b/i, "State"],
  [/^classDiagram\b/i, "Class"],
  [/^erDiagram\b/i, "ER Diagram"],
  [/^gantt\b/i, "Gantt"],
  [/^pie\b/i, "Pie"],
  [/^mindmap\b/i, "Mindmap"],
  [/^timeline\b/i, "Timeline"],
  [/^gitGraph\b/i, "Git Graph"],
  [/^journey\b/i, "Journey"],
  [/^quadrantChart\b/i, "Quadrant"],
  [/^requirementDiagram\b/i, "Requirement"],
  [/^C4(?:Context|Container|Component|Dynamic|Deployment)\b/i, "C4 Diagram"],
  [/^sankey-beta\b/i, "Sankey"],
  [/^xychart-beta\b/i, "XY Chart"],
  [/^block-beta\b/i, "Block"],
  [/^architecture-beta\b/i, "Architecture"],
  [/^kanban\b/i, "Kanban"],
];

export function detectDiagramKind(source: string): string {
  let inAccDescrBlock = false;
  for (const rawLine of source.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("%%")) continue;
    if (inAccDescrBlock) {
      if (line.includes("}")) inAccDescrBlock = false;
      continue;
    }
    if (/^accTitle\s*:/i.test(line)) continue;
    if (/^accDescr\s*:/i.test(line)) continue;
    if (/^accDescr\s*\{/i.test(line)) {
      if (!line.includes("}")) inAccDescrBlock = true;
      continue;
    }
    for (const [pattern, label] of diagramKinds) {
      if (pattern.test(line)) return label;
    }
    return "Diagram";
  }
  return "Diagram";
}
