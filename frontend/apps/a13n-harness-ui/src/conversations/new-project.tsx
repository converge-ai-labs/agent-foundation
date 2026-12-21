import { useTranslation } from "../i18n";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, ModalFrame } from "a13n-ui";
import { useSelectors, useTransport } from "../transport/context";
import { result } from "../transport/client";
import { useRootConfiguration } from "../configuration/root-configuration";
import { template, updateDocument } from "../configuration/documents";
import { ErrorNotice, TextField } from "../shell/ui";
import {
  EnvironmentsEditor,
  invalidEnvironments,
  type EnvironmentSelection,
} from "../configuration/environments";
import styles from "./new-project.module.css";

export function NewProject({
  close,
  created,
}: {
  close: () => void;
  created: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const [id] = useState(() => `project-${crypto.randomUUID()}`);
  const [name, setName] = useState("");
  const selectors = useSelectors();
  const root = useRootConfiguration();
  const [environments, setEnvironments] = useState<EnvironmentSelection>({
    local_roots: [],
    environment_bindings: [],
  });
  const validRoots = !invalidEnvironments(environments, true);
  const save = useMutation({
    mutationFn: () => {
      let content = updateDocument(
        template("project", id),
        ["name"],
        name.trim(),
      );
      content = updateDocument(
        content,
        ["roots"],
        (environments.local_roots ?? []).map((path) => ({ path: path.trim() })),
      );
      content = updateDocument(
        content,
        ["defaults", "environment_profile"],
        environments.environment_profile_id || undefined,
      );
      content = updateDocument(
        content,
        ["defaults", "environment_bindings"],
        environments.environment_bindings,
      );
      content = updateDocument(
        content,
        ["defaults", "default_environment"],
        environments.default_environment || undefined,
      );
      if (environments.browser_bindings !== undefined)
        content = updateDocument(
          content,
          ["defaults", "browser_bindings"],
          environments.browser_bindings,
        );
      // The existing source publication validates the whole configuration before saving.
      return result(
        client.PUT("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: `projects/${id}.yaml` } },
          body: { content },
        }),
      );
    },
    onSuccess: () => {
      void queries.invalidateQueries();
      created(id);
      close();
    },
  });
  return (
    <ModalFrame
      open
      title={t("Add project")}
      closeLabel={t("Close")}
      onOpenChange={(open) => {
        if (!open && !save.isPending) close();
      }}
    >
      <form
        className={styles.form}
        onSubmit={(event) => {
          event.preventDefault();
          if (name.trim() && validRoots && !save.isPending) save.mutate();
        }}
      >
        <TextField label={t("Project name")} value={name} onChange={setName} />
        <EnvironmentsEditor
          requireWorkspace
          value={environments}
          profiles={selectors.data?.environments}
          inheritedProfile={
            root.configuration
              ? (root.configuration.defaults?.environment_profile ??
                "environment-native")
              : undefined
          }
          onChange={(patch) => setEnvironments({ ...environments, ...patch })}
        />
        <ErrorNotice error={save.error} />
        <div data-a13n-form-actions className="flex justify-end gap-2">
          <Button
            type="button"
            variant="outline"
            disabled={save.isPending}
            onClick={close}
          >
            {t("Cancel")}
          </Button>
          <Button
            type="submit"
            loading={save.isPending}
            disabled={!name.trim() || !validRoots}
          >
            {t("Add project")}
          </Button>
        </div>
      </form>
    </ModalFrame>
  );
}
