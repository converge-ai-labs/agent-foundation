import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import { result } from "../transport/client";
import { useTransport } from "../transport/context";

export function useModelChoices(enabled = true) {
  const { client } = useTransport();
  return useQuery({
    queryKey: ["model-choices"],
    enabled,
    queryFn: ({ signal }) =>
      result(client.GET("/api/models/choices", { signal })),
  });
}

export function ModelChoicesStatus({
  query,
}: {
  query: ReturnType<typeof useModelChoices>;
}) {
  const { t } = useTranslation();
  if (query.isLoading)
    return <p role="status">{t("Loading model connections…")}</p>;
  return <ErrorNotice error={query.error} retry={() => void query.refetch()} />;
}
