// @vitest-environment node
import { expect, it } from "vitest";
import { readFileSync, readdirSync } from "node:fs";
import ts from "typescript";
import en from "./locales/en.json";
import { supportedLanguages } from "./locales";
import { i18n } from "./index";

function catalogErrors(catalogs: Record<string, Record<string, string>>) {
  const errors: string[] = [];
  const logical = (key: string) =>
    key.replace(/_(zero|one|two|few|many|other)$/, "");
  const placeholders = (value: string) =>
    [...value.matchAll(/{{\s*([^},]+)(?:,[^}]+)?}}/g)]
      .map((m) => m[1].trim())
      .sort();
  const source = catalogs.en;
  const sourceKeys = new Set(Object.keys(source).map(logical));
  for (const [locale, catalog] of Object.entries(catalogs)) {
    const categories = new Intl.PluralRules(locale).resolvedOptions()
      .pluralCategories;
    for (const key of sourceKeys) {
      const plural = `${key}_other` in source;
      for (const suffix of plural ? categories.map((c) => `_${c}`) : [""]) {
        const entry = key + suffix;
        const value = catalog[entry];
        const reference = source[plural ? `${key}_other` : key];
        if (!value?.trim()) errors.push(`${locale}: missing or empty ${entry}`);
        else if (
          JSON.stringify(placeholders(value)) !==
          JSON.stringify(placeholders(reference))
        )
          errors.push(`${locale}: placeholders differ for ${entry}`);
      }
    }
    for (const key of Object.keys(catalog))
      if (!sourceKeys.has(logical(key)))
        errors.push(`${locale}: unknown ${key}`);
  }
  return errors;
}

it("validates localized catalogs with locale-specific plurals and interpolation", () => {
  const catalogs = import.meta.glob<Record<string, string>>(
    "./locales/*.json",
    {
      eager: true,
      import: "default",
    },
  );
  expect(Object.keys(catalogs).sort()).toEqual(
    supportedLanguages.map((locale) => `./locales/${locale}.json`).sort(),
  );
  expect(
    catalogErrors(
      Object.fromEntries(
        supportedLanguages.map((locale) => [
          locale,
          catalogs[`./locales/${locale}.json`],
        ]),
      ),
    ),
  ).toEqual([]);
  for (const key of Object.keys(en)) expect(i18n.exists(key), key).toBe(true);
}, 15_000);

