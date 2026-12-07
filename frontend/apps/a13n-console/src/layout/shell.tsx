import {
  Button,
  Logo,
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSub,
  SidebarMenuSubButton,
  SidebarMenuSubItem,
  SidebarProvider,
  Tooltip,
  TooltipPopup,
  TooltipTrigger,
  useSidebar,
  Wordmark,
} from "a13n-ui";
import {
  CaretDownIcon,
  KeyIcon,
  type Icon as PhosphorIcon,
  ListIcon,
  SidebarSimpleIcon,
  XIcon,
} from "@phosphor-icons/react";
import {
  Suspense,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { useTranslation } from "react-i18next";
import { NavLink, Outlet, useLocation } from "react-router";
import { Loading } from "../shared/feedback";
import { appIcons } from "../app-plugins/navigation-icons";
import { useAppPlugins } from "../app-plugins/registry";
import { appText, type LoadedApp, type AppPage } from "../app-plugins/types";
import { SessionRouteLoading } from "../features/conversations/session-feedback";
import { routeSkeleton } from "./navigation";
import { AccountMenu } from "./account-menu";
import { navigationGroups } from "./navigation";
import { usePageTitle } from "./page-title";
import { useAccess, useWorkspace } from "./workspace";
import {
  WorkspaceComposer,
  ComposerShortcut,
} from "../features/agents/workspace-composer";
import { WorkspaceMenu } from "./workspace-menu";
import styles from "./layout.module.css";
const SIDEBAR_STATE_KEY = "a13n-console-sidebar";
function PageOutlet() {
  const { pathname } = useLocation();
  // Route transitions to a known destination keep its layout while it loads.
  const skeleton = routeSkeleton(pathname);
  const session = /^\/workspace\/[^/]+\/sessions\/(?!new(?:\/|$))[^/]+/.test(
    pathname,
  );
  return (
    <main
      id="main-content"
      tabIndex={-1}
      className="min-h-0 min-w-0 flex-1 focus:outline-none"
    >
      <Suspense
        fallback={
          session ? (
            <SessionRouteLoading />
          ) : skeleton ? (
            <Loading
              page
              variant={skeleton.variant}
              columns={skeleton.columns}
            />
          ) : (
            <Loading page />
          )
        }
      >
        <Outlet />
      </Suspense>
    </main>
  );
}
export function Shell() {
  const location = useLocation();
  const { workspace, can } = useAccess();
  usePageTitle(workspace?.name);
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem(SIDEBAR_STATE_KEY) === "collapsed";
    } catch {
      return false;
    }
  });
  const updateCollapsed = (value: boolean) => {
    setCollapsed(value);
    try {
      localStorage.setItem(SIDEBAR_STATE_KEY, value ? "collapsed" : "expanded");
    } catch {
      /* Keep the preference for this visit when storage is unavailable. */
    }
  };
  const contextual =
    /^\/[^/]+\/[^/]+\/settings(\/|$)/.test(location.pathname) ||
    /^\/settings(\/|$)/.test(location.pathname) ||
    /^\/organization\/settings(\/|$)/.test(location.pathname);
  const content = contextual ? (
    <div className="min-h-svh bg-background">
      <PageOutlet />
    </div>
  ) : (
    <SidebarProvider
      mobileBreakpoint="lg"
      style={
        {
          "--sidebar-width": collapsed ? "3.25rem" : "14.5rem",
        } as CSSProperties
      }
    >
      <WorkspaceNavigation
        collapsed={collapsed}
        onCollapsedChange={updateCollapsed}
      />
    </SidebarProvider>
  );
  return workspace &&
    location.pathname.startsWith(`/workspace/${workspace.id}`) &&
    can("run") ? (
    <WorkspaceComposer key={workspace.id}>{content}</WorkspaceComposer>
  ) : (
    content
  );
}
function WorkspaceNavigation({
  collapsed,
  onCollapsedChange,
}: {
  collapsed: boolean;
  onCollapsedChange: (collapsed: boolean) => void;
}) {
  const { t, i18n } = useTranslation();
  const { basePath, can } = useWorkspace();
  const { apps } = useAppPlugins();
  const visibleApps = apps
    .map(({ app, contribution }) => ({
      app,
      contribution,
      pages: (contribution?.pages ?? []).filter(
        (page) => !page.permission || can(page.permission),
      ),
    }))
    .filter(({ pages }) => pages.length > 0);

  const { pathname } = useLocation();
  const { setOpenMobile, isMobile } = useSidebar();
  const rail = collapsed && !isMobile;
  const base = basePath;
  const destination = (path: string) =>
    path.startsWith("/") ? path : `${base}/${path}`;
  const close = () => setOpenMobile(false);
  return (
    <>
      <Sidebar
        role="complementary"
        aria-label={t("Main navigation")}
        title={t("Main navigation")}
        description={t("Workspace navigation")}
      >
        <SidebarHeader className="gap-3 px-2 pt-4">
          {rail ? (
            <Button
              variant="ghost"
              size="icon-sm"
              className={`${styles.railButton} group/logo`}
              aria-label={t("Expand navigation")}
              onClick={() => onCollapsedChange(false)}
            >
              <Logo
                alt=""
                width={22}
                height={22}
                className="size-[22px] group-hover/logo:hidden group-focus-visible/logo:hidden"
              />
              <SidebarSimpleIcon
                weight="duotone"
                className="hidden size-4 group-hover/logo:block group-focus-visible/logo:block"
              />
            </Button>
          ) : (
            <div className={`${styles.navigationRow} text-foreground text-xl`}>
              <Logo alt="" width={28} height={28} />
              <Wordmark />
              <Button
                variant="ghost"
                size="icon-sm"
                className="hidden lg:inline-flex"
                aria-label={t("Collapse navigation")}
                onClick={() => onCollapsedChange(true)}
              >
                <SidebarSimpleIcon />
              </Button>
              <Button
                variant="ghost"
                size="icon-sm"
                className="lg:hidden"
                tooltip={false}
                aria-label={t("Close navigation")}
                onClick={close}
              >
                <XIcon />
              </Button>
            </div>
          )}
          <WorkspaceMenu onNavigate={close} compact={rail} />
          <ComposerShortcut
            className={
              rail ? styles.railButton : `${styles.navigationRow} h-8 text-sm`
            }
            compact={rail}
            onClick={close}
          />
        </SidebarHeader>
        <SidebarContent>
          <nav aria-label={t("Workspace navigation")}>
            {navigationGroups.map((group) => (
              <SidebarGroup key={group.label}>
                {group.label &&
                  (rail ? (
                    <div
                      aria-hidden="true"
                      className="mx-auto my-1 h-px w-4 bg-sidebar-border"
                    />
                  ) : (
                    <SidebarGroupLabel>{t(group.label)}</SidebarGroupLabel>
                  ))}
                <SidebarMenu>
                  {group.entries.map(([path, label, Icon, children]) => {
                    // A group stays open on any of its children, not only on
                    // the page its own link leads to.
                    const active = [
                      path,
                      ...(children ?? []).map(([c]) => c),
                    ].some(
                      (p) =>
                        pathname === destination(p) ||
                        pathname.startsWith(`${destination(p)}/`),
                    );
                    return (
                      <SidebarMenuItem key={path}>
                        <NavigationRow
                          to={destination(path)}
                          label={t(label)}
                          icon={Icon}
                          active={active}
                          rail={rail}
                          expandable={!!children}
                          onNavigate={close}
                        />
                        {!rail && children && active && (
                          <SidebarMenuSub className="mt-0.5 gap-0.5 border-0 py-0">
                            {children.map(([childPath, childLabel]) => (
                              <SidebarMenuSubItem key={childPath}>
                                <SidebarMenuSubButton
                                  className="pl-4"
                                  isActive={pathname === `${base}/${childPath}`}
                                  render={
                                    <NavLink
                                      to={`${base}/${childPath}`}
                                      end
                                      onClick={close}
                                    />
                                  }
                                >
                                  {t(childLabel)}
                                </SidebarMenuSubButton>
                              </SidebarMenuSubItem>
                            ))}
                          </SidebarMenuSub>
                        )}
                      </SidebarMenuItem>
                    );
                  })}
                </SidebarMenu>
              </SidebarGroup>
            ))}
            {visibleApps.length > 0 && (
              <SidebarGroup>
                {!rail && <SidebarGroupLabel>{t("Apps")}</SidebarGroupLabel>}
                <SidebarMenu>
                  {visibleApps.map(({ app, contribution, pages }) => (
                    <AppNavigation
                      key={app.app_id}
                      app={app}
                      contribution={contribution}
                      pages={pages}
                      base={base}
                      pathname={pathname}
                      rail={rail}
                      language={i18n.resolvedLanguage ?? i18n.language}
                      onNavigate={close}
                      expandSidebar={() => onCollapsedChange(false)}
                    />
                  ))}
                </SidebarMenu>
              </SidebarGroup>
            )}
          </nav>
        </SidebarContent>
        <SidebarFooter>
          <SidebarMenu>
            <SidebarMenuItem>
              <NavigationRow
                to={destination("api-keys")}
                label={t("API keys")}
                icon={KeyIcon}
                active={pathname === destination("api-keys")}
                rail={rail}
                onNavigate={close}
              />
            </SidebarMenuItem>
          </SidebarMenu>
          <AccountMenu onNavigate={close} compact={rail} />
        </SidebarFooter>
      </Sidebar>
      <SidebarInset render={<div />} className="h-dvh min-w-0">
        <div className="flex shrink-0 px-(--console-page-gutter) pt-4 lg:hidden">
          <Button
            variant="ghost"
            size="icon-sm"
            className="-ml-2 size-8 sm:size-8"
            aria-label={t("Open navigation")}
            onClick={() => setOpenMobile(true)}
          >
            <ListIcon className="size-4" />
          </Button>
        </div>
        <PageOutlet />
      </SidebarInset>
    </>
  );
}

