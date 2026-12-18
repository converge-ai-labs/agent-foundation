# Documentation site localization

The site reads `docs/` through Fumadocs. English is unprefixed under `/docs/`; translated URLs use the locale code defined in `lib/i18n.ts`.

To stage a translation, put `guide.<locale>.md` (or `.mdx`) next to `guide.md` (or `.mdx`). A localized `meta.<locale>.json` controls navigation order and labels for that locale. Use English file paths in Markdown links; the site links to a published translation when available and otherwise to the English page. Keep the English heading order, depths, and explicit span anchors so links also work across languages.

Add the locale to `activeLocales` when its first set of pages is ready. A partial locale publishes the pages it has, without copying missing pages or generating a placeholder homepage. Each page links to its available language variants. Search downloads one index for the current locale and uses Fumadocs' multilingual word segmentation. The English Service OpenAPI tree is canonical; the existing Simplified Chinese operation pages stay published with `noindex`. Other languages link to the English API reference.

Run `uv run --locked python scripts/docs/check_i18n_drift.py` to see coverage, heading/anchor mismatches, and translations whose English source has newer Git changes. Add `--locale <code> --strict` to gate a particular locale on complete and current coverage. Run `make docs-build` to validate the export, navigation links, metadata, and search.
