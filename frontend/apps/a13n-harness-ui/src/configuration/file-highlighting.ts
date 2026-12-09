import {
  Decoration,
  EditorView,
  ViewPlugin,
  type DecorationSet,
  type ViewUpdate,
} from "@codemirror/view";
import { StateEffect } from "@codemirror/state";
import { codeTokenRoles, codeTokenVariables } from "a13n-ui/code-theme";
import { fileLanguage } from "./file-language";
import { highlightService } from "./highlight-service";

const painted = StateEffect.define<DecorationSet>();
const syntaxTheme = EditorView.baseTheme(
  Object.fromEntries(
    codeTokenRoles.map((role) => [
      `.syntax-${role}`,
      {
        color: `var(--syntax-${role}, ${codeTokenVariables[`--syntax-${role}`]})`,
      },
    ]),
  ),
);

// CodeMirror owns file editing and selection. The shared worker only paints text.
export function fileHighlighting(path: string) {
  return [
    syntaxTheme,
    ViewPlugin.fromClass(
      class {
        decorations = Decoration.none;
        cancel?: () => void;
        timer?: ReturnType<typeof setTimeout>;
        constructor(readonly view: EditorView) {
          this.highlight();
        }
        highlight() {
          const doc = this.view.state.doc;
          const language = fileLanguage(path, doc.line(1).text);
          if (!language || typeof Worker === "undefined") return;
          this.cancel = highlightService.request(
            { language, code: doc.toString(), priority: 3 },
            (tokens) => {
              if (this.view.state.doc !== doc) return;
              const marks = tokens.map(([from, to, role]) =>
                Decoration.mark({
                  class: `syntax-${codeTokenRoles[role]}`,
                }).range(from, to),
              );
              this.view.dispatch({
                effects: painted.of(Decoration.set(marks)),
              });
            },
          );
        }
        update(update: ViewUpdate) {
          if (update.docChanged) {
            this.decorations = Decoration.none;
            this.destroy();
            this.timer = setTimeout(() => this.highlight(), 90);
          }
          for (const tr of update.transactions)
            for (const effect of tr.effects)
              if (effect.is(painted)) this.decorations = effect.value;
        }
        destroy() {
          clearTimeout(this.timer);
          this.cancel?.();
        }
      },
      { decorations: (view) => view.decorations },
    ),
  ];
}
