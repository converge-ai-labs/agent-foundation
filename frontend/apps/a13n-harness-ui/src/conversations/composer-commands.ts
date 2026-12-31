const commands = {
  goal: { kind: "Mode", detail: "Work toward a verifiable objective" },
  worktree: { kind: "Mode", detail: "Prepare work in a Git worktree" },
  coordinate: {
    kind: "Mode",
    detail: "Coordinate workers; the role is permanent after sending",
  },
  clear: { kind: "Action", detail: "Confirm clearing the current context" },
  btw: { kind: "Action", detail: "Ask a temporary side question" },
} as const;

export type LocalCommandName = keyof typeof commands;
export type LocalCommand = {
  kind: "Mode" | "Action";
  detail: string;
  name: LocalCommandName;
  unavailable?: string;
};

export function localComposerCommands(
  availability: Record<LocalCommandName, string | boolean>,
  inspectGoal = false,
): LocalCommand[] {
  return (Object.keys(commands) as LocalCommandName[]).flatMap((name) => {
    const status = availability[name];
    return status === false
      ? []
      : [
          {
            ...(name === "goal" && inspectGoal
              ? ({ kind: "Action", detail: "Inspect current Goal" } as const)
              : commands[name]),
            name,
            unavailable: typeof status === "string" ? status : undefined,
          },
        ];
  });
}

export function localCommandPrefix(source: string) {
  const prefix = /^\/([a-z]+)(?=$|[ \t\r\n])(?:\r\n|[ \t\r\n])?/i.exec(source);
  if (!prefix) return;
  const name = prefix[1].toLowerCase();
  if (!Object.hasOwn(commands, name)) return;
  return { name: name as LocalCommandName, end: prefix[0].length };
}