function AppNavigation({
  app,
  contribution,
  pages,
  base,
  pathname,
  rail,
  language,
  onNavigate,
  expandSidebar,
}: {
  app: LoadedApp["app"];
  contribution: LoadedApp["contribution"];
  pages: readonly AppPage[];
  base: string;
  pathname: string;
  rail: boolean;
  language: string;
  onNavigate: () => void;
  expandSidebar: () => void;
}) {
  const [choice, setChoice] = useState<{ path: string; open: boolean }>();
  useEffect(() => setChoice(undefined), [pathname]);
  const disclosure = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);
  useEffect(() => {
    if (!rail && restoreFocus.current) {
      disclosure.current?.focus();
      restoreFocus.current = false;
    }
  }, [rail]);
  const path = (page: AppPage) => `${base}/apps/${app.app_id}/${page.id}`;
  const isActive = (page: AppPage) =>
    pathname === path(page) || pathname.startsWith(`${path(page)}/`);
  const active = pages.some(isActive);
  const open = choice?.path === pathname ? choice.open : active;
  const Icon = appIcons[contribution?.navigation?.icon ?? "puzzle"];
  const label = contribution?.navigation?.label
    ? appText(contribution.navigation.label, language)
    : app.name;
  if (pages.length === 1)
    return (
      <SidebarMenuItem>
        <NavigationRow
          to={path(pages[0])}
          label={appText(pages[0].label, language)}
          icon={Icon}
          active={active}
          rail={rail}
          onNavigate={onNavigate}
        />
      </SidebarMenuItem>
    );
  const toggle = () => {
    setChoice({ path: pathname, open: rail || !open });
    if (rail) {
      restoreFocus.current = true;
      expandSidebar();
    }
  };
  return (
    <SidebarMenuItem>
      {rail ? (
        <Tooltip>
          <TooltipTrigger
            render={
              <SidebarMenuButton
                isActive={active}
                className="justify-center"
                aria-label={label}
                aria-expanded={false}
                onClick={toggle}
              />
            }
          >
            <Icon weight={active ? "duotone" : "regular"} />
          </TooltipTrigger>
          <TooltipPopup side="right">{label}</TooltipPopup>
        </Tooltip>
      ) : (
        <SidebarMenuButton
          ref={disclosure}
          isActive={active && !open}
          className={styles.navigationRow}
          aria-expanded={open}
          onClick={toggle}
        >
          <Icon weight={active ? "duotone" : "regular"} />
          <span className="min-w-0 truncate">{label}</span>
          <CaretDownIcon className={open ? "size-3" : "size-3 -rotate-90"} />
        </SidebarMenuButton>
      )}
      {!rail && open && (
        <SidebarMenuSub className="mt-0.5 gap-0.5 border-0 py-0">
          {pages.map((page) => (
            <SidebarMenuSubItem key={page.id}>
              <SidebarMenuSubButton
                className="pl-4"
                isActive={isActive(page)}
                render={<NavLink to={path(page)} onClick={onNavigate} />}
              >
                {appText(page.label, language)}
              </SidebarMenuSubButton>
            </SidebarMenuSubItem>
          ))}
        </SidebarMenuSub>
      )}
    </SidebarMenuItem>
  );
}

