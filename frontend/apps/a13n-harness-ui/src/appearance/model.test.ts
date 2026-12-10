import { expect, it } from "vitest";
import {
  defaultAppearance,
  parseAppearance,
  regions,
  sizeRules,
} from "./model";

it("defaults all six regions independently and validates each field", () => {
  const defaults = defaultAppearance();
  expect(defaults.sizes).toEqual({
    navigation: 13,
    interface: 14,
    conversation: 15,
    composer: 16,
    code: 12,
    terminal: 13,
  });
  for (const raw of [
    null,
    "bad json",
    "null",
    "[]",
    '{"version":2,"theme":"dark"}',
  ])
    expect(parseAppearance(raw)).toEqual(defaults);
  for (const region of regions) {
    const rule = sizeRules[region];
    for (const invalid of [rule.min - 1, rule.max + 1, 14.5, "16", null]) {
      expect(
        parseAppearance(
          JSON.stringify({ version: 1, sizes: { [region]: invalid } }),
        ),
      ).toEqual(defaults);
    }
    for (const size of [rule.min, rule.max]) {
      expect(
        parseAppearance(
          JSON.stringify({
            version: 1,
            theme: "system",
            sizes: { [region]: size },
          }),
        ),
      ).toEqual({
        ...defaults,
        theme: "system",
        sizes: { ...defaults.sizes, [region]: size },
      });
    }
  }
  expect(
    parseAppearance(
      '{"version":1,"theme":"unknown","sizes":{"code":18,"composer":9}}',
    ),
  ).toEqual({ ...defaults, sizes: { ...defaults.sizes, code: 18 } });

  // Legacy light/dark/skin migration.
  expect(
    parseAppearance('{"version":1,"theme":"light","terminalTheme":"dark"}'),
  ).toEqual({ ...defaults, theme: "default", terminalTheme: "core:dark" });
  expect(
    parseAppearance('{"version":1,"theme":"dark","terminalTheme":"light"}'),
  ).toEqual({ ...defaults, theme: "core:dark", terminalTheme: "core:light" });
  expect(
    parseAppearance('{"version":1,"theme":"dark","terminalTheme":"system"}'),
  ).toEqual({ ...defaults, theme: "core:dark", terminalTheme: "system" });
  expect(
    parseAppearance(
      '{"version":1,"theme":"core:paper","terminalTheme":"core:dracula"}',
    ),
  ).toEqual({
    ...defaults,
    theme: "core:paper",
    terminalTheme: "core:dracula",
  });
  expect(parseAppearance('{"version":1,"terminalTheme":"INVALID"}')).toEqual(
    defaults,
  );
  expect(parseAppearance('{"version":1,"skin":"skins:mocha"}')).toEqual({
    ...defaults,
    theme: "skins:mocha",
  });
  expect(
    parseAppearance('{"version":1,"theme":"light","skin":"core"}'),
  ).toEqual({
    ...defaults,
    theme: "core:light",
  });
  expect(
    parseAppearance(
      '{"version":1,"theme":"system","systemLightTheme":"core:paper","systemDarkTheme":"core:dracula"}',
    ),
  ).toEqual({
    ...defaults,
    theme: "system",
    systemLightTheme: "core:paper",
    systemDarkTheme: "core:dracula",
  });
  expect(parseAppearance('{"version":1,"skin":"invalid skin"}')).toEqual(
    defaults,
  );
});

it("keeps valid companion selections independently of the installed Apps and position", () => {
  const parse = (companion?: unknown, companionPosition?: unknown) =>
    parseAppearance(
      JSON.stringify({ version: 1, companion, companionPosition }),
    );
  for (const invalid of [
    undefined,
    "",
    "unknown",
    "pet:",
    "app:a:b",
    "A:pet",
    `app:${"a".repeat(65)}`,
  ])
    expect(parse(invalid).companion).toBe("current");
  for (const valid of ["current", "default", "missing-app:pet_1"])
    expect(parse(valid, { x: 26, y: 95 })).toMatchObject({
      companion: valid,
      companionPosition: { x: 26, y: 95 },
    });
  expect(parse("default", { x: "9", y: 0 }).companionPosition).toBeNull();
});
