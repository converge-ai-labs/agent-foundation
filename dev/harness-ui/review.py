"""Disposable, scripted WebUI for hands-on design review. No external models."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import signal
import socket
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Literal

import a13n_harness_ui.app as app_module
import httpx2
import uvicorn
import yaml
from a13n_harness.content import project_input_content, request_input_content
from a13n_harness.execution_identity import format_execution_header
from a13n_harness.tool_execution import ExternalExecutionState
from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
from a13n_harness_ui import model_catalog
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.background_input import TOOL_COMPLETION_SOURCE
from a13n_harness_ui.composition.reconstruction import AgentReconstructor
from a13n_harness_ui.connector_models import ConnectorConfiguration
from a13n_harness_ui.connectors.models import SetupOffer
from a13n_harness_ui.dictation import DictationResult
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.surfaces import NewThreadDefaults, SkillReference, ToolExecutionResponse
from a13n_harness_ui.webui import create_webui
from pydantic_ai import RunContext
from pydantic_ai.capabilities import Capability
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

ROOT = Path(__file__).resolve().parents[2]
HOST = "127.0.0.1"
API_KEY = "test-only-key"
VITE_URL = re.compile(r"Local:\s+(http://127\.0\.0\.1:\d+)/")
Seed = Literal["all", "minimal"]

ANSWER = r"""The checkout flow has a small but important gap: a slow request can submit the same order twice.

### Checkout status

- **提交状态：**请求处理中时禁用提交按钮；
- **重试策略：**沿用同一订单标识再次提交。

**支付失败后应保留表单内容。**用户可以检查信息后重试，避免重复填写。

### What I found

The form validates the address correctly, but the **Place order** button stays enabled while payment is pending. A second click creates another request with a new identifier.

### A focused fix

1. Disable submission while a request is in flight.
2. Reuse the same idempotency key when retrying that order.
3. Keep the form values if the payment service is unavailable.

```typescript
async function placeOrder(order: Order) {
  if (pending) return;
  setPending(true);
  try {
    await checkout.submit(order, { idempotencyKey: order.id });
  } finally {
    setPending(false);
  }
}
```

| Scenario | Expected behavior | Result |
| :--- | :--- | :--- |
| Double click | One order created | Passed |
| Slow response | Clear pending feedback | Passed |
| Network failure | Form retained for retry | Passed |

### Reliability model

With independent request failure probability $p$, one explicit retry succeeds with probability $1 - p^2$.

$$
\Pr(\text{success within } n \text{ attempts}) = \sum_{k=1}^{n} (1-p)p^{k-1} = 1-p^n
$$

### Adoption and revenue

For business volume \(N\), adoption share \(a\), and spend per transaction \(b\):

\[
R = N \times a \times b
\]

### Formula layout

Fractions and tall matrices stay fully visible without a nested vertical scrollbar:

$$
h = \sqrt{\frac{1}{2}} = \frac{1}{\sqrt{2}}, \qquad
A = \begin{pmatrix}
\frac{1}{2} & \sqrt{2} \\
\frac{3}{4} & \sqrt{\frac{5}{6}} \\
\frac{7}{8} & \sqrt{\frac{9}{10}}
\end{pmatrix}
$$

This long formula scrolls horizontally on narrow screens:

$$
f(x_1,\ldots,x_{12}) = x_1+x_2+x_3+x_4+x_5+x_6+x_7+x_8+x_9+x_{10}+x_{11}+x_{12}
$$

