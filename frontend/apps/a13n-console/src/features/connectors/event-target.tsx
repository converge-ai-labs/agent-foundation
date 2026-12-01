import { useQuery } from "@tanstack/react-query";
import { ChoiceField, FormField, Input } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { allPages, data, type Schema } from "../../shared/api";
import { ErrorNotice } from "../../shared/feedback";
import styles from "./events.module.css";

type Target = NonNullable<Schema["TriggerCreate"]["target"]>;
export type EventTargetDraft = {
  mode: Target["mode"];
  agentId: string;
  principalId: string;
  sessionId: string;
  threadId: string;
  instruction: string;
};
export function eventTargetDraft(
  target?: Schema["ConnectorTrigger"]["target"],
): EventTargetDraft {
  const execution = target?.mode !== "store_only" ? target : undefined;
  return {
    mode: target?.mode ?? "store_only",
    agentId: execution?.agent_id ?? "",
    principalId: execution?.principal_id ?? "",
    sessionId: target?.mode === "new_thread" ? (target.session_id ?? "") : "",
    threadId: target?.mode === "thread" ? target.thread_id : "",
    instruction: execution?.instruction ?? "",
  };
}
export function validEventTarget(value: EventTargetDraft) {
  return (
    value.mode === "store_only" ||
    !!(
      value.agentId &&
      value.principalId &&
      (value.mode === "new_thread"
        ? value.sessionId.trim()
        : value.threadId.trim())
    )
  );
}
export function eventTarget(
  value: EventTargetDraft,
  previous?: Schema["ConnectorTrigger"]["target"],
): Target {
  if (value.mode === "store_only") return { mode: "store_only" };
  return {
    ...(value.mode === "new_thread"
      ? { mode: value.mode, session_id: value.sessionId.trim() }
      : { mode: value.mode, thread_id: value.threadId.trim() }),
    agent_id: value.agentId,
    principal_id: value.principalId,
    ...(previous?.mode !== "store_only" && previous?.agent_id === value.agentId
      ? { agent_revision_id: previous.agent_revision_id }
      : {}),
    ...(value.instruction ? { instruction: value.instruction } : {}),
  };
}
export function EventTargetFields({
  value,
  onChange,
}: {
  value: EventTargetDraft;
  onChange: (value: EventTargetDraft) => void;
}) {
  const client = useClient(),
    { workspace, can } = useWorkspace(),
    { t } = useTranslation();
  const api = client.workspace(workspace.id);
  const { mode, agentId, principalId, sessionId, threadId, instruction } =
    value;
  const change = (patch: Partial<EventTargetDraft>) =>
    onChange({ ...value, ...patch });
  const agents = useQuery({
    queryKey: ["connector-event-agents", workspace.id],
    enabled: mode !== "store_only" && can("admin"),
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        api
          .GET("/api/v1/agents", {
            params: { query: { cursor, limit: 100 } },
            signal,
          })
          .then(data),
      ),
  });
  const accounts = useQuery({
    queryKey: ["connector-event-accounts", workspace.id],
    enabled: mode !== "store_only" && can("admin"),
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        api
          .GET("/api/v1/workspaces/{workspace_id}/service-accounts", {
            params: {
              path: { workspace_id: workspace.id },
              query: { cursor, limit: 100 },
            },
            signal,
          })
          .then(data),
      ),
  });
  return (
    <>
      <ChoiceField
        label={t("When an event arrives")}
        value={mode}
        onValueChange={(value) =>
          change({ mode: value as EventTargetDraft["mode"] })
        }
        options={[
          { value: "store_only", label: t("Save event") },
          ...(can("admin")
            ? [
                { value: "new_thread", label: t("New thread each time") },
                { value: "thread", label: t("Reuse one thread") },
              ]
            : []),
        ]}
      />
      {mode !== "store_only" && (
        <>
          {mode === "new_thread" ? (
            <FormField
              label={t("Session ID")}
              description={t(
                "Each event creates a new thread in this session.",
              )}
            >
              <Input
                required
                value={sessionId}
                onChange={(event) => change({ sessionId: event.target.value })}
              />
            </FormField>
          ) : (
            <FormField
              label={t("Thread ID")}
              description={t(
                "Each event queues a message for a new run in this thread.",
              )}
            >
              <Input
                required
                value={threadId}
                onChange={(event) => change({ threadId: event.target.value })}
              />
            </FormField>
          )}
          {agents.error && <ErrorNotice error={agents.error} />}
          {accounts.error && <ErrorNotice error={accounts.error} />}
          <ChoiceField
            label={t("Agent")}
            value={agentId}
            onValueChange={(agentId) => change({ agentId })}
            options={(agents.data ?? []).map((agent) => ({
              value: agent.id,
              label: agent.name,
            }))}
          />
          <ChoiceField
            label={t("Service account")}
            value={principalId}
            onValueChange={(principalId) => change({ principalId })}
            options={(accounts.data ?? [])
              .filter((account) => account.status === "active")
              .map((account) => ({ value: account.id, label: account.name }))}
          />
          <FormField label={t("Instructions")}>
            <Input
              value={instruction}
              onChange={(event) => change({ instruction: event.target.value })}
            />
          </FormField>
          <p className={styles.note}>
            {t(
              "The agent revision is fixed when you save. Events already accepted keep their saved target.",
            )}
          </p>
        </>
      )}
    </>
  );
}
