import type { Extension as FromMarkdownExtension } from "mdast-util-from-markdown";
import type { Code, State, Tokenizer } from "micromark-util-types";
import type { Processor } from "unified";
import type {} from "remark-parse";
import type {} from "mdast-util-math";

// Recognize LaTeX in the text tokenizer so Markdown cannot split the formula
// into markup. Rejected candidates fall through to CommonMark's escapes.
declare module "micromark-util-types" {
  interface TokenTypeMap {
    latexMath: "latexMath";
    latexMathData: "latexMathData";
    latexMathLineEnding: "latexMathLineEnding";
  }
}

function lineEnding(code: Code) {
  return code === -5 || code === -4 || code === -3;
}

function pathCharacter(code: Code) {
  return code !== null && /[A-Za-z0-9_/\\-]/.test(String.fromCharCode(code));
}

const endOfLine: Tokenizer = function (effects, ok, nok) {
  return space;

  function space(code: Code): State | undefined {
    if (code === 32 || code === -2 || code === -1) {
      effects.enter("lineSuffix");
      effects.consume(code);
      effects.exit("lineSuffix");
      return space;
    }
    return code === null || lineEnding(code) ? ok(code) : nok(code);
  }
};

const pathExtension: Tokenizer = function (effects, ok, nok) {
  return dot;

  function dot(code: Code): State | undefined {
    if (code !== 46) return nok(code);
    effects.enter("data");
    effects.consume(code);
    effects.exit("data");
    return (next) => (pathCharacter(next) ? ok(next) : nok(next));
  }
};

const tokenize: Tokenizer = function (effects, ok, nok) {
  const context = this;
  const { events, previous } = context;
  const atLineStart =
    previous === null ||
    lineEnding(previous) ||
    events.at(-1)?.[1].type === "linePrefix";
  let math: ReturnType<typeof effects.enter>;
  let closing: Code;
  return start;

  function start(code: Code): State | undefined {
    math = effects.enter("latexMath");
    effects.enter("latexMathData");
    effects.consume(code);
    return opening;
  }

  function opening(code: Code): State | undefined {
    const display = code === 91;
    if (display) {
      if (!atLineStart) return nok(code);
    } else if (code !== 40 || previous === 46 || pathCharacter(previous)) {
      return nok(code);
    }
    // Image alt text stays literal, and link labels can contain inline but
    // not display math. A tentative link opener can also be prose like [0, 1).
    if (
      events.some(
        ([, token]) =>
          (token.type === "labelImage" ||
            (display && token.type === "labelLink")) &&
          !token._balanced,
      )
    ) {
      return nok(code);
    }
    closing = display ? 93 : 41;
    effects.consume(code);
    return body;
  }

  function body(code: Code): State | undefined {
    if (code === null) return nok(code);
    if (lineEnding(code)) {
      effects.exit("latexMathData");
      effects.enter("latexMathLineEnding");
      effects.consume(code);
      effects.exit("latexMathLineEnding");
      effects.enter("latexMathData");
      return body;
    }
    effects.consume(code);
    return code === 92 ? escape : body;
  }

  function escape(code: Code): State | undefined {
    if (code === closing) {
      effects.consume(code);
      effects.exit("latexMathData");
      effects.exit("latexMath");
      if (closing === 93) {
        // An unpadded numeric bracket such as \[1\] is a literal label.
        if (/^\d+$/.test(context.sliceSerialize(math).slice(2, -2))) return nok;
        return effects.check({ tokenize: endOfLine }, ok, nok);
      }
      return inlineEnd;
    }
    // A doubled backslash belongs to TeX (for example a matrix row break),
    // not to a closing delimiter starting at its second character.
    if (code === 92) {
      effects.consume(code);
      return body;
    }
    return body(code);
  }

  function inlineEnd(code: Code): State | undefined {
    if (pathCharacter(code)) return nok(code);
    return code === 46
      ? effects.check({ tokenize: pathExtension }, nok, ok)(code)
      : ok(code);
  }
};

const fromMarkdown: FromMarkdownExtension = {
  enter: {
    latexMath(token) {
      const source = this.sliceSerialize(token);
      const value = source.slice(2, -2).trim();
      this.enter(
        {
          type: "inlineMath",
          value,
          data: {
            hName: "code",
            hProperties: {
              className: [
                "language-math",
                source.startsWith("\\[") ? "math-display" : "math-inline",
              ],
            },
            hChildren: [{ type: "text", value }],
          },
        },
        token,
      );
    },
  },
  exit: {
    latexMath(token) {
      this.exit(token);
    },
  },
};

export function remarkLatex(this: Processor) {
  const data = this.data();
  (data.micromarkExtensions ??= []).push({
    text: { 92: { name: "latexMath", tokenize } },
  });
  (data.fromMarkdownExtensions ??= []).push(fromMarkdown);
}
