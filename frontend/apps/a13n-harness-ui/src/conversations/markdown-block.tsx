import { useTranslation } from "../i18n";
import {
  createContext,
  Fragment,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ComponentProps,
  type CSSProperties,
  type ReactNode,
} from "react";
import type { ExtraProps } from "react-markdown";
import { Button } from "a13n-ui";
import { HtmlCodePreview } from "a13n-ui/html-code-preview";
import {
  detectDiagramKind,
  markdownCodeText,
} from "a13n-ui/markdown-extensions";
import { ArrowsOut, Check, Code, Copy } from "@phosphor-icons/react";
import { ImagePreview } from "../shell/image-preview";
import { renderDiagram } from "a13n-ui/mermaid-render";
import { readSkinDiagramTheme } from "a13n-ui/themes";
import { SyntaxCode } from "./syntax-code";
import styles from "./markdown.module.css";
import { copyText } from "../platform";

export { readSkinDiagramTheme };

const PLAIN_CODE_LANGUAGES = new Set(["", "text", "plaintext", "txt"]);
const CJK_CHAR_RE = /[\u2e80-\u9fff\uf900-\ufaff\ufe10-\ufe6f\uff00-\uffef]/;
// Only prevent extreme downscaling on very wide diagrams; ordinary flowcharts
// fit the reading column cleanly without triggering a horizontal scrollbar.
const WIDE_DIAGRAM_THRESHOLD = 1600;
const WIDE_DIAGRAM_MIN_SCALE = 0.5;

type HastNode = {
  type?: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: HastNode[];
};

const InsideTable = createContext(false);

function hastText(node?: HastNode): string {
  if (!node) return "";
  if (node.type === "text") return node.value ?? "";
  return node.children?.map(hastText).join("") ?? "";
}

function hastContainsPathCode(node?: HastNode): boolean {
  if (!node) return false;
  if (node.type === "element" && node.tagName === "code") {
    const text = hastText(node);
    return text.includes("/") || text.length >= 18;
  }
  return node.children?.some(hastContainsPathCode) ?? false;
}

function visualLength(text: string): number {
  let total = 0;
  for (const ch of text.trim()) {
    total += CJK_CHAR_RE.test(ch) ? 1.7 : 1;
  }
  return total;
}

/**
 * Compute gentle percentage hints for Markdown tables where a long prose column
 * sits beside short key/status or file-path columns, keeping key and path
 * columns readable without inflating compact status columns.
 */
