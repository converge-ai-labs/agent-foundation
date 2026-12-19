import type { TFunction } from "i18next";
import { useTranslation } from "./i18n";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { useLocation, useSearchParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, ChoiceField, Input, ModalFrame } from "a13n-ui";
import {
  ArrowUpRight,
  CaretDown,
  ChatCircle,
  Check,
  Clock,
  Copy,
  GlobeSimple,
  LinkSimple,
  ShareNetwork,
} from "@phosphor-icons/react";
import { result, type Schema } from "./transport/client";
import { useProjects, useTransport } from "./transport/context";
import { useThread } from "./conversations/queries";
import { isUnavailableChat } from "./conversations/conversation-unavailable";
import { ErrorNotice } from "./shell/ui";
import styles from "./sharing.module.css";
import { copyText } from "./platform";
import { BOT_THREAD_ID } from "./bot-identity";

type Permission = Schema<"ShareGrant">["permission"];
type Scope = Schema<"ShareGrant">["scope"];
const permissions = (t: TFunction) => [
  { value: "view", label: t("View only") },
  { value: "prompt", label: t("Send messages") },
];
const formatShareDate = (value: string, locale: string | undefined) =>
  new Date(value).toLocaleString(locale, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });

export function canShareThread(thread: Schema<"ThreadSummary"> | undefined) {
  return (
    !!thread &&
    !thread.app_id &&
    !thread.memory_scope &&
    thread.thread_id !== BOT_THREAD_ID &&
    thread.configuration?.agent_source.kind !== "live"
  );
}

export function ShareButton() {
  const { t } = useTranslation();
  const location = useLocation();
  const [search, setSearch] = useSearchParams();
  const threadId = /^\/threads\/([^/]+)\/?$/.exec(location.pathname)?.[1];
  const detail = useThread(threadId ?? "");
  if (isUnavailableChat(detail.error) || !canShareThread(detail.data?.thread))
    return null;
  return (
    <Button
      variant="ghost"
      size="icon-sm"
      aria-label={t("Share")}
      title={t("Share")}
      onClick={() =>
        setSearch(
          new URLSearchParams([...search.entries(), ["dialog", "share"]]),
        )
      }
    >
      <ShareNetwork aria-hidden size={16} />
    </Button>
  );
}

type ShareGrant = Schema<"ShareGrant">;
// Cache edits retain this marker; only a complete server read replaces it.
type GrantList = { rows: ShareGrant[]; read: symbol };
const MAX_EXPIRY_TIMER_MS = 24 * 60 * 60 * 1_000;
const PAST_DUE_RECHECK_MS = 5_000;
type ShareCreated = Schema<"ShareCreated">;
type ShareCreate = Schema<"ShareCreate">;
type ShareLifetime = Exclude<ShareCreate["lifetime_hours"], undefined>;

const shareQueryKey = (scope: Scope, target: string | null | undefined) =>
  ["shares", scope, target] as const;

function promptWarning(t: TFunction, scope: Scope, coordinator: boolean) {
  if (scope === "project")
    return t(
      "People can send messages using your agent’s tools and access. Share only with people you trust. They can also start new threads.",
    );
  if (coordinator)
    return t(
      "People can send messages to this Coordinator and its workers using their agents’ tools and access. Share only with people you trust.",
    );
  return t(
    "People can send messages using your agent’s tools and access. Share only with people you trust.",
  );
}

