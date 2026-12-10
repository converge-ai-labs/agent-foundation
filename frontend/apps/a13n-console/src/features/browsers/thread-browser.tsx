import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, ChoiceField } from "a13n-ui";
import {
  ArrowDownIcon,
  ArrowUpIcon,
  GlobeIcon,
  XIcon,
} from "@phosphor-icons/react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import {
  allPages,
  data,
  ifMatch,
  representation,
  rowTag,
  type Schema,
} from "../../shared/api";
import { ErrorNotice, Loading, StatePill } from "../../shared/feedback";
import { FormActions } from "../../shared/forms";
import {
  conversationQueries,
  invalidateConversation,
} from "../conversations/api";
import { useInteractiveThread } from "../conversations/transcript/run-actions";
import { useProviderTypes } from "../providers/kind-providers";
import { useBrowser, useBrowserOptions } from "./api";
import { BrowserLifecycle } from "./page";
import { BrowserViewer } from "./viewer";

export function ThreadBrowserPanel({
  thread,
  active = true,
  onClose,
}: {
  thread: Schema["ThreadView"];
  active?: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-12 shrink-0 items-center gap-2 border-b border-border px-4">
        <GlobeIcon size={16} aria-hidden="true" />
        <h2 className="flex-1 text-sm font-medium">{t("Browsers")}</h2>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={t("Close browser panel")}
          onClick={onClose}
        >
          <XIcon size={16} />
        </Button>
      </div>
      <div className="a13n-scrollbar min-h-0 flex-1 overflow-y-auto p-4">
        <ThreadBrowser thread={thread} active={active} />
      </div>
    </div>
  );
}

function ThreadBrowser({
  thread: initial,
  active,
}: {
  thread: Schema["ThreadView"];
  active: boolean;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace, can, basePath } = useWorkspace();
  const thread = useQuery(
    conversationQueries(client, workspace.id).thread(initial.id),
  );
  const interactive = useInteractiveThread(thread.data);
  const editable = can("run") && interactive && !thread.data?.archived_at;
  const [editing, setEditing] = useState(false);
  const [focusedId, setFocusedId] = useState<string>();
  const cache = useQueryClient();
  const bindingsKey = ["thread-browser", workspace.id, initial.id];
  const fetchBindings = (signal?: AbortSignal) =>
    client
      .workspace(workspace.id)
      .GET("/api/v1/threads/{thread_id}/browsers", {
        params: { path: { thread_id: initial.id } },
        signal,
      })
      .then(representation);
  const binding = useQuery({
    queryKey: bindingsKey,
    queryFn: ({ signal }) => fetchBindings(signal),
  });
  const items = binding.data?.value.items ?? [];
  const selected =
    items.find((item) => item.browser_id === focusedId) ?? items[0];
  const browser = useBrowser(selected?.browser_id, active);
  return (
    <div className="flex flex-col gap-4">
      <ErrorNotice
        error={binding.error ?? thread.error ?? browser.error}
        retry={() => {
          void binding.refetch();
          void thread.refetch();
          if (selected) void browser.refetch();
        }}
      />
      {binding.isPending ? (
        <Loading variant="form" />
      ) : editing && editable && binding.data ? (
        <BindingForm
          thread={initial}
          initial={items}
          etag={binding.data.etag}
          reloadBindings={async () => {
            const current = await fetchBindings();
            cache.setQueryData(bindingsKey, current);
            return { items: current.value.items, etag: current.etag };
          }}
          close={() => setEditing(false)}
        />
      ) : (
        !binding.error && (
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-between gap-3">
              {items.length ? (
                <h3 className="text-sm font-medium">{t("Browser bindings")}</h3>
              ) : (
                <p className="text-sm text-muted-foreground">
                  {t("No browser selected.")}
                </p>
              )}
              {editable && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setEditing(true)}
                >
                  {t(items.length ? "Edit browsers" : "Select browser")}
                </Button>
              )}
            </div>
            {items.length > 0 && (
              <ol className="flex flex-col gap-1">
                {items.map((item, index) => (
                  <BindingRow
                    key={item.browser_id}
                    item={item}
                    active={active}
                    isDefault={index === 0}
                    selected={selected?.browser_id === item.browser_id}
                    onClick={() => setFocusedId(item.browser_id)}
                  />
                ))}
              </ol>
            )}
          </div>
        )
      )}
      {browser.data && (
        <>
          {editable && (
            <BrowserControl
              key={browser.data.id}
              browser={browser.data}
              threadId={initial.id}
              active={active}
            />
          )}
          <BrowserLifecycle
            browser={browser.data}
            allowed={editable}
            showDelete={false}
          />
        </>
      )}
      <div>
        <Button
          variant="ghost"
          size="sm"
          render={<Link to={`${basePath}/browsers`} />}
        >
          {t("Manage browsers")}
        </Button>
      </div>
    </div>
  );
}