/** One navigation row: a tooltip-only icon in the rail, icon and label when open. */
function NavigationRow({
  to,
  label,
  icon: Icon,
  active,
  rail,
  expandable = false,
  onNavigate,
}: {
  to: string;
  label: string;
  icon: PhosphorIcon;
  active: boolean;
  rail: boolean;
  expandable?: boolean;
  onNavigate: () => void;
}) {
  if (rail)
    return (
      <Tooltip>
        <TooltipTrigger
          render={
            <SidebarMenuButton
              isActive={active}
              className="justify-center"
              render={<NavLink to={to} onClick={onNavigate} />}
            />
          }
        >
          <Icon weight={active ? "duotone" : "regular"} />
          <span className="sr-only">{label}</span>
        </TooltipTrigger>
        <TooltipPopup side="right">{label}</TooltipPopup>
      </Tooltip>
    );
  // An open group highlights its selected child, never itself as well.
  const selected = active && !expandable;
  return (
    <SidebarMenuButton
      isActive={selected}
      className={styles.navigationRow}
      render={<NavLink to={to} onClick={onNavigate} />}
    >
      <Icon weight={active ? "duotone" : "regular"} />
      <span className="min-w-0 truncate">{label}</span>
      {expandable && (
        <CaretDownIcon className={active ? "size-3" : "size-3 -rotate-90"} />
      )}
    </SidebarMenuButton>
  );
}
