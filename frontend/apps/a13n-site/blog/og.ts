import { readFile } from "node:fs/promises";
import { initWasm, Resvg, type ResvgRenderOptions } from "@resvg/resvg-wasm";
import {
  day,
  esc,
  messages,
  OG_HEIGHT,
  OG_WIDTH,
  readingTime,
  type Locale,
} from "./identity.ts";
import type { Post } from "./posts.ts";

const PAPER = "#fbfbfd";
const INK = "#111118";
const INDIGO = "#4f46e5";
const ACCENT = "#4338ca";
const MUTED = "#575760";
const RULE = "#dddee6";
// Use the WOFF2 files' internal family names, not Fontsource's CSS aliases.
const DISPLAY = "Space Grotesk Light";
const MONO = "JetBrains Mono";
const TEXT = "Inter";
const CJK = "Noto Sans SC Thin";
const EAST_ASIAN = /[\p{Script=Han}\u3000-\u303f\uff01-\uff60]/u;
const OPEN = /[([{（［｛〈《「『【〔〖〘〚‘“]$/u;
const CLOSE = /^[)\]}）］｝〉》」』】〕〗〙〛’”、。；：！？％，…,.!?;:%]/u;
// Headline particles and short connectives read better with the preceding text.
const ATTACHED_HAN = /^[的前后中内里上下时与和]/u;

// Fontsource splits Noto Sans SC into unicode-range WOFF2 subsets. Load only
// subsets used by the card text, and keep them out of the client bundle.
const CJK_CSS = "@fontsource/noto-sans-sc/500.css";
let subsets: ReturnType<typeof loadSubsets> | undefined;
const subsetBuffers = new Map<string, Promise<Buffer>>();

async function loadSubsets() {
  const url = import.meta.resolve(CJK_CSS);
  const css = await readFile(new URL(url), "utf8");
  return [
    ...css.matchAll(
      /src:\s*url\(([^)]+\.woff2)\)[^;]+;\s*unicode-range:\s*([^;]+);/g,
    ),
  ].map(([, file, ranges]) => ({
    url: new URL(file, url).href,
    ranges: ranges.split(",").map((range) =>
      range
        .trim()
        .slice(2)
        .split("-")
        .map((code) => parseInt(code, 16)),
    ),
  }));
}

async function cjkBuffers(value: string) {
  const codes = new Set(
    [...value]
      .filter((ch) => EAST_ASIAN.test(ch))
      .map((ch) => ch.codePointAt(0)!),
  );
  const files = (await (subsets ??= loadSubsets())).filter(({ ranges }) =>
    ranges.some(([start, end = start]) =>
      [...codes].some((code) => start <= code && code <= end),
    ),
  );
  return Promise.all(
    files.map(({ url }) => {
      let buffer = subsetBuffers.get(url);
      if (!buffer) subsetBuffers.set(url, (buffer = readFile(new URL(url))));
      return buffer;
    }),
  );
}

const asset = (specifier: string) =>
  readFile(new URL(import.meta.resolve(specifier)));

let resources: ReturnType<typeof loadResources> | undefined;
async function loadResources() {
  const [fontBuffers, logo] = await Promise.all([
    Promise.all([
      // This resvg release uses the default instance of a variable face. The
      // static Medium outline matches the site's editorial heading weight.
      asset(
        "@fontsource/space-grotesk/files/space-grotesk-latin-500-normal.woff2",
      ),
      asset(
        "@fontsource/space-grotesk/files/space-grotesk-latin-ext-500-normal.woff2",
      ),
      asset(
        "@fontsource-variable/jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2",
      ),
      asset(
        "@fontsource-variable/jetbrains-mono/files/jetbrains-mono-latin-ext-wght-normal.woff2",
      ),
      asset("@fontsource-variable/inter/files/inter-latin-wght-normal.woff2"),
    ]),
    asset("a13n-ui/brand/logo.svg"),
    initWasm(asset("@resvg/resvg-wasm/index_bg.wasm")),
  ]);
  const font = { fontBuffers, defaultFontFamily: DISPLAY };
  return { font, mark: logo.toString("utf8") };
}

const svg = (body: string, width = OG_WIDTH, height = OG_HEIGHT) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">${body}</svg>`;

interface TextStyle {
  family: string;
  weight: number;
  tracking: number;
}

