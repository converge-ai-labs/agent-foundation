import { Button, MenuItem, MenuSeparator } from "a13n-ui";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";
import {
  ArchiveIcon,
  DownloadSimpleIcon,
  PlayIcon,
  HeadCircuitIcon,
} from "@phosphor-icons/react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { data, ifMatch, rowTag, type Schema } from "../../shared/api";
import {
  ArchivedFilter,
  CollectionFooter,
  Empty,
  Pagination,
  ResourceIdentity,
  ResourceTable,
  Toolbar,
  useCursor,
} from "../../shared/collection";
import { Confirm } from "../../shared/dialogs";
import {
  ErrorNotice,
  InlineLoading,
  Loading,
  StatePill,
  Timestamp,
} from "../../shared/feedback";
import { Page } from "../../shared/page";
import { workspaceModelsQuery } from "../models/api";
import { ModelKeyLabel } from "../models/model-icon";
import { AgentAvatar } from "./avatar";
import { ExportAgent } from "./export";
import { ConnectAgent } from "./connect";
import { AgentCreationMenu } from "./import";
import styles from "./agents.module.css";

const PAGE_SIZE = 30;

type Agent = Schema["Agent"];

export function Agents() {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace, can } = useWorkspace();
  const [archived, setArchived] = useState(false),
    [search, setSearch] = useState("");
  const query = search.trim().toLocaleLowerCase();
  const page = useCursor({ query, archived });
  const searching = query.length > 0;
  const filtered = searching || archived;
  const list = useQuery({
    queryKey: ["agents", workspace.id, query, archived, page.cursor],
    queryFn: ({ signal }) =>
      client
        .workspace(workspace.id)
        .GET("/api/v1/agents", {
          params: {
            query: {
              limit: PAGE_SIZE,
              cursor: page.cursor,
              // The chip adds archived items; omitting the filter lists both.
              ...(!archived && { archived: false }),
              ...(searching && { q: query }),
            },
          },
          signal,
        })
        .then(data),
  });
  const items = list.data?.items ?? [];
  const create = can("write") ? <AgentCreationMenu /> : undefined;
  const clear = () => {
    setSearch("");
    setArchived(false);
  };
  return (
    <Page
      title={t("Agents")}
      description={t("The agents your workspace runs on.")}
      actions={create}
      toolbar={
        <Toolbar
          search={search}
          onSearchChange={setSearch}
          searchLabel={t("Find an agent…")}
          filters={
            <>
              <ArchivedFilter value={archived} onChange={setArchived} />
              {filtered && (
                <Button type="button" size="sm" variant="ghost" onClick={clear}>
                  {t("Clear")}
                </Button>
              )}
            </>
          }
        />
      }
    >
      {list.isPending ? (
        <Loading variant="table" columns={4} />
      ) : list.error ? (
        <ErrorNotice error={list.error} retry={() => void list.refetch()} />
      ) : !items.length ? (
        <Empty
          icon={<HeadCircuitIcon aria-hidden="true" />}
          title={
            filtered
              ? t("No matching agents")
              : t("Your next agent starts here")
          }
          description={
            searching
              ? t(
                  "No agent in this workspace matches that name or description.",
                )
              : archived
                ? t("Change or clear the search and filters.")
                : t(
                    "Describe what you need to AI Composer, or configure your agent yourself.",
                  )
          }
          action={!filtered && create}
        />
      ) : (
        <AgentRows items={items} />
      )}
      {!!items.length && (
        <CollectionFooter
          count={
            searching
              ? t("{{count}} matching agents", { count: items.length })
              : t("{{count}} agents on this page", { count: items.length })
          }
        >
          <Pagination page={page} next={list.data?.next_cursor} />
        </CollectionFooter>
      )}
    </Page>
  );
}

/** Fetch only existing revisions and associate each result with its agent. */
function useRevisions(items: readonly Agent[]) {
  const client = useClient(),
    { workspace } = useWorkspace();
  const revisedAgents = items.flatMap(
    ({ id, default_revision_id: revisionId }) =>
      revisionId ? [{ id, revisionId }] : [],
  );
  const revisions = useQueries({
    queries: revisedAgents.map(({ id, revisionId }) => ({
      queryKey: ["agent-revision", workspace.id, id, revisionId],
      staleTime: Infinity,
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        client
          .workspace(workspace.id)
          .GET("/api/v1/agents/{agent_id}/revisions/{revision_id}", {
            params: {
              path: {
                agent_id: id,
                revision_id: revisionId,
              },
            },
            signal,
          })
          .then(data),
    })),
  });
  return new Map(revisedAgents.map(({ id }, index) => [id, revisions[index]]));
}

