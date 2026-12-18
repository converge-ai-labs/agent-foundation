import { ArrowCounterClockwise } from "@phosphor-icons/react";
import { useAppNotifications } from "../app-plugins/notification-presenter";
import { canConnect, isStandalone, pageLifecycle } from "../page-lifecycle";
import { useTranslation } from "../i18n";
import { scheduleHref } from "../schedules/queries";
import { appText } from "../app-plugins/contract";
import { useAppRegistry } from "../app-plugins/registry";
import { useAppearance } from "../appearance/react";
import { isCompanionSelection } from "../appearance/model";
import { SettingsChoice, SettingsRow, SettingsSection } from "./settings";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useMatch, useNavigate } from "react-router";
import { fitVisualViewport } from "./visual-viewport";
import { useQueryClient } from "@tanstack/react-query";
import {
  Button,
  SegmentedControl,
  Switch,
  ToastProvider,
  useToast,
} from "a13n-ui";
import type { Schema } from "../transport/client";
import { readPreference, writePreference } from "./preferences";
import { TransportContext } from "../transport/context";
import {
  PushError,
  disablePush,
  enablePush,
  reportPushActivity,
  isPushStorageEvent,
  pushActivityInterval,
  pushSubscriptionId,
  supportsPush,
  testPush,
  notificationAudience,
  type NotificationAudience,
  notificationScope,
  type NotificationScope,
} from "./push";
import { currentBrowserId } from "./notification-browser";
import { PageHeader } from "./ui";
import { inboxTarget } from "../inbox-target";
import styles from "./notifications.module.css";

type Permission = NotificationPermission | "unavailable" | "install-required";
type Background = "disabled" | "checking" | "enabled" | "error";
type SummaryEvent = Schema<"SummaryInvalidation">;
type NoticeStatus = Schema<"RootOperationNotice">["status"];

function noticeTitle(
  t: ReturnType<typeof useTranslation>["t"],
  {
    status,
    name,
    bot,
    message,
  }: { status: NoticeStatus; name?: string; bot: boolean; message: boolean },
) {
  if (bot && message) return t("New message from Bot");
  if (bot && status === "suspended") return t("Bot needs your response");
  const state = {
    completed: t("Task completed"),
    failed: t("Task failed"),
    suspended: t("Your input is needed"),
    goal_verified: t("Goal verified by the Agent"),
    goal_incomplete: t("Goal not verified"),
  }[status];
  return `${state} - ${Array.from(name || t("Chat"))
    .slice(0, 80)
    .join("")}`;
}

function NoticeTitle(props: Parameters<typeof noticeTitle>[1]) {
  const { t } = useTranslation();
  return <>{noticeTitle(t, props)}</>;
}

function InboxNoticeTitle({ title }: { title: string }) {
  const { t } = useTranslation();
  return (
    <>
      {t("New in Inbox")} - {Array.from(title).slice(0, 80).join("")}
    </>
  );
}

function NoticeActionLabel({ message = false }: { message?: boolean }) {
  const { t } = useTranslation();
  const label = message ? t("View message") : t("Open chat");
  return (
    <>
      <span className="sr-only">{label}</span>
      <span aria-hidden="true" className={styles.desktopLabel}>
        {label}
      </span>
      <span aria-hidden="true" className={styles.mobileLabel}>
        {t("Open")}
      </span>
    </>
  );
}
const ENABLED = "notifications.enabled";
const PROMPT_DISMISSED = "notifications.prompt-dismissed";
export function notificationPermission(): Permission {
  if (!window.isSecureContext) return "unavailable";
  const appleMobile =
    /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  // Prefer capability detection; the platform hint only explains missing APIs.
  if (appleMobile && !isStandalone() && !supportsPush())
    return "install-required";
  return supportsPush() ? Notification.permission : "unavailable";
}

type Notifications = {
  enabled: boolean;
  scope: NotificationScope;
  audience: NotificationAudience;
  setAudience: (value: NotificationAudience) => void;
  setScope: (value: NotificationScope) => void;
  permission: Permission;
  requesting: boolean;
  error: string;
  testStatus: string;
  background: Background;
  setEnabled: (value: boolean) => void;
  request: () => Promise<void>;
  test: () => void;
  receive: (event: SummaryEvent) => void;
  presentation?: ReactNode;
  setCompanionAnchor(node: HTMLElement | null): void;
};
const NotificationsContext = createContext<Notifications | null>(null);
export const useNotifications = () => useContext(NotificationsContext);

