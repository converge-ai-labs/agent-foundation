import { canConnect } from "../page-lifecycle";
import createClient from "openapi-fetch";
import { ConnectivityStore } from "./connectivity";
import { Realtime } from "./realtime";
import type { components, paths } from "../api.generated";
import { apiOrigin } from "../platform";

export type Schema<K extends keyof components["schemas"]> =
  components["schemas"][K];

type RequestIdentity = { method: string; route?: string };
export type RequestDiagnostic = RequestIdentity &
  (
    | {
        category: "fetch" | "response_body" | "empty_response";
        status?: number;
      }
    | { category: "http"; status: number; code?: string }
  );

function diagnosticRoute(pathname: string) {
  const shared = pathname.match(/^\/api\/shared\/[^/]+(\/.*)$/);
  const path = shared ? `/api${shared[1]}` : pathname;
  switch (path) {
    case "/api/status":
    case "/api/projects":
    case "/api/threads":
    case "/api/threads/activity":
    case "/api/threads/lookup":
      return shared ? `/api/shared/{share_id}${shared[1]}` : path;
  }
}

export class NetworkError extends Error {
  constructor(
    cause: unknown,
    readonly diagnostic?: RequestDiagnostic,
  ) {
    super("Unable to reach the server. Check your connection and try again.", {
      cause,
    });
  }
}

export class EmptyResponseError extends Error {
  constructor(readonly diagnostic?: RequestDiagnostic) {
    super("Server returned an empty response.");
  }
}

export function isConnectionError(error: unknown): boolean {
  return (
    error instanceof NetworkError ||
    (error instanceof ApiError &&
      (([502, 503, 504].includes(error.status) &&
        (error.localFallback || !error.code)) ||
        (error.status === 503 &&
          ["app_not_ready", "app_stopping"].includes(error.code ?? ""))))
  );
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code?: string,
    readonly localFallback = false,
    request?: RequestIdentity,
  ) {
    super(message);
    if (request)
      this.diagnostic = {
        ...request,
        category: "http",
        status,
        code: code && /^[a-z][a-z0-9_]{0,63}$/.test(code) ? code : undefined,
      };
  }
  readonly diagnostic?: RequestDiagnostic;
}
export async function responseError(
  response: Response,
  request?: RequestIdentity,
  parsedBody?: unknown,
): Promise<ApiError> {
  let message = `Request failed (${response.status}).`;
  let code: string | undefined;
  let localFallback = true;
  try {
    const body: unknown = parsedBody ?? (await response.clone().json());
    if (typeof body === "object" && body !== null && "error" in body) {
      const error = body.error;
      if (typeof error === "object" && error !== null) {
        if ("message" in error && typeof error.message === "string") {
          message = error.message;
          localFallback = false;
        }
        if ("code" in error && typeof error.code === "string")
          code = error.code;
      }
    }
  } catch {
    /* A proxy may return a non-JSON failure. */
  }
  if (response.status === 401 && code !== "share_unavailable") {
    message = "Access expired. Enter the API key printed by this server.";
    localFallback = true;
  }
  return new ApiError(message, response.status, code, localFallback, request);
}
const responseRequests = new WeakMap<Response, RequestIdentity>();

