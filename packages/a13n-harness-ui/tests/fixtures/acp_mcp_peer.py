"""ACP peer that discovers harness-host tools only on session setup."""

import json
import os
import sys
from urllib.request import Request, urlopen


def send(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def mcp(server, method, **params):
    request = Request(
        server["url"],
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        headers={"Content-Type": "application/json", **{item["name"]: item["value"] for item in server["headers"]}},
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)["result"]


def main():
    for line in sys.stdin:
        frame = json.loads(line)
        if "id" not in frame:
            continue
        method, params = frame["method"], frame["params"]
        if method == "initialize":
            result = {
                "protocolVersion": 1,
                "agentCapabilities": {"mcpCapabilities": {"http": True}, "sessionCapabilities": {"resume": {}}},
            }
        elif method in {"session/new", "session/resume"}:
            setup_method = method
            session = params.get("sessionId", "fixture-session")
            (server,) = params["mcpServers"]
            assert server["name"] == "harness-host"
            mcp(server, "initialize", protocolVersion="2025-11-25")
            tools = sorted(tool["name"] for tool in mcp(server, "tools/list")["tools"])
            result = {"sessionId": session} if method == "session/new" else {}
        elif method == "session/prompt":
            assert params["sessionId"] == session
            payload = {"setup": setup_method, "session": session, "tools": tools, "peer_pid": os.getpid()}
            for block in params["prompt"]:
                for line in block.get("text", "").splitlines():
                    if (name := line.strip()) in tools:
                        payload["tool_result"] = mcp(server, "tools/call", name=name, arguments={})
            send(
                method="session/update",
                params={
                    "sessionId": session,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": json.dumps(payload)},
                    },
                },
            )
            result = {"stopReason": "end_turn"}
        else:
            raise AssertionError(method)
        send(id=frame["id"], result=result)


if __name__ == "__main__":
    main()
