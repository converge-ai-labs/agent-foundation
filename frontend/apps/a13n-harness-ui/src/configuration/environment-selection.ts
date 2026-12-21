import { i18n } from "../i18n";
import type { Schema } from "../transport/client";

export type EnvironmentSelection = Schema<"EnvironmentSelectionPatch">;
export type EnvironmentBinding = Schema<"EnvironmentBindingSelection">;

export const HOST_BROWSER = "host";

export function selectedBrowsers(value: EnvironmentSelection) {
  return value.browser_bindings ?? [HOST_BROWSER];
}

export function hasDeviceBrowser(value: EnvironmentSelection) {
  return value.browser_bindings?.some((key) => key !== HOST_BROWSER) ?? false;
}

export const FULL_CONTROL_PROFILE_ID = "environment-native";

const aliasPattern = /^[a-z0-9](?:[a-z0-9._-]{0,61}[a-z0-9])?$/;
const hostAliases = new Set([
  "workspace",
  "thread-files",
  "configuration",
  "builtin-skills",
  "builtin-coordinator-skills",
  "user-skills",
]);

function reservedAlias(alias: string) {
  return (
    hostAliases.has(alias) || /^(workspace|content-plugin)-[0-9]+$/.test(alias)
  );
}

export function validDirectoryAlias(alias: string) {
  return aliasPattern.test(alias) && !reservedAlias(alias);
}

function directorySegments(path: string) {
  const segments = path.split(/[/\\]+/).filter(Boolean);
  if (/^[A-Za-z]:$/.test(segments[0] ?? "")) segments.shift();
  return segments.length ? segments : ["root"];
}

function aliasSlug(value: string) {
  return value
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/\.{2,}/g, ".")
    .replace(/-{2,}/g, "-")
    .replace(/^[._-]+|[._-]+$/g, "");
}

function boundAlias(value: string, suffix = "") {
  return value.slice(0, 63 - suffix.length).replace(/[._-]+$/, "") + suffix;
}

export function suggestAlias(
  path: string,
  used: ReadonlySet<string>,
  {
    deviceId,
    deviceLabel = "",
    bindings = [],
  }: {
    deviceId?: string;
    deviceLabel?: string;
    bindings?: readonly Pick<
      EnvironmentBinding,
      "alias" | "device_id" | "working_directory"
    >[];
  } = {},
) {
  const segments = directorySegments(path);
  const leaf = boundAlias(aliasSlug(segments.at(-1)!) || "dir");
  const available = (alias: string) =>
    !used.has(alias) && !reservedAlias(alias);
  if (available(leaf)) return leaf;

  const parent = aliasSlug(segments.at(-2) ?? "");
  const device = aliasSlug(deviceLabel);
  const sameDevice =
    deviceId !== undefined &&
    bindings.some(
      (binding) =>
        binding.device_id === deviceId &&
        (binding.alias === leaf ||
          boundAlias(
            aliasSlug(directorySegments(binding.working_directory).at(-1)!) ||
              "dir",
          ) === leaf),
    );
  const parentAlias = parent ? `${parent}-${leaf}` : null;
  const deviceAlias = device && device !== leaf ? `${device}-${leaf}` : null;
  const contexts =
    sameDevice || deviceId === undefined
      ? [parentAlias, deviceAlias]
      : [deviceAlias, parentAlias];
  for (const contextual of [
    ...contexts,
    device && parent ? `${device}-${parent}-${leaf}` : null,
  ]) {
    if (!contextual) continue;
    const alias = boundAlias(contextual);
    if (available(alias)) return alias;
  }

  const stem =
    reservedAlias(leaf) || leaf === "content-plugin"
      ? boundAlias(leaf, "-dir")
      : leaf;
  if (available(stem)) return stem;
  for (let index = 2; ; index++) {
    const alias = boundAlias(stem, `-${index}`);
    if (available(alias)) return alias;
  }
}

export function localAliases(
  roots: readonly string[],
  reserved: Iterable<string> = [],
) {
  const used = new Set(reserved);
  return roots.map((root) => {
    const alias = suggestAlias(root, used);
    used.add(alias);
    return alias;
  });
}

function localIndex(aliases: readonly string[], selection: string) {
  if (selection === "workspace") return aliases.length ? 0 : -1;
  const match = /^workspace-([1-9][0-9]?)$/.exec(selection);
  if (match && match[0] === selection) {
    const index = Number(match[1]) - 1;
    return index >= 1 && index < aliases.length ? index : -1;
  }
  return aliases.indexOf(selection);
}

