import { useTranslation } from "../i18n";
import {
  createContext,
  memo,
  useContext,
  useMemo,
  type ComponentPropsWithoutRef,
} from "react";
import { useCanLinkThread, useGuestAccess } from "../transport/context";
import { Link } from "react-router";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkCjkFriendly from "remark-cjk-friendly/parseOnly";
import remarkMath from "remark-math";
import {
  remarkCitations,
  remarkClosedDiagram,
  remarkLatex,
} from "a13n-ui/markdown-extensions";
import { prepareCitations, type Citation } from "a13n-ui/citations";
import { CitationMark, CitationMarkdown } from "a13n-ui/citation-markdown";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";
import { HtmlPreviewEnabled } from "a13n-ui/html-code-preview";
import { MarkdownPre, MarkdownTable } from "./markdown-block";
import styles from "./markdown.module.css";
import { headingAnchor, lineAnchor, linkedHostFile } from "../shell/page-links";
import { OpenHostFile } from "./tool-call";
import {
  linkedMediaPreviews,
  localFileLinks,
  rejectInvalidFileLinks,
} from "./linked-media";
import { LinkedMediaPreview } from "./linked-media-preview";
import { markdownHeadings, scrollToMarkdownHeading } from "./markdown-headings";

const MarkdownNavigation = createContext<{
  basePath?: string;
  onLineJump?: (line: number) => void;
}>({});

