import {
  createContext,
  memo,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { common, createLowlight } from "lowlight";
import { observeNear } from "./observe-near";
import styles from "./syntax-code.module.css";

const highlighter = createLowlight(common);
type CodeNode = {
  type: string;
  value?: string;
  tagName?: string;
  properties?: Record<string, unknown>;
  children?: CodeNode[];
};
export function codeLanguage(path = "") {
  const extension = path.split(".").at(-1)?.toLowerCase() ?? "";
  return (
    (
      {
        py: "python",
        js: "javascript",
        jsx: "javascript",
        ts: "typescript",
        tsx: "typescript",
        yml: "yaml",
        sh: "bash",
        rs: "rust",
        md: "markdown",
        h: "cpp",
      } as Record<string, string>
    )[extension] ?? extension
  );
}
function highlighted(source: string, language: string): CodeNode[] | undefined {
  try {
    return highlighter.highlight(language, source).children as CodeNode[];
  } catch {
    return;
  }
}
function tokens(nodes: CodeNode[]): ReactNode {
  return nodes.map((node, index) =>
    node.type === "text" ? (
      node.value
    ) : (
      <span
        key={index}
        className={
          Array.isArray(node.properties?.className)
            ? node.properties.className.join(" ")
            : undefined
        }
      >
        {tokens(node.children ?? [])}
      </span>
    ),
  );
}
export const StreamingCode = createContext(false);

// Process at most one visible block per frame across the transcript.
const ready = new Set<() => void>();
let frame: number | undefined;
function schedule() {
  if (frame !== undefined || !ready.size) return;
  frame = requestAnimationFrame(() => {
    frame = undefined;
    const next = ready.values().next().value;
    if (next) {
      ready.delete(next);
      next();
    }
    schedule();
  });
}
function observeCode(element: HTMLElement, upgrade: () => void) {
  function queue() {
    ready.add(run);
    schedule();
  }
  function pause() {
    document.removeEventListener("selectionchange", queue);
    ready.delete(run);
    if (!ready.size && frame !== undefined) {
      cancelAnimationFrame(frame);
      frame = undefined;
    }
  }
  function run() {
    const selection = document.getSelection();
    if (
      selection &&
      !selection.isCollapsed &&
      selection.rangeCount &&
      selection.getRangeAt(0).intersectsNode(element)
    ) {
      document.addEventListener("selectionchange", queue, { once: true });
      return;
    }
    stop();
    upgrade();
  }
  const stop = observeNear(element, (visible) => (visible ? queue() : pause()));
  return () => {
    stop();
    pause();
  };
}

export const SyntaxCode = memo(function SyntaxCode({
  source,
  language = "",
}: {
  source: string;
  language?: string;
}) {
  const streaming = useContext(StreamingCode);
  const code = useRef<HTMLElement>(null);
  const [result, setResult] = useState<{
    source: string;
    language: string;
    content: ReactNode;
  }>();
  useEffect(() => {
    if (
      streaming ||
      source.length > 256 * 1024 ||
      !language ||
      !highlighter.registered(language)
    )
      return;
    return observeCode(code.current!, () => {
      const nodes = highlighted(source, language);
      if (nodes) setResult({ source, language, content: tokens(nodes) });
    });
  }, [source, language, streaming]);
  return (
    <code ref={code} className={styles.syntax}>
      {result?.source === source && result.language === language
        ? result.content
        : source}
    </code>
  );
});
