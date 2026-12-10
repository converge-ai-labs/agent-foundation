import {
  Component,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { result, type Schema, type Transport } from "../transport/client";
import { useTransport } from "../transport/context";
import { BrowserAppContext } from "./context";
import type { AppContext, AppContribution, Json, PeerResult } from "./contract";
import { isAppIconName } from "./icons";

export const inventoryKey = ["app-plugins"] as const;
export type InventoryEntry = Schema<"AppInventoryEntry">;
export type LoadedApp = {
  entry: InventoryEntry;
  contribution: AppContribution;
};
type AppRecord =
  { state: "loading" | "failed" } | ({ state: "ready" } & LoadedApp);
type AppIssue = { appId: string; slot: string };
type Registry = {
  inventory?: Schema<"AppInventory">;
  inventoryError: boolean;
  apps: readonly LoadedApp[];
  records: ReadonlyMap<string, AppRecord>;
  issues: readonly AppIssue[];
  report(appId: string, slot: string): void;
  appContext(entry: InventoryEntry): AppContext;
};
const emptyRegistry: Registry = {
  apps: [],
  records: new Map(),
  issues: [],
  inventoryError: false,
  report() {},
  appContext() {
    throw new Error("Owner App registry is unavailable.");
  },
};
const RegistryContext = createContext<Registry>(emptyRegistry);
export const useAppRegistry = () => useContext(RegistryContext);

const identifier = /^[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*$/;
const object = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);
const text = (value: unknown): boolean =>
  (typeof value === "string" && !!value.trim()) ||
  (object(value) &&
    Object.values(value).length > 0 &&
    Object.values(value).every(
      (label) => typeof label === "string" && !!label.trim(),
    ));
const component = (value: unknown): boolean =>
  typeof value === "function" || (object(value) && "$$typeof" in value);
const isId = (value: unknown): value is string =>
  typeof value === "string" && value.length <= 64 && identifier.test(value);
const positive = (value: unknown): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value > 0;
const icon = (value: unknown): boolean =>
  value === undefined || isAppIconName(value) || component(value);
const label = (item: Record<string, unknown>) => text(item.label);
const view = (item: Record<string, unknown>) =>
  label(item) && component(item.component);

export function validateContribution(input: unknown): AppContribution {
  const value = object(input) ? input : undefined;
  if (!object(value)) throw new Error("Invalid App contribution.");
  const contribution = value;
  function list(
    key: keyof AppContribution,
    id: (item: Record<string, unknown>) => unknown,
    valid: (item: Record<string, unknown>) => boolean,
  ) {
    const entries = contribution[key];
    if (entries === undefined) return;
    const used = new Set();
    if (
      !Array.isArray(entries) ||
      !entries.every((entry: unknown) => {
        if (!object(entry) || !valid(entry)) return false;
        const key = id(entry);
        if (used.has(key)) return false;
        used.add(key);
        return true;
      })
    )
      throw new Error("Invalid App contribution slot.");
  }
  const named = (item: Record<string, unknown>) => item.id;
  for (const key of [
    "pages",
    "settings",
    "headerActions",
    "workbenchTabs",
  ] as const) {
    list(
      key,
      named,
      (item) =>
        isId(item.id) &&
        view(item) &&
        (key === "headerActions" || icon(item.icon)) &&
        (key !== "workbenchTabs" ||
          ((item.singleton === undefined ||
            typeof item.singleton === "boolean") &&
            (item.description === undefined || text(item.description)))),
    );
  }
  const pages = new Set(
    (value.pages as { id: string }[] | undefined)?.map((page) => page.id),
  );
  list(
    "sidebarItems",
    (item) => item.pageId,
    (item) =>
      isId(item.pageId) &&
      pages.has(item.pageId) &&
      (item.label === undefined || text(item.label)) &&
      icon(item.icon) &&
      (item.badge === undefined || component(item.badge)),
  );
  list(
    "overlays",
    named,
    (item) =>
      isId(item.id) &&
      component(item.component) &&
      (item.managedCompanion === undefined || item.managedCompanion === true) &&
      (item.label === undefined || text(item.label)),
  );
  list(
    "composerActions",
    named,
    (item) =>
      isId(item.id) &&
      label(item) &&
      icon(item.icon) &&
      (item.kind === "popover"
        ? component(item.component)
        : (item.kind === "toggle" || item.kind === "button") &&
          typeof item.run === "function"),
  );
  list(
    "appCards",
    (item) => `${item.kind}:${item.schemaVersion}`,
    (item) =>
      typeof item.kind === "string" &&
      !!item.kind &&
      positive(item.schemaVersion) &&
      component(item.component),
  );
  list(
    "exports",
    (item) => `${item.capability}:${item.majorVersion}`,
    (item) =>
      typeof item.capability === "string" &&
      !!item.capability &&
      positive(item.majorVersion) &&
      typeof item.handler === "function",
  );
  if (value.home !== undefined && !component(value.home))
    throw new Error("Invalid App Home.");
  const presenter = value.notificationPresenter;
  if (
    presenter !== undefined &&
    (!object(presenter) ||
      !component(presenter.component) ||
      (presenter.accepts !== undefined &&
        typeof presenter.accepts !== "function"))
  )
    throw new Error("Invalid App notification presenter.");
  return value as AppContribution;
}

function scopedUrl(base: string, path: string): string {
  if (
    path.startsWith("//") ||
    /^[a-z][a-z\d+.-]*:/i.test(path) ||
    path.includes("\\")
  )
    throw new Error("Expected an App-relative URL.");
  const url = new URL(path.replace(/^\//, ""), `${location.origin}${base}`);
  if (url.origin !== location.origin || !url.pathname.startsWith(base))
    throw new Error("URL is outside the App scope.");
  for (const segment of url.pathname.slice(base.length).split("/")) {
    const decoded = decodeURIComponent(segment);
    if (decoded === "." || decoded === ".." || /[/\\]/.test(decoded))
      throw new Error("Invalid App path segment.");
  }
  return `${url.pathname}${url.search}${url.hash}`;
}

function assetRoot(app: InventoryEntry): string {
  return `/api/app-plugins/${encodeURIComponent(app.app_id)}/assets/${encodeURIComponent(app.version)}/`;
}
export function checkedAsset(app: InventoryEntry, path: string): string {
  const root = assetRoot(app);
  if (!path.startsWith(root)) throw new Error("Invalid App asset URL.");
  return scopedUrl(root, path.slice(root.length));
}
function loadStyle(href: string, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = href;
    const cleanup = () => {
      link.onload = null;
      link.onerror = null;
    };
    link.onload = () => {
      cleanup();
      resolve();
    };
    link.onerror = () => {
      cleanup();
      link.remove();
      reject(new Error("App stylesheet failed to load."));
    };
    signal.addEventListener(
      "abort",
      () => {
        cleanup();
        link.remove();
        reject(signal.reason);
      },
      { once: true },
    );
    document.head.append(link);
  });
}
type Loaders = {
  style: typeof loadStyle;
  module(url: string): Promise<{ default?: unknown }>;
};
const browserLoaders: Loaders = {
  style: loadStyle,
  module: (url) => import(/* @vite-ignore */ url),
};

export function connectAppSocket(
  transport: Transport,
  path: string,
  options?: Parameters<AppContext["connectWebSocket"]>[1],
): Promise<WebSocket> {
  const signal = AbortSignal.any(
    options?.signal ? [transport.signal, options.signal] : [transport.signal],
  );
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const socket = new WebSocket(transport.socketUrl(path));
    if (options?.onMessage)
      socket.addEventListener("message", options.onMessage);
    const abort = () => {
      socket.close();
      reject(signal.reason);
    };
    const failed = () => reject(new Error("App WebSocket failed to open."));
    signal.addEventListener("abort", abort, { once: true });
    socket.addEventListener("error", failed, { once: true });
    socket.addEventListener(
      "close",
      () => {
        signal.removeEventListener("abort", abort);
        failed();
      },
      { once: true },
    );
    socket.addEventListener(
      "open",
      () => {
        if (signal.aborted) return;
        socket.send(JSON.stringify({ api_key: transport.key }));
        resolve(socket);
      },
      { once: true },
    );
  });
}