The changes are ready to review. I would keep the retry behavior explicit so a failed payment never looks like a successful order.
"""  # noqa: RUF001 - Fullwidth punctuation exercises CJK emphasis boundaries.


# Scripted post_to_inbox calls: key -> (kind, title, message, lead, closing).
INBOX_POSTS = {
    "checkout": (
        "result",
        "Checkout retry fix is ready for review",
        "The duplicate-submit bug is fixed on branch `fix/checkout-retry`.\n\n"
        "- **Place order** is disabled while payment is pending.\n"
        "- Retries reuse the original order ID, so the provider deduplicates them.\n"
        "- Form input stays after a failed payment.\n\n"
        "Checks: `pnpm test checkout`, 3 passed.",
        "The fix and its checks are done. I'm sending the result to your Inbox.\n\n",
        "The fix is ready. The summary is in your Inbox; the diff is above.",
    ),
    "timeout": (
        "needs_human",
        "Choose the payment provider timeout",
        "I need one decision before I continue the retry work.\n\n"
        "| Option | Timeout | Effect |\n| :--- | :--- | :--- |\n"
        "| A | 8 s | Faster feedback; about 2% of slow payments show a retry prompt |\n"
        "| B | 15 s | Fewer retry prompts; customers wait longer on a stuck request |\n\n"
        "Reply in the chat with **A** or **B**.",
        "I measured both timeouts. One choice is yours, so I'm asking through your Inbox.\n\n",
        "Which timeout do you want: **A (8 s)** or **B (15 s)**? I'll wait for your answer here.",
    ),
    "migration": (
        "milestone",
        "订单历史迁移：已完成 3/5 张表",  # noqa: RUF001
        "`orders`、`order_items` 和 `payments` 已迁移，行数校验通过。\n\n"  # noqa: RUF001
        "剩余 `refunds` 和 `shipments`，预计还需约 40 分钟。迁移期间旧接口保持只读，可以正常查询。",  # noqa: RUF001
        "前三张表已迁移完成，我把这个阶段进展发到你的收件箱。\n\n",  # noqa: RUF001
        "继续迁移剩余两张表。",
    ),
    "notes": (
        "result",
        "0.35 版本发布说明草稿已完成",
        "草稿已写入 `docs/release-notes/0.35.md`：\n\n"  # noqa: RUF001
        "1. 结账重试不再产生重复订单\n2. 支付失败后保留表单内容\n3. 慢速网络下显示支付进度",
        "发布说明已经写好，我把结果发到你的收件箱。\n\n",  # noqa: RUF001
        "草稿已完成，全文见 `docs/release-notes/0.35.md`。",  # noqa: RUF001
    ),
    "audit-keyboard": (
        "milestone",
        "Accessibility audit: keyboard pass complete",
        "Every checkout step works with the keyboard alone. Focus now returns to the first invalid field after an "
        "error. Screen-reader checks are next.",
        "The keyboard pass is complete. I'm posting this milestone to your Inbox.\n\n",
        "Keyboard checks are done; I'll start the screen-reader pass next.",
    ),
    "audit-done": (
        "result",
        "Accessibility audit finished: 4 issues, 2 fixed",
        "The checkout accessibility audit is complete.\n\n"
        "**Fixed**\n\n"
        "1. The payment error was not announced. It now uses a polite live region.\n"
        "2. The promo-code field had no label. It now has a visible label and an accessible name.\n\n"
        "**Open (needs design input)**\n\n"
        "3. The order summary toggle has a 3.1:1 contrast ratio; WCAG AA needs 4.5:1 for its text.\n"
        "4. The delivery-date picker traps focus in Safari when it opens from the keyboard.\n\n"
        "All fixes have regression tests. The open issues have tickets with reproduction steps and screenshots.",
        "The audit is finished. I'm sending the final result to your Inbox.\n\n",
        "The audit is complete. Two issues are fixed and two need design input; details are in your Inbox.",
    ),
    "bot-digest": (
        "result",
        "今日摘要：2 项完成，1 项等你决定",  # noqa: RUF001
        "- 结账重试修复已可评审（Atlas storefront）\n"  # noqa: RUF001
        "- 0.35 发布说明草稿已完成\n"
        "- 支付超时方案等待你选择\n\n"
        "其余工作仍在进行，没有新的失败。",  # noqa: RUF001
        "我汇总了今天的工作，发到你的收件箱。\n\n",  # noqa: RUF001
        "今日摘要已发到收件箱。",
    ),
}


def seed_workspace(workspace: Path) -> None:
    """Create a fictional repository with readable files and reviewable changes."""
    workspace.mkdir(exist_ok=True)
    files = {
        "README.md": "# Atlas\n\nA fictional storefront for interface review.\n",
        "checkout.ts": "export async function placeOrder(order) {\n  await checkout.submit(order);\n}\n",
        "docs/release-notes.md": "# Release notes\n\nCheckout reliability improvements.\n",
        "src/components/checkout/validation.ts": "export const validAddress = (address: string) => address.trim().length > 0;\n",
    }
    for name, content in files.items():
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    environment = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Design review",
        "GIT_AUTHOR_EMAIL": "review@example.invalid",
        "GIT_COMMITTER_NAME": "Design review",
        "GIT_COMMITTER_EMAIL": "review@example.invalid",
    }
    for args in (
        ["init", "-q"],
        ["add", "."],
        ["-c", "commit.gpgsign=false", "commit", "-qm", "Seed fictional storefront"],
    ):
        subprocess.run(["git", *args], cwd=workspace, env=environment, check=True)
    (workspace / "checkout.ts").write_text(
        "let pending = false;\n\nexport async function placeOrder(order) {\n"
        "  if (pending) return;\n  pending = true;\n  try {\n"
        "    await checkout.submit(order, { idempotencyKey: order.id });\n"
        "  } finally {\n    pending = false;\n  }\n}\n"
    )
    (workspace / "docs/release-notes.md").write_text(
        "# Release notes\n\n## Checkout\n\n- Ignore duplicate submissions.\n- Keep the form after a network error.\n"
    )
    (workspace / "src/components/checkout/retry-policy-with-a-deliberately-long-file-name.ts").write_text(
        "export const retryPolicy = { maxAttempts: 3, preserveInput: true };\n"
    )


def configuration(root: Path, *, seed: Seed = "all") -> Path:
    workspace = root / "workspace"
    seed_workspace(workspace)
    for source, name, description in (
        (root, "codex-delegate", "Hand off a focused coding task and review the result."),
        (root, "design-review", "Review a screen for hierarchy, spacing, and interaction details."),
        (root, "release-notes", "Turn merged changes into concise release notes."),
        (workspace, "checkout-audit", "Review the checkout flow for duplicate submissions."),
        (workspace, "test-plan", "Build a focused set of tests for a proposed change."),
    ):
        skill = source / ".agents/skills" / name / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n{description}\n")
    docs = {
        "a13n-harness-ui.yaml": {
            "schema_version": "1",
            "defaults": {"agent": "agent-review"},
            "dictation": {"backend": "codex", "model": "model-review", "codex": {"group": "codex-review"}},
            "browser": {"mode": "disabled"},
            "subagents": {
                "dynamic": {"enabled": True, "allowed_models": ["model-review"], "default_model": "model-review"}
            },
            "tools": {
                "ask_user_question_mode": "sync",
                "execution": {"mode": "inline", "foreground_wait_seconds": 0.1},
            },
            "memory": {"auto_organize": {"enabled": False}},
            "webui": {
                "bot": {
                    # Scripted view/shell_exec tools replace Bot's native workspace tools.
                    "enabled": seed == "all",
                    "files_enabled": False,
                    "shell_enabled": False,
                    "computer_enabled": False,
                    "heartbeat_enabled": False,
                    "connector_interval_seconds": 86400,
                }
            },
        },
        "subscription_groups/review.yaml": {
            "schema_version": "1",
            "kind": "subscription_group",
            "id": "codex-review",
            "name": "Codex · Design review",
            "provider": "codex",
            "accounts": [],
        },
        "models/review.yaml": {
            "schema_version": "1",
            "kind": "model",
            "id": "model-review",
            "name": "GPT-5",
            "route": "openai-responses:gpt-5",
            "model_characteristics": {"capabilities": ["audio_understanding"]},
            "model_configuration": {"base_url": "https://api.openai.com/v1"},
            "authentication": {"kind": "api_key", "env": "REVIEW_MODEL_KEY"},
        },
        "agents/review.yaml": {
            "schema_version": "1",
            "kind": "agent",
            "id": "agent-review",
            "name": "Builder",
            "capabilities": [{"capability": "skills"}],
            "model": "model-review",
        },
        "mcp/tinyfish.yaml": {
            "schema_version": "2",
            "kind": "mcp_server",
            "id": "mcp-tinyfish",
            "name": "TinyFish",
            "tools": ["search", "fetch_content"],
            "transport": {
                "command": sys.executable,
                "arguments": [str(Path(__file__).with_name("review_mcp.py").resolve())],
            },
        },
        "agents/research.yaml": {
            "schema_version": "1",
            "kind": "agent",
            "id": "agent-research",
            "name": "Research assistant",
            "model": "model-review",
            "mcp_servers": ["mcp-tinyfish"],
            "instructions": "Search the web and compare sources before presenting your findings.",
            "tool_search": {
                "groups": {
                    "web": {"description": "Search the web and fetch page content.", "mcp_servers": ["mcp-tinyfish"]}
                }
            },
        },
        "projects/atlas.yaml": {
            "schema_version": "1",
            "kind": "project",
            "id": "project-atlas",
            "name": "Atlas storefront",
            "roots": [{"path": str(workspace)}],
        },
        "projects/research.yaml": {
            "schema_version": "1",
            "kind": "project",
            "id": "project-research",
            "name": "Research notebook",
            "roots": [{"path": str(workspace)}],
        },
    }
    for name, value in docs.items():
        path = root / "config" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(value))
    if seed == "all":
        seed_memory(root / "config")
    return root / "config/a13n-harness-ui.yaml"


def seed_memory(configuration_root: Path) -> None:
    """Populate fictional read-only browsing examples without invoking a model."""
    files = {
        "global/MEMORY.md": "# Working preferences\n\nKeep summaries concise, explain important tradeoffs, and include the checks that were run.\n\n## Communication\n\nUse plain language. Put the result first and keep supporting detail close to the relevant decision.\n",
        "projects/project-atlas/MEMORY.md": "# Atlas storefront\n\nAtlas is a fictional storefront used for interface review.\n\n## Project conventions\n\n- Keep checkout retries explicit and preserve the form after a failed request.\n- Reuse the order identifier as the idempotency key.\n- Run focused checks before changing the payment flow.\n\n## More detail\n\nCheckout decisions are recorded in `checkout.md`.\n",
        "projects/project-atlas/checkout.md": "# Checkout decisions\n\n## Submission and retries\n\nDisable submission while a request is in flight. Retrying a failed order should reuse its identifier so the payment provider can reject duplicates.\n\n## Failure feedback\n\nKeep the original address and payment choices visible. Explain what failed and provide a clear retry action.\n\n## Review checklist\n\n1. Double-click creates one order.\n2. A slow response keeps the pending state visible.\n3. A network failure preserves the form.\n",
    }
    for name, text in files.items():
        target = configuration_root / "memory" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


async def model(messages, info) -> AsyncIterator[str | dict[int, DeltaToolCall] | dict[int, DeltaThinkingPart]]:
    last_input = max(
        (
            i
            for i, message in enumerate(messages)
            if isinstance(message, ModelRequest)
            and any(isinstance(part, UserPromptPart) for part in message.parts)
            and not any(isinstance(part, ToolReturnPart) for part in message.parts)
        ),
        default=0,
    )
    if messages and isinstance(request := messages[last_input], ModelRequest):
        inputs = request_input_content(request)
        if inputs and all(item.metadata.source_id == TOOL_COMPLETION_SOURCE for item in inputs):
            yield "The background tool result is available in Background work."
            return
    authored = [
        text
        for message in messages
        if isinstance(message, ModelRequest)
        for item in request_input_content(message)
        if item.metadata.display
        and (item.metadata.model_extra or {}).get("a13n.steering-source") in (None, "parent_agent")
        if (part := project_input_content(item)) and isinstance(text := part[0], str)
    ]
    separator = "："  # noqa: RUF001 -- Chinese review conversation.
    if any("$codex-delegate" in text for text in authored):
        yield "The checkout form keeps the first request pending. A second click should reuse the same order identifier."
        return
    if any("店名" + separator in text for text in authored):
        if "慢速" in authored[-1]:
            yield "正在整理当前方案…\n\n"
            await asyncio.sleep(12)
        choices = {}
        for text in authored:
            label, _, value = text.partition(separator)
            if label in {"店名", "主色", "标语"} and value.strip():
                choices[label] = value.strip()
        yield (
            "目前确定的方案是" + separator + "、".join(f"{label}「{value}」" for label, value in choices.items()) + "。"
        )
        return
    role = " ".join(authored).partition("Fixture role: ")[2].split(".")[0]
    if role:
        prompt = role
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if "failed" in prompt:
            yield "The migration check found an incompatible constraint."
            raise UsageLimitExceeded("Scripted review failed: constraint mismatch in the migration plan.")
        if "running" not in prompt:
            yield "The focused check is complete. The existing idempotency key handles repeated requests safely."
            return
        if "message" in prompt and not returns:
            yield {
                0: DeltaToolCall(
                    name="send_parent_message",
                    json_args=json.dumps(
                        {
                            "message": "The duplicate-submit guard is in place. I am checking the slow-response cases next."
                        }
                    ),
                )
            }
            return
        if any(part.tool_name == "review_pause" for part in returns):
            yield "The checkout review has ended."
            return
        yield "Checking the checkout edge cases and collecting the results.\n\n"
        yield {0: DeltaToolCall(name="review_pause", json_args='{"until_preview_closes":true}')}
        return
    if authored and authored[-1] == "Summarize the background review handoff.":
        start = max(
            index
            for index, message in enumerate(messages)
            if isinstance(message, ModelRequest)
            and any(
                item.metadata.display and (projected := project_input_content(item)) and projected[0] == authored[-1]
                for item in request_input_content(message)
            )
        )
        returns = [
            part
            for message in messages[start:]
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not any(part.tool_name == "shell_exec" for part in returns):
            yield {
                0: DeltaToolCall(
                    name="shell_exec",
                    json_args=json.dumps({"command": "pnpm --filter atlas-storefront test checkout --reporter=dot"}),
                )
            }
            return
        if not any(part.tool_name == "review_pause" for part in returns):
            yield {0: DeltaToolCall(name="review_pause", json_args="{}")}
            return
        yield "The focused checks passed. The two specialists and the watch command are still running; their records remain available in Background work."
        return
    if authored and "Review checkout reliability with the specialist team" in authored[0]:
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        spawns = [part for part in returns if part.tool_name == "spawn_subagent"]
        if len(spawns) < 24:
            index = len(spawns)
            name = (
                [
                    "Checkout safety reviewer",
                    "Release checklist",
                    "Accessibility and keyboard navigation specialist",
                    "Slow-response and retry investigator",
                ][index]
                if index < 4
                else "Migration compatibility auditor"
                if index == 23
                else f"Completed check {index - 3:02d}"
            )
            state = (
                "running-message"
                if index == 2
                else "running-steer"
                if index == 3
                else "failed"
                if index == 23
                else "succeeded"
            )
            yield {
                0: DeltaToolCall(
                    name="spawn_subagent",
                    json_args=json.dumps(
                        {
                            "name": name,
                            "thinking": "high",
                            "prompt": f"Fixture role: {state}. "
                            + (
                                [
                                    "Check that repeated clicks reuse the order identifier and create only one order.",
                                    "Summarize the release checklist for checkout retry behavior.",
                                    "Review keyboard-only checkout, field focus after errors, and screen-reader feedback.",
                                    "Test delayed provider acknowledgements without losing the customer's address or cart.",
                                ][index]
                                if index < 4
                                else "Audit the migration constraints that protect order idempotency."
                                if index == 23
                                else f"Verify checkout edge case {index - 3}: preserve the cart and prevent duplicate requests."
                            ),
                        }
                    ),
                )
            }
            return
        if not any(part.tool_name == "steer_subagent" for part in returns):
            receipt = spawns[3].content
            if isinstance(receipt, str):
                receipt = json.loads(receipt)
            if not isinstance(receipt, dict):
                raise RuntimeError("The scripted child did not return an execution receipt")
            yield {
                0: DeltaToolCall(
                    name="steer_subagent",
                    json_args=json.dumps(
                        {
                            "execution_id": receipt["execution_id"],
                            "message": "Prioritize slow provider acknowledgement and preserve the original order identifier.",
                        }
                    ),
                )
            }
            return
        if not any(part.tool_name == "shell_start" for part in returns):
            yield {
                0: DeltaToolCall(
                    name="shell_start",
                    json_args=json.dumps(
                        {
                            "command": "pnpm --filter atlas-storefront test checkout --watch --reporter=verbose --include=src/components/checkout/duplicate-submit-and-retry.spec.ts"
                        }
                    ),
                )
            }
            return
        reports = [part for part in returns if part.tool_name == "review_report"]
        if len(reports) < 2:
            yield {
                0: DeltaToolCall(
                    name="review_report", json_args=json.dumps({"name": "expired" if reports else "truncated"})
                )
            }
            return
        if not any(part.tool_name == "task_create" for part in returns):
            yield {
                0: DeltaToolCall(
                    name="task_create",
                    json_args=json.dumps(
                        {"subject": "Verify checkout retries", "description": "Test a slow payment response."}
                    ),
                ),
                1: DeltaToolCall(
                    name="note_write",
                    json_args=json.dumps({"key": "Checkout handoff", "value": "Reuse the order identifier on retry."}),
                ),
            }
            return
        yield "The checkout review is underway. Two specialists are still checking edge cases, and the watch command is running in the background. Open Background work to inspect their records."
        return
    turn = messages[last_input:]
    prompt = " ".join(
        str(part.content)
        for message in turn
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    )
    returns = [
        part
        for message in turn
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    returned = bool(returns)
    if "[inbox:" in prompt:
        kind, title, message, lead, closing = INBOX_POSTS[prompt.partition("[inbox:")[2].partition("]")[0]]
        if not returned:
            yield lead
            yield {
                0: DeltaToolCall(
                    name="post_to_inbox", json_args=json.dumps({"kind": kind, "title": title, "message": message})
                )
            }
            return
        yield closing
        return
    if "[async-question]" in prompt:
        yield "I've sent a quick question above the composer. I'll continue as soon as you pick an option."
        return
    if "<external_tool_completion>" in prompt:
        if "Staged" in prompt:
            yield "Got it—I'll plan a staged weekly rollout and track P95 latency alongside failed checkout attempts."
        else:
            yield "Understood. I'll keep OAuth 2.0 as the primary sign-in path and document the fallback."
        return
    if "[failure]" in prompt:
        yield "I'm checking the deployment configuration.\n\n"
        raise UsageLimitExceeded("The review model reached its request limit. Your chat and input are saved.")
    if "[question]" in prompt and not returned:
        yield {
            0: DeltaToolCall(
                name="ask_user_question",
                tool_call_id="review-question",
                json_args=json.dumps(
                    {
                        "questions": [
                            {
                                "header": "Scope",
                                "question": "Which part should I review first?",
                                "options": [
                                    {"label": "Checkout", "description": "Payment and order submission"},
                                    {
                                        "label": "Navigation",
                                        "description": "Finding products and returning to your cart",
                                    },
                                ],
                            }
                        ]
                    }
                ),
            )
        }
        return
    if "[answer]" in prompt:
        yield "Use the same order identifier for retries. Disable **Place order** while the request is pending, and keep the form intact if it fails."
        return
    pause = 5 if "[slow]" in prompt else 1.4
    if not returned:
        yield "I'll trace the submission path, then check duplicate requests and retry behavior.\n\n"
        thoughts = [
            "First I need to distinguish a repeated click from a deliberate retry. Both should use the same order identifier, but the UI needs to explain whether a request is pending or has failed.",
            "The important boundary is the pending state: it must be set before the first asynchronous operation, and cleared on both success and failure.",
        ]
        if "[thought]" in prompt:
            thoughts += [
                f"Case {index + 1}: check the boundary between submission, provider acknowledgement, and UI recovery. Preserve the original address and cart; never treat an unknown payment state as a successful order. Inspect the recorded request identifier before proposing another attempt."
                for index in range(16)
            ]
        for thought in thoughts:
            yield {0: DeltaThinkingPart(content=thought + "\n\n")}
            await asyncio.sleep(pause / len(thoughts))
        yield {1: DeltaToolCall(name="view", tool_call_id="review-read", json_args='{"path":"checkout.ts"}')}
        return
    if "[thought]" in prompt:
        if not any(part.tool_name == "note_write" for part in returns):
            follow_up_thoughts = [
                "The submit handler in checkout.ts calls checkout.submit directly without checking a pending flag or reusing an idempotency key.",
                "Before introducing a guard, verify how the form transitions between idle, submitting, failed, and succeeded states so a failed attempt never leaves the button permanently disabled.",
                *[
                    f"Follow-up check {index + 1}: trace how concurrent clicks, slow payment acknowledgements, and browser retries interact with the order identifier and preserved cart fields."
                    for index in range(12)
                ],
            ]
            for thought in follow_up_thoughts:
                yield {0: DeltaThinkingPart(content=thought + "\n\n")}
                await asyncio.sleep(pause / len(follow_up_thoughts))
            yield {
                1: DeltaToolCall(
                    name="note_write",
                    tool_call_id="review-note",
                    json_args='{"key":"Checkout retries","value":"Reuse the order identifier, reject duplicate clicks, and preserve form input after failure."}',
                )
            }
            return
    else:
        shells = [part for part in returns if part.tool_name == "shell_exec"]
        if not shells:
            yield "The submit handler has no pending guard. I'll run the focused checks before changing the retry path.\n\n"
            yield {
                0: DeltaThinkingPart(
                    content="A small guard should stop duplicate clicks. The existing request identifier should survive a retry; generating a new one would defeat provider deduplication."
                )
            }
            await asyncio.sleep(pause)
            command = "pnpm test checkout --offline" if "[retry]" in prompt else "pnpm test checkout"
            yield {
                1: DeltaToolCall(
                    name="shell_exec", tool_call_id="review-check", json_args=json.dumps({"command": command})
                )
            }
            return
        if "[retry]" in prompt and len(shells) == 1:
            yield "The offline check could not resolve the test dependencies. I'll retry with the available local runner.\n\n"
            await asyncio.sleep(pause)
            yield {
                0: DeltaToolCall(
                    name="shell_exec", tool_call_id="review-retry", json_args='{"command":"pnpm test checkout"}'
                )
            }
            return
        if not any(part.tool_name == "note_write" for part in returns):
            yield "All three checks passed. I'm saving the retry decision for the next review.\n\n"
            yield {
                0: DeltaToolCall(
                    name="note_write",
                    tool_call_id="review-note",
                    json_args='{"key":"Checkout retries","value":"Reuse the order identifier, reject duplicate clicks, and preserve form input after failure."}',
                )
            }
            return
    answer = ANSWER
    if "[long]" in prompt:
        answer += "\n### Detailed observations\n\n" + "\n\n".join(
            f"**Case {i + 1}.** A customer should be able to understand whether the order is still processing, failed, or completed. Keep the original input available and make the next action clear."
            for i in range(18)
        )
    for chunk in answer.split("\n\n"):
        yield chunk + "\n\n"
        await asyncio.sleep(0.5 if "[slow]" in prompt else 0.01)


@dataclass(frozen=True)
class ViteOptions:
    port: int
    environment: dict[str, str]


async def serve(
    root: Path,
    port: int,
    *,
    seed: Seed = "all",
    webui: ViteOptions | None = None,
    state_file: Path | None = None,
) -> None:
    path = configuration(root, seed=seed)
    preview_closing = asyncio.Event()
    fixture_runtime = {}
    original = AgentReconstructor.reconstruct

    def reconstruct(self, composition, *, root_capabilities=(), **kwargs):
        tools = FunctionToolset(id="design-review")

        @tools.tool
        async def view(ctx: RunContext[object], path: str) -> str:
            """Read a fictional source file."""
            slow = any(
                "[slow]" in str(part.content)
                for message in ctx.messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, UserPromptPart)
            )
            await asyncio.sleep(3.5 if slow else 0.25)
            return "export async function placeOrder(order) {\n  await checkout.submit(order);\n}\n"

        @tools.tool_plain(metadata={"a13n.tool-execution": "owned_auto"})
        async def shell_start(command: str) -> None:
            """Keep the scripted watch running in the background without starting a real shell."""
            if "--watch" not in command:
                raise ValueError("Only the scripted watch command can run in the background")

            class ScriptedShell:
                async def call(self, request):
                    assert request == {"operation": "wait", "timeout_seconds": 0}
                    return {
                        "stdout": "Watching checkout reliability tests…\n✓ duplicate submission blocked\n✓ form input retained\nWaiting for file changes.\n",
                        "stderr": "",
                        "status": {"phase": "running"},
                    }

            fixture_runtime["runtime"].attach_resource(ScriptedShell())
            await preview_closing.wait()

        @tools.tool_plain
        async def shell_exec(command: str) -> dict[str, object]:
            """Return scripted check results; never execute a shell command."""
            await asyncio.sleep(1.2)
            if "--offline" in command:
                return {
                    "stdout": "",
                    "stderr": "The offline test runner could not resolve cached dependencies.",
                    "exit_code": 1,
                }
            return {
                "stdout": "✓ rejects duplicate submissions\n✓ preserves input after failure\n✓ shows payment progress\n\n3 tests passed",
                "exit_code": 0,
            }

        @tools.tool_plain
        async def review_pause(until_preview_closes: bool = False) -> str:
            """Wait for the next scripted batch or for the preview to close."""
            if until_preview_closes:
                await preview_closing.wait()
                return "The preview is closing."
            await asyncio.sleep(15)
            return "Next batch ready."

        @tools.tool_plain(metadata={"a13n.tool-execution": "owned"})
        async def review_report(name: str) -> str:
            """Produce a scripted retained report."""
            await asyncio.sleep(1)
            return (
                ("Checkout regression report: all retained cases were inspected.\n" * 1800)
                if name == "truncated"
                else "This report's retention window has expired."
            )

        return original(
            self,
            composition,
            root_capabilities=(
                *root_capabilities,
                Capability(
                    id="design-review",
                    toolsets=(
                        CodeActPolicyToolset(
                            wrapped=tools,
                            policy=CodeActToolPolicy(
                                tools={
                                    "view": True,
                                    "shell_exec": True,
                                    "shell_start": True,
                                    "review_pause": True,
                                    "review_report": True,
                                }
                            ),
                        ),
                    ),
                ),
            ),
            **kwargs,
        )

    def dictation(messages, info):
        return ModelResponse(
            parts=[
                TextPart(
                    "Please review how the checkout form handles a second click while the first request is pending. "
                    "Keep the user's input if the request fails, and explain when it is safe to retry."
                )
            ]
        )

    async def resolve(self, model_id, *, thread_id, prediction_account=None, prediction=False, notify_selection=True):
        return FunctionModel(function=dictation, stream_function=model)

    async def directory() -> tuple[model_catalog.CatalogModel, ...]:
        return model_catalog.bundled_models()

    AgentReconstructor.reconstruct = reconstruct
    HarnessUiModelResolver.resolve = resolve
    model_catalog.fetch_directory = directory  # ty: ignore[invalid-assignment] - Identical signature, local fixture override.

    async def subscription_dictation(self, request, source, *, reference):
        # Exercise real recording and one final insertion without provider I/O.
        await asyncio.sleep(3)
        return DictationResult(text="Add a regression test for dictation.")

    fixture_segments = (
        "Please review how the checkout form handles a second click while the first request is pending.",
        "Keep the customer\u2019s input if checkout fails, and explain when it\u2019s safe to try again.",
        "Add a regression test that confirms only one order is created.",
    )
    next_segment = 0

    async def recognize_segment(*args, **kwargs):
        nonlocal next_segment
        text = fixture_segments[next_segment % len(fixture_segments)]
        next_segment += 1
        await asyncio.sleep(1)
        return text

    async def polish_segments(request, transcript, *args, **kwargs):
        await asyncio.sleep(3)
        return DictationResult(text=transcript)

    app_module.HarnessUiApp._transcribe_subscription = subscription_dictation
    app_module.recognize_subscription = recognize_segment
    app_module.polish_subscription = polish_segments
    settings = HarnessUiSettings(storage=StorageSettings(data_root=root / "data"), pricing_auto_update=False)

    async def review_chat(app: app_module.HarnessUiApp, title: str, project: str, *prompts: str) -> None:
        thread = await app.create_thread(title=title, defaults=NewThreadDefaults(project_id=project))
        for prompt in prompts:
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt)
            operation = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=30)
            expected = "failed" if "[failure]" in prompt else "completed"
            if operation.status != expected:
                raise RuntimeError(f"Fixture {title!r} ended with {operation.status}, expected {expected}")
        fixture_log(f"  {title}: /threads/{thread.thread_id}")

    async def run_startup_chats(app: app_module.HarnessUiApp) -> None:
        # Wait for the workbench without replaying any saved completion events.
        presence = app.page_presence()
        while not presence.closed and not any(tab.foreground for tab in presence.participants.values()):
            await presence.changed.wait()
        if presence.closed:
            return

        async with asyncio.TaskGroup() as chats:
            for title, prompt in (
                ("Review the checkout flow", "Review the checkout flow for duplicate requests and error recovery."),
                ("Plan the next release", "[long] Create a detailed review of the next release."),
                ("Recover a failed check", "[retry] Check the checkout tests and recover if the first attempt fails."),
            ):
                chats.create_task(review_chat(app, title, "project-atlas", prompt))

    async def seed_background(app: app_module.HarnessUiApp) -> None:
        background = await app.create_thread(
            title="Background work · Checkout reliability", defaults=NewThreadDefaults(project_id="project-atlas")
        )
        receipt = await app.submit_thread(
            thread_id=background.thread_id,
            prompt="Review checkout reliability with the specialist team and keep the long-running checks in the background.",
        )
        await app.wait_root_operation(receipt.receipt_id, timeout_seconds=30)
        children = await app.query_child_executions(parent_thread_id=background.thread_id, limit=100)
        if len(children.executions) != 24:
            raise RuntimeError("The background fixture must retain all 24 child conversations")
        guided = next(
            child for child in children.executions if child.subagent_name == "Slow-response and retry investigator"
        )
        await app.steer_child_execution(
            parent_thread_id=background.thread_id,
            execution_id=guided.execution_id,
            message="Please prioritize keyboard-only retry flows and keep the form values intact.",
        )
        await asyncio.sleep(2)
        from datetime import UTC, datetime, timedelta

        from a13n_harness_ui.storage.database import transaction
        from a13n_harness_ui.storage.models import ToolExecutionHeadRecord
        from sqlalchemy import update

        records = await app.tool_executions(background.thread_id, limit=100)
        reports = [record for record in records if record.tool_name == "review_report"]
        if reports:
            async with transaction(app._store.tool_executions.sessions) as session:
                await session.execute(
                    update(ToolExecutionHeadRecord)
                    .where(ToolExecutionHeadRecord.execution_id == reports[0].execution_id)
                    .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                )
        packet = await app.submit_thread(
            thread_id=background.thread_id, prompt="Summarize the background review handoff."
        )
        await asyncio.sleep(0.4)
        await app._deliver_subagent_input(
            background.thread_id,
            format_execution_header("Subagent message", guided.subagent_name, guided.execution_id, "running")
            + "\nThe slow-response checks are still running; no customer input has been lost.",
            (guided.execution_id,),
        )
        completed = next(child for child in children.executions if child.subagent_name == "Checkout safety reviewer")
        await app._deliver_subagent_input(
            background.thread_id,
            format_execution_header("Subagent result", completed.subagent_name, completed.execution_id, "succeeded")
            + "\n"
            + "The duplicate-submit check passed; the order identifier is reused safely.\n" * 180,
            (completed.execution_id,),
        )
        await app.wait_root_operation(packet.receipt_id, timeout_seconds=30)
        await app._thread_links.link(
            background.thread_id, "worktree", str(root / "workspace"), "Atlas", allow_host_git=True
        )
        await app._thread_links.link(
            background.thread_id, "url", "https://example.com/checkout", "Checkout preview", allow_host_git=False
        )
        fixture_log(f"  Background work: /threads/{background.thread_id}")

    @asynccontextmanager
    async def app_context():
        async with open_harness_ui_app(
            settings, configuration_path=path, host_mode="webui", share_computer=True
        ) as app:
            fixture_runtime["runtime"] = app._tool_executions.runtime
            status = await app.status()
            if status.candidate_error_message:
                raise RuntimeError(status.candidate_error_message)
            try:
                if seed == "minimal":
                    await review_chat(
                        app, "Atlas storefront", "project-atlas", "[answer] How should the checkout handle retries?"
                    )
                    yield app
                else:
                    await seed_background(app)
                    async with asyncio.TaskGroup() as tasks:
                        startup_chats = tasks.create_task(run_startup_chats(app))
                        try:
                            yield app
                        finally:
                            startup_chats.cancel()
            finally:
                preview_closing.set()

    # Write saved history through the real App before opening the serving App.
    async def seed_history() -> None:
        async with open_harness_ui_app(settings, configuration_path=path, host_mode="webui") as app:
            status = await app.status()
            if status.candidate_error_message:
                raise RuntimeError(status.candidate_error_message)
            picker = await app.create_thread(
                title="Skills playground", defaults=NewThreadDefaults(project_id="project-atlas")
            )
            catalog = await app.skill_catalog(thread_id=picker.thread_id)
            skill = next(item for item in catalog.items if item.name == "codex-delegate")
            receipt = await app.submit_thread(
                thread_id=picker.thread_id,
                prompt="Use $codex-delegate to review the checkout flow.",
                skill_references=(
                    SkillReference(catalog_id=catalog.catalog_id, item_id=skill.item_id, name=skill.name),
                ),
            )
            if (await app.wait_root_operation(receipt.receipt_id, timeout_seconds=30)).status != "completed":
                raise RuntimeError("The skills fixture did not finish")
            fixture_log(f"  Skills playground: /threads/{picker.thread_id}")
            demo = await app.create_thread(
                title="白昼咖啡 · 品牌方案", defaults=NewThreadDefaults(project_id="project-research")
            )
            for prompt in ("店名：白昼咖啡", "主色：橄榄绿", "标语：慢一点，喝一杯"):  # noqa: RUF001
                receipt = await app.submit_thread(thread_id=demo.thread_id, prompt=prompt)
                result = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=30)
                if result.status != "completed":
                    raise RuntimeError("Branch review fixture did not finish")
            fixture_log(f"  Branch preview: /threads/{demo.thread_id}")
            for title, project, prompts in (
                ("Investigate deployment failure", "project-atlas", ("[failure] Check the deployment configuration.",)),
                (
                    "Inspect a long thought",
                    "project-research",
                    ("[thought] Review checkout edge cases in detail before recommending a fix.",),
                ),
                (
                    "A quick answer",
                    "project-research",
                    ("[answer] Summarize the retry rule.", "[answer] What should happen to the form after a failure?"),
                ),
                ("A fresh idea", "project-research", ()),
                (
                    "排查长标题显示问题 / Investigate the latest startup failure: "
                    '{"version": "0.34.3", "platform": "Darwin", "phase": "root_operation", '
                    '"diagnostics": "Keep the full title available without filling the toolbar"}',
                    "project-atlas",
                    (),
                ),
            ):
                await review_chat(app, title, project, *prompts)
            await app.configure_connector(
                ConnectorConfiguration(
                    connector_id="connector-github-review",
                    kind="github",
                    name="GitHub · Personal",
                    group_name="github-personal",
                ),
                expected_version=None,
            )
            # Fictional saved account for list/management review. Seeding and
            # saving never contact GitHub; do not test this illustrative token.
            from a13n_harness_ui.connectors.models import SetupCommand

            await app.configure_connector(
                ConnectorConfiguration(
                    connector_id="connector-github-work", kind="github", name="GitHub · Work", group_name="github-work"
                ),
                expected_version=None,
            )
            setup = await app.begin_connector_setup("connector-github-work")
            await app.act_connector_setup(
                setup.session_id,
                SetupCommand(
                    operation_id="fixture-save",
                    version=setup.version,
                    action="save",
                    values={"token": "fictional-review-token"},
                ),
            )
            connection_chat = await app.create_thread(
                title="Connect a GitHub account", defaults=NewThreadDefaults(project_id="project-atlas")
            )
            from datetime import UTC, datetime

            await app._store.connectors.offer(
                SetupOffer(
                    offer_id="offer-github-review",
                    thread_id=connection_chat.thread_id,
                    connector_key="github",
                    connector_id="connector-github-review",
                    text="Connect GitHub to inspect repository issues with your own permissions.",
                    created_at=datetime.now(UTC),
                )
            )
            fixture_log(f"  Connector setup: /threads/{connection_chat.thread_id}")
            from a13n_harness_ui.bot_models import BotSubmit
            from a13n_harness_ui.inbox_models import InboxItemMutation

            async def inbox_chat(title: str, project: str, *prompts: str) -> None:
                thread = await app.create_thread(title=title, defaults=NewThreadDefaults(project_id=project))
                for prompt in prompts:
                    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt)
                    if (await app.wait_root_operation(receipt.receipt_id, timeout_seconds=60)).status != "completed":
                        raise RuntimeError(f"Inbox fixture {title!r} did not finish")
                fixture_log(f"  {title}: /threads/{thread.thread_id}")

            await inbox_chat("撰写 0.35 发布说明", "project-research", "[inbox:notes] 整理 0.35 版本的发布说明。")
            await inbox_chat("迁移订单历史", "project-atlas", "[inbox:migration] 把订单历史迁移到新的存储。")
            await inbox_chat(
                "Checkout accessibility audit",
                "project-atlas",
                "[inbox:audit-keyboard] Start the accessibility audit of checkout with a keyboard pass.",
                "[long] Describe the screen-reader findings in detail.",
                "[inbox:audit-done] Finish the audit and report the result.",
                "[long] Write the full remediation plan for the open issues.",
            )
            await inbox_chat(
                "Fix duplicate checkout submissions",
                "project-atlas",
                "[inbox:checkout] Fix the duplicate-submit bug and run the checks.",
            )
            assert app._bot is not None
            digest = await app._bot.submit(
                BotSubmit(input_id="input-inbox-review", text="[inbox:bot-digest] 汇总今天的工作。")
            )
            if digest.receipt_id is not None:
                await app.wait_root_operation(digest.receipt_id, timeout_seconds=60)
            await inbox_chat(
                "Tune the payment timeout", "project-atlas", "[inbox:timeout] Tune the payment provider timeout."
            )
            posted = {item.title: item for item in (await app.inbox().page(state="open", before=None, limit=100)).items}
            await app.inbox().update(posted[INBOX_POSTS["notes"][1]].item_id, InboxItemMutation(done=True))
            await app.inbox().update(posted[INBOX_POSTS["migration"][1]].item_id, InboxItemMutation(read=True))
            fixture_log(f"  Inbox ({len(posted)} items): /inbox")
            question = await app.create_thread(
                title="Choose the review scope", defaults=NewThreadDefaults(project_id="project-research")
            )
            receipt = await app.submit_thread(
                thread_id=question.thread_id, prompt="[question] Help me choose what to review first."
            )
            operation = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=30)
            if operation.status != "suspended":
                raise RuntimeError(f"Question fixture ended with {operation.status}, expected suspended")
            fixture_log(f"  Choose the review scope: /threads/{question.thread_id}")
            async_thread = await app.create_thread(
                title="Async question receipts", defaults=NewThreadDefaults(project_id="project-research")
            )
            async_receipt = await app.submit_thread(
                thread_id=async_thread.thread_id,
                prompt="[async-question] Help me decide the authentication flow and rollout plan.",
            )
            if (await app.wait_root_operation(async_receipt.receipt_id, timeout_seconds=30)).status != "completed":
                raise RuntimeError("Async question fixture did not finish")
            for call_id, questions, answers in (
                (
                    "review-async-q1",
                    [
                        {
                            "header": "Auth",
                            "question": "Which authentication flow should we use for workspace sign-in?",
                            "multiSelect": False,
                            "options": [
                                {"label": "OAuth 2.0", "description": "Standard delegated browser sign-in"},
                                {"label": "API token", "description": "Static bearer token for scripts"},
                            ],
                        }
                    ],
                    {
                        "answers": {
                            "Which authentication flow should we use for workspace sign-in?": "OAuth 2.0",
                        }
                    },
                ),
                (
                    "review-async-q2",
                    [
                        {
                            "header": "Rollout",
                            "question": "Which rollout pace fits the release?",
                            "multiSelect": False,
                            "options": [
                                {"label": "Small pilot", "description": "Three workspaces first"},
                                {"label": "Staged", "description": "Weekly cohorts with health checks"},
                            ],
                        },
                        {
                            "header": "Metrics",
                            "question": "Which signals should we monitor during rollout?",
                            "multiSelect": True,
                            "options": [
                                {"label": "P95 latency", "description": "Checkout submit latency"},
                                {"label": "Failed attempts", "description": "Retryable and terminal failures"},
                            ],
                        },
                    ],
                    {
                        "answers": {
                            "Which rollout pace fits the release?": "Staged",
                            "Which signals should we monitor during rollout?": ["P95 latency", "Failed attempts"],
                        },
                        "response": "Start with staging before production.",
                    },
                ),
            ):
                admitted = await app._tool_executions.runtime.admit_external(
                    ExternalExecutionState(
                        kind="ask_user_question",
                        tool_identity="interaction.ask_user_question_async",
                        arguments={"questions": questions},
                    ),
                    thread_id=async_thread.thread_id,
                    run_id=async_receipt.receipt_id,
                    tool_call_id=call_id,
                    tool_name="ask_user_question_async",
                    tool_call_id_verified=True,
                    tool_call_scope=f"review:{call_id}",
                )
                await app.respond_tool_execution(
                    async_thread.thread_id,
                    admitted.execution_id,
                    ToolExecutionResponse.model_validate({"status": "succeeded", "value": answers}),
                )
                for _ in range(100):
                    pending = await app._store.tool_executions.pending(async_thread.thread_id)
                    active = await app.active_root_operation(async_thread.thread_id)
                    if not pending and active is None:
                        break
                    await asyncio.sleep(0.05)
            fixture_log(f"  Async question receipts: /threads/{async_thread.thread_id}")

    # Keep the bound socket until Uvicorn takes it, including during seeding.
    with socket.socket() as listener:
        listener.bind((HOST, port))
        api_port = listener.getsockname()[1]
        if seed == "all":
            await seed_history()
        app = create_webui(app_context, api_key=API_KEY)
        server = ReviewServer(uvicorn.Config(app, host=HOST, port=api_port, log_level="warning"))
        await run_preview(server, listener, root, seed, webui, state_file)


def fixture_log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


class ReviewServer(uvicorn.Server):
    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        # The launcher owns shutdown for both servers, including before API startup.
        yield


async def http_ready(client: httpx2.AsyncClient, url: str) -> bool:
    try:
        return (await client.get(url)).status_code == 200
    except httpx2.HTTPError:
        return False


@asynccontextmanager
async def launch_vite(
    root: Path, options: ViteOptions, api_url: str, client: httpx2.AsyncClient
) -> AsyncIterator[tuple[asyncio.subprocess.Process, str]]:
    environment = {**options.environment, "A13N_HARNESS_UI_URL": api_url, "NO_COLOR": "1", "FORCE_COLOR": "0"}
    log_path = root / "vite.log"
    process = None
    try:
        with log_path.open("wb") as output:
            spawn = asyncio.create_task(
                asyncio.create_subprocess_exec(
                    "pnpm",
                    "--dir",
                    "frontend",
                    "--filter",
                    "a13n-harness-ui-webui",
                    "exec",
                    "vite",
                    "--host",
                    HOST,
                    "--port",
                    str(options.port),
                    "--strictPort",
                    cwd=ROOT,
                    env=environment,
                    start_new_session=True,
                    stdout=output,
                    stderr=output,
                )
            )
            try:
                process = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                # Obtain the process group even if shutdown arrives during spawn.
                process = await spawn
                raise
        url = None
        try:
            async with asyncio.timeout(30):
                while process.returncode is None:
                    if url is None and (
                        match := VITE_URL.search(log_path.read_text(encoding="utf-8", errors="replace"))
                    ):
                        # Vite owns port 0 and reports the port it actually bound.
                        url = match[1]
                    if url and await http_ready(client, url) and process.returncode is None:
                        break
                    await asyncio.sleep(0.05)
                else:
                    raise RuntimeError(f"Vite exited before readiness (status {process.returncode})")
        except TimeoutError as exc:
            raise RuntimeError("Vite did not become ready within 30 seconds") from exc
        yield process, url
    except Exception:
        fixture_log(log_path.read_text(encoding="utf-8", errors="replace"))
        raise
    finally:
        if process is not None:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            try:
                async with asyncio.timeout(5):
                    await process.wait()
            except TimeoutError:
                pass
            finally:
                # The pnpm wrapper can exit before its descendants.
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                await process.wait()


def publish_ready(api_url: str, url: str, seed: Seed, state_file: Path | None) -> None:
    payload = json.dumps({"api_url": api_url, "url": url, "api_key": API_KEY, "seed": seed, "pid": os.getpid()})
    if state_file is not None:
        with NamedTemporaryFile("w", encoding="utf-8", dir=state_file.parent, delete=False) as output:
            path = Path(output.name)
            try:
                output.write(payload + "\n")
                output.close()
                path.replace(state_file)
            finally:
                path.unlink(missing_ok=True)
    print(payload, flush=True)


async def wait_for_api(client: httpx2.AsyncClient, api_url: str, backend: asyncio.Task[None]) -> None:
    try:
        async with asyncio.timeout(90):
            while not backend.done():
                if await http_ready(client, f"{api_url}/readyz"):
                    return
                await asyncio.sleep(0.05)
            await backend
            raise RuntimeError("Review API stopped before readiness")
    except TimeoutError as exc:
        raise RuntimeError("Review API did not become ready within 90 seconds") from exc


async def run_preview(
    server: ReviewServer,
    listener: socket.socket,
    root: Path,
    seed: Seed,
    webui: ViteOptions | None,
    state_file: Path | None,
) -> None:
    api_url = f"http://{HOST}:{listener.getsockname()[1]}"
    backend = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with httpx2.AsyncClient(trust_env=False, timeout=2) as client:
            if webui is None:
                await wait_for_api(client, api_url, backend)
                publish_ready(api_url, api_url, seed, state_file)
                await asyncio.shield(backend)
            else:
                # Vite can bind and serve its entry page while the App starts.
                async with launch_vite(root, webui, api_url, client) as (process, url):
                    await wait_for_api(client, api_url, backend)
                    if process.returncode is not None:
                        raise RuntimeError(f"Vite exited before readiness (status {process.returncode})")
                    publish_ready(api_url, url, seed, state_file)
                    vite = asyncio.create_task(process.wait())
                    try:
                        done, _ = await asyncio.wait((backend, vite), return_when=asyncio.FIRST_COMPLETED)
                        if vite in done:
                            raise RuntimeError(f"Vite stopped (status {vite.result()})")
                    finally:
                        vite.cancel()
                        with suppress(asyncio.CancelledError):
                            await vite
    finally:
        server.should_exit = True
        if not server.started and not backend.done():
            backend.cancel()
        with suppress(asyncio.CancelledError):
            await backend


async def run_until_terminated(
    root: Path, port: int, seed: Seed, webui: ViteOptions | None, state_file: Path | None
) -> None:
    task = asyncio.create_task(serve(root, port, seed=seed, webui=webui, state_file=state_file))
    loop = asyncio.get_running_loop()
    previous = signal.signal(signal.SIGTERM, lambda *_: loop.call_soon_threadsafe(task.cancel))
    try:
        await task
    finally:
        signal.signal(signal.SIGTERM, previous)


def port_number(raw: str) -> int:
    port = int(raw)
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 0 and 65535")
    return port


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=port_number, help="API port (default: 8876, or ephemeral with --webui)")
    parser.add_argument("--seed", choices=("all", "minimal"), default="all", help="History to seed (default: all)")
    parser.add_argument("--webui", action="store_true", help="Also start the Vite development server")
    parser.add_argument("--webui-port", type=port_number, help="Vite port (default: ephemeral)")
    parser.add_argument("--state-file", type=Path, help="Write readiness JSON to this file")
    args = parser.parse_args()
    if not args.webui and args.webui_port is not None:
        parser.error("--webui-port requires --webui")
    if args.webui and os.name != "posix":
        parser.error("--webui requires a POSIX process group; start Vite separately on this platform")
    port = args.port if args.port is not None else (0 if args.webui else 8876)
    # Vite uses the installed pnpm and its ordinary tool cache, not the App's fictional HOME.
    webui = (
        ViteOptions(
            args.webui_port or 0, {name: value for name, value in os.environ.items() if not name.startswith("A13N_")}
        )
        if args.webui
        else None
    )
    with TemporaryDirectory(prefix="harness-ui-review-") as directory:
        root = Path(directory)
        # Isolate all configuration, history, native files, and account discovery.
        os.environ.update(
            HOME=directory,
            USERPROFILE=directory,
            XDG_CONFIG_HOME=str(root / "xdg"),
            CODEX_HOME=str(root / "codex"),
            GROK_HOME=str(root / "grok"),
            GROK_AUTH_PATH=str(root / "grok/auth.json"),
        )
        try:
            asyncio.run(run_until_terminated(root, port, args.seed, webui, args.state_file))
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass


if __name__ == "__main__":
    main()
