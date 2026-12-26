import { glob, readFile } from "node:fs/promises";
import { BlockList, isIP } from "node:net";
import { join } from "node:path";
import remarkParse from "remark-parse";
import { unified } from "unified";
import { z } from "zod";

export const CATALOG = join(
  import.meta.dirname,
  "../../../../packages/a13n-service/a13n_service/providers/tools/mcp_servers.json",
);
export const COMMUNITY = join(import.meta.dirname, "community");

// URL normalizes alternate IPv4 spellings. BlockList also checks mapped IPv6 addresses.
const privateIPs = new BlockList();
for (const [address, bits] of [
  ["0.0.0.0", 8],
  ["10.0.0.0", 8],
  ["100.64.0.0", 10],
  ["127.0.0.0", 8],
  ["169.254.0.0", 16],
  ["172.16.0.0", 12],
  ["192.168.0.0", 16],
  ["224.0.0.0", 3],
  ["::", 128],
  ["::1", 128],
  ["fc00::", 7],
  ["fe80::", 10],
  ["ff00::", 8],
] as const)
  privateIPs.addSubnet(address, bits, isIP(address) === 6 ? "ipv6" : "ipv4");

function publicUrl(value: string) {
  if (
    !/^https:\/\/[^/\\\s]/.test(value) ||
    /[\s\\\p{Cc}]/u.test(value) ||
    !URL.canParse(value)
  )
    return false;
  const url = new URL(value);
  if (url.username || url.password || /^https:\/\/[^/?#]*@/.test(value))
    return false;
  for (const key of url.searchParams.keys()) {
    if (
      /^(?:access_token|api[_-]?key|authorization|bearer_token|client_secret|credential|password|private_key|refresh_token|secret|token)$/i.test(
        key,
      )
    )
      return false;
  }
  const host = url.hostname.replace(/\.$/, "").replace(/^\[|\]$/g, "");
  const ip = isIP(host);
  if (ip) return !privateIPs.check(host, ip === 6 ? "ipv6" : "ipv4");
  return (
    host.includes(".") &&
    !/(^|\.)(localhost|local|internal)$/i.test(host) &&
    host
      .split(".")
      .every((label) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(label))
  );
}

function vendorDocs(value: string) {
  return (
    publicUrl(value) &&
    !/(^|\.)(claude\.com|mcpservers\.org|mcp-install-instructions\.alpic\.cloud)\.?$/i.test(
      new URL(value).hostname,
    )
  );
}

// Keep credential headers aligned with Service's providers/tools/mcp.py.
const header = z
  .string()
  .regex(/^[!#$%&'*+.^_`|~0-9a-z-]{1,128}$/)
  .refine(
    (name) =>
      !/^(?:proxy-|sec-|mcp-|(?:authorization|connection|content-length|content-type|accept|accept-encoding|cookie|set-cookie|host|keep-alive|te|trailer|transfer-encoding|upgrade)$)/.test(
        name,
      ),
    "Reserved HTTP header",
  );
const markdown = unified().use(remarkParse);
function plain(max: number) {
  return z
    .string()
    .min(1)
    .max(max)
    .refine((value) => {
      if (
        value.trim() !== value ||
        /[\p{Cc}\p{Cs}]|\[[^\]]*\]\s*\[|~~/u.test(value)
      )
        return false;
      const blocks = markdown.parse(value).children;
      return (
        blocks.length === 1 &&
        blocks[0].type === "paragraph" &&
        blocks[0].children.every((node) => node.type === "text")
      );
    }, "Use plain text without HTML or Markdown");
}
const https = z
  .string()
  .max(2048)
  .refine(publicUrl, "Expected a public, credential-free HTTPS URL");
const docs = z
  .string()
  .max(2048)
  .refine(vendorDocs, "Expected a vendor documentation URL");
const server = z.object({
  key: z
    .string()
    .regex(/^[a-z][a-z0-9-]{0,63}$/)
    .refine(
      (key) => !key.includes("--") && !key.endsWith("-"),
      "Use single hyphens between words for Harness UI resource IDs",
    ),
  name: z.string(),
  description: z.string(),
  url: https,
  auth: z.enum(["oauth", "none", "bearer", "headers"]),
  header_names: z
    .array(header)
    .min(1)
    .max(32)
    .refine((names) => new Set(names).size === names.length, "Repeated header")
    .optional(),
  documentation_url: z.string().optional(),
  requirements: z.string().optional(),
  a13n_guide_url: docs.optional(),
});
const community = z.strictObject({
  ...server.shape,
  name: plain(128),
  description: plain(160),
  requirements: plain(300).optional(),
  documentation_url: docs,
});
export type Integration = z.infer<typeof server> & {
  source: "built-in" | "community";
};

export function communityEntry(
  data: unknown,
  filename: string,
  builtIns: ReadonlySet<string>,
): Integration {
  const item = community.parse(data);
  if (`${item.key}.json` !== filename)
    throw new Error("Key must match filename");
  if (builtIns.has(item.key))
    throw new Error("Key already used by a built-in preset");
  if ((item.auth === "headers") !== !!item.header_names)
    throw new Error(
      "header_names is required for headers authentication and forbidden otherwise",
    );
  return { ...item, source: "community" };
}

export async function loadIntegrations(directory = COMMUNITY) {
  // Strip Service-only data (including remote logos) before rendering or generating snippets.
  const entries: Integration[] = server
    .array()
    .parse(JSON.parse(await readFile(CATALOG, "utf8")))
    .map((item) => ({
      ...item,
      source: "built-in",
      documentation_url:
        item.documentation_url && vendorDocs(item.documentation_url)
          ? item.documentation_url
          : undefined,
    }));
  const keys = new Set(entries.map((item) => item.key));
  for await (const file of glob("*.json", { cwd: directory })) {
    try {
      entries.push(
        communityEntry(
          JSON.parse(await readFile(join(directory, file), "utf8")),
          file,
          keys,
        ),
      );
    } catch (error) {
      throw new Error(`${file}: ${error}`, { cause: error });
    }
  }
  return entries.sort(
    (a, b) =>
      a.name.localeCompare(b.name, "en") || a.key.localeCompare(b.key, "en"),
  );
}