function guestThreadLink(href: string, shareId: string): string | undefined {
  // Check the original path: URL normalization can hide extra path segments.
  const origin = window.location.origin;
  let path = href.startsWith(`${origin}/`) ? href.slice(origin.length) : href;
  const sharePath = `/share/${encodeURIComponent(shareId)}/`;
  if (path.startsWith(sharePath)) path = path.slice(sharePath.length - 1);
  const segment = /^\/threads\/([^/?#\\]+)$/.exec(path)?.[1];
  if (!segment) return;
  try {
    const id = decodeURIComponent(segment);
    if (id !== "." && id !== ".." && !/[/\\?#\s\x00-\x1f\x7f]/.test(id))
      return id;
  } catch {
    // A malformed escape cannot address a Thread.
  }
}

function MarkdownLink({
  href,
  children,
  ...props
}: ComponentPropsWithoutRef<"a">) {
  const openHostFile = useContext(OpenHostFile);
  const guest = useGuestAccess();
  const { basePath, onLineJump } = useContext(MarkdownNavigation);
  const canLinkThread = useCanLinkThread();
  if (!href) return <span>{children}</span>;
  if (guest) {
    if (href.startsWith("#")) {
      if (lineAnchor(href) || !headingAnchor(href))
        return <span>{children}</span>;
    } else {
      const threadId = guestThreadLink(href, guest.grant.share_id);
      if (threadId && canLinkThread(threadId))
        return (
          <Link {...props} to={`/threads/${encodeURIComponent(threadId)}`}>
            {children}
          </Link>
        );
      try {
        const url = new URL(href, window.location.href);
        if (
          url.origin === window.location.origin ||
          !/^https?:$/.test(url.protocol)
        )
          return <span>{children}</span>;
      } catch {
        return <span>{children}</span>;
      }
    }
  }
  if (href.startsWith("#"))
    return (
      <a
        {...props}
        href={href}
        onClick={(event) => {
          event.preventDefault();
          const line = guest ? undefined : lineAnchor(href);
          if (line !== undefined) {
            if (onLineJump) {
              onLineJump(line);
              return;
            }
            if (basePath && openHostFile) {
              openHostFile(basePath, line);
              return;
            }
          }
          const anchor = headingAnchor(href);
          const root = event.currentTarget.closest("[data-markdown-root]");
          if (root && anchor) scrollToMarkdownHeading(root, anchor);
        }}
      >
        {children}
      </a>
    );
  const file = guest ? undefined : linkedHostFile(href, window.location.href);
  if (file && openHostFile)
    return (
      <a
        {...props}
        href={href}
        onClick={(event) => {
          if (
            event.button !== 0 ||
            event.metaKey ||
            event.ctrlKey ||
            event.shiftKey ||
            event.altKey
          )
            return;
          event.preventDefault();
          if (file.anchor === undefined) openHostFile(file.path, file.line);
          else openHostFile(file.path, file.line, file.anchor);
        }}
      >
        {children}
      </a>
    );
  if (file)
    return (
      <a {...props} href={href}>
        {children}
      </a>
    );
  return (
    <a {...props} href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

function MarkdownImage({ alt }: ComponentPropsWithoutRef<"img">) {
  const { t } = useTranslation();
  return (
    <span>
      {t("[Image: {{description}}]", { description: alt || t("attachment") })}
    </span>
  );
}

// A stable component keeps the formula region translated without remounting KaTeX output.
function MarkdownSpan({
  className,
  ...props
}: ComponentPropsWithoutRef<"span">) {
  const { t } = useTranslation();
  return (
    <span
      {...props}
      className={className}
      {...(className === "katex-display"
        ? { role: "region", "aria-label": t("Math formula"), tabIndex: 0 }
        : {})}
    />
  );
}

// Stable component types preserve controls and diagrams while later tokens arrive.
const components: Components & { "a13n-citation": typeof CitationMark } = {
  "a13n-citation": CitationMark,
  a: ({ node: _node, ...props }) => <MarkdownLink {...props} />,
  img: ({ node: _node, ...props }) => <MarkdownImage {...props} />,
  pre: MarkdownPre,
  table: MarkdownTable,
  span: ({ node: _node, ...props }) => <MarkdownSpan {...props} />,
  figure: ({ node, children, ...props }) => {
    const path = node?.properties.dataHostMediaPath;
    return typeof path === "string" ? (
      <LinkedMediaPreview path={path} />
    ) : (
      <figure {...props}>{children}</figure>
    );
  },
};

export const MessageText = memo(function MessageText({
  text,
  previewHtml = false,
  citations,
  basePath,
  onLineJump,
}: {
  text: string;
  previewHtml?: boolean;
  citations?: readonly Citation[];
  basePath?: string;
  onLineJump?: (line: number) => void;
}) {
  const guest = useGuestAccess();
  const { t } = useTranslation();
  const prepared = useMemo(
    () => prepareCitations({ text, citations }),
    [text, citations],
  );
  const fileLinkPlugins: ComponentPropsWithoutRef<
    typeof Markdown
  >["remarkPlugins"] = guest ? [] : [[rejectInvalidFileLinks, { basePath }]];
  return (
    <div className={styles.markdown} data-markdown-root="">
      <CitationMarkdown
        sources={prepared.sources}
        allowLink={(url) => !guest || url.origin !== window.location.origin}
        labels={{
          unavailable: t("Source unavailable"),
          document: t("Cited document"),
          source: (number, name) =>
            t("Source {{number}}: {{name}}", { number, name }),
          sources: (count) => t("Sources ({{count}})", { count }),
        }}
      >
        <HtmlPreviewEnabled value={previewHtml}>
          <MarkdownNavigation value={guest ? {} : { basePath, onLineJump }}>
            <Markdown
              remarkPlugins={[
                remarkGfm,
                remarkCjkFriendly,
                remarkMath,
                remarkLatex,
                remarkClosedDiagram,
                [remarkCitations, prepared],
                ...fileLinkPlugins,
              ]}
              rehypePlugins={
                guest
                  ? [
                      rehypeKatex,
                      [markdownHeadings, { localAnchorsOnly: true }],
                    ]
                  : [
                      rehypeKatex,
                      markdownHeadings,
                      [
                        localFileLinks,
                        { currentPath: window.location.pathname, basePath },
                      ],
                      [
                        linkedMediaPreviews,
                        { currentHref: window.location.href },
                      ],
                    ]
              }
              skipHtml
              components={components}
            >
              {prepared.markdown}
            </Markdown>
          </MarkdownNavigation>
        </HtmlPreviewEnabled>
      </CitationMarkdown>
    </div>
  );
});
