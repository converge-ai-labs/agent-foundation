"""First-prompt ACP peer with explicitly released late model metadata."""

from typing import Any


def update(session_update: str, **fields: Any) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {"sessionId": "model-session", "update": {"sessionUpdate": session_update, **fields}},
    }


def model_peer(mode: str):
    model_option = {
        "id": "provider-model" if mode == "delayed" else "model",
        "name": "Model",
        "type": "select",
        "currentValue": "" if mode == "unselected" else "fixture-model",
        "options": [{"value": "fixture-model", "name": "Fixture Model"}],
    }
    if mode == "delayed":
        model_option["category"] = "model"

    def handle(request: dict[str, Any]) -> list[dict[str, Any]]:
        replies: list[dict[str, Any]] = []
        method = request["method"]
        if "id" not in request:
            return []
        if method == "initialize":
            result = {"protocolVersion": 1, "agentCapabilities": {"sessionCapabilities": {"systemPrompt": {}}}}
        elif method == "session/new":
            result = {"sessionId": "model-session"}
            if mode == "legacy":
                result["models"] = {
                    "currentModelId": "fixture-model",
                    "availableModels": [{"modelId": "fixture-model", "name": "Fixture Model"}],
                }
            elif mode in {"standard", "unselected"}:
                result["configOptions"] = [model_option]
        elif method == "session/prompt":
            text = "\n".join(block["text"] for block in request["params"]["prompt"] if block["type"] == "text")
            replies.append(update("agent_message_chunk", content={"type": "text", "text": text}))
            result = {"stopReason": "end_turn"}
        else:
            raise AssertionError(method)
        return [*replies, {"jsonrpc": "2.0", "id": request["id"], "result": result}]

    return handle, update("config_option_update", configOptions=[model_option])
