import {
  ApiError,
  isSessionCsrfError,
  MissingCsrfToken,
  requireSuccess,
} from "./errors.js";

export type Authentication =
  | { type: "session"; csrfToken?: string }
  | { type: "bearer"; token: string | (() => string | Promise<string>) };

export type SessionInvalidation = "unauthorized" | "csrf";

export interface ClientOptions {
  /** Origin, optionally with a reverse-proxy prefix. */
  baseUrl: string;
  auth: Authentication;
  fetch?: typeof globalThis.fetch;
  maxReadRetries?: number;
  /** A protected session request needs the browser's identity and CSRF token rechecked. */
  onSessionInvalidated?: (reason: SessionInvalidation) => void;
}

/** A login session names the workspace of each business request; management routes take none. */
export function workspaceHeaders(workspaceId: string) {
  return { "X-Workspace-ID": workspaceId };
}

const publicMutations = new Set([
  "/api/v1/auth/bootstrap",
  "/api/v1/auth/login",
  "/api/v1/auth/password-reset",
  "/api/v1/auth/password-reset/confirm",
  "/api/v1/auth/email-change/confirm",
]);

export function delay(
  milliseconds: number,
  signal: AbortSignal,
): Promise<void> {
  signal.throwIfAborted();
  return new Promise((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", abort);
      resolve();
    }, milliseconds);
    signal.addEventListener("abort", abort, { once: true });
  });
}

export class Transport {
  readonly baseUrl: string;
  private readonly shutdown = new AbortController();
  private sessionRequests = new AbortController();
  private readonly fetcher: typeof globalThis.fetch;
  private csrfToken: string | undefined;
  private readonly retries: number;

  constructor(private readonly options: ClientOptions) {
    const url = new URL(options.baseUrl);
    if (
      !["http:", "https:"].includes(url.protocol) ||
      url.username ||
      url.password ||
      url.search ||
      url.hash
    ) {
      throw new TypeError(
        "baseUrl must be an HTTP(S) URL without credentials, query, or fragment.",
      );
    }
    this.baseUrl = url.href.replace(/\/$/, "");
    this.fetcher = options.fetch ?? globalThis.fetch.bind(globalThis);
    this.csrfToken =
      options.auth.type === "session" ? options.auth.csrfToken : undefined;
    this.retries = options.maxReadRetries ?? 2;
    if (!Number.isInteger(this.retries) || this.retries < 0 || this.retries > 5)
      throw new RangeError("maxReadRetries must be 0–5.");
  }

  httpOptions(notifySessionInvalidation = true) {
    return {
      baseUrl: this.baseUrl,
      fetch: (request: Request) =>
        this.fetch(request, notifySessionInvalidation),
      bodySerializer: (body: unknown) =>
        body instanceof Blob || body instanceof ReadableStream
          ? body
          : JSON.stringify(body),
    };
  }

  setCsrfToken(token: string | undefined): boolean {
    const changed = this.csrfToken !== token;
    this.csrfToken = token;
    return changed;
  }
  abortSessionRequests(): void {
    const previous = this.sessionRequests;
    this.sessionRequests = new AbortController();
    previous.abort();
  }
  get signal(): AbortSignal {
    return this.shutdown.signal;
  }
  close(): void {
    this.csrfToken = undefined;
    this.shutdown.abort();
  }

  fetch = async (
    input: Request,
    notifySessionInvalidation = true,
  ): Promise<Response> => {
    const target = new URL(input.url);
    const base = new URL(this.baseUrl);
    if (
      target.origin !== base.origin ||
      !target.pathname.startsWith(`${base.pathname.replace(/\/$/, "")}/api/v1/`)
    ) {
      throw new TypeError("Requests must target the configured Service API.");
    }
    const auth = this.options.auth;
    const path = target.pathname.slice(base.pathname.replace(/\/$/, "").length);
    const protectedSession =
      auth.type === "session" &&
      !publicMutations.has(path) &&
      !/^\/api\/v1\/invitations\/[^/]+\/accept$/.test(path) &&
      !/^\/api\/v1\/invite-links\/[^/]+\/register$/.test(path);
    const observesSession = notifySessionInvalidation && protectedSession;
    const signals = [input.signal, this.shutdown.signal];
    if (observesSession) signals.push(this.sessionRequests.signal);
    const signal = AbortSignal.any(signals);
    signal.throwIfAborted();
    const headers = new Headers(input.headers);
    const notify = (reason: SessionInvalidation) => {
      if (observesSession && !signal.aborted)
        this.options.onSessionInvalidated?.(reason);
    };
    const mutation = !["GET", "HEAD", "OPTIONS"].includes(input.method);
    if (auth.type === "bearer") {
      headers.set(
        "Authorization",
        `Bearer ${typeof auth.token === "function" ? await auth.token() : auth.token}`,
      );
    } else if (mutation && protectedSession) {
      if (!this.csrfToken) {
        notify("csrf");
        throw new MissingCsrfToken();
      }
      headers.set("X-CSRF-Token", this.csrfToken);
    }
    const request = new Request(input, {
      headers,
      signal,
      credentials: auth.type === "session" ? "same-origin" : "omit",
      redirect: "error",
    });
    // The SSE reconnect loop owns retries so its subscribers see the backoff.
    const retries =
      (request.method === "GET" || request.method === "HEAD") &&
      request.headers.get("Accept") !== "text/event-stream"
        ? this.retries
        : 0;
    for (let attempt = 0; ; attempt++) {
      let response: Response;
      try {
        response = await this.fetcher(retries ? request.clone() : request);
      } catch (error) {
        if (signal.aborted || attempt >= retries) throw error;
        await delay(250 * 2 ** attempt, signal);
        continue;
      }
      signal.throwIfAborted();
      if ([429, 502, 503, 504].includes(response.status) && attempt < retries) {
        const retryAfter = response.headers.get("Retry-After");
        const seconds = retryAfter === null ? NaN : Number(retryAfter);
        const milliseconds = Number.isFinite(seconds)
          ? seconds * 1000
          : retryAfter
            ? Date.parse(retryAfter) - Date.now()
            : 250 * 2 ** attempt;
        if (milliseconds <= 30_000 && milliseconds >= 0) {
          await response.body?.cancel();
          await delay(milliseconds, signal);
          continue;
        }
      }
      try {
        await requireSuccess(response);
      } catch (error) {
        signal.throwIfAborted();
        if (error instanceof ApiError && error.status === 401)
          notify("unauthorized");
        else if (isSessionCsrfError(error)) notify("csrf");
        throw error;
      }
      signal.throwIfAborted();
      return response;
    }
  };
}
