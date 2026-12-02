import { useContext, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, FormField, ModalFrame, Textarea } from "a13n-ui";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import { ApiError, result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { readDocument, updateDocument } from "./documents";
import { DraftContext } from "./drafts";

export function ResourceDescriptionField({
  value,
  onChange,
  model = false,
}: {
  value: string;
  onChange: (description: string) => void;
  model?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <FormField label={t("When to use")}>
      <Textarea
        variant="soft"
        rows={3}
        maxLength={2048}
        placeholder={
          model
            ? t(
                "Describe the tasks this model is best for, such as fast exploration or deep coding.",
              )
            : t("Describe the work to delegate to this agent.")
        }
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </FormField>
  );
}

export type DescriptionTarget = {
  id: string;
  kind: string;
  name: string;
  path: string;
};

export function ResourceDescriptionDialog({
  target,
  onClose,
}: {
  target: DescriptionTarget;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const drafts = useContext(DraftContext);
  const [baseline, setBaseline] =
    useState<Schema<"ConfigurationSourceView"> | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const key = ["source", target.path];
  const params = { path: { relative_path: target.path } };
  const source = useQuery({
    queryKey: key,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/configuration/sources/{relative_path}", {
          params,
          signal,
        }),
      ),
  });
  const existingDraft = drafts.get(target.path);
  const hasUnsavedSource =
    !!existingDraft && existingDraft.base !== existingDraft.content;
  const base = baseline ?? source.data;
  const matchesTarget = (source: Schema<"ConfigurationSourceView">) =>
    source.resource_kind === target.kind &&
    source.resource_ids.includes(target.id);
  const targetChanged = !!base && !matchesTarget(base);
  const original = String(
    readDocument(base?.content ?? "")?.get("description") ?? "",
  );
  const value = draft ?? original;
  const save = useMutation({
    mutationFn: async (base: Schema<"ConfigurationSourceView">) => {
      const content = updateDocument(
        base.content!,
        ["description"],
        value.trim() ? value : undefined,
      );
      const published = await result(
        client.PUT("/api/configuration/sources/{relative_path}", {
          params,
          body: { content, expected_source_digest: base.source_digest },
        }),
      );
      return { content, published };
    },
    onSuccess: ({ content, published }) => {
      drafts.set(target.path, {
        content,
        base: content,
        digest: published.source_digest ?? null,
        replacement: false,
      });
      void queries.invalidateQueries({ queryKey: key, exact: true });
      void queries.invalidateQueries({ queryKey: ["sources"] });
      void queries.invalidateQueries({ queryKey: ["selectors"] });
      onClose();
    },
  });
  const conflict = save.error instanceof ApiError && save.error.status === 409;
  const reload = async () => {
    const next = await source.refetch();
    if (next.isSuccess) {
      setBaseline(next.data);
      save.reset();
    }
  };
  return (
    <ModalFrame
      open
      title={t("Edit task guidance")}
      description={target.name}
      closeLabel={t("Close")}
      onOpenChange={(open) => {
        if (!open && !save.isPending) onClose();
      }}
      footer={
        <>
          <Button variant="outline" disabled={save.isPending} onClick={onClose}>
            {t("Cancel")}
          </Button>
          <Button
            loading={save.isPending}
            disabled={
              !base?.writable ||
              !base.content ||
              !base.source_digest ||
              targetChanged ||
              hasUnsavedSource ||
              conflict ||
              source.isFetching ||
              value === original
            }
            onClick={() => base && save.mutate(base)}
          >
            {t("Save")}
          </Button>
        </>
      }
    >
      <div className="grid gap-3">
        <ErrorNotice error={source.error} retry={() => void source.refetch()} />
        {conflict ? (
          <div role="alert" className="grid justify-items-start gap-2 text-sm">
            <p>
              {t(
                "This source changed. Reload it before saving your description.",
              )}
            </p>
            <Button
              size="sm"
              variant="outline"
              loading={source.isFetching}
              onClick={() => void reload()}
            >
              {t("Reload source")}
            </Button>
          </div>
        ) : (
          <ErrorNotice error={save.error} />
        )}
        {targetChanged && (
          <p role="alert" className="text-sm">
            {t(
              "This source no longer contains the selected resource. Close this dialog and reopen it from the list.",
            )}
          </p>
        )}
        {hasUnsavedSource && (
          <p role="status" className="text-sm text-muted-foreground">
            {t(
              "Save or discard the resource’s other edits before changing its description here.",
            )}
          </p>
        )}
        {source.isPending ? (
          <p role="status">{t("Loading…")}</p>
        ) : base?.content && !targetChanged ? (
          <ResourceDescriptionField
            model={target.kind === "model"}
            value={value}
            onChange={(next) => {
              if (!baseline) setBaseline(base);
              setDraft(next);
            }}
          />
        ) : null}
      </div>
    </ModalFrame>
  );
}
