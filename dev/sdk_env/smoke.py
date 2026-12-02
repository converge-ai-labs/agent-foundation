"""Exercise a real disposable Service using HTTP only; prints no credentials or response bodies."""

import json
import os
import stat
import time
from pathlib import Path
from uuid import uuid4

from .http import Client
from .model import ASYNC_TOOL, BLOCKING_TOOL, HELLO, JSON_ANSWER

API = "/api/v1"


def main() -> None:
    url, ca = os.environ["A13N_SERVICE_URL"], os.environ["A13N_CA_BUNDLE"]
    client = Client(url, ca)
    assert client.request("GET", "/healthz")["status"] == "ok"
    client.headers["authorization"] = f"Bearer {os.environ['A13N_API_KEY']}"
    agent = os.environ["A13N_AGENT"]
    assert client.request("GET", f"{API}/agents/{agent}")["id"] == agent
    print("health and workspace-scoped Bearer read: ok")

    def start(agent_id: str, text: str) -> dict:
        body = {"agent_id": agent_id, "input": {"content": [{"type": "text", "text": text}]}}
        return client.request("POST", f"{API}/threads", 201, body=body, headers={"Idempotency-Key": uuid4().hex})

    def until(run_id: str, statuses: set[str]) -> dict:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            run = client.request("GET", f"{API}/runs/{run_id}")
            if run["status"] in statuses:
                return run
            if run["status"] in {"completed", "waiting", "cancelled", "failed"}:
                raise AssertionError(f"unexpected Run status: {run['status']}")
            time.sleep(0.2)
        raise AssertionError("Run did not reach requested status")

    first = until(start(agent, "say hello")["run"]["id"], {"completed"})
    assert first["output"] == HELLO
    assert until(start(agent, "[json]")["run"]["id"], {"completed"})["output"] == JSON_ANSWER
    print("default text and structured Run output: ok")

    tool_id = os.environ["A13N_CLIENT_TOOL_AGENT"]
    waiting = until(start(tool_id, "[tool]")["run"]["id"], {"waiting"})
    assert waiting["wait_reason"] == "call"
    [call] = waiting["pending"]["calls"]
    assert call["tool_name"] == BLOCKING_TOOL
    resume = client.request(
        "POST",
        f"{API}/runs/{waiting['id']}/resume",
        201,
        body={"approvals": {}, "calls": {call["tool_call_id"]: {"status": "returned", "value": "approved"}}},
        headers={"Idempotency-Key": uuid4().hex},
    )
    assert until(resume["id"], {"completed"})["output"] == "Reviewed: approved"
    print("blocking tool wait/resume: ok")

    async_receipt = start(os.environ["A13N_ASYNC_TOOL_AGENT"], "[async_tool]")
    until(async_receipt["run"]["id"], {"completed"})
    execution_path = f"{API}/threads/{async_receipt['thread']['id']}/tool-executions"
    [execution] = client.request("GET", f"{execution_path}?active=true&kind=external")["items"]
    assert execution["external"]["awaiting_response"]
    assert execution["tool_name"] == ASYNC_TOOL
    result = client.request(
        "POST", f"{execution_path}/{execution['execution_id']}/respond", body={"status": "succeeded", "value": "done"}
    )
    assert result["status"] == "succeeded"
    print("async external tool response: ok")

    held = start(agent, "[hold]")["run"]["id"]
    until(held, {"running"})
    client.request("POST", f"{API}/runs/{held}/cancel")
    until(held, {"cancelled"})
    until(start(agent, "[fail]")["run"]["id"], {"failed"})
    print("Run cancellation and provider failure: ok")

    if credentials := os.environ.get("A13N_LOGIN_CREDENTIALS_FILE"):
        path = Path(credentials)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        login = json.loads(path.read_text())
        human = Client(url, ca)
        session = human.request(
            "POST", f"{API}/auth/login", body={"email": login["email"], "password": login["password"]}
        )
        assert any(cookie.name == "__Host-a13n_session" and cookie.secure for cookie in human.cookies)
        human.headers.update(
            {"X-Workspace-ID": login["workspace_id"], "X-CSRF-Token": session["csrf_token"], "Origin": url}
        )
        assert human.request("GET", f"{API}/agents/{agent}")["id"] == agent
        human.request("POST", f"{API}/auth/logout", 204)
        print("fresh HTTPS login, scoped read and CSRF logout: ok")


if __name__ == "__main__":
    main()
