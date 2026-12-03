import { createHighlighterCore } from "shiki/core";
import { createJavaScriptRegexEngine } from "shiki/engine/javascript";
import { bundledLanguages } from "shiki/langs";
import { codeThemes, codeTokenColors } from "a13n-ui/code-theme";
import type {
  HighlightMessage,
  HighlightReply,
  TokenRange,
} from "./highlight-service";

let core: ReturnType<typeof createHighlighterCore> | undefined;
const loaded = new Map<string, Promise<void>>();
// Both themes use the same scope rules, so tokenize once; CSS resolves the
// role into the active palette. A second pass can time out at different spans.
const roles = new Map(
  codeTokenColors.map(([light], role) => [light.toLowerCase(), role]),
);

async function highlight({
  id,
  code,
  language,
}: HighlightMessage): Promise<HighlightReply> {
  const load = Object.hasOwn(bundledLanguages, language)
    ? bundledLanguages[language as keyof typeof bundledLanguages]
    : undefined;
  if (!load) return { id, tokens: [] };
  try {
    core ??= createHighlighterCore({
      engine: createJavaScriptRegexEngine({ forgiving: true }),
      themes: [codeThemes.light],
      langs: [],
    }).catch((error: unknown) => {
      core = undefined;
      throw error;
    });
    const highlighter = await core;
    let languageReady = loaded.get(language);
    if (!languageReady) {
      languageReady = load()
        .then((grammar) => highlighter.loadLanguage(grammar))
        .catch((error: unknown) => {
          loaded.delete(language);
          throw error;
        });
      loaded.set(language, languageReady);
    }
    await languageReady;
    const tokens: TokenRange[] = [];
    for (const line of highlighter.codeToTokensBase(code, {
      lang: language,
      theme: codeThemes.light.name,
      tokenizeMaxLineLength: 2_000,
      tokenizeTimeLimit: 200,
    }))
      for (const token of line) {
        const role = roles.get(token.color?.toLowerCase() ?? "");
        if (role != null && token.content.length)
          tokens.push([
            token.offset,
            token.offset + token.content.length,
            role,
          ]);
      }
    return { id, tokens };
  } catch {
    return { id, tokens: [], failed: true };
  }
}

self.onmessage = ({ data }: MessageEvent<HighlightMessage>) => {
  void highlight(data).then((reply) => self.postMessage(reply));
};
