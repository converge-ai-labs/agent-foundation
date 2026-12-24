import { useTranslation } from "../i18n";
import { SettingsChoice as ChoiceField } from "../shell/settings";
import { useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import { useSubscriptions } from "./subscription-catalog";
import { LogoutDialog, useLogout } from "./logout";
import { DraftContext } from "../configuration/drafts";
import { groupPath } from "../configuration/settings-tabs";
import { GroupOnboarding } from "./group-onboarding";
import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  BrandIcon,
  Button,
  Menu,
  MenuItem,
  MenuPopup,
  MenuSeparator,
  MenuTrigger,
  ModalFrame,
} from "a13n-ui";
import {
  ArrowsClockwiseIcon,
  CaretRightIcon,
  DotsThreeIcon,
  KeyIcon,
  SignOutIcon,
  PauseIcon,
  PencilSimpleIcon,
  PlayIcon,
  PlusIcon,
  TicketIcon,
  TrashIcon,
  WalletIcon,
  WarningCircleIcon,
} from "@phosphor-icons/react";
import { useTransport, useSources } from "../transport/context";
import {
  DraftLinks,
  NewResourceButton,
  SourceDocument,
} from "../configuration/sources";
import { ApiError, result, type Schema } from "../transport/client";
import { EmptyList, ErrorNotice, SearchField } from "../shell/ui";
import { TextField as ModalTextField } from "../shell/ui";
import styles from "./subscriptions.module.css";
import { accountStatus, accountReadyForUse } from "./account-status";
import layout from "../configuration/settings.module.css";
import {
  ChatGPTAllowance,
  CopilotAllowance,
  GrokAllowance,
} from "./provider-usage";
import {
  availableVouchers,
  compactAllowance,
  compactObservedTime,
  quotaTime,
  voucherSummary,
  windowLabel,
} from "./subscription-usage";

type Account = Schema<"SubscriptionAccount">;
type AccountView = Schema<"SubscriptionAccountView">;
type VoucherAttempt = {
  voucher: Schema<"ResetCredit">;
  accountId: string;
  requestId: string;
};

function WindowUsage({
  window,
  label,
}: {
  window: Pick<Schema<"UsageWindow">, "used_percent" | "reset_at">;
  label: string;
}) {
  const { t } = useTranslation();
  const remaining = Math.max(0, Math.min(100, 100 - window.used_percent));
  return (
    <div className={styles.meter}>
      <div className={styles.meterHeading}>
        <span>{label}</span>
        <span>
          {t("{{percent}}% left", { percent: Math.round(remaining) })}
        </span>
      </div>
      <meter
        min={0}
        max={100}
        value={remaining}
        aria-label={t("{{label}} remaining", { label })}
      />
      <span
        className={styles.quotaDetail}
        title={
          window.reset_at > 0 ? quotaTime(window.reset_at * 1000) : undefined
        }
      >
        {window.reset_at > 0
          ? t("Resets {{time}}", {
              time: quotaTime(window.reset_at * 1000, true),
            })
          : t("Reset time unavailable")}
      </span>
    </div>
  );
}

function LimitUsage({
  limits,
  label,
}: {
  limits: Schema<"UsageLimits"> | null | undefined;
  label: string;
}) {
  const { t } = useTranslation();
  const windows = [limits?.primary_window, limits?.secondary_window].filter(
    (window) => window != null,
  );
  return (
    <div className={styles.quotaGroup}>
      {label && <span className={styles.quotaLabel}>{label}</span>}
      <div className={styles.quotaWindows}>
        {windows.map((window, index) => (
          <WindowUsage
            key={index}
            window={window}
            label={windowLabel(window.limit_window_seconds)}
          />
        ))}
        {!windows.length && <span>{t("Usage windows unavailable")}</span>}
      </div>
      {limits && (!limits.allowed || limits.limit_reached) && (
        <span>{t("Included allowance unavailable")}</span>
      )}
    </div>
  );
}

function VoucherSummary({
  usage,
}: {
  usage: Schema<"CodexUsage"> | null | undefined;
}) {
  const { t } = useTranslation();
  const vouchers = voucherSummary(usage);
  return (
    <div className={styles.voucherSummary}>
      <span className={styles.summaryItem}>
        <TicketIcon size={15} aria-hidden />
        {vouchers.count === null
          ? t("Reset vouchers - Unavailable")
          : t("Reset vouchers - {{count}} available", {
              count: vouchers.count,
            })}
      </span>
      {vouchers.expiresAt !== null && (
        <span className={styles.quotaDetail}>
          {t("Expires {{time}}", { time: quotaTime(vouchers.expiresAt) })}
        </span>
      )}
      {vouchers.count !== null &&
        vouchers.count > 0 &&
        vouchers.expiresAt === null && <span>{t("Expiry not provided")}</span>}
      {usage?.reset_unavailable && (
        <span>{t("Voucher details could not be refreshed")}</span>
      )}
    </div>
  );
}