export function selectedLocalDirectory(
  roots: readonly string[],
  selection?: string | null,
  reserved?: Iterable<string>,
) {
  return selection == null
    ? roots[0]
    : roots[localIndex(localAliases(roots, reserved), selection)];
}

export function incompatibleAcpEnvironment(value: EnvironmentSelection) {
  return value.environment_profile_id !== FULL_CONTROL_PROFILE_ID;
}

/** A Device and execution policy own a group of working directories, not vice versa. */
export type DeviceEnvironment = {
  key: string;
  deviceId: string;
  directories: EnvironmentBinding[];
};

function normalizedSandbox(sandbox?: Schema<"SandboxPolicy"> | null) {
  if (!sandbox || sandbox.mode === "disabled") return sandbox;
  return {
    ...sandbox,
    grants: sandbox.grants?.length ? sandbox.grants : undefined,
    ...(sandbox.mode === "restricted" && {
      full_disk_read: sandbox.full_disk_read || undefined,
    }),
  };
}

function normalizedSession(binding: EnvironmentBinding) {
  const { sandbox, egress, isolation, ...rest } = binding.session ?? {};
  return Object.fromEntries(
    Object.entries({
      ...rest,
      sandbox: normalizedSandbox(sandbox),
      egress: egress && {
        ...egress,
        destinations:
          egress.destinations?.mode === "allowlist"
            ? {
                ...egress.destinations,
                hosts: egress.destinations.hosts?.length
                  ? egress.destinations.hosts
                  : undefined,
              }
            : egress.destinations,
        secrets: egress.secrets?.length ? egress.secrets : undefined,
      },
      isolation:
        isolation?.mode === "vm"
          ? {
              ...isolation,
              mounts: isolation.mounts?.length ? isolation.mounts : undefined,
            }
          : isolation,
    }).filter(([, value]) => value != null),
  );
}

export function hasCustomDeviceRules(binding: EnvironmentBinding) {
  return (
    Object.keys(normalizedSession(binding)).length > 0 ||
    !!binding.expected_boundary
  );
}

export function sessionPolicyKey(binding: EnvironmentBinding) {
  const boundary = binding.expected_boundary;
  return JSON.stringify(
    {
      session: normalizedSession(binding),
      boundary: boundary
        ? { ...boundary, sandbox: normalizedSandbox(boundary.sandbox) }
        : null,
    },
    (_, value) =>
      value && typeof value === "object" && !Array.isArray(value)
        ? Object.fromEntries(
            Object.entries(value)
              .filter(([, item]) => item != null)
              .sort(([a], [b]) => a.localeCompare(b)),
          )
        : value,
  );
}

/** Group without rewriting stored order, aliases, or policy values. */
export function deviceEnvironments(bindings: readonly EnvironmentBinding[]) {
  const groups = new Map<string, DeviceEnvironment>();
  for (const binding of bindings) {
    const key = JSON.stringify([
      binding.device_id,
      binding.permission_ceiling
        ? [...(binding.permission_ceiling.operations ?? [])].sort()
        : null,
      sessionPolicyKey(binding),
    ]);
    const group = groups.get(key);
    if (group) group.directories.push(binding);
    else
      groups.set(key, {
        key,
        deviceId: binding.device_id,
        directories: [binding],
      });
  }
  return [...groups.values()];
}

export function environmentSummary(value: EnvironmentSelection) {
  const roots = value.local_roots ?? [];
  const bindings = value.environment_bindings ?? [];
  const directories = roots.length + bindings.length;
  if (!bindings.length)
    return roots.length
      ? i18n.t("Local - {{directories}}", {
          directories: directoryCount(roots.length),
        })
      : i18n.t("Local - Chat files");
  const count = deviceEnvironments(bindings).length + (roots.length ? 1 : 0);
  return i18n.t("{{environments}} - {{directories}}", {
    environments: i18n.t("{{count}} environment", { count }),
    directories: directoryCount(directories),
  });
}

export function directoryCount(count: number) {
  return i18n.t("{{count}} directory", { count });
}

