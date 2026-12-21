import { useTranslation } from "../i18n";
import {
  lazy,
  Suspense,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { createPortal } from "react-dom";
import {
  Button,
  FileTypeIcon,
  Menu,
  MenuCheckboxItem,
  MenuGroup,
  MenuItem,
  MenuPopup,
  MenuSeparator,
  MenuTrigger,
} from "a13n-ui";
import {
  ArrowClockwise,
  Copy,
  DotsThree,
  DownloadSimple,
  FolderOpen,
  LinkSimple,
  MagnifyingGlass,
  ArrowBendDownLeft,
} from "@phosphor-icons/react";
import { result } from "../transport/client";
import { useTransport } from "../transport/context";
import { SourceEditor } from "../configuration/editor";
import type { SourceEditorHandle } from "../configuration/editor-view";
import { ErrorNotice } from "../shell/ui";
import { DebugOnly } from "../shell/debug";
import { MessageText } from "../conversations/message-text";
import { scrollToMarkdownHeading } from "../conversations/markdown-headings";
import {
  basename,
  FileBuffer,
  FileBuffers,
  supportsLineRanges,
} from "./buffer";
import { canCaptureThread, CaptureAction } from "./capture";
import { SelectionTooltip, useSelectionTooltip } from "./selection-tooltip";
import { DocumentPreview } from "./document-preview";
import {
  documentKind,
  documentLimit,
  unavailablePreview,
} from "./document-kind";
import { FileMedia } from "./file-media";
import { downloadFile, fileTransfer } from "./file-transfer";
import { isAmbiguousTsMedia, mediaKind, MAX_MEDIA_BYTES } from "./media-kind";
import { copyText, modifierLabel } from "../platform";
import { isFindShortcut } from "../platform/find-shortcut";
import styles from "./native.module.css";

const MAX_CAPTURE_BYTES = 10 * 1024 * 1024;
const HtmlPreviewFrame = lazy(() => import("a13n-ui/html-preview-frame"));

type FileViewProps = {
  toolbarHost?: HTMLDivElement | null;
  detailsHost?: HTMLDivElement | null;
  path: string;
  threadId?: string;
  fileManager?: "finder" | "explorer" | null;
  getLink?: () => string | undefined;
  open: (path: string) => void;
  lineJump?: { line: number };
  anchorJump?: { anchor: string };
};
export function FileView(props: FileViewProps) {
  const { t } = useTranslation();
  return (
    <div className={styles.previewStage} tabIndex={-1}>
      <div
        className={styles.loadingPreview}
        role="status"
        aria-label={t("Reading file…")}
      >
        <div className={styles.loadingMark} aria-hidden="true">
          <FileTypeIcon name={props.path} size={24} />
        </div>
        <span>{basename(props.path)}</span>
        <div className={styles.loadingTrack} aria-hidden="true" />
      </div>
      <FileContent {...props} />
    </div>
  );
}
// Git counts LF boundaries; CodeMirror also splits standalone CRs.
function editorLineForGitLine(text: string, target: number) {
  let gitLine = 1;
  let editorLine = 1;
  for (let i = 0; i < text.length && gitLine < target; i++) {
    if (text[i] === "\n") {
      gitLine++;
      editorLine++;
    } else if (text[i] === "\r" && text[i + 1] !== "\n") editorLine++;
  }
  return editorLine;
}

function FileContent({
  toolbarHost,
  detailsHost,
  path,
  threadId,
  fileManager,
  getLink,
  open,
  lineJump,
  anchorJump,
}: FileViewProps) {
  const { t } = useTranslation();
  const transport = useTransport();
  const { client } = transport;
  const buffers = useContext(FileBuffers);
  const [error, setError] = useState<unknown>(null);
  const [wrap, setWrap] = useState(() => /\.(?:md|markdown|txt)$/i.test(path));
  const editor = useRef<SourceEditorHandle>(null);
  const focusEditorOnClose = useRef(false);
  const preview = useRef<HTMLElement>(null);
  const markdownPreview = useRef<HTMLElement>(null);
  const requestedAnchor = useRef<FileViewProps["anchorJump"]>(undefined);
  const handledAnchor = useRef<FileViewProps["anchorJump"]>(undefined);
  const [editorReady, setEditorReady] = useState(false);
  const [imageAttempt, setImageAttempt] = useState(0);
  const [chosenMode, setMode] = useState<"preview" | "text">();
  const [textOpened, setTextOpened] = useState(false);
  const [activeLineJump, setActiveLineJump] = useState(lineJump);
  const [captureError, setCaptureError] = useState<unknown>(null);
  useEffect(() => {
    setActiveLineJump(lineJump);
    if (lineJump) {
      setMode("text");
      setTextOpened(true);
    }
  }, [lineJump]);
  const jumpToLine = useCallback((line: number) => {
    setActiveLineJump({ line });
    setMode("text");
    setTextOpened(true);
  }, []);
  const read = useQuery({
    queryKey: ["native", "text", path],
    queryFn: async ({ signal }) => {
      const info = await result(
        client.GET("/api/host/files/info", {
          params: { query: { path } },
          signal,
        }),
      );
      // .ts is both TypeScript and an MPEG transport stream suffix. The text
      // endpoint checks the actual bytes; binary streams keep their media view.
      const next =
        unavailablePreview(info.resolved_path) ||
        documentKind(info.resolved_path) ||
        (mediaKind(info.media_type) &&
          !isAmbiguousTsMedia(info.resolved_path, info.media_type))
          ? info
          : {
              ...(await result(
                client.GET("/api/host/files/text", {
                  params: {
                    query: { path, expected_revision: info.entry.revision },
                  },
                  signal,
                }),
              )),
              media_type: info.media_type,
            };
      const existing = buffers.get(path);
      if (existing) existing.observe(next);
      else buffers.set(path, new FileBuffer(next));
      return next;
    },
    refetchOnMount: "always",
  });
  const buffer = buffers.get(path);
  const text = buffer?.observed.text;
  const editorJump = useMemo(
    () =>
      activeLineJump &&
      (text == null
        ? activeLineJump
        : { line: editorLineForGitLine(text, activeLineJump.line) }),
    [activeLineJump, text],
  );
  const hasContent = !!buffer;
  useLayoutEffect(() => {
    const element = preview.current;
    const stage = element?.parentElement;
    if (!element || !stage) return;
    const active = element.ownerDocument.activeElement;
    // The editor loads lazily and hides the content until ready. Keep focus
    // on its stage meanwhile, without stealing a newer focus choice.
    if (active === element.ownerDocument.body || active === stage)
      (editorReady ? element : stage).focus({ preventScroll: true });
  }, [hasContent, editorReady]);
  const observed = buffer?.observed;
  // A capture can outlive its button, but not the file revision or chat
  // that owns the notice.
  const captureScope = useMemo(
    () => ({ active: false }),
    [path, threadId, observed?.entry.revision],
  );
  useLayoutEffect(() => {
    captureScope.active = true;
    setCaptureError(null);
    return () => {
      captureScope.active = false;
    };
  }, [captureScope]);
  const reportCaptureError = (error: unknown) => {
    if (captureScope.active) setCaptureError(error);
  };
  const isText = observed?.presentation === "text";
  const markdown = isText && /\.(?:md|markdown)$/i.test(path);
  const html =
    isText && (/\.html?$/i.test(path) || observed?.media_type === "text/html");
  const svg = observed?.media_type === "image/svg+xml";
  const media =
    observed &&
    (svg ? "image" : !isText ? mediaKind(observed.media_type) : null);
  const mode =
    chosenMode ?? ((markdown || svg || html) && !lineJump ? "preview" : "text");
  const captureSource = observed && {
    file: { ...observed, entry: { ...observed.entry, path } },
  };
  const captureTooLarge =
    observed != null && observed.entry.size > MAX_CAPTURE_BYTES;
  const captureDisabled = read.isFetching || !!read.error || captureTooLarge;
  const selection = useSelectionTooltip({
    enabled:
      canCaptureThread(threadId) &&
      isText &&
      supportsLineRanges(observed.text ?? ""),
  });
  const dismissSelection = useRef(selection.dismiss);
  useLayoutEffect(() => {
    dismissSelection.current = selection.dismiss;
  }, [selection.dismiss]);
  useLayoutEffect(() => {
    if (!anchorJump) {
      requestedAnchor.current = handledAnchor.current = undefined;
      return;
    }
    if (!markdown || anchorJump === handledAnchor.current) return;

    if (requestedAnchor.current !== anchorJump) {
      requestedAnchor.current = anchorJump;
      if (mode !== "preview") {
        dismissSelection.current();
        setMode("preview");
        return;
      }
    } else if (mode !== "preview") {
      // Leaving Preview supersedes a pending heading jump.
      handledAnchor.current = anchorJump;
      return;
    }

    // A cached buffer may not have the target heading until the read completes.
    if (
      markdownPreview.current &&
      (scrollToMarkdownHeading(markdownPreview.current, anchorJump.anchor) ||
        !read.isFetching)
    ) {
      handledAnchor.current = anchorJump;
    }
  }, [anchorJump, markdown, mode, observed?.text, read.isFetching]);
  const download = async () => {
    if (!observed) return;
    setError(null);
    try {
      const access = await fileTransfer(
        transport,
        path,
        observed.entry.revision,
        "attachment",
      );
      downloadFile(access.url);
    } catch (failure) {
      setError(failure);
    }
  };
  const refreshContent = async () => {
    const revision = observed?.entry.revision;
    const next = await read.refetch();
    // A changed revision already replaces the preview; an unchanged one must
    // still allow retrying a failed fetch or decode.
    if (next.isSuccess && next.data.entry.revision === revision)
      setImageAttempt((value) => value + 1);
  };
  const reveal = async () => {
    setError(null);
    const { error: failure } = await client.POST("/api/host/files/reveal", {
      params: { query: { path } },
    });
    if (failure) {
      setError(new Error(t("Could not show this item in the file manager.")));
    }
  };
  const fileDetails = (
    <Menu>
      <MenuTrigger
        render={<Button variant="ghost" size="icon-sm" disabled={!observed} />}
        aria-label={t("File details")}
        title={t("File details")}
      >
        <DotsThree />
      </MenuTrigger>
      {observed && (
        <MenuPopup
          align="end"
          className={styles.fileDetailsCard}
          finalFocus={() => {
            if (!focusEditorOnClose.current) return true;
            focusEditorOnClose.current = false;
            editor.current?.focus();
            return false;
          }}
        >
          <MenuGroup>
            {isText && mode === "text" && (
              <>
                <MenuCheckboxItem
                  variant="switch"
                  checked={wrap}
                  closeOnClick
                  onCheckedChange={(checked) => {
                    focusEditorOnClose.current = true;
                    setWrap(!!checked);
                  }}
                >
                  <span className={styles.menuCheckboxLabel}>
                    <ArrowBendDownLeft aria-hidden="true" />
                    <span>{t("Wrap long lines")}</span>
                  </span>
                </MenuCheckboxItem>
                <MenuItem
                  disabled={!editorReady}
                  onClick={() => editor.current?.find()}
                >
                  <MagnifyingGlass />
                  {t("Find")} ({modifierLabel()} F)
                </MenuItem>
              </>
            )}
            <MenuItem
              disabled={!observed || read.isFetching || !!read.error}
              onClick={() => void download()}
            >
              <DownloadSimple />
              {t("Download")}
            </MenuItem>
            {fileManager && (
              <MenuItem onClick={() => void reveal()}>
                <FolderOpen />
                {fileManager === "finder"
                  ? t("Show in Finder")
                  : t("Show in File Explorer")}
              </MenuItem>
            )}
            <MenuItem onClick={() => void copyText(path)}>
              <Copy />
              {t("Copy path")}
            </MenuItem>
            {getLink && (
              <MenuItem
                onClick={() => {
                  const href = getLink();
                  if (href) void copyText(href);
                }}
              >
                <LinkSimple />
                {t("Copy link")}
              </MenuItem>
            )}
          </MenuGroup>
          <MenuSeparator />
          <div className={styles.fileDetailsBody}>
            <p className={styles.fileDetailsPath}>{path}</p>
            <p>
              {t("{{size}} bytes - {{type}}", {
                size: observed.entry.size.toLocaleString(),
                type:
                  media ??
                  (observed.presentation ?? "binary").replace("_", " "),
              })}
            </p>
            {observed.resolved_path !== path && (
              <p className={styles.fileDetailsPath}>
                {t("Resolved path: {{path}}", {
                  path: observed.resolved_path,
                })}
              </p>
            )}
            <DebugOnly>
              <p>
                {t("Server file - version {{revision}}", {
                  revision: observed.entry.revision,
                })}
              </p>
            </DebugOnly>
          </div>
        </MenuPopup>
      )}
    </Menu>
  );
  const toolbar = (
    <div className={styles.fileToolbar}>
      <div className={styles.actions} aria-label={t("File actions")}>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={t("Refresh")}
          title={t("Refresh file")}
          onClick={() => void refreshContent()}
          disabled={read.isFetching}
        >
          <ArrowClockwise />
        </Button>
        <CaptureAction
          source={captureSource}
          threadId={threadId}
          disabled={captureDisabled}
          iconOnly
          label={t("Add full file to chat")}
          disabledReason={
            captureTooLarge ? t("An attachment exceeds 10 MiB.") : undefined
          }
          onError={reportCaptureError}
          retainErrorOnUnmount
        />
        {!detailsHost && fileDetails}
      </div>
      {isText && (markdown || svg || html) && (
        <div className={styles.viewControls} aria-label={t("File view")}>
          <Button
            variant={mode === "preview" ? "secondary" : "ghost"}
            size="sm"
            aria-pressed={mode === "preview"}
            onClick={() => {
              selection.dismiss();
              setMode("preview");
            }}
          >
            {t("Preview")}
          </Button>
          <Button
            variant={mode === "text" ? "secondary" : "ghost"}
            size="sm"
            aria-pressed={mode === "text"}
            onClick={() => {
              setMode("text");
              setTextOpened(true);
            }}
          >
            {t("Text")}
          </Button>
        </div>
      )}
    </div>
  );
  const actions = (
    <>
      {toolbarHost ? createPortal(toolbar, toolbarHost) : toolbar}
      {detailsHost ? createPortal(fileDetails, detailsHost) : null}
    </>
  );
  if (!buffer || !observed)
    return (
      <>
        {actions}
        <div className={styles.fileNotices}>
          <ErrorNotice error={read.error} retry={() => void read.refetch()} />
        </div>
        {read.isPending && <span hidden data-file-pending="" />}
      </>
    );

  const symlink = observed.resolved_path !== path;
  const unsupported = unavailablePreview(observed.resolved_path);
  const document = documentKind(observed.resolved_path);
  const showEditor = isText && (textOpened || mode === "text") && !unsupported;
  const range = selection.popup?.tooltip.range;
  return (
    <section
      ref={preview}
      tabIndex={-1}
      className={styles.file}
      aria-label={t("File content")}
      onKeyDownCapture={(event) => {
        if (
          mode !== "text" ||
          !isText ||
          !editor.current ||
          !isFindShortcut(event.nativeEvent) ||
          (event.target instanceof Element &&
            event.target.closest(".cm-editor"))
        )
          return;
        event.preventDefault();
        event.stopPropagation();
        editor.current.find();
      }}
    >
      {actions}
      <div className={styles.fileNotices}>
        {symlink && (
          <div className={styles.notice}>
            {t("Resolved path: {{path}}", {
              path: observed.resolved_path,
            })}
            <Button
              variant="ghost"
              size="sm"
              onClick={() => open(observed.resolved_path)}
            >
              {t("Open target")}
            </Button>
          </div>
        )}
        <ErrorNotice
          errors={[error, read.error]}
          retry={() => void read.refetch()}
        />
        <ErrorNotice inline error={captureError} />
      </div>
      <div
        className={styles.filePreview}
        hidden={showEditor && mode === "text"}
      >
        {unsupported ||
        (!media && !document && observed.presentation === "binary") ? (
          <div className={styles.unsupportedPreview} role="status">
            <span className={styles.previewFileMark}>
              <FileTypeIcon name={path} size={26} />
            </span>
            <strong>{t("Preview not supported")}</strong>
            <span>{t("Download the original to open it in another app.")}</span>
          </div>
        ) : isText ? (
          <>
            {mode === "preview" && markdown && (
              <article
                ref={markdownPreview}
                className={styles.markdownPreview}
                aria-label={t("Markdown preview")}
              >
                <MessageText
                  text={observed.text ?? ""}
                  basePath={observed.resolved_path || path}
                  onLineJump={jumpToLine}
                />
              </article>
            )}
            {mode === "preview" && html && (
              <Suspense fallback={null}>
                <div className={styles.htmlPreview}>
                  <HtmlPreviewFrame
                    source={observed.text ?? ""}
                    title={t("HTML preview")}
                  />
                </div>
              </Suspense>
            )}
            {mode === "preview" && svg && (
              <FileMedia
                key={observed.entry.revision + imageAttempt}
                kind="image"
                svg={true}
                svgText={observed.text ?? ""}
                path={path}
                revision={observed.entry.revision}
                retry={() => void refreshContent()}
              />
            )}
          </>
        ) : document ? (
          observed.entry.size <= documentLimit ? (
            <DocumentPreview
              key={path + observed.entry.revision + imageAttempt}
              path={path}
              revision={observed.entry.revision}
              kind={document}
            />
          ) : (
            <p>{t("Document exceeds the 16 MiB preview limit.")}</p>
          )
        ) : media ? (
          media !== "image" || observed.entry.size <= MAX_MEDIA_BYTES ? (
            <FileMedia
              key={`${path}:${observed.entry.revision}:${imageAttempt}`}
              path={path}
              revision={observed.entry.revision}
              retry={() => void refreshContent()}
              kind={media}
              svg={svg}
            />
          ) : (
            <div className={styles.empty}>
              <h3>{t("Image exceeds the preview limit")}</h3>
              <p>
                {t(
                  "Image too large to preview. Download it to view. The preview limit is 10 MiB.",
                )}
              </p>
            </div>
          )
        ) : (
          <div className={styles.empty}>
            <h3>{t("File exceeds the text preview limit")}</h3>
            <p>
              {t(
                "Preview UTF-8 text files up to 512 KiB, without NUL characters. Upload or attach files up to 10 MiB. Download larger files to view them.",
              )}
            </p>
          </div>
        )}
      </div>
      {showEditor && (
        <div className={styles.fileEditor} hidden={mode !== "text"}>
          <SourceEditor
            ref={editor}
            onCursor={() => setEditorReady(true)}
            value={observed.text ?? ""}
            language="plain"
            filename={path}
            lineJump={editorJump}
            wrap={wrap}
            position={buffer.position}
            onPosition={(position) => {
              buffer.position = position;
            }}
            label={t("File text: {{path}}", { path })}
            fill
            readOnly
            extensions={selection.extensions}
          />
          <SelectionTooltip
            popup={mode === "text" ? selection.popup : null}
            onCaptureStart={selection.cancelDismiss}
          >
            {range && (
              <CaptureAction
                source={captureSource}
                threadId={threadId}
                disabled={captureDisabled}
                range={range}
                selectionKey={selection.key}
                onError={reportCaptureError}
                retainErrorOnUnmount
                floating
                onAdded={selection.dismissAfterAdd}
              />
            )}
          </SelectionTooltip>
        </div>
      )}
    </section>
  );
}
