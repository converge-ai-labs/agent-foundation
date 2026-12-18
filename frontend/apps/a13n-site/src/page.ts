import { brandIcon } from "./brands";
import { STACK } from "./content";
import { $, $$, cssVar, fontsReady } from "./dom";
import { landingUi } from "./landing-ui";
import { Build } from "./scene/build";
import { Call } from "./scene/call";
import { Run } from "./scene/run";
import { Stage } from "./scene/stage";

const COPIED_FOR = 1600; // ms

/** The providers, a row of brand icons per kind; names show on hover. */
function renderStack() {
  const { copy } = landingUi();
  $("#stack").innerHTML = STACK.map(
    ({ brands, more }, index) =>
      `<div class="row" data-in><h3>${copy.stack[index]}</h3><ul class="logos">` +
      brands
        .map(
          (name, i) =>
            `<li class="logo" style="--i:${i}" data-name="${name}"><img src="${brandIcon(name)}" alt="${name}" loading="lazy" decoding="async" referrerpolicy="no-referrer" /></li>`,
        )
        .join("") +
      (more
        ? `<li class="more" style="--i:${brands.length}">${copy.stack[4]}</li>`
        : "") +
      `</ul></div>`,
  ).join("");
}

/** Brand icons named in the markup with data-brand. */
function mountBrandIcons() {
  for (const img of $$<HTMLImageElement>("img[data-brand]"))
    img.src = brandIcon(img.dataset.brand ?? "");
}

/** Statements rise word by word; their gray continuation keeps its color. */
function splitWords() {
  const { locale } = landingUi();
  // Chinese and Japanese text does not use spaces between words. Keep adjacent
  // punctuation with its word so an animation span cannot orphan it on a line.
  const segmenter =
    locale === "zh-CN" || locale === "ja"
      ? new Intl.Segmenter(locale, { granularity: "word" })
      : undefined;
  for (const el of $$("[data-words]")) {
    if (segmenter)
      el.setAttribute(
        "aria-label",
        el.textContent!.trim().replace(/\s+/g, " "),
      );
    let i = 0;
    for (const node of [...el.childNodes]) {
      const text = node.textContent ?? "";
      const segments = segmenter
        ? [...segmenter.segment(text)].reduce<string[]>((parts, part) => {
            if (
              parts.length &&
              /^(?:\p{Pe}|[、。！？：；])/u.test(part.segment)
            )
              parts[parts.length - 1] += part.segment;
            else parts.push(part.segment);
            return parts;
          }, [])
        : text.split(/(\s+)/);
      const fragment = document.createDocumentFragment();
      for (const word of segments) {
        if (!word.trim()) fragment.append(word);
        else {
          const span = document.createElement("span");
          span.className = node.nodeType === Node.TEXT_NODE ? "w" : "w dim";
          span.style.setProperty("--i", String(i++));
          span.textContent = word;
          fragment.append(span);
        }
      }
      node.replaceWith(fragment);
    }
  }
}

/**
 * Reveals come in as they scroll into view, in order within each section.
 * Statements marked data-scroll follow the scene instead.
 */
function observeReveals() {
  for (const section of $$("main > section"))
    $$("[data-reveal]", section).forEach((el, k) =>
      el.style.setProperty("--d", `${120 + k * 90}ms`),
    );
  const io = new IntersectionObserver(
    (entries) => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        e.target.classList.add("in");
        io.unobserve(e.target);
      }
    },
    { rootMargin: "0px 0px -10% 0px" },
  );
  for (const el of $$(
    "[data-reveal], [data-words]:not([data-scroll]), [data-in]",
  ))
    io.observe(el);
}

function bindCopyButtons() {
  const { copy } = landingUi();
  for (const button of $$<HTMLButtonElement>(".copy")) {
    const say = $(".copy-say", button);
    let timer = 0;
    say.textContent = copy.copy;
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(button.dataset.copy ?? "");
      } catch {
        return;
      }
      say.textContent = copy.copied;
      button.classList.add("done");
      clearTimeout(timer);
      timer = window.setTimeout(() => {
        say.textContent = copy.copy;
        button.classList.remove("done");
      }, COPIED_FOR);
    });
  }
}

/**
 * Everything below the hero: the Service scene, the providers, and the end.
 * It loads after the hero is on screen.
 */
export class Page {
  private constructor(
    private readonly stage: Stage,
    private readonly call: Call,
    private readonly run: Run,
  ) {}

  static async mount() {
    const mono = cssVar("--mono");
    // the canvases measure and draw with the text and code faces
    await fontsReady(`400 16px ${cssVar("--text")}`, `400 16px ${mono}`);
    mountBrandIcons();
    renderStack();
    splitWords();
    bindCopyButtons();
    const build = new Build();
    const run = new Run(mono);
    const call = new Call();
    const stage = new Stage(build, call, run);
    observeReveals();
    return new Page(stage, call, run);
  }

  /** Whether the scene has turned the page to night. */
  get dark() {
    return this.stage.dark;
  }

  layout() {
    this.run.layout();
    this.call.size();
    this.stage.layout();
  }

  tick(now: number, dt: number) {
    this.stage.tick(now, dt);
    this.call.tick(now);
    this.run.tick(now);
  }
}
