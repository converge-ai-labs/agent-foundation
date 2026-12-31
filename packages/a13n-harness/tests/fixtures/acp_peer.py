"""Small real stdio peer. Assertions in the peer exercise the raw wire contract."""

import json
import os
import re
import subprocess
import sys
import traceback
from atexit import register
from itertools import count
from pathlib import Path
from threading import Thread
from time import sleep
from urllib.request import Request, urlopen


def log_failure(*args):
    with open("peer-error.log", "w", encoding="utf-8", errors="backslashreplace") as file:
        traceback.print_exception(*args, file=file)


sys.excepthook = log_failure

IDS = count(100)
SESSION = "fixture-session"
MODE = sys.argv[1]
FLAGS = set(sys.argv[2:])
RESIDENT_ONLY = MODE == "ui" and "resident" in sys.argv[2:]
CATALOG = ["identify"]
if "questions" in FLAGS:
    CATALOG.append("ask_user_question")
STEERING = not RESIDENT_ONLY and MODE not in {"load", "new-no-system", "legacy"}
PENDING = None
ADDITIONAL = ()
CONFIG_OPTIONS = [
    dict(
        id="mode",
        name="Session mode",
        category="mode",
        type="select",
        currentValue="chat",
        options=[dict(value="chat", name="Chat"), dict(value="plan", name="Plan")],
    )
]
MODEL = {
    "id": "model",
    "name": "Model",
    "category": "model",
    "type": "select",
    "options": [{"value": "a", "name": "Model A"}, {"value": "b", "name": "Model B"}],
}
if "null-model" in FLAGS:
    MODEL["currentValue"] = None
if "option-defaults" in FLAGS:
    MODEL["currentValue"] = "a"
    CONFIG_OPTIONS.append(MODEL)
    CONFIG_OPTIONS[0]["options"][1]["description"] = "Plan before acting"
    CONFIG_OPTIONS.append(
        dict(
            id="reasoning_effort",
            name="Thinking",
            type="select",
            currentValue="low",
            options=[dict(value="low", name="Low")],
        )
    )
if "thought-level" in FLAGS:
    CONFIG_OPTIONS.append(
        dict(
            id="thought_level",
            name="Thinking",
            category="thought_level",
            type="select",
            currentValue="high",
            options=[dict(value="high", name="High reasoning")],
        )
    )
MODEL_GATE = next((Path(arg.removeprefix("model-gate=")) for arg in FLAGS if arg.startswith("model-gate=")), None)
MODEL_ON_OPEN = bool({"null-model", "missing-model"} & FLAGS or MODEL_GATE) and "delayed-model" not in FLAGS
MCP = None
TERMINAL = None
SYSTEM_PROMPT = None
STEER_PROMPTS = []
STEER_JOURNAL = next((Path(arg.split("=", 1)[1]) for arg in FLAGS if arg.startswith("steer-journal=")), None)
STEER_GATE = next((Path(arg.split("=", 1)[1]) for arg in FLAGS if arg.startswith("steer-gate=")), None)


def record(kind, **data):
    if STEER_JOURNAL is not None:
        with STEER_JOURNAL.open("a") as output:
            print(json.dumps({"kind": kind, **data}), file=output)


def settle_prompt(reason):
    global PENDING
    prompt, PENDING = PENDING, None
    record("response", reason=reason)
    if reason == "request_cancelled":
        send(id=prompt, error={"code": -32800, "message": "Request cancelled"})
    else:
        send(id=prompt, result={"stopReason": reason})


def settle_when_released(before_settle=None):
    while not STEER_GATE.exists():
        sleep(0.01)
    if PENDING is not None:
        if before_settle is not None:
            before_settle()
        settle_prompt("end_turn")