export function computeTableColumnWidths(
  table?: HastNode,
): readonly string[] | null {
  if (!table?.children) return null;
  const thead = table.children.find(
    (child) => child.type === "element" && child.tagName === "thead",
  );
  const tbody = table.children.find(
    (child) => child.type === "element" && child.tagName === "tbody",
  );
  const headerRow = thead?.children?.find(
    (child) => child.type === "element" && child.tagName === "tr",
  );
  const headerCells =
    headerRow?.children?.filter(
      (child) =>
        child.type === "element" &&
        (child.tagName === "th" || child.tagName === "td"),
    ) ?? [];
  const bodyRows =
    tbody?.children
      ?.filter((child) => child.type === "element" && child.tagName === "tr")
      .map((row) =>
        (row.children ?? []).filter(
          (cell) =>
            cell.type === "element" &&
            (cell.tagName === "td" || cell.tagName === "th"),
        ),
      ) ?? [];

  const colCount = headerCells.length;
  if (colCount < 2 || colCount > 5 || bodyRows.length === 0) return null;

  const columns = headerCells.map((headerCell, index) => {
    const headerLen = visualLength(hastText(headerCell));
    let maxLen = 0;
    let hasPathCode = false;
    for (const row of bodyRows) {
      const cell = row[index];
      if (!cell) continue;
      maxLen = Math.max(maxLen, visualLength(hastText(cell)));
      if (hastContainsPathCode(cell)) hasPathCode = true;
    }
    const isProse = maxLen >= 38 && !hasPathCode;
    const isCompact = maxLen <= 14 && headerLen <= 14 && !hasPathCode;
    const weight = isCompact
      ? Math.max(headerLen + 3, maxLen + 2, 9)
      : hasPathCode
        ? Math.min(Math.max(headerLen + 4, Math.min(maxLen, 34)), 36)
        : isProse
          ? Math.min(Math.max(maxLen * 0.65, 36), 54)
          : Math.min(Math.max(headerLen + 4, maxLen + 2), 30);
    return { isCompact, isProse, weight };
  });

  if (
    !columns.some((col) => col.isProse) ||
    columns.every((col) => col.isProse)
  ) {
    return null;
  }

  const totalWeight = columns.reduce((sum, col) => sum + col.weight, 0);
  if (totalWeight <= 0) return null;

  const raw = columns.map((col) => {
    const pct = (col.weight / totalWeight) * 100;
    return col.isCompact ? Math.max(pct, 10) : Math.max(pct, 12);
  });
  const scaledTotal = raw.reduce((sum, value) => sum + value, 0);
  const rounded = raw.map(
    (value) => Math.round((value / scaledTotal) * 100 * 10) / 10,
  );
  const remainder =
    Math.round((100 - rounded.reduce((sum, value) => sum + value, 0)) * 10) /
    10;
  const widestIndex = columns.reduce(
    (best, col, idx) => (col.weight > columns[best].weight ? idx : best),
    0,
  );
  rounded[widestIndex] =
    Math.round((rounded[widestIndex] + remainder) * 10) / 10;
  return rounded.map((value) => `${value}%`);
}

function insertPathBreakOpportunities(children: ReactNode): ReactNode {
  if (typeof children === "string") {
    if (!children.includes("/")) return children;
    const parts = children.split("/");
    return parts.map((part, index) => (
      <Fragment key={index}>
        {index < parts.length - 1 ? (
          <>
            {part}/<wbr />
          </>
        ) : (
          part
        )}
      </Fragment>
    ));
  }
  if (Array.isArray(children)) {
    return children.map((child, index) => (
      <Fragment key={index}>{insertPathBreakOpportunities(child)}</Fragment>
    ));
  }
  return children;
}

export function MarkdownInlineCode({
  node: _node,
  className,
  children,
  ...props
}: ComponentProps<"code"> & ExtraProps) {
  const insideTable = useContext(InsideTable);
  const isBlockCode =
    typeof className === "string" && className.includes("language-");
  return (
    <code {...props} className={className}>
      {insideTable && !isBlockCode
        ? insertPathBreakOpportunities(children)
        : children}
    </code>
  );
}

