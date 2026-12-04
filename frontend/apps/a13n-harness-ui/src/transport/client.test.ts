import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  ApiError,
  createTransport,
  EmptyResponseError,
  result,
  isConnectionError,
  NetworkError,
} from "./client";

beforeEach(() => {
  vi.stubGlobal("window", { location: { origin: "http://localhost:3000" } });
});
afterEach(() => vi.unstubAllGlobals());

it("classifies browser network failures without depending on browser wording", async () => {
  const cause = new TypeError("Load failed");
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(cause));
  const transport = createTransport("", vi.fn());
  const error = await transport
    .fetch("/api/status")
    .catch((error: unknown) => error);
  expect(error).toBeInstanceOf(NetworkError);
  expect(error).toHaveProperty("cause", cause);
  expect(error).toHaveProperty(
    "message",
    "Unable to reach the server. Check your connection and try again.",
  );
  transport.close();
});

it("does not present cancellation as connection loss", async () => {
  const controller = new AbortController();
  const cause = new TypeError("Cancelled");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      controller.abort();
      throw cause;
    }),
  );
  const transport = createTransport("", vi.fn());
  await expect(
    transport.fetch("/api/status", { signal: controller.signal }),
  ).rejects.toBe(cause);
  transport.close();
});

it("rewrites guest JSON and attachment writes with their body bytes intact", async () => {
  const requests: Request[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      requests.push(request);
      return new Response("{}", {
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  const transport = createTransport("guest-key", vi.fn(), "share-one");
  await transport.client.POST("/api/threads/{thread_id}/submit", {
    params: { path: { thread_id: "thread-one" } },
    body: { parts: ["Hello"] },
  });
  expect(new URL(requests[0].url).pathname).toBe(
    "/api/shared/share-one/threads/thread-one/submit",
  );
  expect(await requests[0].json()).toEqual({ parts: ["Hello"] });
  await transport.fetch("/api/threads/thread-one/attachments", {
    method: "POST",
    body: new Uint8Array([1, 2, 3]),
  });
  expect(new Uint8Array(await requests[1].arrayBuffer())).toEqual(
    new Uint8Array([1, 2, 3]),
  );
  transport.close();
});

it.each([
  [new NetworkError(null), true],
  [new TypeError("local exception"), false],
  [new DOMException("Cancelled", "AbortError"), false],
  ...[502, 503, 504].map(
    (status) => [new ApiError("proxy", status), true] as const,
  ),
  [new ApiError("fallback", 503, "proxy", true), true],
  [new ApiError("starting", 503, "app_not_ready"), true],
  [new ApiError("stopping", 503, "app_stopping"), true],
  [new ApiError("different status", 504, "app_not_ready"), false],
  ...[
    "host_git_unavailable",
    "host_terminal_unavailable",
    "browser_runtime_unavailable",
    "browser_runtime_not_ready",
    "connector_runtime_unavailable",
    "update_check_failed",
  ].map(
    (code) => [new ApiError("structured failure", 503, code), false] as const,
  ),
  [new ApiError("Git timed out", 504, "host_git_timeout"), false],
  ...[401, 403, 404, 409, 422, 500].map(
    (status) => [new ApiError("local failure", status), false] as const,
  ),
] as const)("classifies %s as connection-owned: %s", (error, expected) => {
  expect(isConnectionError(error)).toBe(expected);
});

it("reports actual response-body stream errors without classifying invalid JSON", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          new ReadableStream({
            start(controller) {
              controller.error(new TypeError("stream interrupted"));
            },
          }),
        ),
      )
      .mockResolvedValueOnce(new Response("not JSON")),
  );
  const transport = createTransport("", vi.fn());
  await expect(
    (await transport.fetch("/api/status")).json(),
  ).rejects.toBeInstanceOf(NetworkError);
  await expect(
    (await transport.fetch("/api/status")).json(),
  ).rejects.toBeInstanceOf(SyntaxError);
  transport.close();
});

it("keeps diagnostic metadata templated through guest rewriting and body decoding", async () => {
  const sensitive = "share-or-token-never-displayed";
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockRejectedValueOnce(new TypeError(sensitive))
      .mockResolvedValueOnce(
        Response.json(
          { error: { message: sensitive, code: sensitive } },
          { status: 422 },
        ),
      )
      .mockResolvedValueOnce(
        Response.json(
          { error: { message: sensitive, code: "database_busy" } },
          { status: 500 },
        ),
      )
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(
        new Response(
          new ReadableStream({
            start(controller) {
              controller.error(new TypeError(sensitive));
            },
          }),
          { status: 200 },
        ),
      )
      .mockRejectedValueOnce(new TypeError(sensitive)),
  );
  const transport = createTransport(sensitive, vi.fn(), sensitive);
  const lookup = () =>
    result(
      transport.client.GET("/api/shared/{share_id}/threads", {
        params: { path: { share_id: sensitive }, query: { query: sensitive } },
      }),
    );
  const request = { method: "GET", route: "/api/shared/{share_id}/threads" };
  try {
    await expect(lookup()).rejects.toMatchObject({
      diagnostic: { ...request, category: "fetch" },
    });
    const http = await lookup().catch((error: unknown) => error);
    expect(http).toBeInstanceOf(ApiError);
    expect((http as ApiError).diagnostic).toEqual({
      ...request,
      category: "http",
      status: 422,
      code: undefined,
    });
    await expect(lookup()).rejects.toMatchObject({
      diagnostic: {
        ...request,
        category: "http",
        status: 500,
        code: "database_busy",
      },
    });
    const empty = await lookup().catch((error: unknown) => error);
    expect(empty).toBeInstanceOf(EmptyResponseError);
    expect((empty as EmptyResponseError).diagnostic).toEqual({
      ...request,
      category: "empty_response",
      status: 204,
    });
    await expect(lookup()).rejects.toMatchObject({
      diagnostic: { ...request, category: "response_body", status: 200 },
    });
    await expect(
      transport.fetch(
        `/api/shared/${sensitive}/threads/${sensitive}?token=${sensitive}`,
      ),
    ).rejects.toMatchObject({
      diagnostic: { method: "GET", route: undefined, category: "fetch" },
    });
  } finally {
    transport.close();
  }
});
