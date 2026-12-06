"""Render ACP display observations for live terminal output and history."""


def peer_observation_text(name: object, value: object) -> str | None:
    """Concise terminal presentation shared by live and retained ACP observations."""
    if not isinstance(value, dict):
        return None
    if name == "a13n.acp.notice":
        title = f"ACP {value.get('severity', 'info')}: {value.get('title', '')}"
        return " · ".join(str(item) for item in (title, value.get("description")) if item)
    if name == "a13n.acp.compaction":
        summary = value.get("summary") or value.get("error")
        return f"Context compaction · {value.get('status', 'in progress')}" + (f"\n{summary}" if summary else "")
    if name == "a13n.acp.plan":
        if value.get("type") == "removed":
            return ""
        title = "Agent plan" + (f" · {value['planId']}" if value.get("planId") else "")
        if value.get("type") == "markdown":
            return f"{title}\n{value.get('content', '')}"
        if isinstance(entries := value.get("entries"), list):
            return "\n".join(
                [
                    title,
                    *(
                        f"  [{entry.get('status', 'pending')}] {entry.get('content', '')}"
                        for entry in entries
                        if isinstance(entry, dict)
                    ),
                ]
            )
    if name == "a13n.acp.subagent":
        state = value.get("state")
        fields = (
            value.get("title") or value.get("sessionId"),
            state.get("state") if isinstance(state, dict) else None,
            value.get("description"),
        )
        return "Peer session · " + " · ".join(str(field) for field in fields if field)
    if name == "a13n.acp.session_message" and isinstance(text := value.get("text"), str) and text:
        return f"Peer session message · {text}"
    return None


def peer_tool_text(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    lines: list[str] = []
    if isinstance(locations := value.get("locations"), list):
        lines.extend(
            f"{path}:{location['line']}" if location.get("line") is not None else path
            for location in locations
            if isinstance(location, dict) and isinstance(path := location.get("path"), str)
        )
    if isinstance(content := value.get("content"), list):
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "diff" and isinstance(path := block.get("path"), str):
                lines.append(f"{'New file' if block.get('oldText') is None else 'Diff'} · {path}")
            elif block.get("type") == "session" and isinstance(session := block.get("sessionId"), str):
                lines.append(f"Peer session · {session}")
    if isinstance(terminal := value.get("terminalPreview"), dict):
        status = ["Peer terminal output"]
        if type(code := terminal.get("exitCode")) is int:
            status.append(f"exit {code}")
        if isinstance(signal := terminal.get("signal"), str):
            status.append(f"signal {signal}")
        if terminal.get("truncated"):
            status.append("tail")
        lines.append(" · ".join(status))
        if isinstance(text := terminal.get("text"), str) and text:
            lines.extend(text.splitlines()[-5:])
    return "\n".join(lines)