type Binding = Schema["BrowserBinding"];

function BindingRow({
  item,
  active,
  isDefault,
  selected,
  onClick,
}: {
  item: Binding;
  active: boolean;
  isDefault: boolean;
  selected: boolean;
  onClick: () => void;
}) {
  const { t } = useTranslation();
  const browser = useBrowser(item.browser_id, active);
  return (
    <li>
      <button
        type="button"
        aria-pressed={selected}
        onClick={onClick}
        className="flex w-full cursor-pointer flex-col gap-1 rounded-md px-3 py-2 text-left hover:bg-accent aria-pressed:bg-accent focus-visible:outline-2"
      >
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="min-w-0 break-all text-sm font-medium">
            {browser.data?.name ?? item.browser_id}
          </span>
          {isDefault && (
            <span className="text-xs text-muted-foreground">
              {t("Default")}
            </span>
          )}
          {browser.data && <StatePill state={browser.data.status} />}
        </span>
        <span className="text-xs text-muted-foreground">
          {t(
            item.tab_access === "global"
              ? "All browser tabs"
              : "Thread-owned tabs",
          )}
        </span>
      </button>
    </li>
  );
}

const BINDING_LIMIT = 16;

function newBinding(browser_id: string): Binding {
  return { browser_id, tab_access: "thread", preparation: "first_use" };
}