function Diagram({
  source,
  copied,
  copyError,
  onCopy,
  header,
  children,
}: {
  source: string;
  copied: boolean;
  copyError: boolean;
  onCopy: () => void;
  header: (actions: ReactNode) => ReactNode;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const [themeState, setThemeState] = useState(() => ({
    dark: document.documentElement.classList.contains("dark"),
    skin: document.documentElement.dataset.skin ?? "",
  }));
  const [result, setResult] = useState<{
    source: string;
    preview: Awaited<ReturnType<typeof renderDiagram>>;
  }>();
  const [original, setOriginal] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const kind = useMemo(() => detectDiagramKind(source), [source]);

  useEffect(() => {
    const sync = () =>
      setThemeState({
        dark: document.documentElement.classList.contains("dark"),
        skin: document.documentElement.dataset.skin ?? "",
      });
    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "data-skin"],
    });
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    let active = true;
    const variables = themeState.skin ? readSkinDiagramTheme() : undefined;
    const promise = variables
      ? renderDiagram(source, themeState.dark, variables)
      : renderDiagram(source, themeState.dark);
    void promise.then((preview) => {
      if (active) setResult({ source, preview });
    });
    return () => {
      active = false;
    };
  }, [source, themeState.dark, themeState.skin]);

  // Retain the previous theme's image during recoloring, but never a different diagram.
  const current = result?.source === source ? result.preview : undefined;

  if (!original && current?.src) {
    const imageStyle: CSSProperties | undefined =
      current.width && current.width > WIDE_DIAGRAM_THRESHOLD
        ? {
            minWidth: `${Math.round(current.width * WIDE_DIAGRAM_MIN_SCALE)}px`,
          }
        : undefined;
    return (
      <div className={styles.diagramBlock}>
        <span className={styles.diagramKicker}>{kind}</span>
        <div className={styles.diagramFloatBar}>
          <Button
            variant="ghost"
            size="xs"
            className={styles.floatButton}
            onClick={() => setOriginal(true)}
            aria-pressed={false}
            aria-label={t("Source")}
          >
            <Code aria-hidden="true" />
            <span className={styles.actionLabel}>{t("Source")}</span>
          </Button>
          <span className={styles.floatDivider} aria-hidden="true" />
          <Button
            variant="ghost"
            size="icon-xs"
            className={styles.floatIconButton}
            onClick={() => setExpanded(true)}
            aria-label={t("Expand")}
          >
            <ArrowsOut aria-hidden="true" />
          </Button>
          <Button
            variant="ghost"
            size={copied ? "xs" : "icon-xs"}
            className={copied ? styles.floatButton : styles.floatIconButton}
            onClick={onCopy}
            aria-label={t("Copy diagram source")}
          >
            {copied ? (
              <Check aria-hidden="true" />
            ) : (
              <Copy aria-hidden="true" />
            )}
            {copied && <span>{t("Copied")}</span>}
          </Button>
        </div>
        {copyError && (
          <p className={styles.diagramStatus} role="status">
            {t("Could not copy. Select the source to copy it manually.")}
          </p>
        )}
        <div className={styles.diagramCanvas} data-diagram-canvas>
          <img
            src={current.src}
            alt={t("Mermaid diagram")}
            style={imageStyle}
          />
        </div>
        {expanded && (
          <ImagePreview
            src={current.src}
            name={t("Mermaid diagram")}
            close={() => setExpanded(false)}
          />
        )}
      </div>
    );
  }

  return (
    <div className={styles.codeBlock}>
      {header(
        <>
          <Button
            variant="ghost"
            size="xs"
            onClick={() => setOriginal(!original)}
            aria-pressed={original}
            aria-label={t("Source")}
          >
            <Code aria-hidden="true" />
            <span className={styles.actionLabel}>{t("Source")}</span>
          </Button>
          <Button
            variant="ghost"
            size="xs"
            disabled={!current?.src}
            onClick={() => setExpanded(true)}
            aria-label={t("Expand")}
          >
            <ArrowsOut aria-hidden="true" />
            <span className={styles.actionLabel}>{t("Expand")}</span>
          </Button>
        </>,
      )}
      {!current && (
        <p className={styles.diagramStatus} role="status">
          {t("Rendering diagram…")}
        </p>
      )}
      {current?.reason && (
        <p className={styles.diagramStatus} role="status">
          {t(current.reason)}
        </p>
      )}
      <pre tabIndex={0} role="region" aria-label={t("Diagram source")}>
        {children}
      </pre>
      {expanded && current?.src && (
        <ImagePreview
          src={current.src}
          name={t("Mermaid diagram")}
          close={() => setExpanded(false)}
        />
      )}
    </div>
  );
}

