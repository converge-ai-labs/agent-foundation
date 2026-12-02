import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, FormField, ModalFrame, Textarea } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ApiError } from "../../service-client/errors";
import { ConflictNotice } from "../../shared/dialogs";
import { ErrorNotice } from "../../shared/feedback";
import { modelApi } from "./api";

export function ModelDescriptionField({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <FormField
      label={t("Description")}
      data-field-layout="stacked"
      description={t(
        "Agents use this description to choose a model for a subagent’s task.",
      )}
    >
      <Textarea
        variant="soft"
        rows={3}
        maxLength={2048}
        value={value}
        placeholder={t(
          "Describe the tasks this model is best for, such as fast exploration or deep coding.",
        )}
        onChange={(event) => onChange(event.target.value)}
      />
    </FormField>
  );
}

export function ModelDescriptionDialog({
  modelKey,
  name,
  onClose,
}: {
  modelKey: string;
  name: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace } = useWorkspace();
  const queries = useQueryClient();
  const api = modelApi(client, workspace.id);
  const [draft, setDraft] = useState<{ etag: string; text: string }>();
  const model = useQuery({
    queryKey: ["model", workspace.id, modelKey],
    queryFn: ({ signal }) => api.model(modelKey, signal),
  });
  const version = model.data?.etag;
  const save = useMutation({
    mutationFn: ({ etag, text }: NonNullable<typeof draft>) =>
      api.updateModel(modelKey, etag, { description: text.trim() ? text : "" }),
    onSuccess: () => {
      void queries.invalidateQueries({
        queryKey: ["model", workspace.id, modelKey],
      });
      void queries.invalidateQueries({ queryKey: ["models"] });
      void queries.invalidateQueries({
        queryKey: ["agent-choices", workspace.id, "models"],
      });
      onClose();
    },
  });
  const conflict = save.error instanceof ApiError && save.error.status === 412;
  return (
    <ModalFrame
      open
      title={t("Edit task guidance")}
      description={name}
      closeLabel={t("Close")}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      footer={
        <>
          <Button variant="outline" onClick={onClose}>
            {t("Cancel")}
          </Button>
          <Button
            loading={save.isPending}
            disabled={
              !draft || conflict || draft.text === model.data?.value.description
            }
            onClick={() => draft && save.mutate(draft)}
          >
            {t("Save")}
          </Button>
        </>
      }
    >
      <div className="grid gap-3">
        <ErrorNotice error={model.error} retry={() => void model.refetch()} />
        {conflict ? (
          <ConflictNotice
            title={t("Model changed")}
            description={t(
              "Reload the model to save your description against its latest version.",
            )}
            recover={{
              label: t("Reload"),
              pending: model.isFetching,
              onClick: () =>
                void model.refetch().then((result) => {
                  const etag = result.data?.etag;
                  if (result.isSuccess && etag) {
                    setDraft((current) => current && { ...current, etag });
                    save.reset();
                  }
                }),
            }}
          />
        ) : (
          <ErrorNotice error={save.error} />
        )}
        {model.isPending ? (
          <p role="status">{t("Loading…")}</p>
        ) : model.data && !version ? (
          <p role="alert">
            {t("Version information is unavailable. Reload this page.")}
          </p>
        ) : (
          version && (
            <ModelDescriptionField
              value={draft?.text ?? model.data?.value.description ?? ""}
              onChange={(text) =>
                setDraft((current) => ({
                  etag: current?.etag ?? version,
                  text,
                }))
              }
            />
          )
        )}
      </div>
    </ModalFrame>
  );
}
