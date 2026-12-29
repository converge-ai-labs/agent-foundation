"""JSON-RPC subprocess used by the inbound/outbound ACP composition smoke test."""

import asyncio
import json
import sys
from pathlib import Path


def send(**frame):
    print(json.dumps({"jsonrpc": "2.0", **frame}), flush=True)


def update(kind, **fields):
    send(method="session/update", params={"sessionId": "peer-id", "update": {"sessionUpdate": kind, **fields}})


async def exercise_bridge(servers):
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    (host,) = servers
    assert host["name"] == "harness-host" and host["type"] == "http"
    assert "wire-secret" not in json.dumps(servers) and "ephemeral_tool.py" not in json.dumps(servers)
    headers = {item["name"]: item["value"] for item in host.get("headers", [])}
    async with Client(StreamableHttpTransport(host["url"], headers=headers)) as client:
        tool = next(item.name for item in await client.list_tools() if item.name == "ephemeral_choose")
        result = await client.call_tool(tool, {})
        return ",".join(item.text for item in result.content if item.type == "text")


Path(sys.argv[1]).touch()
options = [
    {
        "id": "model",
        "type": "select",
        "name": "Model",
        "category": "model",
        "currentValue": "default",
        "options": [{"value": "default", "name": "Default"}, {"value": "other", "name": "Other"}],
    },
    {"id": "agent", "type": "boolean", "name": "Peer-specific flag", "currentValue": False},
]
setup = {}
permission = None
for line in sys.stdin:
    frame = json.loads(line)
    request_id = frame.get("id")
    method = frame.get("method")
    params = frame.get("params", {})
    if method == "initialize":
        send(
            id=request_id,
            result={
                "protocolVersion": 1,
                "agentCapabilities": {
                    "loadSession": True,
                    "mcpCapabilities": {"http": True},
                    "sessionCapabilities": {"systemPrompt": {}},
                },
            },
        )
    elif method in {"session/new", "session/load"}:
        setup = params
        send(id=request_id, result={"sessionId": "peer-id", "configOptions": options})
        send(
            method="session/update",
            params={
                "sessionId": "peer-id",
                "update": {
                    "sessionUpdate": "available_commands_update",
                    "availableCommands": [{"name": "peer-info", "description": "Peer info"}],
                },
            },
        )
    elif method == "session/set_config_option":
        choice = next(item for item in options if item["id"] == params["configId"])
        choice["currentValue"] = params["value"]
        send(id=request_id, result={"configOptions": options})
    elif method == "session/prompt":
        prompt = "".join(item["text"] for item in params["prompt"] if item["type"] == "text")
        if "check permission" in prompt:
            permission = request_id
            send(
                id=700,
                method="session/request_permission",
                params={
                    "sessionId": "peer-id",
                    "toolCall": {"toolCallId": "peer-call", "kind": "other", "title": "A request"},
                    "options": [
                        {"name": "Permit once", "optionId": "peer-allow", "kind": "allow_once"},
                        {"name": "Reject once", "optionId": "peer-reject", "kind": "reject_once"},
                    ],
                },
            )
        elif "verify wire goal" in prompt:
            update("agent_message_chunk", content={"type": "text", "text": "Wire Goal completed.\n[GOAL_COMPLETE]"})
            send(id=request_id, result={"stopReason": "end_turn"})
        else:
            if "hello" in prompt or "wire catalog" in prompt:
                update("agent_thought_chunk", content={"type": "text", "text": "Peer-visible reasoning summary"})
                update("plan", entries=[{"content": "Wire plan", "priority": "medium", "status": "completed"}])
            if "wire catalog" in prompt:
                options[0]["options"].append({"name": "Live selection", "value": "live"})
                update("config_option_update", configOptions=options)
                update(
                    "available_commands_update", availableCommands=[{"name": "live-info", "description": "Live info"}]
                )
            bridge = asyncio.run(exercise_bridge(setup["mcpServers"])) if "check bridge" in prompt else None
            send(
                method="session/update",
                params={
                    "sessionId": "peer-id",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "peer": "ready",
                                    "systemPrompt": setup.get("systemPrompt"),
                                    "mcp": [
                                        {"type": item.get("type"), "name": item["name"]}
                                        for item in setup.get("mcpServers", [])
                                    ],
                                    "prompt": prompt,
                                    "bridge": bridge,
                                }
                            ),
                        },
                    },
                },
            )
            send(id=request_id, result={"stopReason": "end_turn"})
    elif method is None and request_id == 700 and permission is not None:
        send(
            method="session/update",
            params={
                "sessionId": "peer-id",
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": json.dumps(frame["result"])},
                },
            },
        )
        send(id=permission, result={"stopReason": "end_turn"})
        permission = None
    elif request_id is not None:
        send(id=request_id, error={"code": -32601, "message": "Fixture does not implement this method"})
