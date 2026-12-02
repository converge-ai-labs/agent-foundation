import { expect, it } from "vitest";
import {
  catalogPrice,
  resetModelProvider,
  selectCatalogModel,
  selectDiscoveredModel,
  type Draft,
} from "./model-selection";

const draft: Draft = {
  name: "Custom display name",
  key: "my-model",
  description: "Keep this",
  model_name: "old",
  model_api: "realtime",
  catalog_ref: null,
  characteristics: { capabilities: ["audio_understanding"] },
  pricing: null,
  enabled: true,
};
const price = {
  provider: "openai",
  model: "test-model",
  source: "fixture",
  source_revision: "1",
  rules: [],
};
const official = {
  ref: { provider: "openai", model: "test-model" },
  identity: "openai/test-model",
  name: "Catalog model",
  characteristics: {
    capabilities: ["image_understanding", "document_understanding"],
  },
  pricing: price,
};

it("uses the channel price if present; otherwise falls back only to the exact official identity", () => {
  const channel = {
    ...official,
    ref: { provider: "gateway", model: "vendor/test-model" },
    pricing: null,
  };
  expect(catalogPrice(channel, [channel, official])).toBe(price);
  const alternate = { ...price, provider: "gateway" };
  expect(catalogPrice({ ...channel, pricing: alternate }, [official])).toBe(
    alternate,
  );
  expect(
    catalogPrice(channel, [{ ...official, identity: "other" }]),
  ).toBeNull();
});

it.each([
  [true, true, undefined, "Custom display name", "test-model", "responses"],
  [true, false, "explicit", "Catalog model", "test-model", "explicit"],
  [
    false,
    true,
    undefined,
    "Custom display name",
    "",
    "openai.chat_completions",
  ],
] as const)(
  "uses the correct catalog draft for supported=%s, edited=%s, declared API=%s",
  (supported, nameEdited, model_api, name, model_name, expectedApi) => {
    expect(
      selectCatalogModel(
        draft,
        { ...official, model_api },
        {
          supported,
          nameEdited,
          callingApi: "realtime",
          defaultApi: "responses",
          realtimeApis: ["realtime"],
          pricing: price,
        },
      ),
    ).toMatchObject({
      key: draft.key,
      description: draft.description,
      name,
      model_name,
      model_api: expectedApi,
      catalog_ref: official.ref,
      characteristics: { capabilities: ["image_understanding"] },
    });
  },
);

it("preserves a discovered slug and an edited name without retaining catalog or old provider facts", () => {
  const fromCatalog = { ...draft, catalog_ref: official.ref };
  const found = {
    slug: "vendor/test-model",
    display_name: "Discovered",
    characteristics: official.characteristics,
  };
  expect(
    selectDiscoveredModel(fromCatalog, found, "responses", true),
  ).toMatchObject({
    name: draft.name,
    model_name: found.slug,
    model_api: "responses",
    catalog_ref: null,
    pricing: null,
    characteristics: { capabilities: ["image_understanding"] },
  });
  expect(
    selectDiscoveredModel(fromCatalog, null, "responses", false),
  ).toMatchObject({ name: "", model_name: "", catalog_ref: null });
  expect(resetModelProvider(fromCatalog, "new-api")).toMatchObject({
    name: draft.name,
    model_api: "new-api",
    model_name: "",
    catalog_ref: null,
    characteristics: {},
    pricing: null,
  });
});
