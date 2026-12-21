import { expect, it } from "vitest";
import aliases from "../../../../../packages/a13n-harness-ui/tests/fixtures/directory-aliases.json";
import {
  changeLocalRoots,
  invalidEnvironments,
  incompatibleAcpEnvironment,
  deviceEnvironments,
  localAliases,
  selectedWorkingDirectory,
  suggestAlias,
  validDirectoryAlias,
  replaceDeviceEnvironment,
  remapLocalDefault,
  selectedLocalDirectory,
  type EnvironmentBinding,
} from "./environment-selection";
import { fullControl, readOnly } from "./environment-permissions";
import { connectCommand } from "./device-command";

it("preserves selected local directory identity across reordering and removal", () => {
  const value = {
    local_roots: ["/one", "/two", "/three"],
    default_environment: "workspace-2",
  };
  expect(changeLocalRoots(value, ["/two", "/three"])).toEqual({
    local_roots: ["/two", "/three"],
    default_environment: "two",
  });
  expect(
    changeLocalRoots(value, ["/three", "/one", "/two"]).default_environment,
  ).toBe("two");
  const removed = { ...value, ...changeLocalRoots(value, ["/one", "/three"]) };
  expect(invalidEnvironments(removed)).toBe(true);
  expect(
    invalidEnvironments({ ...removed, default_environment: "thread-files" }),
  ).toBe(false);
  expect(
    changeLocalRoots({ ...value, default_environment: "build" }, []),
  ).toEqual({ local_roots: [] });
});

it("keeps an unspecified default when the automatic first directory stays selected", () => {
  for (const default_environment of [undefined, null]) {
    const value = { local_roots: ["/one", "/two"], default_environment };
    for (const roots of [
      ["/one", "/two", "/three"],
      ["/one"],
      ["/renamed", "/two"],
    ])
      expect(changeLocalRoots(value, roots)).toEqual({ local_roots: roots });
    expect(changeLocalRoots(value, ["/two", "/one"])).toEqual({
      local_roots: ["/two", "/one"],
      default_environment: "one",
    });
  }
});

it("requires a valid explicit default for Devices and at least one Project directory", () => {
  const remote = {
    local_roots: [],
    environment_bindings: [
      { alias: "build", device_id: "device-build", working_directory: "/work" },
    ],
  };
  expect(invalidEnvironments(remote, true)).toBe(true);
  expect(
    invalidEnvironments({ ...remote, default_environment: "build" }, true),
  ).toBe(false);
  expect(invalidEnvironments({ local_roots: [] })).toBe(false);
  expect(invalidEnvironments({ local_roots: [] }, true)).toBe(true);
  expect(invalidEnvironments({ local_roots: ["/one", "/one"] })).toBe(true);
  expect(invalidEnvironments({ local_roots: [""] })).toBe(true);
});

it("generates explicit independent shell and desktop grants for each terminal", () => {
  expect(connectCommand("https://ui.example", "posix", false, false)).toBe(
    "A13N_ENVD_FULL_CONTROL=0 a13n-envd connect 'https://ui.example' --computer-use false",
  );
  expect(connectCommand("https://ui.example", "posix", true, false)).toBe(
    "A13N_ENVD_FULL_CONTROL=1 a13n-envd connect 'https://ui.example' --computer-use false",
  );
  expect(connectCommand("https://ui.example", "powershell", true, true)).toBe(
    "& { $previous = $env:A13N_ENVD_FULL_CONTROL; try { $env:A13N_ENVD_FULL_CONTROL='1'; a13n-envd connect 'https://ui.example' --computer-use true } finally { $env:A13N_ENVD_FULL_CONTROL=$previous } }",
  );
  expect(connectCommand("https://ui.example", "powershell", false, false)).toBe(
    "& { $previous = $env:A13N_ENVD_FULL_CONTROL; try { $env:A13N_ENVD_FULL_CONTROL='0'; a13n-envd connect 'https://ui.example' --computer-use false } finally { $env:A13N_ENVD_FULL_CONTROL=$previous } }",
  );
  expect(connectCommand("https://ui.example", "posix", false, true)).toContain(
    "A13N_ENVD_FULL_CONTROL=0",
  );
});

it.each(["posix", "powershell"] as const)(
  "adds only the requested browser flags to %s commands",
  (shell) => {
    const origin = "https://workbench.example";
    const base = connectCommand(origin, shell, false, true);
    expect(connectCommand(origin, shell, false, true, false, "edge")).toBe(
      base,
    );
    const withArgs = (args: string) =>
      base.replace("--computer-use true", `--computer-use true ${args}`);
    expect(connectCommand(origin, shell, false, true, true)).toBe(
      withArgs("--browser auto"),
    );
    expect(connectCommand(origin, shell, false, true, true, "chrome")).toBe(
      withArgs("--browser auto"),
    );
    for (const channel of ["edge", "brave", "chromium"] as const) {
      expect(connectCommand(origin, shell, false, true, true, channel)).toBe(
        withArgs(`--browser auto --browser-channel ${channel}`),
      );
    }
  },
);

const remote: EnvironmentBinding = {
  device_id: "device-build",
  alias: "build",
  working_directory: "/work",
};