function cloneJson(value: Json): Json {
  return JSON.parse(
    JSON.stringify(value, (_, item: unknown) => {
      if (
        item === undefined ||
        typeof item === "function" ||
        typeof item === "symbol" ||
        typeof item === "bigint" ||
        (typeof item === "number" && !Number.isFinite(item))
      )
        throw new Error("App peer requires JSON.");
      return item;
    }),
  );
}

export function createPeer(
  getRecords: () => ReadonlyMap<string, AppRecord>,
  lifetime: AbortSignal,
) {
  const call = async (
    caller: string,
    target: string,
    capability: string,
    majorVersion: number,
    payload: Json,
    signal?: AbortSignal,
    ancestry: ReadonlySet<string> = new Set(),
  ): Promise<PeerResult> => {
    if (caller === target || ancestry.has(target)) return { status: "failed" };
    const records = getRecords();
    const entry = records.get(target);
    if (records.get(caller)?.state !== "ready" || lifetime.aborted)
      return { status: "unavailable" };
    if (!entry) return { status: "missing" };
    if (entry.state !== "ready") return { status: "unavailable" };
    const interfaces =
      entry.contribution.exports?.filter(
        (candidate) => candidate.capability === capability,
      ) ?? [];
    const match = interfaces.find(
      (candidate) => candidate.majorVersion === majorVersion,
    );
    if (!match)
      return { status: interfaces.length ? "incompatible" : "missing" };
    const callSignal = signal ? AbortSignal.any([signal, lifetime]) : lifetime;
    if (callSignal.aborted) return { status: "failed" };
    let abort = () => {};
    const cancelled = new Promise<PeerResult>((resolve) => {
      abort = () => resolve({ status: "failed" });
      callSignal.addEventListener("abort", abort, { once: true });
    });
    const handler = (async (): Promise<PeerResult> => {
      try {
        const input = cloneJson(payload);
        const path = new Set([...ancestry, caller]);
        const value = await match.handler(input, callSignal, {
          peer: {
            call: (next, capability, major, data, signal) =>
              call(
                target,
                next,
                capability,
                major,
                data,
                signal ? AbortSignal.any([signal, callSignal]) : callSignal,
                path,
              ),
          },
        });
        return { status: "ok", value: cloneJson(value) };
      } catch {
        return { status: "failed" };
      } finally {
        callSignal.removeEventListener("abort", abort);
      }
    })();
    return Promise.race([handler, cancelled]);
  };
  return call;
}