function AgentRows({ items }: { items: readonly Agent[] }) {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace, can, basePath } = useWorkspace(),
    navigate = useNavigate();
  // Names and brands resolve together, so a row never shows a bare key first.
  // Asked before the per-row revisions so it does not queue behind them.
  const models = useQuery({
    ...workspaceModelsQuery(client, workspace.id),
    enabled: items.some((agent) => agent.default_revision_id),
  });
  const revisions = useRevisions(items);
  const state = (agent: Agent) => (agent.archived_at ? "archived" : "enabled");
  return (
    <div className={styles.listTable}>
      <ResourceTable
        items={items}
        caption={t("Agents")}
        onRowActivate={(agent) => navigate(agent.id)}
        rowMenuLabel={t("Agent actions")}
        rowMenu={(agent) => {
          const revision = revisions.get(agent.id)?.data;
          return (
            <>
              {can("run") &&
                (agent.preset_kind !== "finding" || can("write")) && (
                  <MenuItem
                    disabled={!!agent.archived_at}
                    onClick={() =>
                      navigate(
                        agent.preset_kind === "finding"
                          ? `${basePath}/findings?analyze=1`
                          : `${basePath}/sessions/new?agent=${agent.id}`,
                      )
                    }
                  >
                    <PlayIcon aria-hidden="true" />
                    {t(
                      agent.preset_kind === "finding"
                        ? "Analyze traces"
                        : "Try agent",
                    )}
                  </MenuItem>
                )}
              {can("run") && (
                <ConnectAgent
                  key={`${workspace.id}:${agent.id}`}
                  agent={agent}
                />
              )}
              {revision && (
                <ExportAgent
                  agent={agent}
                  config={revision.config}
                  builtinInstructions={revision.builtin_instructions}
                  version={revision.number}
                  triggerNativeButton={false}
                  trigger={
                    <MenuItem closeOnClick={false}>
                      <DownloadSimpleIcon aria-hidden="true" />
                      {t("Export agent")}
                    </MenuItem>
                  }
                />
              )}
              {can("write") && agent.source === "custom" && (
                <>
                  <MenuSeparator />
                  <ArchiveAgent agent={agent} />
                </>
              )}
            </>
          );
        }}
        columns={[
          {
            label: t("Agent"),
            tone: "primary",
            render: (agent) => (
              <ResourceIdentity
                to={agent.id}
                name={agent.name}
                description={agent.description || agent.id}
                resourceId={agent.id}
                icon={
                  <AgentAvatar
                    name={agent.name}
                    id={agent.id}
                    url={agent.image_url}
                    className="size-8 rounded-lg"
                  />
                }
              />
            ),
          },
          {
            label: t("Model"),
            render: (agent) => {
              const revision = revisions.get(agent.id);
              if (!agent.default_revision_id)
                return <span className={styles.modelName}>—</span>;
              if (revision?.isPending || models.isPending)
                return <InlineLoading width="7rem" />;
              const key = revision?.data?.config.model;
              return key ? (
                <ModelKeyLabel
                  modelKey={key}
                  size={16}
                  className={styles.modelName}
                />
              ) : (
                <span className={styles.modelName}>{t("Unavailable")}</span>
              );
            },
          },
          {
            label: t("Status"),
            render: (agent) => <StatePill state={state(agent)} />,
          },
          {
            label: t("Updated"),
            tone: "muted",
            render: (agent) => <Timestamp value={agent.updated_at} relative />,
          },
        ]}
      />
    </div>
  );
}

/** The row's ETag is the one the reader saw; a stale row fails its precondition. */
function ArchiveAgent({ agent }: { agent: Agent }) {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace } = useWorkspace();
  const archived = !!agent.archived_at;
  return (
    <Confirm
      subject={agent.name}
      title={t(archived ? "Unarchive agent" : "Archive agent")}
      description={t(
        "Archived agents leave the default list. Their history remains available.",
      )}
      danger={false}
      triggerNativeButton={false}
      triggerElement={
        <MenuItem closeOnClick={false} variant="default">
          <ArchiveIcon aria-hidden="true" />
          {t(archived ? "Unarchive" : "Archive")}
        </MenuItem>
      }
      action={() =>
        client
          .workspace(workspace.id)
          .POST(
            archived
              ? "/api/v1/agents/{agent_id}/unarchive"
              : "/api/v1/agents/{agent_id}/archive",
            {
              params: {
                path: { agent_id: agent.id },
              },
              headers: ifMatch(rowTag(agent)),
            },
          )
          .then(data)
      }
    />
  );
}