export function MarkdownPre({
  node,
  children,
}: ComponentProps<"pre"> & ExtraProps) {
  const { t } = useTranslation();
  const code = node?.children.find(
    (item) => item.type === "element" && item.tagName === "code",
  );
  const classes =
    code?.type === "element" ? code.properties.className : undefined;
  const language = Array.isArray(classes)
    ? String(
        classes.find((item) => String(item).startsWith("language-")) ?? "",
      ).replace("language-", "")
    : "";
  const source = markdownCodeText(code);
  const normalizedLanguage = language.trim().toLowerCase();
  const diagram = normalizedLanguage === "mermaid";
  const complete =
    code?.type === "element" && code.properties.dataClosedDiagram === true;
  const hideLanguageLabel =
    !diagram && PLAIN_CODE_LANGUAGES.has(normalizedLanguage);
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  const handleCopy = async () => {
    try {
      await copyText(source);
      setCopied(true);
      setCopyError(false);
    } catch {
      setCopyError(true);
    }
  };

  // One compact, divider-less top row owns actions for tagged blocks and
  // diagram source/fallback states.
  const header = (actions?: ReactNode) => (
    <>
      <div className={styles.codeHeader}>
        <span className={styles.codeLanguage}>
          {diagram ? "mermaid" : language}
        </span>
        <div className={styles.codeActions}>
          {actions}
          <Button
            variant="ghost"
            size="xs"
            aria-label={
              diagram ? t("Copy diagram source") : t("Copy code block")
            }
            onClick={handleCopy}
          >
            {copied ? (
              <Check aria-hidden="true" />
            ) : (
              <Copy aria-hidden="true" />
            )}
            {copied ? t("Copied") : t("Copy")}
          </Button>
        </div>
      </div>
      {copyError && (
        <p className={styles.diagramStatus} role="status">
          {t("Could not copy. Select the source to copy it manually.")}
        </p>
      )}
    </>
  );

  const codeSource = (
    <pre
      tabIndex={0}
      role="region"
      aria-label={
        language ? t("{{language}} code", { language }) : t("Code block")
      }
    >
      <SyntaxCode source={source} language={language} />
    </pre>
  );

  if (diagram && complete) {
    return (
      <Diagram
        source={source}
        copied={copied}
        copyError={copyError}
        onCopy={handleCopy}
        header={header}
      >
        {children}
      </Diagram>
    );
  }

  if (normalizedLanguage === "html") {
    return (
      <div className={styles.codeBlock}>
        <HtmlCodePreview
          source={source}
          labels={{
            preview: t("Preview"),
            title: t("HTML preview"),
            tooLarge: t("HTML is too large to preview (200 KB limit)."),
          }}
        >
          {({ actions, preview, hideSource }) => (
            <>
              {header(actions)}
              {preview}
              {!hideSource && codeSource}
            </>
          )}
        </HtmlCodePreview>
      </div>
    );
  }

  if (hideLanguageLabel) {
    return (
      <div className={`${styles.codeBlock} ${styles.codeBlockBare}`}>
        <div className={styles.codeFloatActions}>
          <Button
            variant="ghost"
            size={copied ? "xs" : "icon-xs"}
            className={copied ? styles.floatButton : styles.floatIconButton}
            aria-label={t("Copy code block")}
            onClick={handleCopy}
          >
            {copied ? (
              <Check aria-hidden="true" />
            ) : (
              <Copy aria-hidden="true" />
            )}
            {copied && <span>{t("Copied")}</span>}
          </Button>
        </div>
        {copyError && (
          <p className={styles.diagramStatus} role="status">
            {t("Could not copy. Select the source to copy it manually.")}
          </p>
        )}
        {codeSource}
      </div>
    );
  }

  return (
    <div className={styles.codeBlock}>
      {header()}
      {diagram && (
        <p className={styles.diagramStatus}>
          {t("Waiting for the complete diagram…")}
        </p>
      )}
      {codeSource}
    </div>
  );
}

export function MarkdownTable({
  node,
  children,
  ...props
}: ComponentProps<"table"> & ExtraProps) {
  const { t } = useTranslation();
  const columnWidths = useMemo(
    () => computeTableColumnWidths(node as HastNode | undefined),
    [node],
  );
  return (
    <div
      className={styles.tableScroll}
      role="region"
      aria-label={t("Table")}
      tabIndex={0}
    >
      <InsideTable value={true}>
        <table {...props}>
          {columnWidths && (
            <colgroup>
              {columnWidths.map((width, index) => (
                <col key={index} style={{ width }} />
              ))}
            </colgroup>
          )}
          {children}
        </table>
      </InsideTable>
    </div>
  );
}
