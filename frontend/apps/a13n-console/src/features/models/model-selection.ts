import type { Schema } from "../../shared/api";
import { characteristicsDefaults } from "./model-characteristics";
import { priceTable, type PriceTable } from "./price-table";

export type Draft = {
  name: string;
  key: string;
  description: string;
  model_name: string;
  catalog_ref: Schema["CatalogRef"] | null;
  model_api: string;
  characteristics: Schema["HarnessModelCharacteristics-Input"];
  pricing: PriceTable | null;
  enabled: boolean;
};

type CatalogChoice = Pick<
  Schema["CatalogModel"],
  "ref" | "identity" | "name" | "model_api" | "pricing" | "characteristics"
>;

export function catalogPrice(
  item: CatalogChoice,
  catalog: readonly CatalogChoice[] = [],
) {
  return (
    item.pricing ??
    catalog.find(
      (entry) =>
        entry.identity === item.identity &&
        `${entry.ref.provider}/${entry.ref.model}` === item.identity,
    )?.pricing ??
    null
  );
}

export function selectCatalogModel(
  current: Draft,
  item: CatalogChoice,
  choice: {
    supported: boolean;
    nameEdited: boolean;
    callingApi: string;
    defaultApi?: string | null;
    realtimeApis?: readonly string[] | null;
    pricing: Schema["CatalogModel"]["pricing"];
  },
): Draft {
  return {
    ...current,
    catalog_ref: item.ref,
    model_name: choice.supported ? item.ref.model : "",
    model_api: choice.supported
      ? (item.model_api ??
        (choice.realtimeApis?.includes(choice.callingApi)
          ? (choice.defaultApi ?? "")
          : choice.callingApi))
      : "openai.chat_completions",
    name: current.name && choice.nameEdited ? current.name : item.name,
    characteristics: characteristicsDefaults(item.characteristics),
    pricing: priceTable(choice.pricing ?? null),
  };
}

export function selectDiscoveredModel(
  current: Draft,
  item: Schema["ProviderModel"] | null,
  callingApi: string,
  nameEdited: boolean,
): Draft {
  return {
    ...current,
    catalog_ref: null,
    model_name: item?.slug ?? "",
    model_api: callingApi,
    name: current.name && nameEdited ? current.name : item?.display_name || "",
    characteristics: characteristicsDefaults(item?.characteristics),
    pricing: null,
  };
}

export function resetModelProvider(
  current: Draft,
  preferredApi: string,
): Draft {
  return {
    ...current,
    catalog_ref: null,
    model_name: "",
    model_api: preferredApi,
    characteristics: {},
    pricing: null,
  };
}