it("groups only equal Device policies without mutating legacy selections", () => {
  const first = { ...remote, permission_ceiling: { operations: fullControl } };
  const second = {
    ...first,
    alias: "notes",
    working_directory: "/notes",
    permission_ceiling: { operations: [...fullControl].reverse() },
    session: {
      commands: null,
      egress: null,
      egress_mode: null,
      file_operations: null,
    },
  };
  const others: EnvironmentBinding[] = [
    remote,
    { ...remote, alias: "read", permission_ceiling: { operations: readOnly } },
    { ...remote, alias: "none", permission_ceiling: { operations: [] } },
    { ...remote, alias: "other", device_id: "device-other" },
    {
      ...remote,
      alias: "network",
      session: {
        egress_mode: "controlled",
        egress: { destinations: { mode: "allowlist", hosts: ["example.com"] } },
      },
    },
    {
      ...remote,
      alias: "boundary",
      expected_boundary: { sandbox: { mode: "disabled" }, egress: "inherit" },
    },
  ];
  const bindings = [first, ...others, second];
  const saved = JSON.stringify(bindings);
  const groups = deviceEnvironments(bindings);
  expect(groups).toHaveLength(7);
  expect(groups[0].directories).toEqual([first, second]);
  expect(groups[0].directories[0]).toBe(first);
  expect(JSON.stringify(bindings)).toBe(saved);
});

it("round-trips legacy binding order and retargets only an explicitly renamed default", () => {
  const other = { ...remote, device_id: "device-other", alias: "other" };
  const second = { ...remote, alias: "notes", working_directory: "/notes" };
  const bindings = [remote, other, second];
  const [group] = deviceEnvironments(bindings);
  expect(
    replaceDeviceEnvironment(
      bindings,
      group.directories,
      group.directories,
      "notes",
    ),
  ).toEqual({
    environment_bindings: bindings,
    default_environment: "notes",
  });
  const next = [
    remote,
    { ...second, alias: "references" },
    { ...remote, alias: "third", working_directory: "/third" },
  ];
  expect(
    replaceDeviceEnvironment(bindings, group.directories, next, "notes"),
  ).toEqual({
    environment_bindings: [remote, other, next[1], next[2]],
    default_environment: "references",
  });
});

it.each(aliases.cases)(
  "generates the shared directory alias: $name",
  ({ path, used, options, expected }) => {
    expect(suggestAlias(path, new Set(used), options)).toBe(expected);
    expect(validDirectoryAlias(expected)).toBe(true);
  },
);

it.each(aliases.invalid)("rejects invalid or reserved alias %j", (alias) => {
  expect(validDirectoryAlias(alias)).toBe(false);
});

it.each(aliases.local)(
  "derives shared local aliases for $roots",
  ({ roots, reserved, expected }) => {
    expect(localAliases(roots, reserved)).toEqual(expected);
  },
);

it("reserves a persisted remote alias while resolving legacy mixed local defaults", () => {
  const local_roots = ["/code/project", "/nested/build"];
  const value = { local_roots, environment_bindings: [remote] };
  expect(
    selectedWorkingDirectory({ ...value, default_environment: "workspace" }),
  ).toBe("project");
  expect(
    selectedWorkingDirectory({ ...value, default_environment: "workspace-2" }),
  ).toBe("nested-build");
  expect(selectedLocalDirectory(local_roots, "nested-build", ["build"])).toBe(
    "/nested/build",
  );
  expect(
    selectedLocalDirectory(local_roots, "build", ["build"]),
  ).toBeUndefined();
  expect(
    invalidEnvironments({ ...value, default_environment: "workspace-2" }),
  ).toBe(false);
  expect(remapLocalDefault(local_roots, [remote], [], "nested-build")).toBe(
    "build",
  );
});

it("groups authored and typed nested defaults without conflating explicit command denial", () => {
  const raw: EnvironmentBinding = {
    ...remote,
    session: {
      sandbox: { mode: "restricted" },
      egress_mode: "controlled",
      egress: { destinations: { mode: "allowlist" } },
    },
    expected_boundary: {
      sandbox: { mode: "restricted" },
      egress: "controlled",
    },
  };
  const typed: EnvironmentBinding = {
    ...raw,
    alias: "typed",
    session: {
      ...raw.session,
      commands: null,
      sandbox: { mode: "restricted", grants: [], full_disk_read: false },
      egress: { destinations: { mode: "allowlist", hosts: [] }, secrets: [] },
    },
    expected_boundary: {
      sandbox: { mode: "restricted", grants: [], full_disk_read: false },
      egress: "controlled",
      privilege_gain_blocked: null,
    },
  };
  const noCommands = {
    ...raw,
    alias: "no-commands",
    session: { ...raw.session, commands: false },
  };
  const authored = JSON.stringify(raw);
  expect(
    deviceEnvironments([raw, typed, noCommands]).map(
      (group) => group.directories,
    ),
  ).toEqual([[raw, typed], [noCommands]]);
  expect(JSON.stringify(raw)).toBe(authored);
});

it("checks the local ACP mode independently of Device directories", () => {
  const device = {
    alias: "remote",
    device_id: "device-one",
    working_directory: "/remote",
  };
  for (const local_roots of [[], ["/local"]]) {
    const value = {
      local_roots,
      environment_bindings: [device],
      default_environment: "remote",
    };
    expect(
      incompatibleAcpEnvironment({
        ...value,
        environment_profile_id: "environment-native",
      }),
    ).toBe(false);
    expect(
      incompatibleAcpEnvironment({
        ...value,
        environment_profile_id: "environment-sandbox",
      }),
    ).toBe(true);
  }
});
