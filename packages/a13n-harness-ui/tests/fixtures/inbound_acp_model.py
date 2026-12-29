"""Deterministic provider fixture for the consolidated real ACP stdio scenarios."""

import asyncio
import json
import os
from pathlib import Path

from acp_test_support import stream
from pydantic_ai.messages import BinaryContent, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel


async def scripted(model, messages, info):
    user = [part.content for message in messages for part in message.parts if isinstance(part, UserPromptPart)]
    latest = str(user[-1]) if user else ""
    history = "\n".join(map(str, user))
    tools = {tool.name for tool in info.function_tools}
    if "quick side question" in latest:
        yield (
            "multiline side question retained" if "quick side question\n  keep  this" in latest else "side text changed"
        )
        return
    if "ask the wire question" in history and "continue the wire question" not in history:
        properties = {
            "questions": [
                {
                    "question": "Which option?",
                    "header": "Option",
                    "options": [
                        {"label": "First", "description": "First option"},
                        {"label": "Second", "description": "Second option"},
                    ],
                }
            ]
        }
        if not any(
            isinstance(part, ToolReturnPart) and part.tool_call_id == "ask-1"
            for message in messages
            for part in message.parts
        ):
            tool_name = next(tool.name for tool in info.function_tools if tool.name.startswith("ask_user_question"))
            yield {0: DeltaToolCall(name=tool_name, tool_call_id="ask-1", json_args=json.dumps(properties))}
            return
        yield "answer recorded" if "Second" in str(messages[-1]) else "question pending"
        return
    if "continue the wire question" in history:
        yield "next turn accepted answer" if "Second" in history else "answer missing"
        return
    if "wait here" in history:
        selected = history.count("<skill-selection")
        if "steer now" not in history:
            yield "waiting with skill" if selected == 1 else "waiting without skill"
            await asyncio.Event().wait()
        media = [
            part for prompt in user if not isinstance(prompt, str) for part in prompt if isinstance(part, BinaryContent)
        ]
        yield (
            "steered with image and skill"
            if selected == 2 and any(part.media_type == "image/png" for part in media)
            else "steering context missing"
        )
        return
    if "delegate" not in tools and Path("model-requests").exists():
        async with asyncio.timeout(20):
            while not Path("release-background").exists():
                await asyncio.sleep(0.05)
        yield "child work is done"
        return
    if "start background" in history:
        with Path("model-requests").open("a", encoding="utf-8") as requests:
            requests.write("request\n")
        if "follow up" in history:
            yield f"follow-up shell={history.count('Tool notification · shell_exec')} child={history.count('Subagent result · explorer')}"
            return
        calls = {
            part.tool_call_id for message in messages for part in message.parts if isinstance(part, ToolReturnPart)
        }
        if "shell-bg" not in calls and "child-bg" not in calls:
            command = (
                "while (!(Test-Path release-background)) { Start-Sleep -Milliseconds 50 }; Write-Output 'background command finished'"
                if os.name == "nt"
                else "while [ ! -f release-background ]; do sleep 0.05; done; printf 'background command finished'"
            )
            yield {
                0: DeltaToolCall(
                    name="shell_exec",
                    tool_call_id="shell-bg",
                    json_args=json.dumps({"command": command, "execution_timeout_seconds": 25}),
                ),
                1: DeltaToolCall(
                    name="delegate",
                    tool_call_id="child-bg",
                    json_args=json.dumps({"subagent_name": "explorer", "prompt": "run detached"}),
                ),
            }
            return
        yield "both started"
        return
    async for delta in stream(model, messages, info, workspace=Path.cwd()):
        yield delta


def create_model(name, **kwargs):
    async def respond(messages, info):
        async for delta in scripted(name, messages, info):
            yield delta

    return FunctionModel(stream_function=respond, profile={"supports_thinking": True})
