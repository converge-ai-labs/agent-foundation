import { parse } from "parse5";

function documentHead(document) {
  return document.childNodes
    .find((node) => node.tagName === "html")
    ?.childNodes.find((node) => node.tagName === "head");
}

export function parseHead(html) {
  const boundary = /(<\/head>\s*)(<body(?:\s[^>]*)?>)/i.exec(html);
  if (boundary) {
    const end = boundary.index + boundary[0].length;
    const head = documentHead(
      parse(html.slice(0, end), { sourceCodeLocationInfo: true }),
    );
    const body = head?.parentNode.childNodes.find(
      (node) => node.tagName === "body",
    );
    const bodyStart = body?.sourceCodeLocation?.startTag;
    // A match in raw text or a truncated body attribute isn't an HTML boundary.
    if (
      head?.sourceCodeLocation?.endTag?.startOffset === boundary.index &&
      bodyStart?.startOffset === boundary.index + boundary[1].length &&
      bodyStart.endOffset === end
    ) {
      return head;
    }
  }
  return documentHead(parse(html));
}