export function workingDirectories(
  value: EnvironmentSelection,
  devices: readonly Pick<Schema<"DeviceSummary">, "id" | "name">[] = [],
) {
  const bindings = value.environment_bindings ?? [];
  const roots = value.local_roots ?? [];
  const aliases = localAliases(
    roots,
    bindings.map((item) => item.alias),
  );
  const deviceLabel = (binding: EnvironmentBinding) =>
    `${devices.find((device) => device.id === binding.device_id)?.name ?? binding.device_id} - ${binding.working_directory}`;
  return [
    ...roots.map((path, index) => ({
      value: aliases[index],
      label: i18n.t("Local - {{path}}", {
        path: path || i18n.t("Empty directory"),
      }),
    })),
    { value: "thread-files", label: i18n.t("Local - Chat files") },
    ...bindings.map((binding) => ({
      value: binding.alias,
      label:
        bindings.filter((item) => deviceLabel(item) === deviceLabel(binding))
          .length > 1
          ? `${deviceLabel(binding)} - ${binding.alias}`
          : deviceLabel(binding),
    })),
  ];
}

export function selectedWorkingDirectory(value: EnvironmentSelection) {
  const aliases = localAliases(
    value.local_roots ?? [],
    value.environment_bindings?.map((item) => item.alias),
  );
  const selected = value.default_environment;
  return selected == null
    ? (aliases[0] ?? "thread-files")
    : (aliases[localIndex(aliases, selected)] ?? selected);
}

/** Existing slots and unrelated policies survive a grouped edit unchanged. */
export function replaceDeviceEnvironment(
  bindings: readonly EnvironmentBinding[],
  previous: readonly EnvironmentBinding[],
  next: readonly EnvironmentBinding[],
  defaultDirectory: string | null,
) {
  const replacements = new Map(
    previous.map((item, index) => [item.alias, next[index]]),
  );
  const selected = previous.findIndex(
    (item) => item.alias === defaultDirectory,
  );
  return {
    environment_bindings: [
      ...bindings.map((item) => replacements.get(item.alias) ?? item),
      ...next.slice(previous.length),
    ],
    default_environment:
      selected < 0
        ? (defaultDirectory ?? next[0]?.alias ?? null)
        : next[selected].alias,
  };
}

/** Preserve an explicit local default when changing Device bindings shifts derived aliases. */
export function remapLocalDefault(
  roots: readonly string[],
  previous: readonly EnvironmentBinding[],
  next: readonly EnvironmentBinding[],
  selected: string | null,
) {
  if (selected === null) return null;
  const before = localAliases(
    roots,
    previous.map((item) => item.alias),
  );
  const index = localIndex(before, selected);
  if (index < 0) return selected;
  const after = localAliases(
    roots,
    next.map((item) => item.alias),
  );
  return before[index] === after[index] ? selected : after[index];
}

/** Keep a selected directory's identity as the derived aliases change. */
export function changeLocalRoots(
  value: EnvironmentSelection,
  roots: string[],
): EnvironmentSelection {
  const previous = value.local_roots ?? [];
  const reserved = value.environment_bindings?.map((item) => item.alias);
  const selected = localIndex(
    localAliases(previous, reserved),
    selectedWorkingDirectory(value),
  );
  if (selected < 0) return { local_roots: roots };
  const match = roots.indexOf(previous[selected]);
  const next = match < 0 && roots.length === previous.length ? selected : match;
  if (value.default_environment == null && next === 0)
    return { local_roots: roots };
  return {
    local_roots: roots,
    // An unresolved draft selection must never silently point at another directory.
    default_environment:
      next < 0 ? "workspace-0" : localAliases(roots, reserved)[next],
  };
}

export function invalidEnvironments(
  value: EnvironmentSelection,
  requireWorkspace = false,
) {
  const roots = value.local_roots ?? [];
  const bindings = value.environment_bindings ?? [];
  const choices = [
    "thread-files",
    ...localAliases(
      roots,
      bindings.map((item) => item.alias),
    ),
    ...bindings.map((item) => item.alias),
  ];
  return (
    roots.some((root) => !root.trim()) ||
    new Set(roots).size !== roots.length ||
    bindings.some((item) => !validDirectoryAlias(item.alias)) ||
    new Set(choices).size !== choices.length ||
    (!!value.default_environment &&
      !choices.includes(selectedWorkingDirectory(value))) ||
    (bindings.length > 0 && !value.default_environment) ||
    (requireWorkspace &&
      roots.length + bindings.length === 0 &&
      !hasDeviceBrowser(value))
  );
}