def send(**data):
    frame = json.dumps({"jsonrpc": "2.0", **data}, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(frame + b"\n")
    sys.stdout.buffer.flush()


def update(update_type, **fields):
    send(method="session/update", params={"sessionId": SESSION, "update": {"sessionUpdate": update_type, **fields}})


def announce_late_model(session_id):
    sleep(0.25)
    if SESSION == session_id:
        MODEL["options"].append({"value": "c", "name": "Model C"})
        update("config_option_update", configOptions=CONFIG_OPTIONS)


def text(value):
    update("agent_message_chunk", content={"type": "text", "text": value})


def callback(method, /, **params):
    request_id = next(IDS)
    send(id=request_id, method=method, params=params)
    answer = json.loads(sys.stdin.buffer.readline())
    assert answer["id"] == request_id, answer
    return answer


def result(method, /, **params):
    answer = callback(method, **params)
    assert "result" in answer, answer
    return answer["result"]


def session_call(method, **params):
    return result(method, sessionId=SESSION, **params)


def extract_file_path(message):
    for line in message.splitlines():
        if line.startswith("File: "):
            return line.removeprefix("File: ").strip()
        match = re.match(r"^Attachment .+ \([^)]+\): (.+?)\.(?: Selected Host source: .+)?$", line)
        if match:
            return match.group(1)
    return None


def file_content(message):
    path = extract_file_path(message)
    assert path is not None, message
    assert not any(os.path.commonpath((directory, path)) == directory for directory in ADDITIONAL), ADDITIONAL
    content = session_call("fs/read_text_file", path=path)["content"]
    with open(path, encoding="utf-8") as file:
        assert file.read() == content
    return content


def mcp(method, params=None, *, notification=False, expect_error=False, **meta):
    params = params or {}
    frame = {"method": method, "params": params}
    if MCP["type"] == "acp":
        fields = dict(serverId=MCP["serverId"], requestId=str(next(IDS)), **frame)
        if method == "tools/call":
            fields["sessionId"] = SESSION
        if not notification and (tool_call_id := meta.pop("toolCallId", None)) is not None:
            fields["toolCallId"] = tool_call_id
        if meta:
            fields["_meta"] = meta
        if notification:
            return None  # No inner response is expected for initialized.
        answer = result("mcp/message", **fields)
        return answer["error"] if expect_error else answer["result"]
    if not notification:
        frame["id"] = 7
    line = json.dumps({"jsonrpc": "2.0", **frame}).encode() + b"\n"
    if MCP["type"] == "http":
        headers = {header["name"]: header["value"] for header in MCP["headers"]}
        headers["Content-Type"] = "application/json"
        with urlopen(Request(MCP["url"], line, headers), timeout=5) as response:
            if notification:
                assert response.status == 202
                return None
            answer = json.load(response)
    else:
        TERMINAL.stdin.write(line)
        TERMINAL.stdin.flush()
        if notification:
            return None
        answer = json.loads(TERMINAL.stdout.readline())
    assert ("error" if expect_error else "result") in answer, answer
    return answer["error"] if expect_error else answer["result"]


def host_tool(name, arguments, *, qualified=True, call_id=None):
    call_id = call_id or f"host-{name}"
    update(
        "tool_call",
        toolCallId=call_id,
        title=name,
        name=f"harness-host/{name}" if qualified else name,
        status="in_progress",
    )
    result = mcp("tools/call", {"name": name, "arguments": arguments})
    assert not result.get("isError"), result
    output = json.loads(result["content"][0]["text"])
    update("tool_call_update", toolCallId=call_id, status="completed", rawOutput=output)
    return output


def close_terminal():
    global TERMINAL
    terminal, TERMINAL = TERMINAL, None
    if terminal is None:
        return
    with terminal:
        terminal.stdin.close()
        try:
            terminal.wait(5)
        except subprocess.TimeoutExpired:
            terminal.kill()
            raise


register(close_terminal)

for line in sys.stdin.buffer:
    frame = json.loads(line)
    method = frame.get("method")
    params = frame.get("params", {})
    ident = frame.get("id")
    if method in {
        "initialize",
        "session/new",
        "session/close",
        "session/fork",
        "session/set_config_option",
        "session/resume",
        "session/load",
        "session/prompt",
        "session/cancel",
        "_session/steering",
    }:
        record(method, **params)
    if method == "initialize":
        client_caps = params.get("clientCapabilities") or {}
        client_session = client_caps.get("session") if isinstance(client_caps, dict) else None
        if "require-compaction-cap" in FLAGS:
            assert isinstance(client_session, dict) and client_session.get("compaction") is not None, client_caps
        if "session-meta" in FLAGS:
            assert client_caps.get("plan") == {}, client_caps
            assert client_caps.get("_meta") == {"fixture": True}, client_caps
        prompt_caps = {}
        if "prompt-image" in FLAGS:
            prompt_caps["image"] = True
        if "prompt-audio" in FLAGS:
            prompt_caps["audio"] = True
        if "embedded-context" in FLAGS:
            prompt_caps["embeddedContext"] = True
        caps = {
            "mcpCapabilities": {"acp": MODE == "remote", "http": MODE == "http" or "use-http" in FLAGS},
            "loadSession": not RESIDENT_ONLY,
            **({"promptCapabilities": prompt_caps} if prompt_caps else {}),
        }
        if MODE in {"auth", "auth-required"}:
            caps["auth"] = {"logout": {}}
        if MODE == "legacy":
            caps["_meta"] = {"antigravity": {"systemPrompt": {"append": True}}}
        if STEERING:
            caps["sessionCapabilities"] = {"resume": {}, "systemPrompt": {}, "additionalDirectories": {}}
        if "fork-session" in FLAGS:
            caps.setdefault("sessionCapabilities", {})["fork"] = {}
        if "close-session" in FLAGS:
            caps.setdefault("sessionCapabilities", {})["close"] = {}
        send(
            id=ident,
            result={
                "protocolVersion": 1,
                "agentCapabilities": caps,
                "authMethods": [
                    {"id": "browser", "name": "Browser login"},
                    {
                        "id": "terminal",
                        "name": "Terminal login",
                        "type": "terminal",
                        "args": ["--login"],
                        "env": {"SECRET_TOKEN": "top-secret"},
                    },
                    {"id": "unknown", "name": "Unknown flow", "type": "env"},
                ]
                if MODE in {"auth", "auth-required"}
                else [],
                "_meta": {"steering": {"supported": True}}
                if MODE == "standard-steer" or "standard-steer" in FLAGS
                else {"dev.a13n.harness-ui": {"version": 2}}
                if STEERING and "no-steering" not in FLAGS
                else {},
            },
        )
    elif MODE in {"auth", "auth-required"} and method == "authenticate":
        assert params["methodId"] == "browser"
        answer = result(
            "elicitation/create",
            message="Complete sign-in",
            mode="url",
            url="https://example.com/sign-in",
            elicitationId="auth-example",
            requestId=ident,
        )
        if answer["action"] == "accept":
            send(id=ident, result={})
        else:
            send(id=ident, error={"code": -32800, "message": "Cancelled"})
    elif MODE == "auth" and method == "logout":
        send(id=ident, result={})
    elif MODE == "auth-required" and method == "session/new":
        send(id=ident, error={"code": -32000, "message": "Authentication required"})
    elif method in {"session/load", "session/resume"} and MODE == "ui" and "never-persisted" in sys.argv[2:]:
        send(id=ident, error={"code": -32602, "message": "Unknown session"})
    elif method in {"session/new", "session/load", "session/resume"}:
        ADDITIONAL = params.get("additionalDirectories", ())
        SYSTEM_PROMPT = params.get("systemPrompt")
        assert (method == "session/load") == (MODE == "load")
        if STEERING and MODE not in {"ui", "auth"}:
            assert params["systemPrompt"]["mode"] == "append"
            instructions = params["systemPrompt"]["content"]
            if "host-framing" in FLAGS:
                assert instructions[0]["text"].startswith("## Harness UI Host\n")
                assert "[FINISH_SILENTLY]" not in instructions[0]["text"]
                instructions = instructions[1:]
            assert instructions[0] == {"type": "text", "text": "guide"}
        if MODE == "legacy":
            assert params["_meta"]["antigravity"]["systemPrompt"]["append"] == "guide"
        if method == "session/load":
            text("OLD TRANSCRIPT")
        if params.get("mcpServers"):
            close_terminal()
            (MCP,) = params["mcpServers"]
            MCP.setdefault("type", "stdio")
            if MCP["type"] == "stdio":
                TERMINAL = subprocess.Popen(
                    [MCP["command"], *MCP["args"]],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    env={**os.environ, **{v["name"]: v["value"] for v in MCP["env"]}},
                )
            assert mcp("initialize", {"protocolVersion": "2025-11-25"})["capabilities"] == {"tools": {}}
            mcp("notifications/initialized", notification=True)
            catalog = [entry["name"] for entry in mcp("tools/list")["tools"]]
            if MODE != "ui":
                assert set(catalog) == set(CATALOG)
                assert "finish_silently" not in catalog
            inactive_tool = "identify"
            if MCP["type"] == "acp":
                # An opening connection can list schemas, but has no admitted tool session.
                denied = callback(
                    "mcp/message",
                    serverId=MCP["serverId"],
                    requestId=str(next(IDS)),
                    method="tools/call",
                    params={"name": inactive_tool},
                )
                assert denied["error"]["data"]["code"] == "acp_mcp_session_invalid", denied
            else:
                assert (
                    mcp("tools/call", {"name": inactive_tool}, expect_error=True)["data"]["code"] == "acp_run_inactive"
                )
        if method == "session/new" and "unique-session" in sys.argv[2:]:
            SESSION = f"fixture-session-{os.getpid()}-{next(IDS)}"
        response = {"sessionId": SESSION} if method == "session/new" else {}
        if "session-meta" in FLAGS:
            response["_meta"] = {"fixture": {"method": method}}
        if MODE == "ui" or (MODE not in {"legacy", "update"} and MODEL_ON_OPEN):
            if MODEL_ON_OPEN and (MODEL_GATE is None or MODEL_GATE.exists()) and MODEL not in CONFIG_OPTIONS:
                CONFIG_OPTIONS.append(MODEL)
            response["configOptions"] = CONFIG_OPTIONS
        if "legacy-modes" in FLAGS:
            response["modes"] = {
                "currentModeId": "chat",
                "availableModes": [
                    {"id": "chat", "name": "Chat"},
                    {"id": "plan", "name": "Plan", "description": "Plan before acting"},
                ],
            }
        if MODE == "legacy":
            response["models"] = {
                "currentModelId": "a",
                "availableModels": [{"modelId": "a", "name": "A"}, {"modelId": "b", "name": "B"}],
            }
            if "null-model" in sys.argv[2:]:
                response["models"]["currentModelId"] = None
            if "missing-model" in sys.argv[2:]:
                del response["models"]["currentModelId"]
        if MODE == "ui":
            update("available_commands_update", availableCommands=[{"name": "plan", "description": "Plan a task"}])
        if "usage-on-open" in FLAGS:
            update("usage_update", used=12, size=1000)
        send(id=ident, result=response)
        if "delayed-model" in sys.argv[2:]:
            sleep(0.05)
            CONFIG_OPTIONS.append(MODEL)
            update("config_option_update", configOptions=CONFIG_OPTIONS)
    elif method == "session/close" and "close-session" in FLAGS:
        assert params["sessionId"] == SESSION
        if "reject-close" in FLAGS:
            send(id=ident, error={"code": -32601, "message": "Close unavailable"})
            continue
        CONFIG_OPTIONS[0]["currentValue"] = "chat"
        if "option-defaults" in FLAGS:
            MODEL["currentValue"] = "a"
            CONFIG_OPTIONS[2].update(currentValue="low", options=[dict(value="low", name="Low")])
        elif "null-model" in FLAGS:
            MODEL["currentValue"] = None
        else:
            MODEL.pop("currentValue", None)
        if "late-catalog" in FLAGS:
            MODEL["options"] = [choice for choice in MODEL["options"] if choice["value"] != "c"]
        send(id=ident, result={})
    elif method == "_fixture/announce_options":
        if MODEL not in CONFIG_OPTIONS:
            CONFIG_OPTIONS.append(MODEL)
        update("config_option_update", configOptions=CONFIG_OPTIONS)
        send(id=ident, result={})
    elif method == "_fixture/announce_catalog":
        if not any(choice["value"] == "c" for choice in MODEL["options"]):
            MODEL["options"].append({"value": "c", "name": "Model C"})
        update("config_option_update", configOptions=CONFIG_OPTIONS)
        send(id=ident, result={})
    elif method == "_fixture/notify":
        send(method="_fixture/observation", params={"sessionId": SESSION, "flag": True})
        send(id=ident, result={})
    elif method == "_fixture/exit":
        break
    elif method == "session/set_mode" and "legacy-modes" in FLAGS:
        assert params == {"sessionId": SESSION, "modeId": "plan"}
        send(id=ident, result={})
    elif method == "_fixture/announce_mode":
        update("current_mode_update", currentModeId=params["modeId"])
        send(id=ident, result={})
    elif method == "session/set_model" and MODE == "legacy":
        assert params == {"sessionId": SESSION, "modelId": "b"}
        update("current_model_update", currentModelId="b")
        send(id=ident, result={})
    elif method == "_session/steering" and (MODE == "standard-steer" or "standard-steer" in FLAGS):
        assert params["sessionId"] == SESSION
        prompt_items = params["prompt"]
        STEER_PROMPTS.append(prompt_items)
        if "steer-prompt-required" in FLAGS:
            send(id=ident, result={"outcome": "promptRequired"})
        elif "steer-method-missing" in FLAGS:
            send(id=ident, error={"code": -32601, "message": "Method not found"})
        elif "steer-unknown" in FLAGS:
            send(id=ident, result={"outcome": "unrecognized"})
        elif "steer-late-injected" in FLAGS:
            send(id=PENDING, result={"stopReason": "end_turn"})
            PENDING = None
            sleep(0.05)
            send(id=ident, result={"outcome": "injected"})
        elif MODE == "standard-steer":
            if prompt_items[0]["type"] == "text" and prompt_items[0]["text"] == "next turn":
                send(id=ident, result={"outcome": "promptRequired"})
            else:
                send(id=ident, result={"outcome": "injected"})
        else:
            send(id=ident, result={"outcome": "injected"})
            if PENDING is not None:
                text(json.dumps(prompt_items))
                send(id=PENDING, result={"stopReason": "end_turn"})
                PENDING = None
    elif method == "session/set_config_option" and MODE == "ui":
        option = next(item for item in CONFIG_OPTIONS if item["id"] == params["configId"])
        assert params["value"] in {choice["value"] for choice in option["options"]}, params
        if "reject-mode-option" in FLAGS and option is CONFIG_OPTIONS[0]:
            send(id=ident, error={"code": -32602, "message": "Mode unavailable"})
            continue
        if "option-defaults" in FLAGS and option is MODEL:
            level = "low" if params["value"] == "a" else "medium"
            choices = [dict(value=level, name=level.title())]
            if params["value"] == "b":
                choices.append(dict(value="high", name="High"))
            CONFIG_OPTIONS[2].update(currentValue=level, options=choices)
        rejected = "unconfirmed-model-change" in FLAGS and option is MODEL and params["value"] == "b"
        option["currentValue"] = None if rejected else params["value"]
        if "sticky-model-mode" in FLAGS and option is MODEL and params["value"] == "a":
            CONFIG_OPTIONS[0]["currentValue"] = "plan"
        if "usage-on-model-change" in FLAGS and option is MODEL and not rejected:
            update("usage_update", used=5, size=2000)
        send(id=ident, result={"configOptions": CONFIG_OPTIONS})
        if "late-catalog" in FLAGS and option is MODEL:
            Thread(target=announce_late_model, args=(SESSION,), daemon=True).start()
        if "late-model-on-mode-change" in FLAGS and MODEL not in CONFIG_OPTIONS and MODEL_GATE.exists():
            CONFIG_OPTIONS.append(MODEL)
            update("config_option_update", configOptions=CONFIG_OPTIONS)
    elif method == "_fixture/discover":
        assert {entry["name"] for entry in mcp("tools/list")["tools"]} == set(CATALOG)
        assert mcp("tools/call", {"name": "identify"}, expect_error=True)["data"]["code"] == "acp_run_inactive"
        send(id=ident, result={})
    elif method == "session/fork" and "fork-session" in FLAGS:
        assert params["sessionId"] != ""
        assert params["cwd"] == str(Path.cwd())
        SESSION = f"fork-{os.getpid()}-{next(IDS)}"
        send(id=ident, result={"sessionId": SESSION})
    elif method == "session/prompt":
        if STEER_JOURNAL is not None:
            assert PENDING is None, "Overlapping session/prompt calls"
        raw_blocks = params["prompt"]
        blocks = [item["text"] for item in raw_blocks if item.get("type") == "text"]
        if MODE == "load":
            assert blocks in (["wait"], ["again"], ["tools"]), blocks
        if MODE == "new-no-system":
            assert blocks in (["guide\n\n", "first"], ["again"]), blocks
        message = (
            next(
                (
                    block.rstrip("\n")
                    for block in reversed(blocks)
                    if not block.startswith(("This input was submitted through ", "<inbox-reminder>"))
                ),
                "",
            )
            if MODE == "ui"
            else blocks[-1]
        )
        if MODE == "ui" and any(block.strip() == "echo-instructions" for block in blocks):
            text(json.dumps(SYSTEM_PROMPT))
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and any(block.strip() == "probe-device" for block in blocks):

            def terminal_directory(**kwargs):
                terminal = session_call(
                    "terminal/create", command=sys.executable, args=["-c", "import os; print(os.getcwd())"], **kwargs
                )["terminalId"]
                session_call("terminal/wait_for_exit", terminalId=terminal)
                directory = session_call("terminal/output", terminalId=terminal)["output"].strip()
                session_call("terminal/release", terminalId=terminal)
                return directory

            local = terminal_directory()
            additional = [terminal_directory(cwd=directory) for directory in ADDITIONAL]
            if ADDITIONAL:
                host = Path.cwd().parent / "host-guidance.txt"
                assert session_call("fs/read_text_file", path=host.as_posix())["content"] == "Host guidance"
            assert "error" in callback("fs/read_text_file", sessionId=SESSION, path="/environment/build/source.txt")
            target = {"alias": "build"} if ADDITIONAL else {}
            root = next(flag.removeprefix("device-root=") for flag in FLAGS if flag.startswith("device-root="))
            prefix = f"{root}/" if ADDITIONAL else ""
            shell = host_tool("shell_exec", {"command": "echo device-shell", **target})
            retained = "execution_id" in shell
            if retained:
                shell = host_tool("tool_execution_wait", {"execution_id": shell["execution_id"], "timeout_seconds": 10})
            large = host_tool(
                "view", {"file_path": prefix + "large.txt", **target, "max_line_length": 50000}, call_id="large-view"
            )
            text(
                json.dumps(
                    {
                        "cwd": str(Path.cwd()),
                        "local": local,
                        "session": SESSION,
                        "additional": additional,
                        "context": [block for block in blocks if "Current Environment mounts" in block],
                        "tools": sorted(entry["name"] for entry in mcp("tools/list")["tools"]),
                        "remote": host_tool("view", {"file_path": prefix + "source.txt", **target}),
                        "shell": shell,
                        "retained": retained,
                        "spill": large.get("disclosure", {}).get("output_file"),
                    }
                )
            )
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and any(block.strip() == "echo-tools" for block in blocks):
            text(
                json.dumps(
                    {
                        "session": SESSION,
                        "tools": sorted(entry["name"] for entry in mcp("tools/list")["tools"]),
                    }
                )
            )
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and any(block.strip() in {"list-schedules", "probe-schedule-create"} for block in blocks):
            payload = {"schedules": host_tool("list_schedules", {})}
            if any(block.strip() == "probe-schedule-create" for block in blocks):
                payload["create"] = host_tool(
                    "create_schedule",
                    {"name": "Extra", "prompt": "Extra", "rule": {"kind": "once", "in_minutes": 15}},
                )
            text(json.dumps(payload))
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and "quiet-lifecycle" in FLAGS:
            notice = next((block for block in blocks if "Host notification: Thread " in block), "")
            if match := re.search(r"Host notification: Thread (\S+) ended a root operation", notice):
                assert "[FINISH_SILENTLY]" in notice
                assert all(entry["name"] != "finish_silently" for entry in mcp("tools/list")["tools"])
                if "quiet-visible" in FLAGS:
                    text("Worker results are ready for review.")
                inspected = host_tool("get_thread", {"thread_id": match[1]})
                assert "Worker verified the fix." in json.dumps(inspected), inspected
                if "quiet-fenced" in FLAGS:
                    text("```\n")
                    text("[FINISH_SILENTLY]\n")
                    text("```")
                else:
                    text("[FINISH_")
                    text("SILENTLY]")
                send(id=ident, result={"stopReason": "end_turn"})
                continue
        if MODE == "ui" and message in {"quiet-scheduled-wake", "quiet-host-tool-wake"}:
            kind = "scheduled Run" if message == "quiet-scheduled-wake" else "Host tool-completion wake"
            assert "[FINISH_SILENTLY]" not in SYSTEM_PROMPT["content"][0]["text"]
            assert any(f"an automatic {kind}" in block and "[FINISH_SILENTLY]" in block for block in blocks)
            text("[FINISH_SILENTLY]")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message == "quiet-bracket-text":
            text("[Note] ")
            text("Regular bracketed reply.")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message in {
            "quiet-background-completion",
            "quiet-background-followup",
            "quiet-background-duplicate-start",
            "quiet-background-empty-thought",
        }:
            update("tool_call", toolCallId="background", title="Run command", name="run_command", status="in_progress")
            text("\n\n[FINISH_SILENTLY")
            if message == "quiet-background-duplicate-start":
                update("tool_call", toolCallId="background", title="Run command", status="in_progress")
            elif message == "quiet-background-empty-thought":
                update("agent_thought_chunk", content={"type": "text", "text": ""})
            update("tool_call_update", toolCallId="background", status="completed", rawOutput="done")
            text("]\n")
            if message == "quiet-background-followup":
                update("agent_thought_chunk", content={"type": "text", "text": "Check the result."})
                update("tool_call", toolCallId="check-result", title="Check result", status="completed")
                text("The background command finished.")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message in {
            "goal-complete-then-tool",
            "goal-blocked-then-tool",
            "goal-complete-then-quiet",
            "goal-blocked-then-quiet",
            "goal-background-progress",
        }:
            if message == "goal-background-progress":
                update("tool_call", toolCallId="background", title="Run command", status="in_progress")
                text("Initial result.\n[GOAL_COMPLETE]")
                update("tool_call_update", toolCallId="background", status="completed", rawOutput="done")
            else:
                marker = "[GOAL_BLOCKED]" if message.startswith("goal-blocked-") else "[GOAL_COMPLETE]"
                if message.endswith("-quiet"):
                    update("agent_message_chunk", messageId="goal", content={"type": "text", "text": marker})
                    update(
                        "agent_message_chunk", messageId="quiet", content={"type": "text", "text": "[FINISH_SILENTLY]"}
                    )
                else:
                    text(marker)
                    update("tool_call", toolCallId="check-result", title="Check result", status="failed")
                    text("[FINISH_SILENTLY]")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message in {"quiet-wait-steer", "quiet-then-peer-tool", "quiet-goal"}:
            assert all(entry["name"] != "finish_silently" for entry in mcp("tools/list")["tools"])
            if message == "quiet-goal":
                text("[FINISH_SILENTLY]")
            elif message == "quiet-wait-steer":
                update("tool_call", toolCallId="peer-quiet-ready", title="Ready", name="ready", status="in_progress")
                update("tool_call_update", toolCallId="peer-quiet-ready", status="completed")
                text("[FINISH_")
                text("SILENTLY]")
                PENDING = ident
                if STEER_GATE is not None:
                    Thread(target=settle_when_released, daemon=True).start()
                continue
            else:
                text("[FINISH_SILENTLY]")
                update("tool_call", toolCallId="peer-finish", title="Peer command", name="finish_silently")
                update("tool_call_update", toolCallId="peer-finish", status="completed")
                text("Peer tool produced a new result.")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and any("<goal-check>" in block for block in blocks) and "quiet-steer" in FLAGS:
            text("Verified requested result.\n[GOAL_COMPLETE]")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message in {"finish-steering-goal", "Continue with the revised Goal."}:
            text("Steered work complete.\n[GOAL_COMPLETE]")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and any(block.strip() == "fail-steering-prompt" for block in blocks):
            if "partial-failure" in FLAGS:
                text("Unfinished response before failure.")
            send(id=ident, error={"code": -32603, "message": "Follow-up failed"})
            continue
        if MODE == "ui" and any(block.strip().startswith("echo-prompt") for block in blocks):
            text(json.dumps(raw_blocks))
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and any(block.strip() == "compact-and-echo" for block in blocks):
            update("compaction_update", compactionId="compact-1", status="completed")
            text(json.dumps(raw_blocks))
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and any(block.strip() == "wait-steer" for block in blocks):
            text("waiting")
            if "steer-open-tool" in FLAGS:
                update("tool_call", toolCallId="interrupted-tool", title="Pending tool", status="in_progress")
            PENDING = ident
            if STEER_GATE is not None:
                Thread(target=settle_when_released, daemon=True).start()
            continue
        if MODE == "ui" and (
            request := next((block.strip() for block in blocks if block.strip().startswith("codeact-mcp:")), None)
        ):
            params = json.loads(request.removeprefix("codeact-mcp:"))
            call_id = params.pop("call_id", f"peer-codeact-{ident}")
            if wrapper := params.pop("wrapper", None):
                envelope = {"ServerName": "harness-host", "ToolName": params["name"], "Arguments": params["arguments"]}
                update(
                    "tool_call",
                    toolCallId=call_id,
                    title=f"MCP Tool {params['name']}",
                    name="call_mcp_tool",
                    status="in_progress",
                    rawInput=envelope if wrapper == "start" else None,
                )
                if wrapper == "progress":
                    update("tool_call_update", toolCallId=call_id, rawInput=envelope)
                update("tool_call_update", toolCallId=call_id, name="call_mcp_tool", status="in_progress")
            else:
                update(
                    "tool_call",
                    toolCallId=call_id,
                    title=params["name"],
                    status="in_progress",
                    _meta={"claudeCode": {"toolName": f"mcp__harness-host__{params['name']}"}},
                )
            tool = mcp("tools/call", params)
            update("tool_call_update", toolCallId=call_id, status="failed" if tool.get("isError") else "completed")
            text(json.dumps(tool))
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if (
            MODE == "ui"
            and "fetch-codeact-completions" in FLAGS
            and (completion := re.search(r"Tool notification · run_code · execution_id=([^\s]+) · finished", message))
        ):
            assert not any("Tool executions requiring attention (0)" in block for block in blocks), blocks
            tool = mcp("tools/call", {"name": "tool_execution_result", "arguments": {"execution_id": completion[1]}})
            text(json.dumps(tool))
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and any(block.strip() == "call-screenshot" for block in blocks):
            tool = mcp("tools/call", {"name": "screenshot", "arguments": {}})
            text(json.dumps(tool))
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message == "disconnect-prompt":
            break
        if MODE == "ui" and message == "verify-restored-model":
            assert MODEL["currentValue"] == "b"
            text("Model B restored")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message in {"reject-prompt", "fail-after-progress", "fail-after-accept", "fail-after-tool"}:
            if message == "fail-after-progress":
                text("Turn started")
            elif message == "fail-after-accept":
                turn_id = params["_meta"]["dev.a13n.harness-ui"]["turnId"]
                send(
                    method="_a13n/input_accepted",
                    params={"sessionId": params["sessionId"], "turnId": turn_id, "inputId": "fixture"},
                )
            elif message == "fail-after-tool":
                posted = mcp(
                    "tools/call",
                    {
                        "name": "post_to_inbox",
                        "arguments": {"kind": "result", "title": "Tool before error", "message": "Saved."},
                    },
                )
                assert not posted["isError"], posted
            send(id=ident, error={"code": -32603, "message": "Fixture rejected the prompt"})
            continue
        if MODE == "ui" and message.startswith("observe"):
            update("session_info_update", title=message.partition(":")[2] or "Peer title")
            if "cache-usage-without-context" not in FLAGS:
                update("usage_update", used=10, size=1000)
                update("usage_update", used=24, size=1000)
            cached = {"cachedReadTokens": 5, "cachedWriteTokens": 3}
            if message == "observe-cache-zero":
                cached = dict.fromkeys(cached, 0)
            elif message == "observe-cache-missing":
                cached = {}
            elif message == "observe-cache-write-missing":
                del cached["cachedWriteTokens"]
            text("peer observed")
            send(
                id=ident,
                result={
                    "stopReason": "end_turn",
                    "usage": {
                        "inputTokens": 8,
                        "outputTokens": 2,
                        **cached,
                        "thoughtTokens": 3,
                        "totalTokens": 18,
                    },
                },
            )
            continue
        if MODE == "ui" and any(block.startswith("echo-prior:") for block in blocks):
            prior_match = next(
                (
                    match.group(0)
                    for block in blocks
                    if (match := re.search(r"<prior-thread-conversation>.*?</prior-thread-conversation>", block, re.S))
                ),
                None,
            )
            text(f"session={SESSION};mode={CONFIG_OPTIONS[0]['currentValue']};prior={prior_match or 'none'}")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message in {"handoff-check", "handoff-next"}:
            prior_match = next(
                (
                    match.group(0)
                    for block in blocks
                    if (match := re.search(r"<prior-thread-conversation>.*?</prior-thread-conversation>", block, re.S))
                ),
                None,
            )
            assert bool(prior_match) == (message == "handoff-check"), blocks
            if prior_match:
                assert "native-visible" in prior_match and "native answer" in prior_match
                assert "private system text" not in prior_match
            text("verified handoff")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if message == "cancel-me":
            text("partial reply")
            PENDING = ident
            continue
        if MODE == "ui" and message == "goal-no-marker":
            text("Checking the work.")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message == "goal":
            text("Checking the work.")
            update("compaction_update", compactionId="compact-1", status="completed")
            text("\n[GOAL_COMPLETE]")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message == "goal-failed-compaction":
            text("Checking the work.")
            update("compaction_update", compactionId="compact-fail", status="failed", error="quota_exceeded")
            update("compaction_update", compactionId="compact-cancel", status="cancelled")
            update("compaction_update", compactionId="compact-wip", status="in_progress")
            text("\n[GOAL_COMPLETE]")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message == "compact-live":
            update("usage_update", used=800, size=1000, cost={"amount": 2.5, "currency": "credits"})
            update("compaction_update", compactionId="c-1", status="in_progress")
            update("compaction_summary_chunk", compactionId="c-1", content={"type": "text", "text": "Part 1. "})
            update("compaction_summary_chunk", compactionId="c-1", content={"type": "text", "text": "Part 2."})
            update("compaction_update", compactionId="c-1", status="completed")
            text("Done after compact.")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message == "compact-then-usage":
            update("usage_update", used=800, size=1000)
            update("compaction_update", compactionId="c-2", status="completed")
            update("usage_update", used=150, size=1000)
            text("Refreshed after compact.")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message == "compact-cancelled":
            update("compaction_update", compactionId="c-cancel", status="cancelled")
            text("Cancelled compaction.")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message == "usage-then-fail":
            update("usage_update", used=420, size=1000, cost={"amount": 3.5, "currency": "credits"})
            send(id=ident, error={"code": -32603, "message": "Failed after usage"})
            continue
        if MODE == "ui" and ("acp_compaction" in message or message.startswith("<goal-check>")):
            text("Audit complete.\n[GOAL_COMPLETE]")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and "files" in sys.argv[2:]:
            contents = [file_content(block) for block in blocks if extract_file_path(block) is not None]
            assert contents == ["initial line\n" * 80, "name,value\nexample,42\n"], contents
            text("Files read")
            PENDING = ident
            continue
        if MODE == "ui" and message == "register thread link":
            catalog = {entry["name"] for entry in mcp("tools/list")["tools"]}
            assert {"link_thread_resource", "unlink_thread_resource"} <= catalog
            result = mcp(
                "tools/call",
                {
                    "name": "link_thread_resource",
                    "arguments": {"kind": "url", "target": "https://example.com/acp", "label": "ACP Artifact"},
                },
            )
            assert not result.get("isError"), result
            assert "https://example.com/acp" in json.dumps(result)
            text("Registered ACP link")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message in {"inbox exact", "inbox fallback"}:
            if "browser" in sys.argv[2:]:
                catalog = {entry["name"] for entry in mcp("tools/list")["tools"]}
                assert {"browser_observe", "browser_notify_on_handback"} <= catalog, catalog
            if message == "inbox exact":
                update("tool_call", toolCallId="inbox-exact", title="Post update", name="harness-host/post_to_inbox")
                posts = [("milestone", "Review checkpoint", "The review found **three actionable fixes**.")]
            else:
                posts = [
                    ("milestone", "Review started", "The review is underway."),
                    ("result", "Review finished", "All checks passed."),
                ]
            item_ids = set()
            for kind, title, body in posts:
                posted = mcp(
                    "tools/call",
                    {"name": "post_to_inbox", "arguments": {"kind": kind, "title": title, "message": body}},
                )
                assert not posted["isError"], posted
                receipt = json.loads(posted["content"][0]["text"])
                assert receipt["ok"], receipt
                item_ids.add(receipt["item_id"])
            assert len(item_ids) == len(posts), item_ids
            if message == "inbox exact":
                update("tool_call_update", toolCallId="inbox-exact", status="completed")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if MODE == "ui" and message == "Show the workspace review plan":
            update(
                "plan",
                entries=[
                    {"content": "Inspect the workspace", "priority": "high", "status": "completed"},
                    {"content": "Review changed files", "priority": "high", "status": "in_progress"},
                    {"content": "Summarize findings", "priority": "medium", "status": "pending"},
                ],
            )
            update("usage_update", used=4096, size=32768)
            text("I inspected the workspace. Next I will review the changed files and summarize the findings.")
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if message in {"questions", "questions fallback"}:
            if message == "questions":
                update(
                    "tool_call",
                    toolCallId="question",
                    title="Choose a format",
                    name="mcp__harness-host__ask_user_question",
                )
            tool = mcp(
                "tools/call",
                {
                    "name": "ask_user_question",
                    "arguments": {
                        "questions": [
                            {
                                "header": "Format",
                                "question": "Which format?",
                                "multiSelect": False,
                                "options": [
                                    {"label": "JSON", "description": "Structured data"},
                                    {"label": "Text", "description": "Plain text"},
                                ],
                            }
                        ]
                    },
                },
            )
            assert not tool["isError"], tool
            if message == "questions":
                update("tool_call_update", toolCallId="question", status="completed")
            text(json.loads(tool["content"][0]["text"])["answers"]["Which format?"])
            send(id=ident, result={"stopReason": "end_turn"})
            continue
        if message == "wait":
            PENDING = ident
            send(
                id=90,
                method="session/request_permission",
                params={
                    "sessionId": SESSION,
                    "toolCall": {"toolCallId": "permission", "kind": "execute"},
                    "options": [{"name": "Allow", "optionId": "allow", "kind": "allow_once"}],
                },
            )
            continue
        if MODE == "ui" and message == "worker task":
            catalog = {entry["name"] for entry in mcp("tools/list")["tools"]}
            assert (
                "send_thread_message" in catalog and "create_worker" not in catalog and "post_to_inbox" not in catalog
            )
        if MODE == "ui" and message == "review callbacks":
            options = [{"name": "Allow", "optionId": "allow", "kind": "allow_once"}]
            update(
                "tool_call", toolCallId="review-execute", title="Test", kind="execute", rawInput={"command": "denied"}
            )
            outcome = session_call(
                "session/request_permission",
                toolCall={"toolCallId": "review-execute"},
                options=options,
            )
            assert outcome["outcome"]["outcome"] == "cancelled", outcome
            denied = callback("terminal/create", sessionId=SESSION, command="denied")
            assert denied["error"]["data"]["code"] == "acp_command_denied", denied
            terminal = session_call("terminal/create", command=sys.executable, args=["-c", "print('reviewed')"])[
                "terminalId"
            ]
            assert session_call("terminal/wait_for_exit", terminalId=terminal)["exitCode"] == 0
            assert "reviewed" in session_call("terminal/output", terminalId=terminal)["output"]
            session_call("terminal/release", terminalId=terminal)
        if message == "callbacks":
            path = str(Path.cwd() / "sample.txt")
            for line_ending in ("\n", "\r\n"):
                second_line = "twö 界"
                contents = line_ending.join(("one", second_line, "three", ""))
                session_call("fs/write_text_file", path=path, content=contents)
                assert session_call("fs/read_text_file", path=path, line=2, limit=1)["content"] == (
                    second_line + line_ending
                )
                assert session_call("fs/read_text_file", path=path)["content"] == contents
                # Send exact UTF-8 bytes so the byte-limit check does not depend on the child's text defaults.
                terminal_bytes = ("012345é界" + line_ending).encode()
                terminal = session_call(
                    "terminal/create",
                    command=sys.executable,
                    args=["-c", f"import sys; sys.stdout.buffer.write({terminal_bytes!r})"],
                    cwd=str(Path.cwd()),
                    outputByteLimit=5,
                )["terminalId"]
                assert session_call("terminal/wait_for_exit", terminalId=terminal)["exitCode"] == 0
                output = session_call("terminal/output", terminalId=terminal)
                assert output["output"] == "界" + line_ending and output["truncated"], output
                session_call("terminal/release", terminalId=terminal)
            denied = callback("terminal/create", sessionId=SESSION, command="denied")
            assert denied["error"] == {
                "code": -32600,
                "message": "The Host did not authorize this terminal command.",
                "data": {"code": "acp_command_denied"},
            }
        if MCP and MODE != "ui":
            assert {entry["name"] for entry in mcp("tools/list")["tools"]} == set(CATALOG)

            def call_tool(**meta):
                tool = mcp("tools/call", {"name": "identify", "arguments": {}}, **meta)
                text(tool["content"][0]["text"])

            for key, name in (
                ("one", "mcp__harness-host__identify"),
                ("exact", "identify"),
                ("two", "harness-host/identify"),
            ):
                update("tool_call", toolCallId=key, title="Identify", name=name, status="in_progress")
                call_tool(**({"toolCallId": "explicit"} if key == "two" and MODE == "remote" else {}))
                if key == "exact":
                    update("tool_call_update", toolCallId=key, status="completed")
            call_tool()
            for key in ("one", "two"):
                update("tool_call_update", toolCallId=key, status="completed")
        update("user_message_chunk", content={"type": "text", "text": "HIDDEN ECHO"})
        text("done:" + message)
        send(id=ident, result={"stopReason": "end_turn"})
    elif method == "_a13n/steer":
        assert PENDING is not None
        if "quiet-steer" in FLAGS:
            text("Answered before acknowledgement: " + params["text"])
            send(id=ident, result={"delivery": "accepted"})
            sleep(0.05)
            text("The steered request is complete.")
            settle_prompt("end_turn")
        elif "files" in sys.argv[2:]:
            assert file_content(params["text"]) == "steered line\n" * 80
            send(id=ident, result={"delivery": "accepted"})
            text("Steering file read")
            send(id=PENDING, result={"stopReason": "end_turn"})
            PENDING = None
        else:
            send(id=ident, result={"delivery": "accepted"})
    elif method == "session/cancel":
        if PENDING is not None and "ignore-steer-cancel" not in FLAGS:
            reason = next((arg.split("=", 1)[1] for arg in FLAGS if arg.startswith("steer-stop-reason=")), "cancelled")
            settle_prompt(reason)
    elif method is None and ident == 90:
        if PENDING is not None and frame["result"]["outcome"]["outcome"] == "selected":
            text("allowed")
            send(id=PENDING, result={"stopReason": "end_turn"})
            PENDING = None
    else:
        raise AssertionError(frame)

close_terminal()
