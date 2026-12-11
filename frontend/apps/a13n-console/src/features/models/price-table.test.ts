import { expect, it } from "vitest";
import type { Schema } from "../../shared/api";
import { priceTable, priceEntry, type PriceTable } from "./price-table";

const catalogPrice: Schema["ModelPricingEntry-Output"] = {
  provider: "anthropic",
  model: "claude-opus-5",
  context_window_tokens: 1000000,
  source: "genai_prices",
  source_revision: "2026-09-01",
  source_url: "https://example.com/pricing",
  rules: [
    {
      rule_id: "standard",
      constraint: { kind: "always" },
      prices: [
        {
          price_key: "input_mtok",
          price: "5",
          tiers: [{ start: 200000, price: "10" }],
        },
        { price_key: "output_mtok", price: "25" },
        { price_key: "cache_write_1h_mtok", price: "10" },
      ],
    },
  ],
};

it("reads the standard rule's token prices into threshold rows", () => {
  expect(priceTable(catalogPrice)).toEqual({
    tiers: [
      { above: null, rates: { input_mtok: "5", output_mtok: "25" } },
      { above: 200000, rates: { input_mtok: "10" } },
    ],
  });
  expect(priceTable(null)).toBeNull();
});

it("saves an edited table under the entry it was read from without dropping prices the editor does not show", () => {
  const table = priceTable(catalogPrice)!;
  table.tiers[0].rates.output_mtok = "30";
  expect(
    priceEntry(table, catalogPrice, {
      provider: "openai",
      model: "gateway-opus",
    }),
  ).toEqual({
    provider: "anthropic",
    model: "claude-opus-5",
    context_window_tokens: 1000000,
    source: "console",
    source_revision: "manual",
    rules: [
      {
        rule_id: "standard",
        constraint: { kind: "always" },
        prices: [
          { price_key: "cache_write_1h_mtok", price: "10" },
          {
            price_key: "input_mtok",
            price: "5",
            tiers: [{ start: 200000, price: "10" }],
          },
          { price_key: "output_mtok", price: "30", tiers: [] },
        ],
      },
    ],
  });
});

it("edits only base prices and preserves service-tier rules and their limits", () => {
  const priority = {
    rule_id: "priority",
    service_tier: "priority",
    max_input_tokens: 272000,
    prices: [{ price_key: "input_mtok", price: "20" }],
  };
  const entry = { ...catalogPrice, rules: [...catalogPrice.rules, priority] };
  const table = priceTable(entry)!;
  expect(table).toEqual(priceTable(catalogPrice));
  table.tiers[0].rates.input_mtok = "6";
  const saved = priceEntry(table, entry, { provider: "openai", model: "test" });
  expect(saved?.rules[1]).toEqual(priority);
  expect(saved?.rules[0].prices).toContainEqual({
    price_key: "input_mtok",
    price: "6",
    tiers: [{ start: 200000, price: "10" }],
  });
});

it("names hand-entered prices after the model and clears an empty table", () => {
  const table: PriceTable = {
    tiers: [{ above: null, rates: { input_mtok: "1", output_mtok: null } }],
  };
  expect(
    priceEntry(table, null, { provider: "openai", model: "company-smart" }),
  ).toMatchObject({
    provider: "openai",
    model: "company-smart",
    rules: [
      {
        rule_id: "standard",
        prices: [{ price_key: "input_mtok", price: "1", tiers: [] }],
      },
    ],
  });
  expect(
    priceEntry({ tiers: [{ above: null, rates: {} }] }, null, {
      provider: "openai",
      model: "company-smart",
    }),
  ).toBeNull();
});