const headline = { family: DISPLAY, weight: 500, tracking: -0.035 };
const monospace = { family: MONO, weight: 400, tracking: 0 };

function text(
  value: string,
  x: number,
  y: number,
  size: number,
  style: TextStyle,
  color = INK,
) {
  return `<text x="${x}" y="${y}" font-family="${style.family}" font-weight="${style.weight}" font-size="${size}" letter-spacing="${size * style.tracking}" fill="${color}">${esc(value)}</text>`;
}

/** Measure with the same shaping, fonts and tracking used for the final PNG. */
function measure(font: ResvgRenderOptions["font"], style: TextStyle) {
  const widths = new Map<string, number>();
  return (value: string, size: number) => {
    let width = widths.get(value);
    if (width === undefined) {
      const renderer = new Resvg(
        svg(text(value, 10, 125, 100, style), 16384, 200),
        { font },
      );
      const bounds = renderer.innerBBox();
      width = bounds ? (bounds.x + bounds.width - 10) / 100 : 0;
      widths.set(value, width);
      bounds?.free();
      renderer.free();
    }
    return width * size;
  };
}

const wordsZh = new Intl.Segmenter("zh-CN", { granularity: "word" });

/** Keep Latin words, punctuation, and trailing particles together. Prefer Chinese word boundaries. */
export function wrapCjk(
  value: string,
  width: number,
  widthOf: (line: string) => number,
) {
  const chars = [...value];
  const preferred = new Set(
    [...wordsZh.segment(value)].map(({ index }) => index),
  );
  const breaks = [0];
  for (let i = 1; i < chars.length; i++) {
    const before = chars[i - 1];
    const after = chars[i];
    if (
      after === " " ||
      !(before === " " || EAST_ASIAN.test(before) || EAST_ASIAN.test(after))
    )
      continue;
    if (
      !OPEN.test(chars[i - (before === " " ? 2 : 1)] ?? "") &&
      !CLOSE.test(after) &&
      !ATTACHED_HAN.test(after)
    )
      breaks.push(i);
  }
  breaks.push(chars.length);
  const text = (from: number, to: number) =>
    chars.slice(from, to).join("").trim();
  const natural = (point: number) =>
    preferred.has(chars.slice(0, point).join("").length);
  const lines: Array<[number, number]> = [];
  let position = 0;
  while (position < breaks.length - 1) {
    const start = breaks[position];
    let end = position + 1;
    while (
      end < breaks.length - 1 &&
      widthOf(text(start, breaks[end + 1])) <= width
    )
      end++;
    const limit = breaks[end];
    // Prefer a whole word if it costs no more than one character of space.
    if (
      end < breaks.length - 1 &&
      end > position + 1 &&
      !natural(limit) &&
      limit - breaks[end - 1] <= 1 &&
      natural(breaks[end - 1])
    )
      end--;
    lines.push([start, breaks[end]]);
    position = end;
  }
  const last = lines.length - 1;
  if (last > 0) {
    const [start, prior] = lines[last - 1];
    const [, end] = lines[last];
    const upperWidth = widthOf(text(start, prior));
    const lowerWidth = widthOf(text(prior, end));
    if (lowerWidth < upperWidth * 0.65) {
      const penalty = (point: number) => {
        const trailing = chars[point - (chars[point - 1] === " " ? 2 : 1)];
        // Prefer ending a phrase with its particle to breaking a word for balance.
        return (
          (natural(point) ? 0 : width * 0.25) -
          (ATTACHED_HAN.test(trailing) ? width * 0.2 : 0)
        );
      };
      let score = upperWidth - lowerWidth + penalty(prior);
      for (const point of breaks.filter(
        (point) => start < point && point < prior,
      )) {
        const upper = widthOf(text(start, point));
        const lower = widthOf(text(point, end));
        const gap = Math.abs(upper - lower) + penalty(point);
        if (lower <= width && gap < score) {
          score = gap;
          lines.splice(last - 1, 2, [start, point], [point, end]);
        }
      }
    }
  }
  return lines.map(([start, end]) => text(start, end));
}

