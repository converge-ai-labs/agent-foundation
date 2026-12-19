import {
  ApiError,
  data as responseData,
  isRecord,
  ProtocolError,
  type Client,
  type components,
} from "../service-client";
export type Schema = components["schemas"];

export const workspacesKey = (userId?: string, organizationId?: string) =>
  ["workspaces", userId, organizationId] as const;
/** Console consumers use complete responses; the generic client still supports every read view. */
export function data<T>(result: { data?: T; response: Response }): Detailed<T> {
  return requireDetailed(responseData(result));
}
export function representation<T>(result: { data?: T; response: Response }) {
  return {
    value: data(result),
    etag: result.response.headers.get("ETag") ?? undefined,
  };
}
/** Detailed reads must not feed summaries or text fragments into display or edit state. */
type Detailed<T> = T extends unknown
  ? "view" extends keyof T
    ? never
    : "representation" extends keyof T
      ? never
      : T extends { items: (infer Item)[] }
        ? Omit<T, "items"> & { items: Detailed<Item>[] }
        : T
  : never;

function requireDetailed<T>(value: T): Detailed<T> {
  if (value && typeof value === "object") {
    if ("view" in value || "representation" in value)
      throw new ProtocolError(
        "Expected a complete detailed response from the Service.",
      );
    if ("items" in value && Array.isArray(value.items))
      value.items.forEach(requireDetailed);
  }
  return value as Detailed<T>;
}

/** Field-level issues from the Service's invalid_argument response. */
export function fieldIssues(
  error: unknown,
): { field: string; reason: string }[] {
  if (!(error instanceof ApiError) || error.code !== "invalid_argument")
    return [];
  const fields = error.details.fields;
  return Array.isArray(fields)
    ? fields.flatMap((item: unknown) =>
        isRecord(item) &&
        typeof item.field === "string" &&
        typeof item.reason === "string"
          ? [{ field: item.field, reason: item.reason }]
          : [],
      )
    : [];
}

export function isUnauthorized(error: unknown) {
  return error instanceof ApiError && error.status === 401;
}
/**
 * The Service's strong ETag of a row as the reader saw it, for rows read from a
 * collection, whose response carries no per-item ETag.
 */
export function rowTag(row: { id: string; version: number }) {
  return `"${row.id}:${row.version}"`;
}
export function ifMatch(etag: string | undefined) {
  return etag ? { "If-Match": etag } : {};
}
/** Execution commands (new thread, message, fork, resume, upload) replay by request key. */
export function commandHeaders(key: string) {
  return { "Idempotency-Key": key };
}
/** Stage one file for a resource that takes its `upload_id`; the key replays a lost acknowledgement. */
export async function uploadFile(
  client: Client,
  workspaceId: string,
  file: File,
  key: string,
): Promise<Schema["Upload"]> {
  return data(
    await client.workspace(workspaceId).POST("/api/v1/uploads", {
      params: {
        header: commandHeaders(key),
      },
      body: { file },
      bodySerializer: () => {
        const form = new FormData();
        form.append("file", file);
        return form;
      },
    }),
  );
}
/** Picker collections traverse the canonical cursor; table views page explicitly. */
export async function allPages<T>(
  read: (
    cursor?: string,
  ) => Promise<{ items: T[]; next_cursor?: string | null }>,
): Promise<T[]> {
  return (await allPagesWithUnavailable(read)).items;
}

/** Read every page, including references to members that require repair. */
export async function allPagesWithUnavailable<T>(
  read: (cursor?: string) => Promise<{
    items: T[];
    unavailable?: Schema["UnavailableConfiguration"][];
    next_cursor?: string | null;
  }>,
) {
  const items: T[] = [],
    unavailable: Schema["UnavailableConfiguration"][] = [],
    seen = new Set<string>();
  let cursor: string | undefined;
  do {
    const page = await read(cursor);
    items.push(...page.items);
    unavailable.push(...(page.unavailable ?? []));
    cursor = page.next_cursor ?? undefined;
    if (cursor && seen.has(cursor))
      throw new Error("The Service returned a repeated pagination cursor.");
    if (cursor) seen.add(cursor);
  } while (cursor);
  return { items, unavailable };
}
/**
 * A table page of a collection the Service cannot search or filter: a filtered
 * view reads the collection whole and matches in the browser.
 */
export async function matchingPage<T>(
  read: (
    cursor?: string,
    limit?: number,
  ) => Promise<{ items: T[]; next_cursor?: string | null }>,
  cursor: string | undefined,
  match?: (item: T) => boolean,
): Promise<{ items: T[]; next_cursor?: string | null }> {
  if (!match) return read(cursor);
  const items = await allPages((next) => read(next, 100));
  return { items: items.filter(match), next_cursor: null };
}
/** Whether any of the texts contains a search term already trimmed and lowercased. */
export function matchesSearch(
  term: string,
  ...texts: (string | null | undefined)[]
) {
  return (
    !term || texts.some((text) => text?.toLocaleLowerCase().includes(term))
  );
}
