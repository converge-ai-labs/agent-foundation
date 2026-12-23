import mermaid from "mermaid";
import {
  maxTextSize,
  maxEdges,
  type FrameReply,
  type FrameRequest,
} from "./mermaid-protocol";
import { buildMermaidTheme, refineDiagramSvg } from "./mermaid-style";

// The HTML asset is also addressable by URL. Only an opaque-origin frame
// embedded by the app may accept user diagrams.
if (window.origin === "null" && parent !== window) {
  const appOrigin = location.origin;
  const reply = (message: FrameReply) => parent.postMessage(message, appOrigin);
  window.addEventListener(
    "message",
    async (event: MessageEvent<FrameRequest>) => {
      if (
        event.source !== parent ||
        event.origin !== appOrigin ||
        event.data?.kind !== "render-mermaid"
      )
        return;
      const { id, source, dark, themeVariables } = event.data;
      const theme = buildMermaidTheme(dark, themeVariables);
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        suppressErrorRendering: true,
        maxTextSize,
        maxEdges,
        theme: "base",
        look: "classic",
        htmlLabels: true,
        flowchart: {
          curve: "basis",
          nodeSpacing: 30,
          rankSpacing: 44,
          padding: 12,
          wrappingWidth: 220,
          subGraphTitleMargin: { top: 10, bottom: 12 },
        },
        sequence: {
          actorMargin: 44,
          messageMargin: 36,
          boxMargin: 12,
          noteMargin: 12,
          useMaxWidth: false,
        },
        fontFamily: theme.fontFamily,
        themeVariables: theme.themeVariables,
        themeCSS: theme.themeCSS,
      });
      const host = document.createElement("div");
      document.body.append(host);
      try {
        // The parent displays the SVG as an image; never bind interactive callbacks.
        const { svg } = await mermaid.render(`diagram-${id}`, source, host);
        // Mermaid returns HTML serialization, where void labels like <br> are
        // legal. Serialize the inert SVG as XML for the parent's image URL.
        const markup = document.createElement("template");
        markup.innerHTML = svg;
        const svgRoot = markup.content.firstElementChild!;
        refineDiagramSvg(svgRoot, theme.palette.dotFill);
        const image = new XMLSerializer().serializeToString(svgRoot);
        reply({ kind: "mermaid-result", id, svg: image });
      } catch (error) {
        const reason =
          error instanceof Error && error.name === "UnknownDiagramError"
            ? "unsupported-type"
            : error instanceof Error &&
                error.message.startsWith("Edge limit exceeded.")
              ? "too-many-edges"
              : error instanceof DOMException && error.name === "EncodingError"
                ? "image-unavailable"
                : "invalid-diagram";
        reply({ kind: "mermaid-result", id, reason });
      } finally {
        host.remove();
      }
    },
  );
  reply({ kind: "mermaid-ready" });
}