export function AccountUsage({
  view,
  onVouchers,
}: {
  view: AccountView;
  onVouchers?: () => void;
}) {
  const { t } = useTranslation();
  const status = accountStatus(
    view.authentication,
    view.account.enabled,
    view.usage,
  );
  const observed = view.usage.usage;
  if (observed && "windows" in observed) {
    return (
      <div className={styles.usage}>
        {observed.windows.map((window, index) => (
          <WindowUsage
            key={index}
            window={window}
            label={windowLabel(window.limit_window_seconds)}
          />
        ))}
        <UsageFreshness
          snapshot={view.usage}
          reauthenticate={status.reauthenticate}
        />
      </div>
    );
  }
  const usage = observed && "account_id" in observed ? observed : null;
  if (observed?.provider === "grok") {
    return (
      <div className={styles.usage}>
        <GrokAllowance
          usage={observed?.provider === "grok" ? observed : null}
        />
        <UsageFreshness
          snapshot={view.usage}
          reauthenticate={status.reauthenticate}
        />
      </div>
    );
  }
  const monthly = usage?.spend_control?.individual_limit;
  return (
    <div className={styles.usage}>
      <LimitUsage limits={usage?.rate_limit} label="" />
      {(usage?.additional_rate_limits ?? []).map((limit, index) => (
        <LimitUsage
          key={`${limit.metered_feature}-${index}`}
          limits={limit.rate_limit}
          label={
            limit.normal_model_slug
              ? `${limit.limit_name} - ${limit.normal_model_slug}`
              : limit.limit_name
          }
        />
      ))}
      {monthly && (
        <div className={styles.quotaGroup}>
          <WindowUsage window={monthly} label={t("Monthly credit limit")} />
          <span>
            {t("{{used}} / {{limit}} credits used - {{remaining}} remaining", {
              used: monthly.used,
              limit: monthly.limit,
              remaining: monthly.remaining,
            })}
          </span>
        </div>
      )}
      {usage?.spend_control?.reached && (
        <span>{t("Workspace spending limit reached")}</span>
      )}
      <div className={styles.balanceSummary}>
        <div className={styles.balanceCell}>
          <VoucherSummary usage={usage} />
          {onVouchers && (
            <Button
              variant="ghost"
              size="sm"
              disabled={!status.canRefresh}
              onClick={onVouchers}
            >
              {t("View vouchers")}
              <CaretRightIcon />
            </Button>
          )}
        </div>
        {usage?.credits && (
          <div className={styles.balanceCell}>
            <span className={styles.summaryItem}>
              <WalletIcon size={15} aria-hidden />
              {t("Rechargeable credits")}
            </span>
            <strong
              className={styles.balanceValue}
              title={usage.credits.balance ?? undefined}
            >
              {usage.credits.unlimited
                ? t("Unlimited")
                : usage.credits.balance != null
                  ? Number(usage.credits.balance).toLocaleString(undefined, {
                      maximumFractionDigits: 2,
                    })
                  : usage.credits.has_credits
                    ? t("Available")
                    : t("None")}
            </strong>
          </div>
        )}
      </div>
      <UsageFreshness
        snapshot={view.usage}
        reauthenticate={status.reauthenticate}
      />
    </div>
  );
}

function UsageFreshness({
  snapshot,
  reauthenticate,
}: {
  snapshot: Schema<"UsageSnapshot">;
  reauthenticate: boolean;
}) {
  const { t } = useTranslation();
  const failure = reauthenticate
    ? t("Authorization is no longer valid. Sign in again.")
    : snapshot.error
      ? snapshot.checked_at
        ? t("Refresh failed at {{time}}", {
            time: quotaTime(snapshot.checked_at * 1000),
          })
        : t("Usage refresh failed")
      : null;
  const observed = snapshot.observed_at
    ? quotaTime(snapshot.observed_at * 1000)
    : null;
  return (
    <div className={styles.freshness}>
      {failure && <span className={styles.usageWarning}>{failure}</span>}
      <span>
        {observed
          ? failure || snapshot.required_action === "refresh"
            ? t("Last observed {{time}}", { time: observed })
            : t("Updated {{time}}", { time: observed })
          : t("Not refreshed yet")}
      </span>
    </div>
  );
}

function ConnectionStatus({
  status,
}: {
  status: ReturnType<typeof accountStatus>;
}) {
  const { t } = useTranslation();
  return (
    <span className={styles.status} data-tone={status.tone}>
      {status.tone === "warning" && <WarningCircleIcon aria-hidden />}
      {t(status.label)}
    </span>
  );
}

