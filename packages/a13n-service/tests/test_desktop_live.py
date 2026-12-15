"""Automatic screen sharing uses the Agent's existing Computer tool permissions."""

import pytest
from a13n_harness.environment.models import EnvironmentPermissionSet
from a13n_service.resources.agents.schemas import AgentConfig
from a13n_service.resources.agents.toolsets import default_toolsets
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
