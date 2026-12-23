import { useTranslation } from "../i18n";
import {
  createContext,
  memo,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useMemo,
  type ComponentPropsWithoutRef,
} from "react";
import { useCanLinkThread, useGuestAccess } from "../transport/context";
import { Link, useInRouterContext, useLocation } from "react-router";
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
import { StreamingCode } from "./syntax-code";
import {
  MarkdownInlineCode,
  MarkdownPre,
  MarkdownTable,
} from "./markdown-block";
import styles from "./markdown.module.css";
import {
  headingAnchor,
  lineAnchor,
  linkedHostChanges,
  linkedHostFile,
  linkedWorkbenchPanel,
  sameInstanceAppLink,
  sameWorkbench,
} from "../shell/page-links";
import { OpenHostChanges, OpenWorkbenchPanel } from "../native/workspace-links";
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
  currentHref?: string;
  inRouter?: boolean;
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

type MarkdownLinkProps = ComponentPropsWithoutRef<"a">;

function MarkdownLink({ href, children, ...props }: MarkdownLinkProps) {
  const openHostFile = useContext(OpenHostFile);
  const openHostChanges = useContext(OpenHostChanges);
  const openWorkbenchPanel = useContext(OpenWorkbenchPanel);
  const guest = useGuestAccess();
  const {
    basePath,
    onLineJump,
    currentHref = window.location.href,
    inRouter,
  } = useContext(MarkdownNavigation);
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
  const file = guest ? null : linkedHostFile(href, currentHref);
  const app = guest ? null : sameInstanceAppLink(href, currentHref);
  const target = app ?? (file ? new URL(href, currentHref) : null);
  if (target) {
    const inPlace = sameWorkbench(target, new URL(currentHref));
    const changes = inPlace ? linkedHostChanges(href, currentHref) : null;
    const panel = inPlace ? linkedWorkbenchPanel(href, currentHref) : null;
    const onClick: MarkdownLinkProps["onClick"] = (event) => {
      if (
        !inPlace ||
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey
      )
        return;
      if (file && openHostFile) {
        if (file.anchor === undefined) openHostFile(file.path, file.line);
        else openHostFile(file.path, file.line, file.anchor);
      } else if (changes && openHostChanges) openHostChanges(changes);
      else if (!panel || !openWorkbenchPanel?.(panel)) return;
      event.preventDefault();
    };
    return inRouter ? (
      <Link
        {...props}
        to={target.pathname + target.search + target.hash}
        onClick={onClick}
      >
        {children}
      </Link>
    ) : (
      <a {...props} href={href} onClick={onClick}>
        {children}
      </a>
    );
  }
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
  code: MarkdownInlineCode,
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

type MessageTextProps = {
  text: string;
  previewHtml?: boolean;
  streaming?: boolean;
  citations?: readonly Citation[];
  basePath?: string;
  onLineJump?: (line: number) => void;
};

// Coalesce only the rich view. Source text, copy, and the final render stay
// current; never render a partial citation set with another version of the text.
export const MessageText = memo(function MessageText(next: MessageTextProps) {
  const [visible, setVisible] = useState<MessageTextProps | null>(null);
  const interval =
    next.streaming && next.text.length >= 4096
      ? next.text.length >= 16384
        ? 500
        : 200
      : 0;
  const latest = useRef(next);
  const behind =
    !!interval &&
    (visible?.text !== next.text || visible?.citations !== next.citations);
  useLayoutEffect(() => {
    latest.current = next;
  }, [next]);
  // A concurrent chunk can keep us behind even as the visible text advances.
  useEffect(() => {
    if (!behind) return;
    const timer = setTimeout(() => setVisible(latest.current), interval);
    return () => clearTimeout(timer);
  }, [behind, interval, visible]);
  const continuing = visible && next.text.startsWith(visible.text);
  if (interval && !continuing) setVisible(next);
  else if (!interval && visible) setVisible(null);
  const props =
    behind && continuing
      ? { ...next, text: visible.text, citations: visible.citations }
      : next;

  return useInRouterContext() ? (
    <RoutedMessageText {...props} />
  ) : (
    <MarkdownMessage {...props} currentHref={window.location.href} />
  );
});

function RoutedMessageText(props: MessageTextProps) {
  const { pathname, search } = useLocation();
  const currentUrl = new URL(window.location.origin);
  currentUrl.pathname = pathname;
  // The new-chat project is part of its workspace identity. Pane queries and
  // fragments do not change how Markdown links resolve.
  if (["/", "/new", "/new/"].includes(pathname)) {
    const project = new URLSearchParams(search).get("project");
    if (project !== null) currentUrl.searchParams.set("project", project);
  }
  return <MarkdownMessage {...props} currentHref={currentUrl.href} inRouter />;
}

const MarkdownMessage = memo(function MarkdownMessage({
  text,
  previewHtml = false,
  streaming = false,
  citations,
  basePath,
  onLineJump,
  currentHref,
  inRouter,
}: MessageTextProps & { currentHref: string; inRouter?: boolean }) {
  const guest = useGuestAccess();
  const { t } = useTranslation();
  const prepared = useMemo(
    () => prepareCitations({ text, citations }),
    [text, citations],
  );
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
          <MarkdownNavigation
            value={
              guest
                ? {}
                : {
                    basePath,
                    onLineJump,
                    currentHref,
                    inRouter,
                  }
            }
          >
            <StreamingCode value={streaming}>
              <ParsedMarkdown
                prepared={prepared}
                guest={!!guest}
                basePath={basePath}
                currentHref={currentHref}
              />
            </StreamingCode>
          </MarkdownNavigation>
        </HtmlPreviewEnabled>
      </CitationMarkdown>
    </div>
  );
});

// Only document and link policy changes should run the Markdown pipeline.
const ParsedMarkdown = memo(function ParsedMarkdown({
  prepared,
  guest,
  basePath,
  currentHref,
}: {
  prepared: ReturnType<typeof prepareCitations>;
  guest: boolean;
  basePath?: string;
  currentHref: string;
}) {
  const currentUrl = new URL(currentHref);
  const fileLinkPlugins: ComponentPropsWithoutRef<
    typeof Markdown
  >["remarkPlugins"] = guest ? [] : [[rejectInvalidFileLinks, { basePath }]];
  return (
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
          ? [rehypeKatex, [markdownHeadings, { localAnchorsOnly: true }]]
          : [
              rehypeKatex,
              markdownHeadings,
              [
                localFileLinks,
                {
                  currentPath: currentUrl.pathname,
                  project: currentUrl.searchParams.get("project"),
                  basePath,
                },
              ],
              [linkedMediaPreviews, { currentHref }],
            ]
      }
      skipHtml
      components={components}
    >
      {prepared.markdown}
    </Markdown>
  );
});