function SubscriptionAccountRow({
  view,
  status,
  membership,
  children,
  refreshing,
  onRefresh,
  onSignIn,
  onEnable,
  onVouchers,
}: {
  view: AccountView;
  status: ReturnType<typeof accountStatus>;
  membership: ReactNode;
  children: ReactNode;
  refreshing: boolean;
  onRefresh?: () => void;
  onSignIn?: () => void;
  onEnable?: () => void;
  onVouchers?: () => void;
}) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const { account } = view;
  const [params] = useSearchParams();
  const targeted = params.get("account") === account.id;
  const card = useRef<HTMLElement>(null);
  useEffect(() => {
    if (targeted) card.current?.scrollIntoView?.({ block: "center" });
  }, [targeted]);
  const { reauthenticate, canRefresh, refreshFailed, stale, recovery } = status;
  const usage = view.usage.usage;
  const usageAvailable = !!usage || (!!onRefresh && canRefresh);
  const allowance = compactAllowance(usage);
  const observedAt = view.usage.observed_at
    ? view.usage.observed_at * 1000
    : null;
  return (
    <article
      className={styles.accountCard}
      ref={card}
      data-targeted={targeted || undefined}
    >
      <header className={styles.accountHeader}>
        <div className={styles.identity}>
          <strong>{account.name}</strong>
          <span className={styles.accountMeta}>
            <ConnectionStatus status={status} />
            {usage && "plan_type" in usage && usage.plan_type !== "unknown" && (
              <span className={styles.plan}>{usage.plan_type}</span>
            )}
          </span>
        </div>
        <div className={styles.cardActions}>
          {recovery === "enable" && onEnable ? (
            <Button variant="outline" size="sm" onClick={onEnable}>
              {t("Enable")}
            </Button>
          ) : recovery === "signIn" && onSignIn ? (
            <Button
              variant={reauthenticate ? "default" : "outline"}
              size="sm"
              onClick={onSignIn}
            >
              {reauthenticate ? t("Sign in again") : t("Sign in")}
            </Button>
          ) : recovery === "refresh" && onRefresh ? (
            <Button
              variant="outline"
              size="sm"
              loading={refreshing}
              onClick={onRefresh}
            >
              {t("Retry refresh")}
            </Button>
          ) : null}
          {onRefresh && canRefresh && !refreshFailed && (
            <Button
              variant="ghost"
              size="sm"
              loading={refreshing}
              onClick={onRefresh}
            >
              <ArrowsClockwiseIcon />
              {t("Refresh")}
            </Button>
          )}
          {children}
        </div>
      </header>
      {membership}
      {(usageAvailable || (canRefresh && refreshFailed)) && (
        <div className={styles.allowanceRow}>
          {usageAvailable && (
            <Button
              className={styles.allowanceButton}
              variant="ghost"
              size="sm"
              aria-label={t("Usage for {{name}}", { name: account.name })}
              aria-expanded={expanded}
              onClick={() => setExpanded(!expanded)}
            >
              <span className={styles.allowanceSummary}>
                {allowance || t("Usage")}
              </span>
              <CaretRightIcon
                className={expanded ? styles.expanded : undefined}
              />
            </Button>
          )}
          {stale && usage && (
            <span
              className={styles.lastKnown}
              title={observedAt ? quotaTime(observedAt) : undefined}
            >
              {observedAt
                ? t("Last known · {{time}}", {
                    time: compactObservedTime(observedAt),
                  })
                : t("Last known usage")}
            </span>
          )}
          {canRefresh && refreshFailed && (
            <span className={styles.usageWarning}>
              {t("Usage refresh failed")}
            </span>
          )}
        </div>
      )}
      {expanded && usageAvailable && (
        <div className={styles.usageDetails}>
          <div className={styles.usageToolbar}>
            <span>{t("Usage & allowance")}</span>
          </div>
          <AccountUsage view={view} onVouchers={onVouchers} />
        </div>
      )}
    </article>
  );
}

