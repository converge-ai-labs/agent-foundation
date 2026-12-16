"""Automatic screen sharing uses the Agent's existing Computer tool permissions."""

import pytest
from a13n_harness.environment.models import EnvironmentPermissionSet
from a13n_harness.tools import ToolIdentity
from a13n_service.resources.agents.definition import tool_permissions
from a13n_service.resources.agents.schemas import AgentConfig
from a13n_service.resources.agents.toolsets import default_toolsets, enabled_tool
from a13n_service.runs.environments.desktop.live import select_desktop
from a13n_service.runs.schemas import EnvironmentMount


def desktop(*operations):
    return EnvironmentMount(
        name="workspace",
        environment_id="env_desktop",
        permission_ceiling=EnvironmentPermissionSet(operations={f"environment.computer.{name}" for name in operations}),
    )


def configured(*enabled, permissions=None, reviewer=None):
    return AgentConfig.model_validate(
        {
            "model": "voice",
            "reviewer": reviewer,
            "toolsets": {
                "computer": {
                    "enabled": True,
                    "tools": {
                        name: {"enabled": name in enabled, "permission": (permissions or {}).get(name, "inherit")}
                        for name in default_toolsets()["computer"].tools
                    },
                },
            },
        }
    )


def test_automatic_share_requires_enabled_observe():
    config = configured("describe", "notify")
    assert select_desktop(config, [desktop("observe", "click")], connection_types={}) is None


@pytest.mark.parametrize("permission", ["deny", "ask", "review"])
def test_automatic_share_requires_unconditional_observe_permission(permission):
    config = configured("observe", "click", permissions={"observe": permission}, reviewer={"model": "reviewer"})
    assert select_desktop(config, [desktop("observe", "click")], connection_types={}) is None


@pytest.mark.parametrize(
    ("click_enabled", "click_permission", "operations", "mode"),
    [
        (False, "allow", ("observe", "click"), "guide"),
        (True, "deny", ("observe", "click"), "guide"),
        (True, "allow", ("observe",), "guide"),
        (True, "allow", ("click",), None),
        (True, "ask", ("observe", "click"), "control"),
    ],
)
def test_share_mode_respects_enabled_tools_permissions_and_mount(click_enabled, click_permission, operations, mode):
    tools = ("observe", "click") if click_enabled else ("observe",)
    config = configured(*tools, permissions={"click": click_permission})
    mount = desktop(*operations)
    assert select_desktop(config, [mount], connection_types={}) == ((mount, mode) if mode else None)


@pytest.mark.parametrize(
    ("tools", "permission", "operation", "mode"),
    [
        (("batch",), "allow", "click", "control"),
        (("batch", "overlay"), "ask", "press_keys", "control"),
        (("batch", "overlay"), "deny", "click", "guide"),
        (("batch",), "allow", "write_clipboard", "guide"),
        (("batch",), "allow", "ax_focus", "guide"),
        (("overlay",), "allow", "click", "guide"),
    ],
)
def test_batch_admits_control_only_with_a_permitted_batch_step(tools, permission, operation, mode):
    config = configured("observe", *tools, permissions={"batch": permission})
    mount = desktop("observe", operation)
    assert select_desktop(config, [mount], connection_types={}) == (mount, mode)


def test_overlay_selection_distinguishes_disabled_and_denied_tools():
    disabled = configured("observe")
    assert enabled_tool(disabled.toolsets, "computer", "overlay") is None

    denied = configured("observe", "overlay", permissions={"overlay": "deny"})
    assert enabled_tool(denied.toolsets, "computer", "overlay") is not None
    assert tool_permissions(denied, {}).resolve(ToolIdentity("a13n.overlay.set")) == "deny"


@pytest.mark.anyio
async def test_turn_based_inbox_override_streams_mount_scoped_annotations(executing, scripted_model, listen, runs_kit):
    import asyncio

    from .test_desktop_control import create_native_environment

    agent = await runs_kit.create_agent(executing, scripted_model, toolsets={"computer": {"enabled": False}})
    environment = await create_native_environment(executing)
    mount_name = "drawing"
    scripted_model.say("Ready")
    created = await runs_kit.start_thread(
        executing,
        agent,
        "Start a conversation",
        environments=[
            {
                "name": mount_name,
                "environment_id": environment,
                "permission_ceiling": {"operations": ["environment.computer.observe"]},
            }
        ],
    )
    assert (await runs_kit.sealed(executing, created["run"]["id"]))["status"] == "completed"
    first = await scripted_model.request()
    assert all(tool["function"]["name"] != "overlay_set" for tool in first.get("tools", ()))

    gate = asyncio.Event()
    scripted_model.call(
        "overlay_set",
        {"upsert": [{"id": "marker", "kind": "point", "x": 350, "y": 250}]},
        call_id="call_annotate",
        gate=gate,
    )
    scripted_model.say("Marked")
    headers = await runs_kit.bearer(executing)
    thread = created["thread"]
    async with listen(executing.app) as base:
        reply = await executing.client.post(
            f"{executing.api}/threads/{thread['id']}/inbox",
            headers={**headers, **runs_kit.fresh_key()},
            json=runs_kit.message(
                agent,
                "Mark a point on the desktop",
                options={
                    "overrides": {"toolsets": {"computer": {"enabled": True, "tools": {"overlay": {"enabled": True}}}}}
                },
            ),
        )
        assert reply.status_code == 201, reply.text
        run_id = reply.json()["run"]["id"]
        request = await scripted_model.request()
        assert "overlay_set" in {tool["function"]["name"] for tool in request["tools"]}
        async with (
            runs_kit.frames(f"{base}{executing.api}/sessions/{thread['session_id']}/stream", headers) as session,
            runs_kit.frames(f"{base}{executing.api}/threads/{thread['id']}/stream", headers) as thread_stream,
        ):
            await runs_kit.until(session, lambda frame: frame[0] == "items" and frame[2]["run_id"] == run_id)
            gate.set()

            def annotation(frame):
                return (
                    frame[0] == "delta"
                    and frame[2]["run_id"] == run_id
                    and frame[2]["event"].get("name") == "a13n.desktop.overlay"
                )

            for events in await asyncio.gather(
                runs_kit.until(session, annotation), runs_kit.until(thread_stream, annotation)
            ):
                data = events[-1][2]
                assert data.get("item") is None and data["event"]["type"] == "CUSTOM"
                payload = data["event"]["value"]["event"]["payload"]
                assert payload["target"] == {"mount": mount_name, "target_id": None, "share_epoch": 0}
                assert payload["items"][0]["id"] == "marker"
    assert (await runs_kit.sealed(executing, run_id))["status"] == "completed"
    items = await executing.client.get(f"{executing.api}/runs/{run_id}/items", headers=headers)
    assert items.status_code == 200 and "a13n.desktop.overlay" not in items.text
