import type { BackendModule } from "i18next";

const catalogs = import.meta.glob<Record<string, string>>(
  ["./locales/*.json", "!./locales/en.json"],
  { import: "default" },
);

export const catalogBackend: BackendModule = {
  type: "backend",
  init() {},
  // i18next registers the resource before committing the language change and
  // ignores changes superseded while the import is in flight.
  async read(language, _namespace) {
    const load = catalogs[`./locales/${language}.json`];
    if (!load) throw new Error(`No catalog for ${language}`);
    return load();
  },
};