export function SubscriptionAccounts({
  renderConnection,
}: {
  renderConnection: (
    connection: Schema<"AccountConnection">,
    accountId?: string,
  ) => ReactNode;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const catalog = useSubscriptions(true, true);
  const activeLogin = useQuery({
    queryKey: ["active-login"],
    queryFn: ({ signal }) => result(client.GET("/api/auth/logins", { signal })),
    refetchInterval: (query) => (query.state.data?.session_id ? 2000 : false),
  });
  const previousLogin = useRef<string | null>(null);
  useEffect(() => {
    const session = activeLogin.data?.session_id ?? null;
    if (previousLogin.current && previousLogin.current !== session) {
      // Login can complete while its dialog is closed. Refresh the list even
      // when the provider-specific completion observer is no longer mounted.
      for (const key of [
        "account",
        "account-sources",
        "subscriptions",
        "setup",
      ])
        void queries.invalidateQueries({ queryKey: [key] });
    }
    previousLogin.current = session;
  }, [activeLogin.data?.session_id, queries]);
  const [creating, setCreating] = useState(false);
  const connections = catalog.data?.providers ?? [];
  const [selectedProvider, setProvider] = useState<string>();
  const selected =
    selectedProvider === undefined
      ? connections[0]
      : connections.find((item) => item.provider === selectedProvider);
  const provider = selected?.provider ?? "";
  const [connectionLogin, setConnectionLogin] =
    useState<Schema<"AccountConnection"> | null>(null);
  const singleConnections = connections.filter(
    (item) => !item.managed_accounts,
  );
  const singleAccounts = useQueries({
    queries: singleConnections.map((connection) => ({
      queryKey: ["account", connection.provider],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        result(
          client.GET("/api/auth/accounts/{provider}", {
            params: { path: { provider: connection.provider } },
            signal,
          }),
        ),
    })),
  });
  const connected = singleConnections.flatMap((connection, index) => {
    const status = singleAccounts[index].data;
    return status?.availability === "available" || status?.account_id
      ? [{ connection, status }]
      : [];
  });
  const namedProvider = selected?.managed_accounts;
  const [newAccountId, setNewAccountId] = useState<string>();
  const [onboarding, setOnboarding] = useState<Account | null>(null);
  const [signingOut, setSigningOut] = useState<Account | null>(null);
  const [editedName, setName] = useState<string>();
  const [confirmation, setConfirmation] = useState("");
  const providerAccounts =
    catalog.data?.accounts.filter(
      (view) => view.account.provider === provider,
    ) ?? [];
  const suggestion = selected
    ? `${selected.label} ${providerAccounts.length + 1}`
    : "";
  const name = editedName ?? suggestion;
  const [editing, setEditing] = useState<Account | null>(null);
  const [login, setLogin] = useState<Account | null>(null);
  const [deleting, setDeleting] = useState<Account | null>(null);
  const [reset, setReset] = useState<Account | null>(null);
  const [pendingRedemptions, setPendingRedemptions] = useState<
    Record<string, VoucherAttempt>
  >({});
  const rememberRedemption = (accountId: string, attempt?: VoucherAttempt) =>
    setPendingRedemptions((previous) => {
      const next = { ...previous };
      if (attempt) next[accountId] = attempt;
      else delete next[accountId];
      return next;
    });
  const [filter, setFilter] = useState("");
  const invalidate = () =>
    queries.invalidateQueries({ queryKey: ["subscriptions"] });
  const create = useMutation({
    mutationFn: (provider: string) =>
      result(
        client.POST("/api/subscriptions/accounts", {
          body: { provider, name: name.trim() },
        }),
      ),
    onSuccess: (account) => {
      setCreating(false);
      setNewAccountId(account.id);
      setLogin(account);
      setName(undefined);
      void invalidate();
    },
  });
  const update = useMutation({
    mutationFn: ({
      id,
      ...body
    }: {
      id: string;
      name?: string;
      enabled?: boolean;
    }) =>
      result(
        client.PATCH("/api/subscriptions/accounts/{account_id}", {
          params: { path: { account_id: id } },
          body,
        }),
      ),
    onSuccess: () => {
      setEditing(null);
      void invalidate();
    },
  });
  const remove = useMutation({
    mutationFn: (account: Account) =>
      result(
        client.DELETE("/api/subscriptions/accounts/{account_id}", {
          params: { path: { account_id: account.id } },
        }),
      ),
    onSuccess: () => {
      setDeleting(null);
      void invalidate();
    },
  });
  const refresh = useMutation({
    mutationFn: (id: string) =>
      result(
        client.POST("/api/subscriptions/accounts/{account_id}/refresh", {
          params: { path: { account_id: id } },
        }),
      ),
    onSuccess: () => {
      void invalidate();
    },
  });
  const accounts = catalog.data?.accounts ?? [];
  const groups = catalog.data?.groups ?? [];
  const memberships = (account: Account) =>
    groups.filter(
      (group) =>
        group.provider === account.provider &&
        group.accounts?.some((item) => item.account === account.id),
    );
  const newView = accounts.find((view) => view.account.id === newAccountId);
  useEffect(() => {
    if (
      !newView ||
      !accountReadyForUse(newView) ||
      (login && login.id !== newAccountId) ||
      creating ||
      onboarding ||
      reset ||
      editing ||
      deleting ||
      signingOut ||
      connectionLogin
    )
      return;
    setNewAccountId(undefined);
    if (
      connections.some(
        (item) =>
          item.provider === newView.account.provider && item.supports_groups,
      )
    ) {
      setLogin((current) =>
        current?.id === newView.account.id ? null : current,
      );
      setOnboarding(newView.account);
    }
  }, [
    newView,
    connections,
    login,
    newAccountId,
    creating,
    onboarding,
    reset,
    editing,
    deleting,
    signingOut,
    connectionLogin,
  ]);
  const loginConnection = connections.find(
    (item) => item.managed_accounts && item.provider === login?.provider,
  );
  const matches = (text: string) =>
    text.toLowerCase().includes(filter.trim().toLowerCase());
  const visibleAccounts = accounts.filter(({ account }) =>
    matches(`${account.name} ${account.provider}`),
  );
  const visibleSingles = connected.filter(({ connection, status }) =>
    matches(`${connection.label} ${status.account_id ?? ""}`),
  );
  const pendingAccount = accounts.find(
    ({ account }) => account.id === activeLogin.data?.account_id,
  )?.account;
  const pendingConnection = singleConnections.find(
    (item) => item.provider === activeLogin.data?.provider,
  );
  return (
    <section className={styles.section} aria-label={t("Subscription accounts")}>
      <div className={styles.listToolbar}>
        <SearchField
          label={t("Search accounts")}
          value={filter}
          onChange={setFilter}
        />
        <Button
          disabled={!connections.length}
          onClick={() => {
            setName(undefined);
            setProvider(undefined);
            create.reset();
            setCreating(true);
          }}
        >
          <PlusIcon aria-hidden="true" />
          {t("Add account")}
        </Button>
      </div>
      <CatalogNotice catalog={catalog} />
      {confirmation && (
        <p role="status" className={styles.help}>
          {confirmation}
        </p>
      )}
      <ErrorNotice
        error={
          activeLogin.error ||
          update.error ||
          refresh.error ||
          singleAccounts.find((item) => item.error)?.error
        }
      />
      {activeLogin.data?.session_id &&
        ((pendingAccount &&
          connections.some(
            (item) =>
              item.managed_accounts &&
              item.provider === pendingAccount.provider,
          )) ||
          pendingConnection) && (
          <div className={styles.row} role="status">
            <span>
              {t("Sign-in in progress - {{name}}", {
                name: pendingAccount?.name ?? pendingConnection?.label,
              })}
            </span>
            <Button
              variant="outline"
              onClick={() => {
                if (pendingAccount) setLogin(pendingAccount);
                else if (pendingConnection)
                  setConnectionLogin(pendingConnection);
              }}
            >
              {t("Continue sign-in")}
            </Button>
          </div>
        )}
      {catalog.isPending && <p role="status">{t("Loading accounts…")}</p>}
      <div className={styles.rows}>
        {Array.from(
          new Set([
            ...connections
              .filter((item) => item.managed_accounts)
              .map((item) => item.provider),
            ...accounts.map((item) => item.account.provider),
          ]),
        ).map((provider) => {
          const connection = connections.find(
            (item) => item.provider === provider && item.managed_accounts,
          );
          const label = connection?.label ?? provider;
          const providerAccounts = visibleAccounts.filter(
            ({ account }) => account.provider === provider,
          );
          if (!providerAccounts.length) return null;
          return (
            <section
              key={provider}
              className={styles.providerSection}
              aria-label={t("{{provider}} accounts", {
                provider: label,
              })}
            >
              <header className={styles.providerHeading}>
                {connection?.logo_url ? (
                  <img
                    src={connection.logo_url}
                    width={20}
                    height={20}
                    alt=""
                    referrerPolicy="no-referrer"
                  />
                ) : (
                  <BrandIcon
                    identity={connection?.brand ?? provider}
                    size={20}
                  />
                )}
                <h3>{label}</h3>
                {!connection &&
                  providerAccounts.some(
                    (view) => view.provider_installed === false,
                  ) &&
                  catalog.isSuccess && (
                    <span>{t("Provider not installed")}</span>
                  )}
                <span>
                  {providerAccounts.length === 1
                    ? t("1 account")
                    : t("{{count}} accounts", {
                        count: providerAccounts.length,
                      })}
                </span>
              </header>
              <div className={styles.accountList}>
                {providerAccounts.map((view) => {
                  const { account } = view;
                  const status = accountStatus(
                    view.authentication,
                    account.enabled,
                    view.usage,
                  );
                  const linked = memberships(account);
                  const refreshing =
                    refresh.isPending && refresh.variables === account.id;
                  return (
                    <SubscriptionAccountRow
                      key={account.id}
                      view={view}
                      status={status}
                      membership={
                        <div className={styles.membership}>
                          {linked.length ? (
                            <>
                              {t("Account groups")}
                              {linked.map((group) => (
                                <Link key={group.id} to={groupPath(group.id)}>
                                  {group.name}
                                </Link>
                              ))}
                            </>
                          ) : (
                            connection?.supports_groups && (
                              <>
                                {t("Not in any group yet")}
                                <Button
                                  variant="link"
                                  size="sm"
                                  onClick={() => setOnboarding(account)}
                                >
                                  {t("Add to group")}
                                </Button>
                              </>
                            )
                          )}
                        </div>
                      }
                      refreshing={refreshing}
                      onRefresh={
                        connection?.supports_usage
                          ? () => refresh.mutate(account.id)
                          : undefined
                      }
                      onSignIn={
                        connection ? () => setLogin(account) : undefined
                      }
                      onEnable={() =>
                        update.mutate({ id: account.id, enabled: true })
                      }
                      onVouchers={
                        connection?.supports_reset_vouchers
                          ? () => setReset(account)
                          : undefined
                      }
                    >
                      <Menu>
                        <MenuTrigger
                          render={
                            <Button
                              variant="ghost"
                              size="icon-sm"
                              aria-label={t("Manage account")}
                            />
                          }
                        >
                          <DotsThreeIcon />
                        </MenuTrigger>
                        <MenuPopup align="end">
                          {connection && (
                            <MenuItem onClick={() => setLogin(account)}>
                              <KeyIcon />
                              {status.reauthenticate
                                ? t("Sign in again…")
                                : view.authentication.availability ===
                                    "available"
                                  ? t("Reconnect…")
                                  : t("Sign in…")}
                            </MenuItem>
                          )}
                          {view.authentication.availability === "available" && (
                            <MenuItem onClick={() => setSigningOut(account)}>
                              <SignOutIcon />
                              {t("Log out…")}
                            </MenuItem>
                          )}
                          <MenuItem
                            onClick={() => {
                              setName(account.name);
                              setEditing(account);
                            }}
                          >
                            <PencilSimpleIcon />
                            {t("Rename")}
                          </MenuItem>
                          <MenuItem
                            disabled={update.isPending}
                            onClick={() =>
                              update.mutate({
                                id: account.id,
                                enabled: !account.enabled,
                              })
                            }
                          >
                            {account.enabled ? <PauseIcon /> : <PlayIcon />}
                            {account.enabled ? t("Pause") : t("Enable")}
                          </MenuItem>
                          {connection?.supports_reset_vouchers && (
                            <MenuItem
                              disabled={!status.canRefresh}
                              onClick={() => setReset(account)}
                            >
                              <TicketIcon />
                              {t("Reset voucher…")}
                            </MenuItem>
                          )}
                          {connection?.supports_usage && (
                            <MenuItem
                              disabled={!status.canRefresh || refreshing}
                              onClick={() => refresh.mutate(account.id)}
                            >
                              <ArrowsClockwiseIcon />
                              {t("Refresh usage")}
                            </MenuItem>
                          )}
                          <MenuSeparator />
                          <MenuItem
                            variant="destructive"
                            onClick={() => setDeleting(account)}
                          >
                            <TrashIcon />
                            {t("Delete…")}
                          </MenuItem>
                        </MenuPopup>
                      </Menu>
                    </SubscriptionAccountRow>
                  );
                })}
              </div>
            </section>
          );
        })}
        {visibleSingles.map(({ connection, status }) => (
          <section
            key={connection.provider}
            className={styles.providerSection}
            aria-label={t("{{provider}} accounts", {
              provider: connection.label,
            })}
          >
            <header className={styles.providerHeading}>
              <BrandIcon
                identity={connection.brand ?? connection.provider}
                size={20}
              />
              <h3>{connection.label}</h3>
              <span>{t("1 account")}</span>
            </header>
            <div className={styles.accountList}>
              <article className={styles.accountCard}>
                <header className={styles.accountHeader}>
                  <div className={styles.accountIdentity}>
                    <div className={styles.identity}>
                      <strong>
                        {status.account_id ?? t("Server account")}
                      </strong>
                      <span className={styles.accountMeta}>
                        <ConnectionStatus status={accountStatus(status)} />
                      </span>
                    </div>
                  </div>
                  <Button
                    variant={
                      status.required_action === "reauthenticate"
                        ? "default"
                        : "ghost"
                    }
                    onClick={() => setConnectionLogin(connection)}
                  >
                    {status.required_action === "reauthenticate"
                      ? t("Sign in again")
                      : t("Manage account")}
                  </Button>
                </header>
                <details className={styles.legacyUsage}>
                  <summary>{t("Usage & allowance")}</summary>
                  {connection.allowance_view === "copilot" ? (
                    <CopilotAllowance
                      identity={`${status.source_id ?? ""}:${status.account_id ?? ""}`}
                      ready={accountStatus(status).canRefresh}
                    />
                  ) : connection.allowance_view === "chatgpt" ? (
                    <ChatGPTAllowance />
                  ) : null}
                </details>
              </article>
            </div>
          </section>
        ))}
        {catalog.isSuccess &&
          connections.length > 0 &&
          !visibleAccounts.length &&
          !visibleSingles.length &&
          singleAccounts.every((item) => item.isSuccess) && (
            <EmptyList>
              {filter.trim()
                ? t("No matching accounts.")
                : t("No accounts connected. Add an account to get started.")}
            </EmptyList>
          )}
      </div>
      {catalog.data?.adoption &&
        Object.keys(catalog.data.adoption).length > 0 && (
          <details className={`${styles.migration} ${layout.disclosure}`}>
            <summary>{t("CLI login import status")}</summary>
            <p>
              {t(
                "Imported once on first startup. CLI files stay unchanged. Signing out or deleting an account won't import it again.",
              )}
            </p>
            {Object.entries(catalog.data.adoption).map(([key, value]) => (
              <p key={key}>
                {key}: {value.status}
                {value.message ? ` - ${value.message}` : ""}
              </p>
            ))}
          </details>
        )}
      <ModalFrame
        open={creating || !!editing}
        onOpenChange={(open) => {
          if (!open) {
            setCreating(false);
            setEditing(null);
          }
        }}
        title={editing ? t("Rename account") : t("Add account")}
        closeLabel={t("Close")}
        footer={
          (editing || namedProvider) && (
            <>
              <Button
                variant="outline"
                disabled={create.isPending || update.isPending}
                onClick={() => {
                  setCreating(false);
                  setEditing(null);
                }}
              >
                {t("Cancel")}
              </Button>
              <Button
                loading={create.isPending || update.isPending}
                disabled={
                  editing
                    ? !name.trim()
                    : !selected || (namedProvider && !name.trim())
                }
                onClick={() => {
                  if (editing)
                    update.mutate({ id: editing.id, name: name.trim() });
                  else if (namedProvider) create.mutate(provider);
                }}
              >
                {editing ? t("Save name") : t("Continue")}
              </Button>
            </>
          )
        }
      >
        <div className={styles.form}>
          <ErrorNotice errors={[create.error, update.error]} />
          {!editing && !connections.length && (
            <CatalogNotice catalog={catalog} />
          )}
          {!editing && connections.length > 0 && (
            <ChoiceField
              placeholder={t("Choose a provider")}
              label={t("Provider")}
              layout="stacked"
              value={provider}
              disabled={create.isPending}
              onValueChange={(value) => {
                setName(undefined);
                setProvider(value);
                create.reset();
              }}
              options={connections.map((item) => ({
                value: item.provider,
                label: item.label,
              }))}
            />
          )}
          {editing || namedProvider ? (
            <ModalTextField
              label={t("Account name")}
              value={name}
              onChange={setName}
            />
          ) : selected ? (
            renderConnection(selected)
          ) : connections.length ? (
            <p>{t("Choose a provider")}</p>
          ) : null}
        </div>
      </ModalFrame>
      <ModalFrame
        open={!!connectionLogin}
        onOpenChange={(open) => {
          if (!open) setConnectionLogin(null);
        }}
        title={connectionLogin?.label ?? t("Sign in")}
        closeLabel={t("Done")}
      >
        {connectionLogin && renderConnection(connectionLogin)}
      </ModalFrame>
      <ModalFrame
        open={!!login}
        onOpenChange={(open) => {
          if (!open) setLogin(null);
        }}
        title={login?.name ?? t("Sign in")}
        closeLabel={t("Done")}
      >
        {login &&
          (loginConnection ? (
            renderConnection(loginConnection, login.id)
          ) : (
            <p>{t("Provider details unavailable")}</p>
          ))}
      </ModalFrame>
      <ModalFrame
        open={!!deleting}
        onOpenChange={(open) => {
          if (!open) setDeleting(null);
        }}
        title={t("Delete {{name}}?", { name: deleting?.name ?? t("account") })}
        description={t(
          "Remove this saved account? Future requests can't use it, even through saved groups. Original CLI files are kept.",
        )}
        closeLabel={t("Close")}
        footer={
          <>
            <Button
              variant="outline"
              disabled={remove.isPending}
              onClick={() => setDeleting(null)}
            >
              {t("Cancel")}
            </Button>
            <Button
              variant="destructive"
              loading={remove.isPending}
              onClick={() => deleting && remove.mutate(deleting)}
            >
              {t("Delete account")}
            </Button>
          </>
        }
      >
        {deleting && memberships(deleting).length > 0 && (
          <p>
            {t("Account groups")}:{" "}
            {memberships(deleting)
              .map((group) => group.name)
              .join(", ")}
          </p>
        )}
        <ErrorNotice error={remove.error} />
      </ModalFrame>
      {onboarding && (
        <GroupOnboarding
          account={onboarding}
          groups={groups.filter(
            (group) =>
              group.provider === onboarding.provider &&
              !memberships(onboarding).includes(group),
          )}
          onSaved={(group) => {
            setConfirmation(
              t("Added {{account}} to {{group}}.", {
                account: onboarding.name,
                group: group.name,
              }),
            );
            setOnboarding(null);
          }}
          close={() => setOnboarding(null)}
        />
      )}
      {signingOut && (
        <ManagedLogout account={signingOut} close={() => setSigningOut(null)} />
      )}
      {reset && (
        <ResetVoucher
          key={reset.id}
          account={reset}
          pending={pendingRedemptions[reset.id]}
          remember={(attempt) => rememberRedemption(reset.id, attempt)}
          close={() => setReset(null)}
        />
      )}
    </section>
  );
}

function ManagedLogout({
  account,
  close,
}: {
  account: Account;
  close: () => void;
}) {
  const logout = useLogout(account.provider, account.id, close);
  return (
    <LogoutDialog
      open
      setLogoutOpen={close}
      provider={account.name}
      managed
      logout={logout}
    />
  );
}

function CatalogNotice({
  catalog,
}: {
  catalog: ReturnType<typeof useSubscriptions>;
}) {
  const { t } = useTranslation();
  if (catalog.error)
    return (
      <ErrorNotice error={catalog.error} retry={() => void catalog.refetch()} />
    );
  if (!catalog.data) return null;
  const { providers, accounts } = catalog.data;
  if (
    providers?.length &&
    accounts.every(
      (view) =>
        view.provider_installed === false ||
        providers.some(
          (provider) => provider.provider === view.account.provider,
        ),
    )
  )
    return null;
  return (
    <div className={styles.row} role="alert">
      {t("Provider details unavailable")}
      <Button variant="outline" onClick={() => void catalog.refetch()}>
        {t("Retry")}
      </Button>
    </div>
  );
}

export function AccountGroups() {
  const { t } = useTranslation();
  const catalog = useSubscriptions(true, true);
  const connections =
    catalog.data?.providers?.filter((item) => item.supports_groups) ?? [];
  const [params, setParams] = useSearchParams();
  const [filter, setFilter] = useState("");
  const id = params.get("group");
  const accounts = catalog.data?.accounts ?? [];
  const groups =
    catalog.data?.groups.filter((item) =>
      `${item.name} ${item.provider}`
        .toLowerCase()
        .includes(filter.toLowerCase()),
    ) ?? [];
  const sources = useSources(!!id);
  const drafts = useContext(DraftContext);
  const draftPath = params.get("draft");
  if (
    id === "new" &&
    draftPath?.startsWith("subscription_groups/") &&
    drafts.has(draftPath)
  ) {
    const path = draftPath;
    return <SourceDocument key={path} path={path} isNew accountGroup />;
  }
  if (id && id !== "new") {
    const path = sources.data?.sources.find(
      (item) =>
        item.resource_kind === "subscription_group" &&
        item.resource_ids.includes(id),
    )?.relative_path;
    if (path) return <SourceDocument key={path} path={path} accountGroup />;
    return (
      <>
        <Link to={groupPath()}>{t("Account groups")}</Link>
        <ErrorNotice
          error={sources.error}
          retry={() => void sources.refetch()}
        />
        {!sources.error && (
          <p role="status">
            {sources.isPending ? t("Loading groups…") : t("Group not found.")}
          </p>
        )}
      </>
    );
  }
  return (
    <section className={styles.section} aria-label={t("Account groups")}>
      <CatalogNotice catalog={catalog} />
      {catalog.isPending && <p role="status">{t("Loading groups…")}</p>}
      <div className={styles.listToolbar}>
        {!catalog.data?.groups.length && (
          <p className={styles.help}>
            {t("Combine accounts from the same provider.")}
          </p>
        )}
        {!!catalog.data?.groups.length && (
          <SearchField
            label={t("Search groups")}
            value={filter}
            onChange={setFilter}
          />
        )}
        {connections.length > 0 && (
          <NewResourceButton
            kind="subscription_group"
            label={t("Add group")}
            initial={{ provider: connections[0].provider }}
          />
        )}
      </div>
      <DraftLinks kinds={["subscription_group"]} search={filter} />
      <div className={styles.rows}>
        {groups.map((item) => (
          <article key={item.id} className={styles.row}>
            <div className={styles.identity}>
              <strong>{item.name}</strong>
              <span>
                {connections.find(
                  (connection) => connection.provider === item.provider,
                )?.label ?? item.provider}{" "}
                ·{" "}
                {item.strategy === "weighted" ? t("By weight") : t("In order")}{" "}
                ·{" "}
                {item.accounts?.length === 1
                  ? t("1 account")
                  : t("{{count}} accounts", {
                      count: item.accounts?.length ?? 0,
                    })}
                {item.allow_credits
                  ? ` · ${t("Credits allowed")}`
                  : ` · ${t("Included allowance only")}`}
              </span>
              <div className={styles.members}>
                {item.accounts?.map((member) => {
                  const view = accounts.find(
                    (entry) => entry.account.id === member.account,
                  );
                  const status =
                    view &&
                    accountStatus(
                      view.authentication,
                      view.account.enabled,
                      view.usage,
                    );
                  const detail =
                    status?.kind === "connected"
                      ? status.stale
                        ? t(
                            status.refreshFailed
                              ? "Usage refresh failed"
                              : "Last known usage",
                          )
                        : compactAllowance(view?.usage.usage)
                      : status && t(status.label);
                  return (
                    <span key={member.account} data-tone={status?.tone}>
                      {view?.account.name ??
                        (catalog.isSuccess
                          ? t("{{value}} (unavailable)", {
                              value: member.account,
                            })
                          : member.account)}
                      {detail && (
                        <span className={styles.memberDetail}> · {detail}</span>
                      )}
                      {item.strategy === "weighted"
                        ? ` ×${member.weight ?? 1}`
                        : ""}
                    </span>
                  );
                })}
              </div>
            </div>
            <Button
              variant="ghost"
              onClick={() => setParams({ tab: "groups", group: item.id })}
            >
              {t("Manage group")}
            </Button>
          </article>
        ))}
        {catalog.isSuccess && !!connections.length && !groups.length && (
          <p className={layout.emptySection}>
            {catalog.data?.groups.length
              ? t("No matching groups.")
              : t("No account groups yet.")}
          </p>
        )}
      </div>
    </section>
  );
}

function ResetVoucher({
  account,
  pending,
  remember,
  close,
}: {
  account: Account;
  pending?: VoucherAttempt;
  remember: (attempt?: VoucherAttempt) => void;
  close: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const [selection, setSelection] = useState<VoucherAttempt | undefined>(
    pending,
  );
  const vouchers = useQuery({
    queryKey: ["reset-vouchers", account.id],
    queryFn: () =>
      result(
        client.GET("/api/subscriptions/accounts/{account_id}/reset-vouchers", {
          params: { path: { account_id: account.id } },
        }),
      ),
    retry: false,
  });
  const redeem = useMutation({
    mutationFn: (attempt: VoucherAttempt) =>
      result(
        client.POST("/api/subscriptions/accounts/{account_id}/reset", {
          params: { path: { account_id: account.id } },
          body: {
            account_id: attempt.accountId,
            credit_id: attempt.voucher.id,
            redeem_request_id: attempt.requestId,
          },
        }),
      ),
    retry: false,
    onSuccess: () => {
      remember();
      void queries.invalidateQueries({ queryKey: ["subscriptions"] });
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status < 500) remember();
    },
  });
  const available = availableVouchers(vouchers.data?.reset_credits);
  const cancelRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (selection) cancelRef.current?.focus();
  }, [selection]);
  return (
    <ModalFrame
      open
      onOpenChange={(open, details) => {
        if (open) return;
        if (redeem.isPending) details.cancel();
        else close();
      }}
      title={
        redeem.isSuccess
          ? t("Voucher result - {{name}}", { name: account.name })
          : selection
            ? t("Use voucher - {{name}}?", { name: account.name })
            : t("Reset vouchers - {{name}}", { name: account.name })
      }
      description={
        redeem.isSuccess
          ? undefined
          : selection
            ? t(
                "This consumes one voucher to reset this account’s included allowance.",
              )
            : t(
                "Use a voucher to reset your included allowance. Earliest expiry first.",
              )
      }
      closeLabel={t("Close")}
      footer={
        selection &&
        !redeem.isSuccess && (
          <>
            <Button
              variant="ghost"
              ref={cancelRef}
              disabled={!!pending || !redeem.isIdle}
              onClick={() => setSelection(undefined)}
            >
              {t("Cancel")}
            </Button>
            <Button
              disabled={redeem.isPending}
              loading={redeem.isPending}
              onClick={() => {
                remember(selection);
                redeem.mutate(selection);
              }}
            >
              {(pending && redeem.isIdle) || redeem.isError
                ? t("Retry use voucher")
                : t("Use voucher")}
            </Button>
          </>
        )
      }
    >
      <div className={styles.form}>
        <ErrorNotice errors={[vouchers.error, redeem.error]} />
        {vouchers.isPending && (
          <p role="status">{t("Checking available vouchers…")}</p>
        )}
        {vouchers.data?.reset_unavailable && (
          <p>{vouchers.data.reset_unavailable}</p>
        )}
        {!selection && !redeem.isSuccess && (
          <>
            {vouchers.data?.reset_credits && !available.length && (
              <p>{t("No available reset vouchers.")}</p>
            )}
            {!!available.length && (
              <ul
                className={styles.voucherList}
                aria-label={t("Available reset vouchers")}
              >
                {available.map((item) => (
                  <li key={item.id} className={styles.voucherRow}>
                    <VoucherDetails voucher={item} />
                    <Button
                      variant="outline"
                      onClick={() =>
                        setSelection({
                          voucher: item,
                          accountId: vouchers.data!.account_id,
                          requestId: crypto.randomUUID(),
                        })
                      }
                    >
                      {t("Use")}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
        {selection && !redeem.isSuccess && (
          <>
            <div className={styles.voucherRow}>
              <VoucherDetails voucher={selection.voucher} />
            </div>
            <p className={styles.quotaDetail}>
              {t("Account: {{name}} - {{id}}", {
                name: account.name,
                id: selection.accountId,
              })}
            </p>
          </>
        )}
        {redeem.isSuccess && (
          <p role="status">
            {redeem.data.code.replaceAll("_", " ")} -{" "}
            {t("{{count}} windows reset", { count: redeem.data.windows_reset })}
          </p>
        )}
      </div>
    </ModalFrame>
  );
}

function VoucherDetails({ voucher }: { voucher: Schema<"ResetCredit"> }) {
  const { t } = useTranslation();
  return (
    <div className={styles.voucherDetails}>
      <strong>{voucher.title || t("Reset voucher")}</strong>
      {voucher.description && <p>{voucher.description}</p>}
      <span>
        {voucher.expires_at
          ? t("Expires {{time}}", {
              time: quotaTime(Date.parse(voucher.expires_at)),
            })
          : t("Expiry not provided")}
      </span>
    </div>
  );
}