export function NotificationsProvider({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <ToastProvider
      closeLabel={t("Dismiss notification")}
      viewportLabel={t("Notifications")}
    >
      <NotificationState>{children}</NotificationState>
    </ToastProvider>
  );
}
function NotificationState({ children }: { children: ReactNode }) {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage;
  const { present, presentation, setCompanionAnchor } = useAppNotifications();
  const [audience, updateAudience] = useState(notificationAudience);
  const [scope, updateScope] = useState(notificationScope);
  const frame = useRef<HTMLDivElement>(null);
  useEffect(
    () => (frame.current ? fitVisualViewport(frame.current) : undefined),
    [],
  );
  const [enabled, updateEnabled] = useState(
    () => readPreference(ENABLED, "true") !== "false",
  );
  const [promptDismissed, setPromptDismissed] = useState(
    () => readPreference(PROMPT_DISMISSED, "false") === "true",
  );
  const dismissPrompt = () => {
    writePreference(PROMPT_DISMISSED, "true");
    setPromptDismissed(true);
  };
  const [permission, setPermission] = useState(notificationPermission);
  const [requesting, setRequesting] = useState(false);
  const [error, updateError] = useState<{
    text: string;
    raw?: boolean;
    push?: PushError;
  }>({
    text: "",
  });
  const setError = (text: string, raw = false, push?: PushError) =>
    updateError({ text, raw, push });
  const [testStatus, setTestStatus] = useState("");
  const [background, setBackground] = useState<Background>(() =>
    pushSubscriptionId() ? "checking" : "disabled",
  );
  const [refreshVersion, refreshSubscription] = useState(0);
  const transport = useContext(TransportContext);
  const navigate = useNavigate();
  const settings = useMatch("/settings/*");
  const botPage = useMatch("/bot");
  const viewedThread =
    useMatch("/threads/:threadId/*")?.params.threadId ??
    (botPage ? "thread_bot" : undefined);
  const queries = useQueryClient();
  const toast = useToast();
  const seen = useRef(new Set<string>());
  const alive = useRef(false);
  const current = useRef({
    enabled,
    navigate,
    toast,
    background,
    viewedThread,
    audience,
    scope,
  });
  current.current = {
    enabled,
    navigate,
    toast,
    background,
    viewedThread,
    audience,
    scope,
  };
  useEffect(() => {
    alive.current = true;
    const refresh = () => {
      setPermission(notificationPermission());
      updateScope(notificationScope());
      updateAudience(notificationAudience());
      if (document.visibilityState === "visible")
        refreshSubscription((version) => version + 1);
      updateEnabled(
        readPreference(ENABLED, String(current.current.enabled)) !== "false",
      );
    };
    const refreshStorage = (event: StorageEvent) => {
      if (isPushStorageEvent(event)) refresh();
    };
    window.addEventListener("focus", refresh);
    window.addEventListener("storage", refreshStorage);
    window.addEventListener("online", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      alive.current = false;
      window.removeEventListener("focus", refresh);
      window.removeEventListener("storage", refreshStorage);
      window.removeEventListener("online", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);
  useEffect(() => {
    if (requesting) return;
    if (!pushSubscriptionId()) {
      setBackground("disabled");
      return;
    }
    if (!transport) return;
    let active = true;
    setBackground("checking");
    const sync =
      enabled && permission === "granted"
        ? enablePush(transport, false)
        : disablePush(transport);
    void sync
      .then(() => {
        if (active) {
          setBackground(pushSubscriptionId() ? "enabled" : "disabled");
          updateError((previous) =>
            previous.text ===
            "Background alerts are paused. Reconnect to resume delivery."
              ? { text: "" }
              : previous,
          );
        }
      })
      .catch(() => {
        if (active) {
          setBackground("error");
          setError(
            "Background alerts are paused. Reconnect to resume delivery.",
          );
        }
      });
    return () => {
      active = false;
    };
  }, [
    transport,
    enabled,
    permission,
    refreshVersion,
    requesting,
    scope,
    audience,
    language,
  ]);
  useEffect(() => {
    if (!transport || !enabled || permission !== "granted" || requesting)
      return;
    let pending: AbortController | undefined;
    let timer: number | undefined;
    const pulse = () => {
      if (pending || !canConnect()) return;
      const controller = new AbortController();
      pending = controller;
      void reportPushActivity(transport, controller.signal)
        .catch(() => undefined)
        .then((nextAt) => {
          if (pending !== controller) return;
          pending = undefined;
          // The shared Web Lock can delay the start; schedule from the actual
          // attempt instead of a timer anchored before acquiring the lock.
          timer = window.setTimeout(
            pulse,
            nextAt === undefined
              ? pushActivityInterval
              : Math.max(0, nextAt - Date.now()),
          );
        });
    };
    const stop = () => {
      pending?.abort();
      pending = undefined;
      window.clearTimeout(timer);
      timer = undefined;
    };
    const update = () => {
      if (!canConnect()) return stop();
      window.clearTimeout(timer);
      timer = undefined;
      pulse();
    };
    const unsubscribe = pageLifecycle.subscribe(update);
    update();
    return () => {
      unsubscribe();
      stop();
    };
  }, [transport, enabled, permission, requesting, background]);
  const setEnabled = (value: boolean) => {
    current.current.enabled = value;
    writePreference(ENABLED, String(value));
    updateEnabled(value);
    if (value) {
      writePreference(PROMPT_DISMISSED, "false");
      setPromptDismissed(false);
    }
    setPermission(notificationPermission());
    setError("");
    setTestStatus("");
    if (!value) {
      current.current.background = "disabled";
      setBackground("disabled");
      void disablePush(transport ?? undefined)
        .then(() => setBackground("disabled"))
        .catch(() => {
          setBackground("error");
          setError(
            "Could not confirm background notifications were disabled. Check browser site permissions and try again.",
          );
        });
    }
  };
  const setAudience = (value: NotificationAudience) => {
    current.current.audience = value;
    writePreference("notifications.audience", value);
    updateAudience(value);
  };
  const setScope = (value: NotificationScope) => {
    current.current.scope = value;
    writePreference("notifications.scope", value);
    updateScope(value);
  };
  const request = async () => {
    if (
      requesting ||
      !transport ||
      ["denied", "unavailable", "install-required"].includes(
        notificationPermission(),
      )
    )
      return;
    setEnabled(true);
    setRequesting(true);
    try {
      await enablePush(transport);
      if (alive.current)
        setBackground(pushSubscriptionId() ? "enabled" : "disabled");
      if (alive.current) setPermission(notificationPermission());
    } catch (failure) {
      if (alive.current) {
        setBackground("error");
        setPermission(notificationPermission());
        setError(
          failure instanceof Error
            ? failure.message
            : "Notification setup failed. Check this site's browser settings.",
          failure instanceof Error && !(failure instanceof PushError),
          failure instanceof PushError ? failure : undefined,
        );
      }
    } finally {
      if (alive.current) setRequesting(false);
    }
  };
  const translate = useRef(t);
  translate.current = t;
  const receive = useCallback(
    (event: SummaryEvent) => {
      const acceptsOrigin = (id: string | null | undefined) =>
        current.current.audience === "workspace" ||
        (!!id && id === currentBrowserId());
      const notice = event.notice;
      const threadId = event.root_thread_id;
      if (alive.current && event.kind === "inbox" && event.inbox && threadId) {
        const item = event.inbox;
        const id = `${event.epoch}:${item.item_id}`;
        if (seen.current.has(id)) return;
        seen.current.add(id);
        if (!acceptsOrigin(item.origin_browser_id)) return;
        const { scope, viewedThread } = current.current;
        if (scope === "bot" && threadId !== "thread_bot") return;
        if (viewedThread === threadId) return;
        const open = () =>
          current.current.navigate(inboxTarget(threadId, item.item_id));
        const title = `${translate.current("New in Inbox")} - ${Array.from(item.title).slice(0, 80).join("")}`;
        present(
          {
            id,
            kind: "inbox",
            status: item.kind,
            title,
            message: item.brief,
            threadId,
            projectId: item.project_id ?? undefined,
            inboxItemId: item.item_id,
            timeout: item.kind === "needs_human" ? 0 : 8000,
            open,
          },
          (timeout, notice) => {
            if (!alive.current) return notice.dismiss();
            current.current.toast.add({
              id,
              title: <InboxNoticeTitle title={item.title} />,
              description: item.brief,
              type: item.kind === "needs_human" ? "warning" : "info",
              timeout,
              onClose: notice.dismiss,
              actionProps: {
                children: <NoticeActionLabel message />,
                onClick: notice.open,
              },
            });
          },
        );
        return;
      }
      if (
        !alive.current ||
        !notice ||
        !threadId ||
        event.kind !== "root_operation"
      )
        return;
      const bot = threadId === "thread_bot";
      const message = bot && !!notice.message_id;
      const id = `${event.epoch}:${notice.message_id ?? notice.receipt_id}`;
      if (seen.current.has(id)) return;
      seen.current.add(id);
      if (seen.current.size > 256)
        seen.current.delete(seen.current.values().next().value!);
      if (!acceptsOrigin(notice.origin_browser_id)) return;
      if (current.current.scope === "inbox") return;
      if (current.current.scope === "bot" && !bot) return;
      // The viewed conversation owns its feedback. Consume the identity above
      // so navigation cannot replay a suppressed notice; server Push is independent.
      if (current.current.viewedThread === threadId) return;
      const detail = queries.getQueryData<Schema<"ThreadDetail">>([
        "thread",
        threadId,
        "detail",
      ]);
      const origin = notice.schedule_origin;
      const name =
        origin?.name_snapshot ||
        detail?.thread.title ||
        detail?.thread.excerpt?.first_input;
      const path = origin
        ? scheduleHref(origin.schedule_id, origin.occurrence_id)
        : bot
          ? "/bot"
          : `/threads/${encodeURIComponent(threadId)}`;
      const open = () => current.current.navigate(path);
      const title = noticeTitle(translate.current, {
        status: notice.status,
        name,
        bot,
        message,
      });
      present(
        {
          id,
          kind: "root_operation",
          status: notice.status,
          title,
          message: notice.brief,
          threadId,
          projectId: notice.project_id ?? undefined,
          timeout: notice.status === "suspended" ? 0 : 8000,
          open,
        },
        (timeout, delivery) => {
          if (!alive.current) return delivery.dismiss();
          current.current.toast.add({
            id,
            title: (
              <NoticeTitle
                status={notice.status}
                name={name}
                bot={bot}
                message={message}
              />
            ),
            description: notice.brief,
            type: message
              ? "info"
              : notice.status === "failed"
                ? "error"
                : notice.status === "suspended" ||
                    notice.status === "goal_incomplete"
                  ? "warning"
                  : "success",
            timeout,
            onClose: delivery.dismiss,
            actionProps: {
              children: <NoticeActionLabel message={message} />,
              onClick: delivery.open,
            },
          });
        },
      );
    },
    [queries, present],
  );
  const test = () => {
    setError("");
    setTestStatus("");
    if (background === "enabled" && pushSubscriptionId() && transport) {
      setTestStatus("Sending through the background push service…");
      void testPush(transport)
        .then(() => {
          if (alive.current)
            setTestStatus(
              "Test accepted by the push service; delivery is not confirmed. Check your device for the notification.",
            );
        })
        .catch((failure: unknown) => {
          if (!alive.current) return;
          setTestStatus("");
          setBackground("error");
          setError(
            failure instanceof Error
              ? failure.message
              : "Background notification test failed.",
            failure instanceof Error && !(failure instanceof PushError),
            failure instanceof PushError ? failure : undefined,
          );
        });
      return;
    }
  };
  const value = {
    enabled,
    scope,
    setScope,
    audience,
    setAudience,
    permission,
    requesting,
    error: error.push?.registration
      ? t("{{message}} {{guidance}} Browser detail: {{detail}}", {
          message: t(
            "Browser push registration failed before a subscription could be saved to Harness UI.",
          ),
          guidance: t(error.push.registration.guidance),
          detail: error.push.registration.detail,
        })
      : error.text
        ? error.raw
          ? error.text
          : t(error.text)
        : "",
    testStatus: testStatus ? t(testStatus) : "",
    background,
    setEnabled,
    request,
    test,
    receive,
    presentation,
    setCompanionAnchor,
  };
  return (
    <NotificationsContext value={value}>
      <div className={styles.frame} ref={frame}>
        {children}
        {enabled &&
          !promptDismissed &&
          !settings &&
          !requesting &&
          background !== "checking" &&
          (permission !== "granted" ||
            (supportsPush() &&
              (background === "disabled" || background === "error"))) && (
            <PermissionToast onDismiss={dismissPrompt} />
          )}
      </div>
    </NotificationsContext>
  );
}

const permissionLabels: Record<Permission, string> = {
  default: "Not yet allowed",
  granted: "Allowed",
  denied: "Blocked by browser",
  unavailable: "Unavailable here",
  "install-required": "Open from Home Screen",
};
const backgroundLabels: Record<Background, string> = {
  disabled: "Not enabled",
  checking: "Checking subscription…",
  enabled: "Enabled on this device",
  error: "Subscription needs attention",
};
function PermissionDescription({ permission }: { permission: Permission }) {
  const { t } = useTranslation();
  return (
    <>
      {permission === "install-required"
        ? t(
            "Add Harness to your Home Screen and open it there to enable alerts. Requires iOS or iPadOS 16.4 or later.",
          )
        : permission === "denied"
          ? t(
              "Allow notifications in this site's browser settings or the Home Screen app's system settings.",
            )
          : permission === "unavailable"
            ? t(
                "Use a supported browser on HTTPS or localhost. In-app notices remain available.",
              )
            : t(
                "Get alerts when an agent finishes, fails, or needs your input.",
              )}
    </>
  );
}
function PermissionToast({ onDismiss }: { onDismiss: () => void }) {
  const { t } = useTranslation();
  const notifications = useNotifications()!;
  const toast = useToast();
  const navigate = useNavigate();
  const latest = useRef({ onDismiss, navigate, toast });
  latest.current = { onDismiss, navigate, toast };
  const issue = notifications.background === "error";
  useEffect(() => {
    let active = true;
    const manager = latest.current.toast;
    const id = manager.add({
      id: "notification-setup",
      title: issue
        ? t("Background alerts paused")
        : t("Get task notifications"),
      description: issue
        ? t("Alerts still appear here. Reconnect in Settings.")
        : t("Get notified when a task finishes or needs your input."),
      type: issue ? "warning" : "info",
      timeout: 8000,
      actionProps: {
        children: t("Settings"),
        onClick: () => {
          latest.current.onDismiss();
          latest.current.navigate("/settings/notifications");
        },
      },
      onClose: () => {
        if (active) latest.current.onDismiss();
      },
    });
    return () => {
      active = false;
      manager.close(id);
    };
  }, [issue, t]);
  return null;
}
function ForegroundPresentation() {
  const { t, i18n } = useTranslation();
  const {
    appearance: { companion, companionPosition },
    store,
  } = useAppearance();
  const { apps, issues } = useAppRegistry();
  const options = [
    { value: "current", label: t("Current presentation") },
    { value: "default", label: t("Default (desktop pet)") },
  ];
  for (const { entry, contribution } of apps) {
    const companions =
      contribution.overlays?.filter((item) => item.managedCompanion) ?? [];
    for (const { id, label } of companions) {
      if (
        issues.some(
          (issue) =>
            issue.appId === entry.app_id && issue.slot === `overlay:${id}`,
        )
      )
        continue;
      options.push({
        value: `${entry.app_id}:${id}`,
        label: label
          ? appText(label, i18n.resolvedLanguage ?? "en")
          : companions.length === 1
            ? entry.name
            : `${entry.name} (${id})`,
      });
    }
  }
  if (!options.some(({ value }) => value === companion))
    options.push({
      value: companion,
      label: t("{{ref}} (unavailable)", { ref: companion }),
    });
  return (
    <SettingsRow
      controlId="foreground-presentation"
      label={t("Foreground presentation")}
    >
      <div className={styles.presentationControl}>
        <SettingsChoice
          id="foreground-presentation"
          hideLabel
          label={t("Foreground presentation")}
          value={companion}
          options={options}
          onValueChange={(value) => {
            if (isCompanionSelection(value)) store.setCompanion(value);
          }}
        />
        {companion === "default" && (
          <Button
            variant="ghost"
            size="icon"
            tooltip
            aria-label={t("Reset desktop pet position")}
            disabled={companionPosition === null}
            onClick={() => store.setCompanionPosition(null)}
          >
            <ArrowCounterClockwise size={16} />
          </Button>
        )}
      </div>
    </SettingsRow>
  );
}

export function NotificationSettings({
  embedded = false,
}: {
  embedded?: boolean;
}) {
  const { t } = useTranslation();
  const notifications = useNotifications()!;
  const pushReady =
    notifications.enabled &&
    notifications.permission === "granted" &&
    supportsPush();
  const backgroundLabel = pushSubscriptionId()
    ? t("Reconnect background notifications")
    : t("Enable background notifications");
  return (
    <div className={styles.settings}>
      {!embedded && (
        <PageHeader
          title={t("Notifications")}
          description={t(
            "Bot messages, Inbox items, task results and requests for your input on this browser.",
          )}
        />
      )}
      <SettingsSection
        variant="grouped"
        title={embedded ? t("Notifications") : undefined}
      >
        <ForegroundPresentation />
        <SettingsRow
          label={t("Enable browser notifications")}
          stackOnNarrow={false}
          controlId="desktop-notifications"
          description={t(
            "Enable system alerts on this browser. Previews may appear on your lock screen.",
          )}
        >
          <Switch
            id="desktop-notifications"
            checked={notifications.enabled}
            onCheckedChange={notifications.setEnabled}
          />
        </SettingsRow>
        <SettingsRow
          label={t("Receive notifications from")}
          description={t("My runs are those started from this browser.")}
        >
          <SegmentedControl
            label={t("Receive notifications from")}
            value={notifications.audience}
            onValueChange={(value) => {
              if (value === "workspace" || value === "mine")
                notifications.setAudience(value);
            }}
            options={[
              { value: "workspace", label: t("Entire workspace") },
              { value: "mine", label: t("My runs only") },
            ]}
          />
        </SettingsRow>
        <SettingsRow
          label={t("Notify me about")}
          description={t(
            "Applies to in-app notices and background notifications on this browser.",
          )}
        >
          <SegmentedControl
            label={t("Notification scope")}
            value={notifications.scope}
            onValueChange={(value) => {
              if (value === "all" || value === "bot" || value === "inbox")
                notifications.setScope(value);
            }}
            options={[
              { value: "all", label: t("All") },
              { value: "inbox", label: t("Inbox only") },
              { value: "bot", label: t("Bot only") },
            ]}
          />
        </SettingsRow>
        <SettingsRow
          label={t("Browser permission")}
          description={
            notifications.permission !== "granted" && (
              <PermissionDescription permission={notifications.permission} />
            )
          }
        >
          <div className={styles.state}>
            <span className={styles.status}>
              {t(permissionLabels[notifications.permission])}
            </span>
            {notifications.enabled &&
              notifications.permission === "default" && (
                <Button
                  variant="outline"
                  onClick={() => void notifications.request()}
                  loading={notifications.requesting}
                >
                  {t("Enable alerts")}
                </Button>
              )}
          </div>
        </SettingsRow>
        <SettingsRow
          label={t("Background delivery")}
          description={
            notifications.background === "enabled"
              ? t(
                  "Alerts stay active for six hours after your last visit on this device.",
                )
              : notifications.permission !== "granted"
                ? t(
                    "Needs notification permission. In-app notices remain available.",
                  )
                : t(
                    "Without working push delivery, only in-app notices are available while WebUI is open.",
                  )
          }
        >
          <div className={styles.state}>
            <span className={styles.status}>
              {t(backgroundLabels[notifications.background])}
            </span>
            {pushReady && (
              <Button
                onClick={() => void notifications.request()}
                loading={notifications.requesting}
                variant={
                  notifications.background === "enabled" ? "outline" : "default"
                }
                aria-label={backgroundLabel}
              >
                {pushSubscriptionId() ? t("Reconnect") : t("Enable")}
              </Button>
            )}
          </div>
        </SettingsRow>
        <SettingsRow
          label={t("Test notification")}
          description={t("Send an alert to check delivery on this device.")}
        >
          <Button
            variant="outline"
            aria-label={t("Send test notification")}
            disabled={
              !notifications.enabled ||
              notifications.permission !== "granted" ||
              notifications.requesting ||
              notifications.background !== "enabled"
            }
            onClick={notifications.test}
          >
            {t("Send test")}
          </Button>
        </SettingsRow>
      </SettingsSection>
      {notifications.error && (
        <p role="alert" className={styles.message}>
          {notifications.error}
        </p>
      )}
      {notifications.testStatus && (
        <p role="status" className={styles.message}>
          {notifications.testStatus}
        </p>
      )}
      <details className={styles.details}>
        <summary>{t("Delivery help")}</summary>
        <p>
          {t(
            "Keep the server running and connected to your browser's push service.",
          )}
        </p>
        <ul>
          <li>
            {t(
              "iPhone / iPad: in Safari, choose Share → Add to Home Screen. Enable notifications in the installed app.",
            )}
          </li>
          <li>
            {t(
              "Android: allow notifications for this site and Chrome. Battery limits, force-stop and Do Not Disturb may block alerts.",
            )}
          </li>
          <li>
            {t(
              "Delivery stays active for six hours after a visible visit. Missed alerts are not replayed.",
            )}
          </li>
        </ul>
        <p>
          {t(
            "In-app notices still work without permission. System alerts may also appear for the chat you are viewing.",
          )}
        </p>
      </details>
    </div>
  );
}