function BindingForm({
  thread,
  initial,
  etag,
  reloadBindings,
  close,
}: {
  thread: Schema["ThreadView"];
  initial: Binding[];
  etag?: string;
  reloadBindings: () => Promise<{ items: Binding[]; etag?: string }>;
  close: () => void;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const cache = useQueryClient();
  const { workspace } = useWorkspace();
  const [basis, setBasis] = useState(etag);
  const [items, setItems] = useState(initial);
  const options = useBrowserOptions();
  const available = (options.data ?? []).filter(
    (item) => !["deleted", "deleting", "lost"].includes(item.status),
  );
  const selected = new Set(items.map((item) => item.browser_id));
  const add = available.find((item) => !selected.has(item.id));
  const missing = items.some(
    (item) => !available.some((option) => option.id === item.browser_id),
  );
  const save = useMutation({
    mutationFn: () =>
      client
        .workspace(workspace.id)
        .PUT("/api/v1/threads/{thread_id}/browsers", {
          params: { path: { thread_id: thread.id } },
          headers: ifMatch(basis),
          body: { items },
        })
        .then(data),
    onSuccess: () => {
      void cache.invalidateQueries({
        queryKey: ["thread-browser", workspace.id, thread.id],
      });
      void invalidateConversation(cache, workspace.id, {
        sessionId: thread.session_id,
        threadId: thread.id,
      });
      close();
    },
  });
  const reload = useMutation({
    mutationFn: reloadBindings,
    onSuccess: (current) => {
      setItems(current.items);
      setBasis(current.etag);
      save.reset();
    },
  });
  function update(index: number, next: Partial<Binding>) {
    setItems((previous) =>
      previous.map((item, position) =>
        position === index ? { ...item, ...next } : item,
      ),
    );
  }
  function move(index: number, next: number) {
    setItems((previous) => {
      const moved = [...previous];
      [moved[index], moved[next]] = [moved[next], moved[index]];
      return moved;
    });
  }
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <p className="text-xs text-muted-foreground">
        {t("The first browser is the default. Changes apply to the next run.")}
      </p>
      <ol className="flex flex-col gap-4">
        {items.map((item, index) => {
          const choices = available.filter(
            (option) =>
              option.id === item.browser_id || !selected.has(option.id),
          );
          if (!choices.some((option) => option.id === item.browser_id)) {
            choices.unshift({
              id: item.browser_id,
              name: item.browser_id,
            } as Schema["Browser"]);
          }
          return (
            <li
              key={item.browser_id}
              className="flex flex-col gap-2 border-b border-border pb-4"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs text-muted-foreground">
                  {index === 0 ? t("Default") : index + 1}
                </span>
                <div className="flex gap-1">
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={t("Move browser up")}
                    disabled={index === 0}
                    onClick={() => move(index, index - 1)}
                  >
                    <ArrowUpIcon size={14} />
                  </Button>
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={t("Move browser down")}
                    disabled={index === items.length - 1}
                    onClick={() => move(index, index + 1)}
                  >
                    <ArrowDownIcon size={14} />
                  </Button>
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={t("Remove browser")}
                    onClick={() =>
                      setItems((previous) =>
                        previous.filter((_, position) => position !== index),
                      )
                    }
                  >
                    <XIcon size={14} />
                  </Button>
                </div>
              </div>
              <ChoiceField
                label={t("Browser")}
                value={item.browser_id}
                onValueChange={(value) =>
                  update(index, { browser_id: String(value) })
                }
                options={choices.map((option) => ({
                  value: option.id,
                  label: option.name,
                }))}
              />
              <ChoiceField
                label={t("Tab access")}
                value={item.tab_access ?? "thread"}
                onValueChange={(value) =>
                  update(index, {
                    tab_access: value === "global" ? "global" : "thread",
                  })
                }
                options={[
                  { value: "thread", label: t("Thread-owned tabs") },
                  { value: "global", label: t("All browser tabs") },
                ]}
              />
              <ChoiceField
                label={t("Start browser")}
                value={item.preparation ?? "first_use"}
                onValueChange={(value) =>
                  update(index, {
                    preparation:
                      value === "run_start" ? "run_start" : "first_use",
                  })
                }
                options={[
                  { value: "first_use", label: t("On first browser tool use") },
                  { value: "run_start", label: t("When the run starts") },
                ]}
              />
            </li>
          );
        })}
      </ol>
      <div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={!add || items.length >= BINDING_LIMIT}
          onClick={() => {
            if (add) setItems((previous) => [...previous, newBinding(add.id)]);
          }}
        >
          {t("Add browser")}
        </Button>
      </div>
      {missing && !options.isPending && !options.error && (
        <p role="status" className="text-xs text-muted-foreground">
          {t("Replace or remove unavailable browsers before saving.")}
        </p>
      )}
      <ErrorNotice
        error={reload.error ?? save.error ?? options.error}
        retry={() => {
          reload.mutate();
          void options.refetch();
        }}
      />
      <FormActions
        pending={save.isPending || reload.isPending}
        disabled={
          !basis ||
          (items.length > 0 &&
            (missing || options.isPending || !!options.error))
        }
        onCancel={close}
        label={t("Save selection")}
      />
    </form>
  );
}

