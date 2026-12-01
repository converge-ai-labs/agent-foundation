import { parse } from "parse5";

function documentHead(document) {
  return document.childNodes
    .find((node) => node.tagName === "html")
    ?.childNodes.find((node) => node.tagName === "head");
}

export function parseHead(html) {
  const boundary = /<\/head>\s*<body(?:\s[^>]*)?>/i.exec(html);
  if (boundary) {
    const end = boundary.index + boundary[0].length;
    const document = parse(html.slice(0, end), {
      sourceCodeLocationInfo: true,
    });
    const head = documentHead(document);
    const body = head?.parentNode?.childNodes.find(
      (node) => node.tagName === "body",
    );
    // A boundary in raw script or style text has no matching element locations.
    if (
      head?.sourceCodeLocation?.endTag &&
      body?.sourceCodeLocation?.startTag?.endOffset === end
    )
      return head;
  }
  return documentHead(parse(html));
}