// Scan all production TypeScript sources, rather than a curated surface list.
function sourceFiles(directory: URL, prefix = ""): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = `${prefix}${entry.name}`;
    if (entry.isDirectory())
      return sourceFiles(new URL(`${entry.name}/`, directory), `${path}/`);
    return /\.tsx?$/.test(path) && !/\.(test|spec|d)\.tsx?$/.test(path)
      ? [path]
      : [];
  });
}
const surfaces = sourceFiles(new URL("../", import.meta.url));
const surfaceText = new Map<string, string>();
const parsedSurfaces = new Map<string, ts.SourceFile>();
function readSurface(path: string): string {
  let text = surfaceText.get(path);
  if (text === undefined) {
    text = readFileSync(new URL(`../${path}`, import.meta.url), "utf8");
    surfaceText.set(path, text);
  }
  return text;
}
function sourceAst(path: string, source?: string): ts.SourceFile {
  if (source !== undefined)
    return ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true);
  let ast = parsedSurfaces.get(path);
  if (!ast) {
    ast = ts.createSourceFile(
      path,
      readSurface(path),
      ts.ScriptTarget.Latest,
      true,
    );
    parsedSurfaces.set(path, ast);
  }
  return ast;
}
// Exceptions are protocol names, product brands, code languages, or example paths,
// scoped to their source file so unrelated application copy is still detected.
const untranslatedExceptions: Record<string, string[]> = {
  "app.tsx": ["Harness"],
  "configuration/appearance.tsx": [
    'const greeting = "Hello, 世界";',
    'echo "Hello, 世界"',
  ],
  "configuration/device-fields.tsx": ["/api/devices/", "/connect"],
  "configuration/envd.tsx": ["envd"],
  "configuration/envd-fields.tsx": ["envd"],
  "configuration/update-notices.tsx": ["a13n-harness-ui update"],
  "i18n/language.tsx": ["English"],
  "shell/debug.tsx": ["undefined"],
  "configuration/project-folders.tsx": ["/path/to/project"],
  "conversations/markdown-block.tsx": ["mermaid", "text"],
  "mcp-apps/app-card.tsx": ["- MCP App"],
  "setup/subscriptions.tsx": ["Codex", "Grok"],
  "shell/startup.tsx": ["Harness"],
  "shell/workbench.tsx": ["Harness UI -", "Harness", "Harness UI"],
  "usage/page.tsx": ["USD -"],
};
const displayAttributes = new Set([
  "title",
  "label",
  "description",
  "placeholder",
  "aria-label",
  "closeLabel",
  "text",
]);
function untranslatedJSX(path: string, source?: string): string[] {
  const ast = sourceAst(path, source);
  const errors: string[] = [];
  function check(value: string, node: ts.Node) {
    const text = value.trim().replace(/\s+/g, " ");
    if (
      /[a-zA-Z]{3}/.test(text) &&
      !/^[A-Z]+$/.test(text) &&
      !untranslatedExceptions[path]?.includes(text)
    )
      errors.push(
        `${path}:${ast.getLineAndCharacterOfPosition(node.getStart()).line + 1}: ${text}`,
      );
  }
  // Resolve only unambiguous local constants; imported and runtime data remain opaque.
  const constants = new Map<string, ts.Expression | null>();
  function collect(node: ts.Node) {
    if (
      ts.isVariableDeclaration(node) &&
      ts.isIdentifier(node.name) &&
      node.initializer &&
      ts.isVariableDeclarationList(node.parent) &&
      node.parent.flags & ts.NodeFlags.Const
    ) {
      const name = node.name.text;
      constants.set(name, constants.has(name) ? null : node.initializer);
    }
    ts.forEachChild(node, collect);
  }
  collect(ast);
  const resolving = new Set<string>();
  function expression(node: ts.Expression) {
    if (ts.isIdentifier(node)) {
      const value = constants.get(node.text);
      if (value && !resolving.has(node.text)) {
        resolving.add(node.text);
        expression(value);
        resolving.delete(node.text);
      }
    } else if (
      ts.isElementAccessExpression(node) &&
      ts.isIdentifier(node.expression)
    ) {
      const value = constants.get(node.expression.text);
      if (value && ts.isObjectLiteralExpression(value))
        for (const property of value.properties)
          if (ts.isPropertyAssignment(property))
            expression(property.initializer);
    } else if (ts.isTemplateExpression(node)) {
      check(
        node.head.text +
          node.templateSpans.map((span) => span.literal.text).join(" "),
        node,
      );
    } else if (
      ts.isStringLiteral(node) ||
      ts.isNoSubstitutionTemplateLiteral(node)
    )
      check(node.text, node);
    else if (ts.isConditionalExpression(node)) {
      expression(node.whenTrue);
      expression(node.whenFalse);
    } else if (
      ts.isBinaryExpression(node) &&
      [
        ts.SyntaxKind.BarBarToken,
        ts.SyntaxKind.QuestionQuestionToken,
        ts.SyntaxKind.AmpersandAmpersandToken,
      ].includes(node.operatorToken.kind)
    )
      expression(node.right);
    else if (ts.isParenthesizedExpression(node)) expression(node.expression);
  }
  function choiceOptions(node: ts.Expression) {
    if (ts.isIdentifier(node)) {
      const value = constants.get(node.text);
      if (value && ts.isArrayLiteralExpression(value)) choiceOptions(value);
    } else if (ts.isArrayLiteralExpression(node)) {
      for (const option of node.elements) {
        if (!ts.isObjectLiteralExpression(option)) continue;
        for (const property of option.properties)
          if (
            ts.isPropertyAssignment(property) &&
            property.name.getText(ast) === "label"
          )
            expression(property.initializer);
      }
    }
  }
  function toastProperties(object: ts.ObjectLiteralExpression) {
    for (const property of object.properties) {
      if (!ts.isPropertyAssignment(property)) continue;
      const name = property.name.getText(ast).replace(/^['\"]|['\"]$/g, "");
      if (["title", "description", "children", "aria-label"].includes(name))
        expression(property.initializer);
      if (
        name === "actionProps" &&
        ts.isObjectLiteralExpression(property.initializer)
      )
        toastProperties(property.initializer);
    }
  }
  function visit(node: ts.Node) {
    if (
      ts.isCallExpression(node) &&
      ts.isPropertyAccessExpression(node.expression) &&
      node.expression.name.text === "add" &&
      /(?:toast|manager)$/.test(node.expression.expression.getText(ast)) &&
      node.arguments[0] &&
      ts.isObjectLiteralExpression(node.arguments[0])
    )
      toastProperties(node.arguments[0]);
    if (
      ts.isJsxAttribute(node) &&
      node.name.getText(ast) === "options" &&
      ts.isJsxAttributes(node.parent) &&
      (ts.isJsxOpeningElement(node.parent.parent) ||
        ts.isJsxSelfClosingElement(node.parent.parent)) &&
      node.parent.parent.tagName.getText(ast) === "ChoiceField" &&
      node.initializer &&
      ts.isJsxExpression(node.initializer) &&
      node.initializer.expression
    )
      choiceOptions(node.initializer.expression);
    if (ts.isJsxText(node)) check(node.text, node);
    if (
      ts.isJsxAttribute(node) &&
      displayAttributes.has(node.name.getText(ast)) &&
      node.initializer &&
      ts.isStringLiteral(node.initializer)
    )
      check(node.initializer.text, node);
    if (
      ts.isJsxExpression(node) &&
      node.expression &&
      (!ts.isJsxAttribute(node.parent) ||
        displayAttributes.has(node.parent.name.getText(ast)))
    )
      expression(node.expression);
    ts.forEachChild(node, visit);
  }
  visit(ast);
  return errors;
}
it("detects untranslated JSX text, attributes, and value branches across production sources", () => {
  expect(
    surfaces
      .filter((path) => {
        if (path.endsWith(".tsx")) return true;
        const text = readSurface(path);
        return text.includes(".add(") && /toast|manager/.test(text);
      })
      .flatMap((path) => untranslatedJSX(path)),
  ).toEqual([]);
});

it("keeps literal translation calls in the catalogs", () => {
  const missing: string[] = [];
  for (const path of surfaces) {
    const text = readSurface(path);
    if (!/\bt\(|\.t\(|VoiceMessage/.test(text)) continue;
    const ast = sourceAst(path);
    function checkKey(node: ts.Expression) {
      if (ts.isStringLiteral(node)) {
        const key = node.text;
        if (!(key in en) && !(`${key}_other` in en))
          missing.push(
            `${path}:${ast.getLineAndCharacterOfPosition(node.getStart()).line + 1}: ${key}`,
          );
      } else if (ts.isConditionalExpression(node)) {
        checkKey(node.whenTrue);
        checkKey(node.whenFalse);
      } else if (ts.isParenthesizedExpression(node)) {
        checkKey(node.expression);
      }
    }
    function visit(node: ts.Node) {
      if (
        ts.isCallExpression(node) &&
        ((ts.isIdentifier(node.expression) && node.expression.text === "t") ||
          (ts.isPropertyAccessExpression(node.expression) &&
            node.expression.name.text === "t")) &&
        node.arguments[0]
      )
        checkKey(node.arguments[0]);
      if (
        path === "voice-session.ts" &&
        ts.isNewExpression(node) &&
        ts.isIdentifier(node.expression) &&
        node.expression.text === "VoiceMessage" &&
        node.arguments?.[0]
      )
        checkKey(node.arguments[0]);
      ts.forEachChild(node, visit);
    }
    visit(ast);
  }
  expect(missing).toEqual([]);
});

// Expand template keys whose substitutions come from a local literal array's find().
// Other dynamic expressions need their own source-specific checks or runtime tests.
function missingFiniteTemplateKeys(path: string, source?: string): string[] {
  const ast = sourceAst(path, source);
  const arrays = new Map<string, string[]>();
  const missing: string[] = [];
  function collect(node: ts.Node) {
    if (
      ts.isVariableDeclaration(node) &&
      ts.isIdentifier(node.name) &&
      node.initializer &&
      ts.isCallExpression(node.initializer) &&
      ts.isPropertyAccessExpression(node.initializer.expression) &&
      node.initializer.expression.name.text === "find" &&
      ts.isArrayLiteralExpression(node.initializer.expression.expression)
    ) {
      const elements = node.initializer.expression.expression.elements;
      if (elements.every(ts.isStringLiteral))
        arrays.set(
          node.name.text,
          elements.map((item) => (item as ts.StringLiteral).text),
        );
    }
    ts.forEachChild(node, collect);
  }
  collect(ast);
  function visit(node: ts.Node) {
    if (
      ts.isCallExpression(node) &&
      ts.isIdentifier(node.expression) &&
      node.expression.text === "t" &&
      node.arguments[0] &&
      ts.isTemplateExpression(node.arguments[0])
    ) {
      const template = node.arguments[0];
      let keys = [template.head.text];
      for (const span of template.templateSpans) {
        const values = ts.isIdentifier(span.expression)
          ? arrays.get(span.expression.text)
          : undefined;
        if (!values) {
          keys = [];
          break;
        }
        keys = keys.flatMap((key) =>
          values.map((value) => key + value + span.literal.text),
        );
      }
      for (const key of keys)
        if (!(key in en) && !(`${key}_other` in en))
          missing.push(`${path}: ${key}`);
    }
    ts.forEachChild(node, visit);
  }
  visit(ast);
  return missing;
}
it("checks finite template translation keys from literal lookup arrays", () => {
  expect(
    surfaces
      .filter((path) => {
        const text = readSurface(path);
        return text.includes(".find(") && text.includes("t(`");
      })
      .flatMap((path) => missingFiniteTemplateKeys(path)),
  ).toEqual([]);
  expect(
    missingFiniteTemplateKeys(
      "fixture.tsx",
      'const kind = ["threads", "mystery"].find(test); t(`Discovered ${kind}`);',
    ),
  ).toEqual(["fixture.tsx: Discovered mystery"]);
  expect(
    missingFiniteTemplateKeys(
      "fixture.tsx",
      'const kind = ["threads", "projects"].find(test); t(`Discovered ${kind}`); t(provider.value);',
    ),
  ).toEqual([]);
});

// Local error sources are translated at render time, rather than where created.
// Inspect only the named application-owned sources; external Error values stay raw.

// Check literal values retained in React state that is translated when rendered.
// Nonliteral values may be external and require source-specific coverage.

// Check locally defined finite lookup tables passed to translation. Dynamic server
// values and generated labels have separate ownership and runtime coverage.