export function SharePanel({
  open,
  onClose,
  threadId,
  projectId,
}: {
  open: boolean;
  onClose: () => void;
  threadId?: string;
  projectId?: string | null;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const detail = useThread(open ? (threadId ?? "") : "");
  const role = detail.data?.thread.role;
  const [selectedScope, setScope] = useState<Scope>();
  const scope = selectedScope ?? (threadId ? "thread" : "project");
  const coordinator = scope === "thread" && role === "coordinator";
  const target = scope === "thread" ? threadId : projectId;
  const [permission, setPermission] = useState<Permission>("view");
  const [hours, setHours] = useState<ShareLifetime>(24);
  const formRef = useRef<HTMLElement>(null);
  const copyButton = useRef<HTMLButtonElement>(null);
  const footerAction = useRef<HTMLButtonElement>(null);
  const refocusForm = useRef(false);

  const grants = useQuery({
    queryKey: shareQueryKey(scope, target),
    enabled: open && !!target,
    staleTime: 0,
    queryFn: async ({ signal }): Promise<GrantList> => ({
      rows: await result(
        client.GET("/api/shares", {
          params: { query: { scope, target_id: target! } },
          signal,
        }),
      ),
      read: Symbol(),
    }),
  });
  const create = useMutation({
    mutationFn: async (body: ShareCreate) => {
      const link = await result(client.POST("/api/shares", { body }));
      const queryKey = shareQueryKey(body.scope, body.target_id);
      await queries.cancelQueries({ queryKey, exact: true });
      const previous = queries.getQueryData<GrantList>(queryKey);
      if (previous)
        queries.setQueryData<GrantList>(queryKey, {
          ...previous,
          rows: [
            link.grant,
            ...previous.rows.filter(
              (grant) => grant.share_id !== link.grant.share_id,
            ),
          ],
        });
      return { link, previousRead: previous?.read };
    },
    onSettled: (_data, _error, body) => {
      void queries.invalidateQueries({
        queryKey: shareQueryKey(body.scope, body.target_id),
      });
    },
    retry: false,
    gcTime: 0,
  });
  const { reset: resetCreate } = create;
  const created = create.data?.link;
  const currentCreatedId = useRef<string>(undefined);
  const [linksOpen, setLinksOpen] = useState(false);

  useLayoutEffect(() => {
    currentCreatedId.current = open ? created?.grant.share_id : undefined;
  }, [open, created]);

  useLayoutEffect(() => {
    if (open) return;
    // ModalFrame keeps the last body and footer for its exit transition. Detach
    // this observer so a late creation response cannot reappear on the next open.
    resetCreate();
    setScope(undefined);
    setPermission("view");
    setHours(24);
    setLinksOpen(false);
    refocusForm.current = false;
  }, [open, resetCreate]);

  useLayoutEffect(() => {
    if (!open || !created) return;
    const focused = document.activeElement;
    // React can reuse the Create button as Close. Move focus from it, but
    // don't interrupt an owner who moved into link management during creation.
    if (
      focused === document.body ||
      focused === footerAction.current ||
      focused === copyButton.current?.closest("[role=dialog]")
    ) {
      copyButton.current?.focus();
    }
  }, [open, created]);

  useLayoutEffect(() => {
    if (open && !created && refocusForm.current) {
      refocusForm.current = false;
      formRef.current
        ?.querySelector<HTMLElement>("[role=combobox]:not(:disabled)")
        ?.focus();
    }
  }, [open, created]);

  useLayoutEffect(() => {
    if (
      open &&
      created &&
      created.grant.scope === scope &&
      created.grant.target_id === target &&
      currentCreatedId.current === created.grant.share_id &&
      grants.data &&
      grants.data.read !== create.data?.previousRead &&
      !grants.data.rows.some(
        (grant) => grant.share_id === created.grant.share_id,
      )
    ) {
      refocusForm.current = true;
      resetCreate();
    }
  }, [
    open,
    created,
    scope,
    target,
    grants.data,
    create.data?.previousRead,
    resetCreate,
  ]);

  const grantRows = grants.data?.rows;
  const createdExpiry = created?.grant.expires_at;
  useEffect(() => {
    if (!open || !target) return;
    const nextExpiry = Math.min(
      ...(grantRows ?? []).flatMap(({ expires_at }) =>
        expires_at === null ? [] : [Date.parse(expires_at)],
      ),
      createdExpiry ? Date.parse(createdExpiry) : Infinity,
    );
    if (!Number.isFinite(nextExpiry)) return;
    let timer: number;
    let stopped = false;
    const schedule = () => {
      const remaining = nextExpiry - Date.now();
      // The server still owns whether a past-due grant is active. Allow a
      // clock-skewed client or failed read to recheck without hiding Revoke.
      const delay =
        remaining <= 0
          ? PAST_DUE_RECHECK_MS
          : Math.min(remaining, MAX_EXPIRY_TIMER_MS);
      timer = window.setTimeout(async () => {
        await queries.invalidateQueries(
          { queryKey: shareQueryKey(scope, target), exact: true },
          { cancelRefetch: false },
        );
        if (!stopped) schedule();
      }, delay);
    };
    schedule();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [open, scope, target, grantRows, createdExpiry, queries]);

  const mayCreate = !!target && (scope !== "thread" || !!role);
  const currentGrant = grants.data?.rows.find(
    (grant) => grant.share_id === created?.grant.share_id,
  );
  return (
    <ModalFrame
      open={open}
      onOpenChange={(value) => {
        if (!value) onClose();
      }}
      title={t("Share")}
      closeLabel={t("Close")}
      footer={
        created ? (
          <>
            <Button
              variant="ghost"
              onClick={() => {
                refocusForm.current = true;
                resetCreate();
              }}
            >
              {t("New link")}
            </Button>
            <Button ref={footerAction} variant="outline" onClick={onClose}>
              {t("Close")}
            </Button>
          </>
        ) : (
          <>
            <Button variant="outline" onClick={onClose}>
              {t("Cancel")}
            </Button>
            <Button
              ref={footerAction}
              loading={create.isPending}
              disabled={!mayCreate}
              onClick={() => {
                if (mayCreate && target)
                  create.mutate({
                    scope,
                    target_id: target,
                    permission,
                    lifetime_hours: hours,
                  });
              }}
            >
              <LinkSimple size={16} aria-hidden />
              {t("Create link")}
            </Button>
          </>
        )
      }
    >
      {open && (
        <div className={styles.panel}>
          <ShareDetails
            threadId={threadId}
            projectId={projectId}
            role={role}
            scope={scope}
            permission={
              currentGrant?.permission ??
              created?.grant.permission ??
              permission
            }
            hours={hours}
            created={created}
            pending={create.isPending}
            formRef={formRef}
            copyButton={copyButton}
            onScopeChange={setScope}
            onPermissionChange={setPermission}
            onHoursChange={setHours}
          />
          {!created && scope === "thread" && !role && (
            <ErrorNotice
              error={detail.error}
              retry={() => void detail.refetch()}
            />
          )}
          {!created && create.isError && (
            <div className={styles.notice}>
              <ErrorNotice error={create.error} />
              <p className={styles.hint}>
                {t(
                  "The link may already exist. Check Manage links before trying again.",
                )}
              </p>
            </div>
          )}
          {target && (
            <ManagedLinks
              key={`${scope}:${target}`}
              scope={scope}
              target={target}
              coordinator={coordinator}
              createdId={created?.grant.share_id}
              onRevoked={(id) => {
                if (id === currentCreatedId.current) resetCreate();
              }}
              grants={grants}
              open={linksOpen}
              onToggle={() => setLinksOpen(!linksOpen)}
            />
          )}
        </div>
      )}
    </ModalFrame>
  );
}

function LinkOption({
  icon,
  label,
  subtitle,
  description,
  children,
}: {
  icon: ReactNode;
  label: string;
  subtitle?: ReactNode;
  description?: ReactNode;
  children: (describedBy?: string) => ReactNode;
}) {
  const hintId = useId();
  const subtitleId = useId();
  const descriptions = [subtitle && subtitleId, description && hintId]
    .filter(Boolean)
    .join(" ");
  return (
    <div className={styles.linkOption}>
      {icon}
      <div className={styles.optionLabel}>
        {label}
        {subtitle && (
          <p id={subtitleId} className={styles.hint}>
            {subtitle}
          </p>
        )}
      </div>
      {children(descriptions || undefined)}
      {description && (
        <p id={hintId} className={styles.optionHint}>
          {description}
        </p>
      )}
    </div>
  );
}

function ShareDetails({
  threadId,
  projectId,
  role,
  scope,
  permission,
  hours,
  created,
  pending,
  formRef,
  copyButton,
  onScopeChange,
  onPermissionChange,
  onHoursChange,
}: {
  threadId?: string;
  projectId?: string | null;
  role?: Schema<"ThreadSummary">["role"];
  scope: Scope;
  permission: Permission;
  hours: ShareLifetime;
  created?: ShareCreated;
  pending: boolean;
  formRef: RefObject<HTMLElement | null>;
  copyButton: RefObject<HTMLButtonElement | null>;
  onScopeChange: (scope: Scope) => void;
  onPermissionChange: (permission: Permission) => void;
  onHoursChange: (hours: ShareLifetime) => void;
}) {
  const { t, i18n } = useTranslation();
  const projects = useProjects();
  const projectName =
    projects.data?.find((p) => p.project_id === projectId)?.name ??
    t("Project");
  const threadLabel =
    role === "coordinator" ? t("This thread & its workers") : t("This thread");
  const projectLabel = t("All threads in {{name}}", { name: projectName });
  const scopeLabel = scope === "project" ? projectLabel : threadLabel;
  const scopeNote =
    scope === "project"
      ? t("Shares every thread in this project, including new ones.")
      : role === "coordinator"
        ? t(
            "Shares this Coordinator and its managed workers, including new ones.",
          )
        : undefined;
  const audience = t("Anyone with the link");

  if (created)
    return (
      <>
        <LinkResult
          key={created.grant.share_id}
          created={created}
          copyButton={copyButton}
        />
        <section aria-label={t("Link sharing")}>
          <dl className={styles.summary}>
            <div>
              <dt>{t("Include")}</dt>
              <dd>
                {scopeLabel}
                {scopeNote && <p className={styles.hint}>{scopeNote}</p>}
              </dd>
            </div>
            <div>
              <dt>{t("Link access")}</dt>
              <dd>
                {permission === "prompt" ? t("Send messages") : t("View only")}
                <p className={styles.hint}>{audience}</p>
              </dd>
            </div>
            <div>
              <dt>{t("Expires")}</dt>
              <dd>
                {created.grant.expires_at === null
                  ? t("Never expires")
                  : formatShareDate(
                      created.grant.expires_at,
                      i18n.resolvedLanguage,
                    )}
              </dd>
            </div>
          </dl>
        </section>
      </>
    );

  return (
    <section
      ref={formRef}
      className={styles.linkOptions}
      aria-label={t("Link sharing")}
    >
      <LinkOption
        icon={<ChatCircle aria-hidden />}
        label={t("Include")}
        description={scopeNote}
      >
        {(describedBy) =>
          threadId && projectId ? (
            <ChoiceField
              label={t("Include")}
              className={styles.linkChoice}
              hideLabel
              value={scope}
              disabled={pending}
              aria-describedby={describedBy}
              options={[
                { value: "thread", label: threadLabel },
                { value: "project", label: projectLabel },
              ]}
              onValueChange={(value) => onScopeChange(value as Scope)}
            />
          ) : (
            <span className={styles.staticValue}>{scopeLabel}</span>
          )
        }
      </LinkOption>
      <LinkOption
        icon={<GlobeSimple aria-hidden />}
        label={t("Link access")}
        subtitle={audience}
        description={
          permission === "prompt"
            ? promptWarning(t, scope, role === "coordinator")
            : undefined
        }
      >
        {(describedBy) => (
          <ChoiceField
            label={t("Link access")}
            className={styles.linkChoice}
            hideLabel
            value={permission}
            disabled={pending}
            aria-describedby={describedBy}
            options={permissions(t)}
            onValueChange={(value) => onPermissionChange(value as Permission)}
          />
        )}
      </LinkOption>
      <LinkOption icon={<Clock aria-hidden />} label={t("Expires after")}>
        {() => (
          <ChoiceField
            label={t("Expires after")}
            className={styles.linkChoice}
            hideLabel
            value={hours === null ? "never" : String(hours)}
            disabled={pending}
            options={[
              { value: "1", label: t("1 hour") },
              { value: "24", label: t("1 day") },
              { value: "168", label: t("7 days") },
              { value: "never", label: t("Never expires") },
            ]}
            onValueChange={(value) =>
              onHoursChange(
                value === "never" ? null : (Number(value) as ShareLifetime),
              )
            }
          />
        )}
      </LinkOption>
    </section>
  );
}

function LinkResult({
  created,
  copyButton,
}: {
  created: ShareCreated;
  copyButton: RefObject<HTMLButtonElement | null>;
}) {
  const { t } = useTranslation();
  const headingId = useId();
  const hintId = useId();
  const [copyStatus, setCopyStatus] = useState<"copied" | "failed">();
  const link = `${window.location.origin}/share/${created.grant.share_id}#key=${encodeURIComponent(created.key)}`;
  const copy = async () => {
    try {
      await copyText(link);
      setCopyStatus("copied");
    } catch {
      setCopyStatus("failed");
    }
  };
  return (
    <section className={styles.linkResult} aria-labelledby={headingId}>
      <h2 id={headingId}>{t("Link created")}</h2>
      <div className={styles.linkBar}>
        <Input
          aria-label={t("Sharing link")}
          aria-describedby={hintId}
          readOnly
          value={link}
          onFocus={(e) => e.target.select()}
        />
        <Button ref={copyButton} onClick={() => void copy()}>
          {copyStatus === "copied" ? (
            <Check aria-hidden size={16} />
          ) : (
            <Copy aria-hidden size={16} />
          )}
          <span className={styles.copyLabel}>
            <span
              aria-hidden={copyStatus === "copied"}
              className={copyStatus === "copied" ? styles.reserve : undefined}
            >
              {t("Copy link")}
            </span>
            <span
              aria-hidden={copyStatus !== "copied"}
              className={copyStatus === "copied" ? undefined : styles.reserve}
            >
              {t("Copied")}
            </span>
          </span>
        </Button>
      </div>
      <span className="sr-only" role="status">
        {copyStatus === "copied" ? t("Copied") : ""}
      </span>
      <p id={hintId} className={styles.hint}>
        {t(
          "Copy this link now. It won’t be shown again after you close this dialog or start a new link.",
        )}
      </p>
      {copyStatus === "failed" && (
        <p className={styles.hint} role="status">
          {t("Select the link above and copy it manually.")}
        </p>
      )}
      <Button
        className={styles.previewLink}
        variant="link"
        render={<a href={link} target="_blank" rel="noreferrer" />}
      >
        {t("Open shared view")} <ArrowUpRight aria-hidden size={14} />
      </Button>
    </section>
  );
}

function ManagedLinks({
  scope,
  target,
  coordinator,
  createdId,
  onRevoked,
  grants,
  open,
  onToggle,
}: {
  scope: Scope;
  target: string;
  coordinator: boolean;
  createdId?: string;
  onRevoked: (id: string) => void;
  grants: Pick<
    ReturnType<typeof useQuery<GrantList>>,
    "data" | "isPending" | "error" | "refetch"
  >;
  open: boolean;
  onToggle: () => void;
}) {
  const { t, i18n } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const [confirmingId, setConfirmingId] = useState<string>();
  const linksId = useId();
  const manage = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const deletion = useRef<{
    id: string;
    index: number;
    row: Element | null | undefined;
  }>(undefined);
  const queryKey = shareQueryKey(scope, target);
  const revoke = useMutation({
    mutationFn: (share_id: string) =>
      client.DELETE("/api/shares/{share_id}", {
        params: { path: { share_id } },
      }),
    onSuccess: (_response, id) => {
      queries.setQueryData<GrantList>(
        queryKey,
        (items) =>
          items && {
            ...items,
            rows: items.rows.filter((grant) => grant.share_id !== id),
          },
      );
    },
    onSettled: () => {
      void queries.invalidateQueries({ queryKey });
    },
  });

  const activeRows = grants.data?.rows;
  const rows = activeRows ?? [];
  useLayoutEffect(() => {
    const removed = deletion.current;
    if (
      !removed ||
      !revoke.isSuccess ||
      rows.some((grant) => grant.share_id === removed.id)
    )
      return;
    deletion.current = undefined;
    if (
      !open ||
      (document.activeElement !== document.body &&
        !removed.row?.contains(document.activeElement))
    )
      return;
    const elements = list.current?.children;
    const next = elements?.item(Math.min(removed.index, elements.length - 1));
    (
      next?.querySelector<HTMLElement>("[role=combobox]:not(:disabled)") ??
      manage.current
    )?.focus();
  });

  const firstCreatedAt = new Set<string>();
  const duplicateDates = new Set<string>();
  const creationDates = rows.map((grant) => {
    const date = formatShareDate(grant.created_at, i18n.resolvedLanguage);
    if (firstCreatedAt.has(date)) duplicateDates.add(date);
    firstCreatedAt.add(date);
    return date;
  });
  return (
    <section className={styles.manage}>
      <Button
        ref={manage}
        variant="ghost"
        className={styles.manageButton}
        aria-expanded={open}
        aria-controls={linksId}
        onClick={() => {
          if (open && !revoke.isPending) {
            setConfirmingId(undefined);
            revoke.reset();
          }
          onToggle();
        }}
      >
        {activeRows
          ? t("Manage links - {{count, number}}", { count: activeRows.length })
          : t("Manage links")}
        <CaretDown aria-hidden size={12} />
      </Button>
      <div id={linksId} className={styles.managedContents} hidden={!open}>
        <ErrorNotice error={grants.error} retry={() => void grants.refetch()} />
        {grants.isPending && (
          <p role="status" className={styles.hint}>
            {t("Loading links…")}
          </p>
        )}
        {activeRows?.length === 0 && (
          <p className={styles.hint}>
            {scope === "thread"
              ? t("No shared links for this thread yet.")
              : t("No shared links for this project yet.")}
          </p>
        )}
        {rows.length > 0 && (
          <ul className={styles.grantList} ref={list}>
            {rows.map((grant, index) => (
              <GrantRow
                key={grant.share_id}
                grant={grant}
                queryKey={queryKey}
                coordinator={coordinator}
                justCreated={grant.share_id === createdId}
                date={creationDates[index]}
                disambiguate={duplicateDates.has(creationDates[index])}
                confirming={confirmingId === grant.share_id}
                revokePending={revoke.isPending}
                revokeError={
                  confirmingId === grant.share_id ? revoke.error : null
                }
                onConfirm={() => {
                  setConfirmingId(grant.share_id);
                  revoke.reset();
                }}
                onCancel={() => {
                  setConfirmingId(undefined);
                  revoke.reset();
                }}
                onRevoke={() => {
                  if (revoke.isPending) return;
                  deletion.current = {
                    id: grant.share_id,
                    index,
                    row: list.current?.children.item(index),
                  };
                  revoke.mutate(grant.share_id, {
                    onSuccess: () => {
                      setConfirmingId(undefined);
                      onRevoked(grant.share_id);
                    },
                  });
                }}
              />
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function GrantRow({
  grant,
  queryKey,
  coordinator,
  justCreated,
  date,
  disambiguate,
  confirming,
  revokePending,
  revokeError,
  onConfirm,
  onCancel,
  onRevoke,
}: {
  grant: ShareGrant;
  queryKey: ReturnType<typeof shareQueryKey>;
  coordinator: boolean;
  justCreated: boolean;
  date: string;
  disambiguate: boolean;
  confirming: boolean;
  revokePending: boolean;
  revokeError: unknown;
  onConfirm: () => void;
  onCancel: () => void;
  onRevoke: () => void;
}) {
  const { t, i18n } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const [draft, setDraft] = useState<Permission>();
  const permission = draft ?? grant.permission;
  const changed = permission !== grant.permission;
  const warn = changed && permission === "prompt";
  const identityId = useId();
  const warningId = useId();
  const consequenceId = useId();
  const row = useRef<HTMLLIElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const revoke = useRef<HTMLButtonElement>(null);
  const previousConfirmation = useRef(false);
  const restoreSaveFocus = useRef(false);
  const save = useRef<HTMLButtonElement>(null);
  const confirmRevoke = useRef<HTMLButtonElement>(null);

  useLayoutEffect(() => {
    if (confirming) cancel.current?.focus();
    // A different row can take over confirmation; don't steal its focus.
    if (
      !confirming &&
      previousConfirmation.current &&
      document.activeElement === document.body
    )
      revoke.current?.focus();
    previousConfirmation.current = confirming;
  }, [confirming]);

  useLayoutEffect(() => {
    if (confirming && revokeError && document.activeElement === document.body)
      confirmRevoke.current?.focus();
  }, [confirming, revokeError]);

  const update = useMutation({
    mutationFn: (permission: Permission) =>
      result(
        client.PATCH("/api/shares/{share_id}", {
          params: { path: { share_id: grant.share_id } },
          body: { permission },
        }),
      ),
    onSuccess: (saved) => {
      queries.setQueryData<GrantList>(
        queryKey,
        (items) =>
          items && {
            ...items,
            rows: items.rows.map((item) =>
              item.share_id === saved.share_id ? saved : item,
            ),
          },
      );
    },
    onSettled: () => {
      void queries.invalidateQueries({ queryKey });
    },
  });
  useLayoutEffect(() => {
    if (!restoreSaveFocus.current || update.isPending) return;
    restoreSaveFocus.current = false;
    if (document.activeElement === document.body) {
      (update.isError
        ? save.current
        : row.current?.querySelector<HTMLElement>("[role=combobox]")
      )?.focus();
    }
  }, [update.isPending, update.isError]);
  return (
    <li ref={row} className={styles.grant} aria-labelledby={identityId}>
      <div id={identityId} className={styles.grantIdentity}>
        <div className={styles.grantTitle}>
          <strong>{t("Created {{date}}", { date })}</strong>
          {justCreated && (
            <span className={styles.justCreated}>{t("Just created")}</span>
          )}
        </div>
        <p className={styles.hint}>
          {grant.expires_at === null
            ? t("Never expires")
            : t("Expires {{date}}", {
                date: formatShareDate(grant.expires_at, i18n.resolvedLanguage),
              })}
          {disambiguate && (
            <>
              {" "}
              <span className={styles.grantCode}>
                · <bdi title={grant.share_id}>{grant.share_id.slice(-8)}</bdi>
              </span>
            </>
          )}
        </p>
      </div>
      {confirming ? (
        <div className={styles.confirmation}>
          <div id={consequenceId}>
            <strong>{t("Revoke this link?")}</strong>
            <p className={styles.hint}>
              {t(
                "Anyone using this link will lose access. This can’t be undone.",
              )}
            </p>
          </div>
          <ErrorNotice error={revokeError} />
          <div className={styles.confirmActions}>
            <Button
              ref={cancel}
              variant="outline"
              disabled={revokePending}
              onClick={onCancel}
            >
              {t("Cancel")}
            </Button>
            <Button
              ref={confirmRevoke}
              variant="destructive"
              loading={revokePending}
              aria-describedby={`${identityId} ${consequenceId}`}
              onClick={onRevoke}
            >
              {t("Revoke")}
            </Button>
          </div>
        </div>
      ) : (
        <>
          <div className={styles.grantActions}>
            <ChoiceField
              label={t("Permission")}
              className={styles.permissionControl}
              hideLabel
              value={permission}
              disabled={update.isPending}
              options={permissions(t)}
              aria-describedby={
                warn ? `${identityId} ${warningId}` : identityId
              }
              onValueChange={(value) => {
                update.reset();
                setDraft(
                  value === grant.permission
                    ? undefined
                    : (value as Permission),
                );
              }}
            />
            {changed && (
              <Button
                ref={save}
                variant="outline"
                loading={update.isPending}
                aria-describedby={identityId}
                onClick={() => {
                  restoreSaveFocus.current = true;
                  update.mutate(permission, {
                    onSuccess: () => setDraft(undefined),
                  });
                }}
              >
                {t("Save")}
              </Button>
            )}
            <Button
              ref={revoke}
              variant="ghost"
              className={styles.revokeButton}
              disabled={revokePending || update.isPending}
              aria-describedby={identityId}
              onClick={onConfirm}
            >
              {t("Revoke")}
            </Button>
          </div>
          {warn && (
            <p id={warningId} className={styles.grantNotice}>
              {promptWarning(t, grant.scope, coordinator)}
            </p>
          )}
          {update.error != null && (
            <div className={styles.grantNotice}>
              <ErrorNotice error={update.error} />
            </div>
          )}
        </>
      )}
    </li>
  );
}