export function createTransport(
  key: string,
  onUnauthorized: () => void,
  shareId?: string,
  onGuestScopeUnavailable?: (realtime: boolean) => void,
) {
  const apiUrl = (path: string) => {
    const url = new URL(path, apiOrigin());
    if (
      shareId &&
      url.origin === apiOrigin() &&
      url.pathname.startsWith("/api/") &&
      !url.pathname.startsWith("/api/shared/")
    )
      url.pathname = `/api/shared/${encodeURIComponent(shareId)}/${url.pathname.slice(5)}`;
    return url;
  };
  const socketUrl = (path: string) => {
    const url = apiUrl(path);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    return url;
  };
  // One lifetime covers queries, writes and response bodies, including open SSE streams.
  // Closing observation does not roll back a write the server may already have accepted.
  const lifetime = new AbortController();
  const connectivity = new ConnectivityStore(isConnectionError, () =>
    realtime.retry(),
  );
  const realtime = new Realtime(
    key,
    () => {
      if (shareId) onGuestScopeUnavailable?.(true);
      else {
        lifetime.abort();
        onUnauthorized();
      }
    },
    socketUrl("/api/realtime/connect"),
    !!shareId,
    () => connectivity.suspect(),
    connectivity.realtimeReady,
  );
  lifetime.signal.addEventListener("abort", () => realtime.close(), {
    once: true,
  });
  const accessFetch =
    (report: boolean, ownerAdmission = true): typeof fetch =>
    async (input, init) => {
      lifetime.signal.throwIfAborted();
      let request = new Request(
        input instanceof Request
          ? input
          : new URL(input.toString(), apiOrigin()),
        init,
      );
      const identity = {
        method: request.method,
        route: diagnosticRoute(new URL(request.url).pathname),
      };
      if (shareId) {
        // A Request used as init exposes its body as a stream. Materialize the
        // bounded JSON/attachment body so URL rewriting also works over HTTP/1.
        request = new Request(apiUrl(request.url), {
          method: request.method,
          headers: request.headers,
          body: request.body ? await request.arrayBuffer() : undefined,
          signal: request.signal,
          credentials: request.credentials,
          redirect: request.redirect,
        });
      }
      const headers = new Headers(request.headers);
      if (key) headers.set("Authorization", `Bearer ${key}`);
      const signal = AbortSignal.any([lifetime.signal, request.signal]);
      const requestUrl = new URL(request.url);
      const atListener = requestUrl.origin === apiOrigin();
      const reads =
        ["GET", "HEAD"].includes(request.method) ||
        requestUrl.pathname.endsWith("/apps/open") ||
        requestUrl.pathname.endsWith("/threads/lookup") ||
        requestUrl.pathname.endsWith("/threads/configuration-preview");
      const failed = (error: Error) => {
        if (report && atListener && isConnectionError(error))
          connectivity.suspect(reads ? error : undefined);
        return error;
      };
      // Request construction can throw independently of network I/O.
      const prepared = new Request(request, {
        headers,
        cache: "no-store",
        signal,
      });
      let response: Response;
      try {
        response = await fetch(prepared);
      } catch (error) {
        if (!signal.aborted && error instanceof TypeError)
          throw failed(
            new NetworkError(error, { ...identity, category: "fetch" }),
          );
        throw error;
      }
      signal.throwIfAborted();
      if (
        !response.ok &&
        (ownerAdmission || response.type !== "opaqueredirect")
      ) {
        const error = await responseError(response, identity);
        signal.throwIfAborted();
        if (ownerAdmission && response.status === 401 && canConnect()) {
          if (
            shareId &&
            new URL(request.url).pathname !== apiUrl("/api/access").pathname
          ) {
            onGuestScopeUnavailable?.(false);
          } else {
            lifetime.abort();
            onUnauthorized();
          }
        }
        throw failed(error);
      }
      // Fetch can resolve headers before an interrupted response body is read.
      // Keep decode errors, body reuse and caller/lifetime aborts distinct.
      for (const method of ["json", "text", "arrayBuffer", "blob"] as const) {
        const read = response[method].bind(response);
        Object.defineProperty(response, method, {
          value: async () => {
            const available = !response.bodyUsed && !response.body?.locked;
            try {
              return await read();
            } catch (error) {
              if (available && !signal.aborted && error instanceof TypeError)
                throw failed(
                  new NetworkError(error, {
                    ...identity,
                    category: "response_body",
                    status: response.status,
                  }),
                );
              throw error;
            }
          },
        });
      }
      responseRequests.set(response, identity);
      return response;
    };
  const authenticatedFetch = accessFetch(true);
  return {
    connectivity,
    probeClient: createClient<paths>({
      baseUrl: apiOrigin(),
      fetch: accessFetch(false),
    }),
    client: createClient<paths>({
      baseUrl: apiOrigin(),
      fetch: authenticatedFetch,
    }),
    fetch: authenticatedFetch,
    appFetch: accessFetch(false, false),
    realtime,
    socketUrl,
    shareId,
    key,
    signal: lifetime.signal,
    close() {
      lifetime.abort();
    },
  };
}
export type Transport = ReturnType<typeof createTransport>;
export async function result<T>(
  request: Promise<{ data?: T; response?: Response }>,
): Promise<T> {
  const { data, response } = await request;
  if (data === undefined) {
    const identity = response && responseRequests.get(response);
    throw new EmptyResponseError(
      identity && {
        ...identity,
        category: "empty_response",
        status: response.status,
      },
    );
  }
  return data;
}