export function clearAppSession(transport: Transport): Promise<Response> {
  return transport.appFetch("/api/app-plugins/session/clear", {
    method: "POST",
    signal: AbortSignal.timeout(1800),
  });
}

export function AppPluginsProvider({
  children,
  markModuleLoaded,
  enabled = true,
  allowInventory,
  loaders = browserLoaders,
}: {
  children: ReactNode;
  markModuleLoaded: () => void;
  enabled?: boolean;
  allowInventory?: () => boolean;
  loaders?: Loaders;
}) {
  const transport = useTransport();
  const inventory = useQuery({
    queryKey: inventoryKey,
    enabled,
    queryFn: async ({ signal }) => {
      if (allowInventory?.() === false)
        throw new Error("App authorization is being revoked.");
      const data = await result(
        transport.client.GET("/api/app-plugins/", { signal }),
      );
      if (
        !data ||
        !Array.isArray(data.apps) ||
        !Array.isArray(data.diagnostics) ||
        !object(data.surfaces)
      )
        throw new Error("Invalid App inventory.");
      return data;
    },
    // Renew the scoped cookie while visible, and reread listener diagnostics on returning to the tab.
    refetchInterval: 5 * 60 * 1000,
    staleTime: 0,
    retry: false,
  });
  const registry = useMemo(
    () => ({
      records: new Map<string, AppRecord>(),
      loads: new Map<string, AbortController>(),
    }),
    [transport],
  );
  const [revision, revise] = useState(0);
  const [issues, setIssues] = useState<AppIssue[]>([]);
  const report = useCallback(
    (appId: string, slot: string) =>
      setIssues((previous) =>
        previous.some((issue) => issue.appId === appId && issue.slot === slot)
          ? previous
          : [...previous, { appId, slot }],
      ),
    [],
  );
  const sync = () => revise((n) => n + 1);
  useEffect(
    () => () => {
      for (const controller of registry.loads.values()) controller.abort();
      registry.loads.clear();
      registry.records.clear();
    },
    [enabled, registry],
  );
  useEffect(() => {
    if (!enabled || !inventory.data || allowInventory?.() === false) return;
    for (const entry of inventory.data.apps) {
      if (
        !entry.enabled ||
        !entry.entry_url ||
        registry.loads.has(entry.app_id)
      )
        continue;
      const controller = new AbortController();
      registry.loads.set(entry.app_id, controller);
      registry.records.set(entry.app_id, { state: "loading" });
      sync();
      void (async () => {
        const signal = AbortSignal.any([controller.signal, transport.signal]);
        try {
          if (entry.bridge !== 1) throw new Error("Unsupported App bridge.");
          const source = checkedAsset(entry, entry.entry_url!);
          const styles = (entry.styles ?? []).map((path) =>
            checkedAsset(entry, path),
          );
          // Once import is dispatched its evaluation cannot be canceled. A document
          // reload on logout also clears modules which finish during logout.
          markModuleLoaded();
          const [esm, ...css] = await Promise.allSettled([
            loaders.module(source),
            ...styles.map((path) => loaders.style(path, signal)),
          ]);
          if (signal.aborted) return;
          if (
            esm.status === "rejected" ||
            css.some((style) => style.status === "rejected")
          )
            throw new Error("App assets failed to load.");
          const contribution = validateContribution(esm.value.default);
          if (entry.surfaces?.includes("home") && !contribution.home)
            report(entry.app_id, "home");
          if (
            entry.surfaces?.includes("notification_presenter") &&
            !contribution.notificationPresenter
          )
            report(entry.app_id, "notification-presenter");
          registry.records.set(entry.app_id, {
            state: "ready",
            entry,
            contribution,
          });
        } catch {
          if (signal.aborted) return;
          controller.abort();
          registry.records.set(entry.app_id, { state: "failed" });
          report(entry.app_id, "frontend");
        }
        sync();
      })();
    }
  }, [
    enabled,
    allowInventory,
    inventory.data,
    transport,
    registry,
    markModuleLoaded,
    report,
    loaders,
  ]);
  const peer = useMemo(
    () => createPeer(() => registry.records, transport.signal),
    [registry, transport],
  );
  const appContext = useCallback(
    (entry: InventoryEntry): AppContext => {
      const appId = entry.app_id;
      const root = `/api/apps/${encodeURIComponent(appId)}/`;
      const storageKey = (key: string) => `a13n-harness-ui.app.${appId}.${key}`;
      return {
        appId,
        name: entry.name,
        version: entry.version,
        request: async (path, init) =>
          transport.appFetch(scopedUrl(root, path), init),
        hostRequest: async (path, init) =>
          transport.appFetch(
            scopedUrl("/api/", path.replace(/^\/?api\//, "")),
            init,
          ),
        connectWebSocket: (path, options) =>
          connectAppSocket(transport, scopedUrl(root, path), options),
        assetUrl: (path) => scopedUrl(assetRoot(entry), path),
        queryKey: (...key) => ["app-plugin", appId, ...key],
        storage: {
          getItem: (key) => localStorage.getItem(storageKey(key)),
          setItem: (key, value) => localStorage.setItem(storageKey(key), value),
          removeItem: (key) => localStorage.removeItem(storageKey(key)),
        },
        peer: { call: (...args) => peer(appId, ...args) },
      };
    },
    [transport, peer],
  );
  const records = useMemo(
    () => new Map(registry.records),
    [registry, revision],
  );
  const apps = useMemo(
    () =>
      (inventory.data?.apps ?? []).flatMap(({ app_id }) => {
        const app = records.get(app_id);
        return app?.state === "ready" ? [app] : [];
      }),
    [inventory.data, records],
  );
  return (
    <RegistryContext.Provider
      value={
        enabled
          ? {
              inventory: inventory.data,
              inventoryError: inventory.isError,
              apps,
              records,
              issues,
              report,
              appContext,
            }
          : emptyRegistry
      }
    >
      {children}
    </RegistryContext.Provider>
  );
}

class AppBoundary extends Component<
  { fallback?: ReactNode; failure: () => void; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch() {
    this.props.failure();
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

export function AppSlot({
  app,
  slot,
  fallback,
  children,
  onFailure,
}: {
  app: LoadedApp;
  slot: string;
  fallback?: ReactNode;
  children: ReactNode;
  onFailure?: () => void;
}) {
  const registry = useAppRegistry();
  const context = useMemo(
    () => registry.appContext(app.entry),
    [registry.appContext, app.entry],
  );
  return (
    <AppBoundary
      key={`${app.entry.app_id}:${app.entry.version}:${slot}`}
      fallback={fallback}
      failure={() => {
        registry.report(app.entry.app_id, slot);
        onFailure?.();
      }}
    >
      <BrowserAppContext.Provider value={context}>
        {children}
      </BrowserAppContext.Provider>
    </AppBoundary>
  );
}
