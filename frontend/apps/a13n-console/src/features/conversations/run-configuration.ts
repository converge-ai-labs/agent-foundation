export function allowedHostsMode(hosts: string[] | null | undefined) {
  if (hosts == null) return "unrestricted";
  return hosts.length ? "specific" : "deny-all";
}

export type AllowedHostsDraft = {
  mode: ReturnType<typeof allowedHostsMode>;
  text: string;
};

export const unrestrictedHosts: AllowedHostsDraft = {
  mode: "unrestricted",
  text: "",
};

type HostRules =
  | { hosts: string[] | undefined }
  | { error: "empty" }
  | { error: "host" | "regex"; line: number };

export function parseAllowedHosts({
  mode,
  text,
}: AllowedHostsDraft): HostRules {
  if (mode === "unrestricted") return { hosts: undefined };
  if (mode === "deny-all") return { hosts: [] };

  const hosts: string[] = [];
  for (const [index, input] of text.split(/\r?\n/).entries()) {
    const rule = input.trim();
    if (!rule) continue;
    if (rule.startsWith("regex:")) {
      if (!validPattern(rule.slice(6)))
        return { error: "regex", line: index + 1 };
    } else if (!validExactHost(rule)) {
      return { error: "host", line: index + 1 };
    }
    hosts.push(rule);
  }
  return hosts.length ? { hosts } : { error: "empty" };
}

function validExactHost(rule: string) {
  const host = rule.replace(/\.+$/, "");
  if (host.includes(":")) {
    // Brackets are only for the browser's IPv6 parser, not part of the rule.
    return (
      /^[\da-f:.]+(?:%[\w.-]+)?$/i.test(host) &&
      URL.canParse(`http://[${host.split("%", 1)[0]}]/`)
    );
  }
  if (/[\s/*?#@%\\[\]<>^|]/.test(host)) return false;

  // Use the browser's IDN conversion for checking labels, not to rewrite the rule.
  // Avoid URL parsing ASCII DNS names: it interprets numeric names as IPv4.
  let ascii = host;
  if (/[^\x00-\x7f]/.test(host)) {
    try {
      ascii = new URL(`http://${host}/`).hostname;
    } catch {
      return false;
    }
  }
  return (
    ascii.length <= 253 &&
    ascii
      .split(".")
      .every((label) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(label))
  );
}

function validPattern(pattern: string) {
  if (!pattern) return false;
  // Leave Python-specific constructs to Service. Use JavaScript compilation
  // only on the common subset to catch basic syntax errors.
  if (/\\[NU]|\(\?(?![:=!])|[?*+}]\+/.test(pattern)) return true;
  try {
    new RegExp(pattern);
    return true;
  } catch {
    return false;
  }
}
