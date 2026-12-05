"""Daytona owns resource boot; Agent execution and readiness use shared EIP."""

import json
from unittest.mock import AsyncMock

import httpx2
import pytest
from a13n_harness.environment.errors import EnvironmentProviderError, EnvironmentProviderErrorCategory, provider_error
from a13n_harness.providers.environment.native.http import NativeHTTP
from a13n_service.providers.environment.errors import observed_environment_state
from a13n_service.providers.environments.daytona import DAYTONA, management

from .test_native_http_providers import BACKENDS, NativeCloud


@pytest.mark.anyio
@pytest.mark.parametrize("fault", [None, "boot", "eip", "deletion", "lost_create"])
async def test_boot_readiness_lifecycle_and_retained_identity(monkeypatch, fault):
    cloud = NativeCloud("daytona")
    cloud.lose_create_response = fault == "lost_create"
    if fault == "deletion":
        import asyncio as _asyncio

        _orig_sleep = _asyncio.sleep

        async def _fast_sleep(_seconds):
            await _orig_sleep(0.01)

        monkeypatch.setattr(management.asyncio, "sleep", _fast_sleep)

    def transport_init(self, key, url, token, timeout, **kwargs):
        self.key = key
        self.client = httpx2.AsyncClient(base_url=url, transport=httpx2.MockTransport(cloud.request))

    monkeypatch.setattr(NativeHTTP, "__init__", transport_init)
    execution = AsyncMock()
    if fault in {"boot", "eip"}:
        execution.open.side_effect = provider_error(
            "daytona",
            "envd_bootstrap_failed" if fault == "boot" else "provider_device_mismatch",
            EnvironmentProviderErrorCategory.INVALID,
        )
    references = []

    def connect(ref):
        references.append(ref)
        return execution

    monkeypatch.setattr(management, "http_execution", connect)
    recipe = DAYTONA.validate_environment(
        {
            "snapshot": "envd-snapshot",
            "volumes": [
                {"volume_id": "assets", "mount_path": "/assets"},
                {"volume_id": "workspaces", "mount_path": "/data", "subpath": "projects/a"},
            ],
            "environment": {"APP_MODE": "agent-default"},
            "envd": {"limits": {"max_concurrent_file_transfers": 32}},
            "desktop": True,
            "request_timeout_seconds": 0.05 if fault == "deletion" else 1,
        }
    )
    async with await DAYTONA.open_provider(
        configuration=BACKENDS["daytona"], credential={"api_key": "fixture"}
    ) as provider:

        async def manage(operation, state=None):
            return await getattr(provider, operation)(
                recipe, environment_id="env-fixture", state=state, operation_id="op-test"
            )

        if fault in {"boot", "eip"}:
            with pytest.raises(EnvironmentProviderError) as error:
                await manage("create")
            state = observed_environment_state(error.value, None)
            assert state is not None
            assert state.state["target_id"] == "target-1"
            assert cloud.count == 1
            if fault == "eip":
                execution.close.assert_awaited_once()
            await manage("destroy", state)
            return
        if fault == "lost_create":
            with pytest.raises(EnvironmentProviderError):
                await manage("create")
            assert cloud.count == 1
        state = await manage("create")
        assert cloud.target["env"]["A13N_ENVD_DEVICE_ID"] == "env-fixture"
        assert cloud.target["env"]["APP_MODE"] == "agent-default"
        assert json.loads(cloud.target["env"]["A13N_ENVD_CONFIG_JSON"]) == recipe.envd.overrides()
        assert cloud.target["env"]["A13N_DESKTOP"] == "true"
        assert cloud.target["env"]["A13N_DESKTOP_ACCESS"] == "false"
        assert not any("computeruse" in path or "/process/execute" in path for _, path in cloud.calls)
        assert cloud.target["volumes"] == [
            {"volumeId": "assets", "mountPath": "/assets"},
            {"volumeId": "workspaces", "mountPath": "/data", "subpath": "projects/a"},
        ]
        assert references[0].state == state
        execution.check_ready.assert_awaited_with(frozenset({"computer"}))
        cloud.target["autoDeleteInterval"] = 0
        with pytest.raises(EnvironmentProviderError) as error:
            await manage("stop", state)
        assert error.value.code == "provider_stop_retention_unsupported"
        cloud.target["autoDeleteInterval"] = -1
        await manage("stop", state)
        assert cloud.target["state"] == "stopped"
        assert await manage("start", state) == state
        assert cloud.target["env"]["APP_MODE"] == "agent-default"
        assert cloud.count == 1
        if fault == "deletion":
            cloud.delete_pending = 100
            with pytest.raises(EnvironmentProviderError) as error:
                await manage("destroy", state)
            assert error.value.code == "provider_delete_unconfirmed"
            assert observed_environment_state(error.value, None) == state
            assert sum(method == "DELETE" for method, _ in cloud.calls) == 1
        else:
            await manage("destroy", state)
            assert cloud.target is None


def test_volume_identity_preserves_unmounted_targets_and_canonicalizes_mount_order():
    default = DAYTONA.validate_environment({"snapshot": "fixture"})
    assert "volumes" not in default.model_dump()
    assert default.fingerprint == DAYTONA.validate_environment({"snapshot": "fixture", "volumes": []}).fingerprint
    mounts = [{"volume_id": "v", "mount_path": "/a"}, {"volume_id": "v", "mount_path": "/b", "subpath": "work/one"}]

    def fingerprint(volumes):
        return DAYTONA.validate_environment({"snapshot": "fixture", "volumes": volumes}).fingerprint

    assert fingerprint(mounts) == fingerprint(mounts[::-1])
    assert fingerprint(mounts) != fingerprint([mounts[0], mounts[1] | {"subpath": "work/two"}])


@pytest.mark.parametrize(
    "mounts",
    [
        [{"mount_path": "../dir"}],
        [{"mount_path": "/var/lib"}],
        [{"mount_path": "/etc"}],
        [{"mount_path": "/data", "subpath": "../other"}],
        [{"mount_path": "/data", "subpath": "/absolute"}],
        [{"mount_path": "/data"}, {"mount_path": "/data"}],
        [{"mount_path": "/data"}, {"mount_path": "/data/child"}],
    ],
)
def test_invalid_daytona_volumes(mounts):
    with pytest.raises(EnvironmentProviderError) as error:
        DAYTONA.validate_environment({"volumes": [{"volume_id": "v", **m} for m in mounts]})
    assert error.value.code == "provider_spec_invalid"
