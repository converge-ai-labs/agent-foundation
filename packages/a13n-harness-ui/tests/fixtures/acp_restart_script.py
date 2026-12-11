"""Scripted ACP frames for restart handoff tests."""

import asyncio
from typing import Any


class RestartJournal:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []
        self.prompts = 0
        self.changed = asyncio.Event()

    def record(self, method: str, params: dict[str, Any]) -> None:
        self.frames.append({"method": method, "params": params})
        self.changed.set()

    def protocol(self, method: str | None = None) -> list[dict[str, Any]]:
        return [frame for frame in self.frames if method is None or frame["method"] == method]

    async def wait_for_prompt(self, number: int = 1) -> None:
        async with asyncio.timeout(10):
            while self.prompts < number:
                self.changed.clear()
                await self.changed.wait()


def restart_peer(journal: RestartJournal, transport: str, behavior: str):
    pending = None
    session_id = "restart-fixture"
    mode = {
        "id": "mode",
        "type": "select",
        "name": "Mode",
        "category": "mode",
        "currentValue": "plan",
        "options": [{"value": "chat", "name": "Chat"}, {"value": "plan", "name": "Plan"}],
    }

    opening_options = [mode]
    if behavior == "model-missing":
        opening_options.append(
            {
                "id": "model",
                "type": "select",
                "name": "Model",
                "category": "model",
                "currentValue": "fixture-model",
                "options": [{"value": "fixture-model", "name": "Fixture Model"}],
            }
        )

    def handle(message: dict[str, Any]) -> list[dict[str, Any]]:
        nonlocal pending
        replies = []

        def send(**message):
            replies.append({"jsonrpc": "2.0", **message})

        def reply_text(text):
            send(
                method="session/update",
                params={
                    "sessionId": session_id,
                    "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}},
                },
            )

        method, params, request_id = message["method"], message.get("params", {}), message.get("id")
        journal.record(method, params)
        if method == "initialize":
            capabilities = {"loadSession": transport == "load"}
            if transport == "resume":
                capabilities["sessionCapabilities"] = {"resume": {}}
            send(id=request_id, result={"protocolVersion": 1, "agentCapabilities": capabilities})
        elif method == "session/new":
            send(id=request_id, result={"sessionId": session_id, "configOptions": opening_options})
        elif method in {"session/resume", "session/load"}:
            assert params["sessionId"] == session_id
            if behavior == "resume-error":
                send(id=request_id, error={"code": -32603, "message": "Test peer cannot reopen session"})
            else:
                reopened = {**mode, "currentValue": "chat"}
                if behavior == "options-error":
                    reopened["options"] = [mode["options"][0]]
                send(id=request_id, result={"configOptions": [reopened]})
        elif method == "session/set_config_option":
            assert params["configId"] == "mode" and params["value"] == "plan"
            send(id=request_id, result={"configOptions": [mode]})
        elif method == "session/prompt":
            journal.prompts += 1
            if (behavior == "chained" and journal.prompts <= 2) or (
                journal.prompts == 1 and behavior not in {"goal-boundary", "early"}
            ):
                pending = request_id
                if behavior == "goal-compaction":
                    send(
                        method="session/update",
                        params={
                            "sessionId": session_id,
                            "update": {
                                "sessionUpdate": "compaction_update",
                                "compactionId": "test",
                                "status": "completed",
                            },
                        },
                    )
                reply_text(f"Partial reply {journal.prompts}.")
                send(
                    method="session/update",
                    params={
                        "sessionId": session_id,
                        "update": {"sessionUpdate": "usage_update", "used": 34, "size": 100},
                    },
                )
            else:
                reply_text(
                    "ACP finished.\n[GOAL_COMPLETE]"
                    if behavior.startswith("goal-") and journal.prompts > 1
                    else "ACP finished."
                )
                send(id=request_id, result={"stopReason": "end_turn"})
        elif method == "session/cancel" and pending is not None:
            reason = "cancelled"
            if behavior == "natural":
                reply_text(" Finished before shutdown.")
                reason = "end_turn"
            send(
                id=pending,
                result={"stopReason": reason, "usage": {"inputTokens": 11, "outputTokens": 7, "totalTokens": 18}},
            )
            pending = None
        elif request_id is not None:
            send(id=request_id, error={"code": -32601, "message": "Unimplemented fixture method"})
        return replies

    return handle