/** Wrap and shrink within the type scale; cap extreme input with an ellipsis. */
function fit(
  value: string,
  width: number,
  largest: number,
  smallest: number,
  maxLines: number,
  widthOf: ReturnType<typeof measure>,
) {
  const normalized = value.trim().replace(/\s+/gu, " ");
  const cjk = EAST_ASIAN.test(normalized);
  const words = normalized.split(" ");
  function wrap(size: number) {
    if (cjk) return wrapCjk(normalized, width, (line) => widthOf(line, size));
    const lines: string[] = [];
    let line = "";
    for (const word of words) {
      const candidate = line ? `${line} ${word}` : word;
      if (line && widthOf(candidate, size) > width) {
        lines.push(line);
        line = word;
      } else line = candidate;
    }
    return [...lines, line];
  }
  for (let size = largest; size >= smallest; size -= 2) {
    const lines = wrap(size);
    if (
      lines.length <= maxLines &&
      lines.every((line) => widthOf(line, size) <= width)
    ) {
      const last = lines.length - 1;
      const prior = lines[last - 1];
      // Move a word down when the last line would otherwise be a short widow.
      const split = prior?.lastIndexOf(" ") ?? -1;
      if (
        !cjk &&
        split > 0 &&
        widthOf(lines[last], size) < widthOf(prior, size) * 0.65
      ) {
        const upper = prior.slice(0, split);
        const lower = `${prior.slice(split + 1)} ${lines[last]}`;
        const uneven = Math.abs(
          widthOf(prior, size) - widthOf(lines[last], size),
        );
        if (
          widthOf(lower, size) <= width &&
          Math.abs(widthOf(upper, size) - widthOf(lower, size)) < uneven
        ) {
          lines.splice(last - 1, 2, upper, lower);
        }
      }
      return { lines, size };
    }
  }
  const wrapped = wrap(smallest);
  const lines = wrapped.slice(0, maxLines).map((line, index) => {
    const more = index === maxLines - 1 && wrapped.length > maxLines;
    if (!more && widthOf(line, smallest) <= width) return line;
    const glyphs = [...line];
    while (widthOf(`${glyphs.join("")}…`, smallest) > width) glyphs.pop();
    return `${glyphs.join("").trimEnd()}…`;
  });
  return { lines, size: smallest };
}

/** Carry the plate.css drawing kit into standalone SVG, without browser CSS or OS fonts. */
const coverStyle = `<style>
  .pf { fill:none; stroke:#c4c4cb; stroke-width:1.5 }
  .pl { fill:none; stroke:#0b0b0c; stroke-width:2 }
  .pa { fill:none; stroke:${INDIGO}; stroke-width:3; stroke-linecap:round }
  .thick { stroke-width:4 }
  .thin { stroke-width:1.75 }
  .dash { stroke-dasharray:3 4; stroke-linecap:butt }
  .fa { fill:${INDIGO} }
  .fi { fill:#0b0b0c }
  .ff { fill:#0b0b0c; fill-opacity:0.075 }
  .band { fill:${INDIGO}; fill-opacity:0.07 }
  .pt { font-family:'${MONO}'; font-weight:500; font-size:20px; fill:#6b6b74 }
  .pt.ink { fill:#2b2b30 }
  .pt.acc { fill:${INDIGO} }
  .benchmark-cover .cover-detailed { display:none }
</style>`;

function placeSvg(
  source: string,
  x: number,
  y: number,
  width: number,
  height: number,
) {
  return source
    .trim()
    .replace(/^<\?xml[^>]*>\s*/, "")
    .replace(
      /<svg\b([^>]*)>/,
      (_tag, attrs: string) =>
        `<svg x="${x}" y="${y}" width="${width}" height="${height}"${attrs.replace(/\s(?:x|y|width|height)=(?:"[^"]*"|'[^']*')/g, "")}>`,
    );
}

function coverPlate(cover: string) {
  // Benchmark plates choose their authored compact layout at this width. Resolve their
  // inline font shorthand: resvg understands the individual properties, not var() or font:.
  const families = { display: DISPLAY, mono: MONO, text: TEXT };
  const drawing = cover.replace(
    /font:\s*(\d+)\s+([\d.]+px)\s+var\(--(display|mono|text)\)/g,
    (_, weight: string, size: string, family: keyof typeof families) =>
      `font-weight:${weight};font-size:${size};font-family:'${families[family]}'`,
  );
  return `${coverStyle}
    <rect x="606" y="139" width="530" height="344" fill="#f4f4fa" stroke="${RULE}" />
    ${placeSvg(drawing, 617, 151, 508, 320)}`;
}