function BrowserControl({
  browser,
  threadId,
  active,
}: {
  browser: Schema["Browser"];
  threadId: string;
  active: boolean;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const cache = useQueryClient();
  const { workspace } = useWorkspace();
  const [viewing, setViewing] = useState(false);
  const managed = browser.source === "managed";
  const providers = useQuery({
    queryKey: ["browser-providers", workspace.id, "options"],
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        client
          .workspace(workspace.id)
          .GET("/api/v1/browser-providers", {
            params: { query: { cursor, limit: 100 } },
            signal,
          })
          .then(data),
      ),
    enabled: managed,
  });
  const types = useProviderTypes("browser", managed);
  const provider = providers.data?.find(
    (item) => item.id === browser.provider_id,
  );
  const definition = types.data?.items.find(
    (item) => item.type === provider?.type,
  );
  const operation = useMutation({
    mutationFn: (action: "takeover" | "handback") =>
      client
        .workspace(workspace.id)
        .POST(`/api/v1/browsers/{browser_id}/${action}`, {
          params: { path: { browser_id: browser.id } },
          headers: ifMatch(rowTag(browser)),
          ...(action === "takeover" ? { body: { thread_id: threadId } } : {}),
        })
        .then(data),
    onSuccess: (next) => {
      cache.setQueryData(
        ["browsers", workspace.id, "detail", browser.id],
        next,
      );
      void cache.invalidateQueries({ queryKey: ["browsers", workspace.id] });
    },
  });
  if (browser.source === "external_cdp")
    return (
      <p className="text-sm text-muted-foreground">
        {t("External CDP browsers do not provide a viewer or human control.")}
      </p>
    );
  if (providers.isPending || types.isPending) return <Loading variant="form" />;
  if (providers.error || types.error)
    return (
      <ErrorNotice
        error={providers.error ?? types.error}
        retry={() => {
          void providers.refetch();
          void types.refetch();
        }}
      />
    );
  if (!definition) return null;
  if (!definition.supports_viewer)
    return (
      <p className="text-sm text-muted-foreground">
        {t("This browser provider does not support a viewer or human control.")}
      </p>
    );
  if (["stopped", "deleted", "deleting", "lost"].includes(browser.status))
    return null;
  return (
    <section className="flex flex-col gap-3" aria-label={t("Browser control")}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="text-xs text-muted-foreground">
          {t(`browser.control.${browser.control}`, {
            defaultValue: browser.control,
          })}
        </span>
        <div className="flex flex-wrap gap-2">
          {browser.control === "automation" && browser.status === "ready" && (
            <Button
              size="sm"
              loading={operation.isPending}
              onClick={() => operation.mutate("takeover")}
            >
              {t("Take control")}
            </Button>
          )}
          {browser.control === "human" && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setViewing(!viewing)}
            >
              {t(viewing ? "Close viewer" : "Open viewer")}
            </Button>
          )}
          {(browser.control === "draining" || browser.control === "human") && (
            <Button
              variant="outline"
              size="sm"
              loading={operation.isPending}
              onClick={() => {
                setViewing(false);
                operation.mutate("handback");
              }}
            >
              {t("Return control")}
            </Button>
          )}
        </div>
      </div>
      {browser.control === "automation" && browser.status === "ready" && (
        <p className="text-xs text-muted-foreground">
          {t("Take control to pause automation in this browser.")}
        </p>
      )}
      {browser.control === "draining" && (
        <p role="status" className="text-sm text-muted-foreground">
          {t("Preparing the viewer…")}
        </p>
      )}
      {browser.control === "returning" && (
        <p role="status" className="text-sm text-muted-foreground">
          {t("Returning control to the agent…")}
        </p>
      )}
      <ErrorNotice
        error={operation.error}
        retry={() => {
          void cache.invalidateQueries({
            queryKey: ["browsers", workspace.id],
          });
          operation.reset();
        }}
      />
      {active && viewing && browser.control === "human" && (
        <BrowserViewer
          key={`${browser.generation}:${browser.episode}`}
          id={browser.id}
          generation={browser.generation}
          episode={browser.episode}
          controlExpiresAt={browser.control_expires_at}
          desktopSize={browser.display_size}
          canResizeDesktop={browser.desktop_resize_available ?? false}
        />
      )}
    </section>
  );
}
