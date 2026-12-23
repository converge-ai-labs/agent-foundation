import { expect, it } from "vitest";
import { unified } from "unified";
import remarkParse from "remark-parse";
import {
  detectDiagramKind,
  remarkClosedDiagram,
} from "../src/markdown-extensions";

it.each([
  ["```mermaid\nflowchart LR\n```", true],
  ["> ~~~~mermaid\n> flowchart LR\n> ~~~~", true],
  ["- ```mermaid\n  flowchart LR\n  ```", true],
  ["````mermaid\nflowchart LR\n```", false],
  ["```mermaid\nflowchart LR\n~~~", false],
  ["```mermaid\nflowchart LR", false],
  ["```text\nflowchart LR\n```", false],
])("records a closing Mermaid fence in %j", (text, closed) => {
  const processor = unified().use(remarkParse).use(remarkClosedDiagram);
  const tree = processor.parse(text);
  expect(JSON.stringify(tree).includes("dataClosedDiagram")).toBe(closed);
});

it.each([
  ["flowchart LR\nA --> B", "Flowchart"],
  ["%% comment\ngraph TD\nA --> B", "Flowchart"],
  [
    "accTitle: Order flow\naccDescr {\n  multi-line\n}\nsequenceDiagram\nA->>B: ok",
    "Sequence",
  ],
  ["stateDiagram-v2\n[*] --> Ready", "State"],
  ["classDiagram\nclass Order", "Class"],
  ["erDiagram\nORDER ||--o{ ITEM : has", "ER Diagram"],
  ["unknownDiagram\nA --> B", "Diagram"],
  ["   \n%% only comment", "Diagram"],
])("detects Mermaid diagram kind for %j", (source, expected) => {
  expect(detectDiagramKind(source)).toBe(expected);
});
