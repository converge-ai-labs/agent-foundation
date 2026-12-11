import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, ChoiceField, FormField, Input, ModalFrame } from "a13n-ui";
import { MonitorIcon, PlusIcon } from "@phosphor-icons/react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { allPages, data, ifMatch, rowTag, type Schema } from "../../shared/api";
import { MOUNT_NAME_PATTERN } from "../../shared/mount-name";
import { ListRow, ListRows, ListRowsEmpty } from "../../shared/collection";
import { ErrorNotice, Loading } from "../../shared/feedback";
import { FormActions } from "../../shared/forms";
import { WorkingDirectory } from "../environments/working-directory";
import { ComputerCheck } from "./computer-check";
import { MountComputerPermissions } from "./mount-computer-permissions";
import { ThreadSessionBinding } from "./session-binding";
import { EnvironmentReference } from "../environments/reference";
import { conversationQueries, invalidateConversation } from "./api";
import { useInteractiveThread } from "./transcript/run-actions";

/** The environments a Thread mounts for its later Runs. */
export function ThreadEnvironmentMounts({
  thread: { id: threadId },
}: {
  thread: Schema["ThreadView"];
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace, can } = useWorkspace();
  const [open, setOpen] = useState(false);
  const thread = useQuery(
    conversationQueries(client, workspace.id).thread(threadId),
  );
  const interactive = useInteractiveThread(thread.data);
  const mounts = useQuery(
    conversationQueries(client, workspace.id).environments(threadId),
  );
  return (
    <section className="flex flex-col gap-3" aria-label={t("Environments")}>
      <div className="flex items-center justify-between gap-2">
        <h3>{t("Environments")}</h3>
        {can("run") && thread.data && interactive && (
          <ModalFrame
            open={open}
            onOpenChange={setOpen}
            title={t("Add environment")}
            description={t(
              "Mounted environments apply to this thread's later runs. A run keeps the environments it started with.",
            )}
            closeLabel={t("Close")}
            trigger={
              <Button type="button" variant="outline" size="sm">
                <PlusIcon size={14} />
                {t("Add environment")}
              </Button>
            }
          >
            {open && (
              <AddMountForm thread={thread.data} close={() => setOpen(false)} />
            )}
          </ModalFrame>
        )}
      </div>
      <ErrorNotice error={mounts.error ?? thread.error} />
      {mounts.isPending ? (
        <Loading variant="list" rows={1} />
      ) : mounts.data?.length ? (
        <ListRows>
          {mounts.data.map((mount) => (
            <ListRow
              key={mount.name}
              icon={<MonitorIcon size={16} />}
              name={mount.name}
              secondary={mount.working_directory ?? undefined}
              className="flex-wrap"
              control={<EnvironmentReference id={mount.environment_id} />}
            >
              <div className="order-last flex w-full flex-col items-start gap-3 pt-2">
                {thread.data && (
                  <ThreadSessionBinding
                    key={`${thread.data.id}/${mount.environment_id}/${mount.session_binding ?? "default"}`}
                    thread={thread.data}
                    mount={mount}
                    editable={can("run") && interactive}
                  />
                )}
                {thread.data && (
                  <MountComputerPermissions
                    thread={thread.data}
                    mount={mount}
                    editable={can("run") && interactive}
                  />
                )}
                <ComputerCheck
                  key={mount.environment_id}
                  environmentId={mount.environment_id}
                  canCheck={can("run") && interactive}
                />
              </div>
            </ListRow>
          ))}
        </ListRows>
      ) : (
        !mounts.error && (
          <ListRowsEmpty>{t("No environments mounted.")}</ListRowsEmpty>
        )
      )}
    </section>
  );
}

function AddMountForm({
  thread,
  close,
}: {
  thread: Schema["ThreadView"];
  close: () => void;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace } = useWorkspace();
  const cache = useQueryClient();
  const [environmentId, setEnvironmentId] = useState("");
  const [name, setName] = useState("");
  const [directory, setDirectory] = useState("");
  const environments = useQuery({
    queryKey: ["mount-environment-options", workspace.id],
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        client
          .workspace(workspace.id)
          .GET("/api/v1/environments", {
            params: {
              query: { cursor },
            },
            signal,
          })
          .then(data),
      ),
  });
  const selected = environments.data?.find((item) => item.id === environmentId);
  const save = useMutation({
    mutationFn: () =>
      client
        .workspace(workspace.id)
        .POST("/api/v1/threads/{thread_id}/environments", {
          params: {
            path: { thread_id: thread.id },
          },
          // The mount changes the Thread the reader saw.
          headers: ifMatch(rowTag(thread)),
          body: {
            name,
            environment_id: environmentId,
            ...(directory ? { working_directory: directory } : {}),
          },
        })
        .then(data),
    onSuccess: () => {
      void invalidateConversation(cache, workspace.id, {
        sessionId: thread.session_id,
        threadId: thread.id,
      });
      close();
    },
  });
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <ErrorNotice error={environments.error} />
      <ChoiceField
        label={t("Environment")}
        placeholder={t("Select environment")}
        required
        value={environmentId}
        onValueChange={(value) => {
          setEnvironmentId(value);
          setDirectory("");
        }}
        options={(environments.data ?? []).map((item) => ({
          value: item.id,
          label: `${item.name} (${item.id})`,
        }))}
      />
      <FormField
        label={t("Mount name")}
        description={t(
          "A unique name for this Run, such as reference-files. The name workspace is reserved.",
        )}
      >
        <Input
          required
          value={name}
          onChange={(event) => setName(event.target.value)}
          pattern={MOUNT_NAME_PATTERN}
          maxLength={63}
        />
      </FormField>
      {selected && (
        <WorkingDirectory
          key={selected.id}
          value={directory}
          onChange={setDirectory}
        />
      )}
      <ErrorNotice error={save.error} />
      <FormActions
        pending={save.isPending}
        onCancel={close}
        label={t("Add environment")}
      />
    </form>
  );
}
