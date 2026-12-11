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
        "currentValue": "" if mode in {"unselected", "empty-model"} else "fixture-model",
        "options": [] if mode == "empty-model" else [{"value": "fixture-model", "name": "Fixture Model"}],
    }
    if mode == "delayed":
        model_option["category"] = "model"
    mode_option = {
        "id": "mode",
        "name": "Mode",
        "type": "select",
        "currentValue": "default",
        "options": [{"value": "default", "name": "Default"}],
    }

    def handle(request: dict[str, Any]) -> list[dict[str, Any]]:
        replies: list[dict[str, Any]] = []
        result: dict[str, Any]
        method = request["method"]
        if "id" not in request:
            return []
        if method == "initialize":
            result = {
                "protocolVersion": 1,
                "agentCapabilities": {"sessionCapabilities": {"systemPrompt": {}, "resume": {}}},
            }
        elif method in {"session/new", "session/resume"}:
            result = {"sessionId": "model-session"}
            if method == "session/resume":
                result = {}
            if mode == "legacy":
                result["models"] = {
                    "currentModelId": "fixture-model",
                    "availableModels": [{"modelId": "fixture-model", "name": "Fixture Model"}],
                }
            elif mode in {"standard", "unselected", "empty-model"}:
                result["configOptions"] = [model_option, mode_option]
            else:
                result["configOptions"] = [mode_option]
        elif method == "session/set_config_option":
            option = model_option if request["params"]["configId"] == "model" else mode_option
            option["currentValue"] = request["params"]["value"]
            result = {"configOptions": [model_option, mode_option]}
        elif method == "session/prompt":
            text = "\n".join(block["text"] for block in request["params"]["prompt"] if block["type"] == "text")
            replies.append(update("agent_message_chunk", content={"type": "text", "text": text}))
            result = {"stopReason": "end_turn"}
        else:
            raise AssertionError(method)
        return [*replies, {"jsonrpc": "2.0", "id": request["id"], "result": result}]

    return handle, update("config_option_update", configOptions=[model_option])