interface Card {
  section: "BLOG" | "PROJECT";
  locale?: Locale;
  title: string;
  footer: string;
  cover?: string | null;
}

async function renderCard({
  section,
  title,
  footer,
  cover,
  locale = "en",
}: Card) {
  const { font: base, mark } = await (resources ??= loadResources());
  const chinese = locale === "zh-CN";
  const font = chinese
    ? {
        ...base,
        fontBuffers: [
          ...base.fontBuffers,
          ...(await cjkBuffers(title + footer + messages[locale].title)),
        ],
      }
    : base;
  const titleStyle = chinese
    ? { ...headline, family: `'${DISPLAY}', '${CJK}'`, tracking: -0.012 }
    : headline;
  const footerStyle = chinese
    ? { ...monospace, family: `'${MONO}', '${CJK}'` }
    : monospace;
  const home = section === "PROJECT";
  const width = cover ? 532 : home ? 775 : 1040;
  const { lines, size } = fit(
    title,
    width - 8,
    cover ? 60 : home ? 86 : 94,
    cover ? 42 : 54,
    home ? 2 : 3,
    measure(font, titleStyle),
  );
  const lineHeight = size * (chinese ? 1.17 : 1.07);
  const firstBaseline =
    317 + size * 0.32 - (lineHeight * (lines.length - 1)) / 2;
  const {
    lines: [footerLine],
    size: footerSize,
  } = fit(footer, chinese ? 795 : 805, 22, 16, 1, measure(font, footerStyle));

  const source = svg(`
    <rect width="1200" height="630" fill="${PAPER}" />
    <defs><pattern id="og-grid" width="32" height="32" patternUnits="userSpaceOnUse">
      <path d="M0 0h32M0 0v32" fill="none" stroke="#e9e9f3" />
    </pattern></defs>
    <rect x="32.5" y="32.5" width="1135" height="565" fill="none" stroke="${RULE}" />
    <rect x="864" y="33" width="303" height="564" fill="url(#og-grid)" />
    <path d="M32.5 111.5H1167.5 M32.5 519.5H1167.5" fill="none" stroke="${RULE}" />
    <path d="M32.5 45V32.5H45 M1155 32.5H1167.5V45 M32.5 585V597.5H45 M1155 597.5H1167.5V585" fill="none" stroke="#a5a4c1" />
    ${placeSvg(mark, 62, 49, 47, 47)}
    ${text("a13n", 119, 85, 33, headline)}
    <path d="M213.5 59V87" stroke="${RULE}" />
    ${text(chinese ? messages[locale].title : section, 235, 80, 19, footerStyle, ACCENT)}
    <path d="M64 159h39" stroke="${INDIGO}" stroke-width="3" />
    ${lines.map((line, index) => text(line, 61, firstBaseline + lineHeight * index, size, titleStyle)).join("")}
    ${cover ? coverPlate(cover) : home ? placeSvg(mark, 839, 187, 256, 256) : ""}
    ${text(footerLine, 64, 567, footerSize, footerStyle, MUTED)}
    ${text(home ? "a13n.dev" : chinese ? "a13n.dev/blog/zh-CN" : "a13n.dev/blog", home ? 1030 : chinese ? 885 : 964, 567, 22, monospace, ACCENT)}
  `);
  const renderer = new Resvg(source, { font });
  try {
    const image = renderer.render();
    try {
      return image.asPng();
    } finally {
      image.free();
    }
  } finally {
    renderer.free();
  }
}

export function postOg(post: Post) {
  const authors = post.authors.map((author) =>
    typeof author === "string" ? author : author.name,
  );
  return renderCard({
    section: "BLOG",
    locale: post.locale,
    title: post.title,
    footer: `${day(post.date, post.locale)} · ${readingTime(post.minutes, post.locale)} · ${authors.join(", ")}`,
    cover: post.cover,
  });
}

export function blogOg(locale: Locale = "en") {
  const m = messages[locale];
  return renderCard({
    section: "BLOG",
    locale,
    title: `${m.tagline}${locale === "en" ? "." : ""}`,
    footer: m.ogFooter,
  });
}

export function homeOg() {
  return renderCard({
    section: "PROJECT",
    title: "Open-source managed AI agents",
    footer: "Agent Foundation",
  });
}
