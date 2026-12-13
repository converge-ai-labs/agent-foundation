import { useProviderTypesQuery } from "../providers/discovery";
import { useQuery } from "@tanstack/react-query";
import { realtimeModelApis } from "./model-options";
import { type Schema } from "../../shared/api";

export function useModelProviderDefinitions() {
  return useQuery({
    ...useProviderTypesQuery("model"),
  });
}

export function useRequestModelChoices() {
  const definitions = useModelProviderDefinitions();
  const realtime = realtimeModelApis(definitions.data?.items);
  return {
    definitions,
    accepts: (model: Schema["Model"]) =>
      !!definitions.data && !realtime.has(model.config.model_api),
  };
}
