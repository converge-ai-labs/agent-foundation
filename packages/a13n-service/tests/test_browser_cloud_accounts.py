"""Cloud Browser definitions through the Service account API."""

from dataclasses import replace

import pytest
from a13n_service.distribution import OSS
from a13n_service.providers.browser.builtins import builtins
from a13n_service.providers.registry import Registry
from a13n_service.settings import Browsers

pytestmark = pytest.mark.anyio


async def test_cloud_account_registration(service):
    service.runtime = replace(service.runtime, registry=Registry.of((*OSS.providers, *builtins(Browsers(root=None)))))
    service.app.state.runtime = service.runtime
    response = await service.client.get("/api/v1/provider-types/browser")
    assert response.status_code == 200
    items = response.json()["items"]
    for kind, config, timeout_field in (
        ("browserbase", {"project_id": "project"}, "timeout"),
        ("kernel", {"organization_id": "org"}, "timeout_seconds"),
        ("browser_use", {"project_id": "project"}, "timeout_minutes"),
        ("cloudflare", {"account_id": "a" * 32}, "keep_alive_seconds"),
    ):
        definition = next(item for item in items if item["type"] == kind)
        assert definition["supports_stop"] is False
        assert definition["supports_viewer"] is False
        assert timeout_field in definition["browser_recipe_schema"]["properties"]
        created = await service.client.post(
            f"{service.api}/browser-providers",
            json={"type": kind, "name": f"Cloud {kind}", "config": config, "credential": {"api_key": "fixture-secret"}},
        )
        assert created.status_code == 201
        account = created.json()
        assert account["credential_configured"] is True
        assert "fixture-secret" not in created.text
        browser = await service.client.post(
            f"{service.api}/browsers", json={"provider_id": account["id"], "name": f"Cloud browser {kind}"}
        )
        assert browser.status_code == 201


def test_cloud_definitions_available_without_local_browser_root() -> None:
    definitions = {definition.type: definition for definition in builtins(Browsers(root=None))}
    assert set(definitions) == {"browserbase", "kernel", "browser_use", "cloudflare"}
    for definition in definitions.values():
        definition.validate_domain()
        assert definition.credential_model is not None
        assert not definition.supports_stop and not definition.supports_viewer and not definition.supports_files
    bb = definitions["browserbase"]
    config = bb.configuration_model.model_validate({"project_id": "project"})
    assert bb.backend_identity(config) == {"project_id": "project"}
    kernel = definitions["kernel"]
    config = kernel.configuration_model.model_validate({"organization_id": "org"})
    assert kernel.backend_identity(config) == {"organization_id": "org", "project_id": None}
    browser_use = definitions["browser_use"]
    config = browser_use.configuration_model.model_validate({"project_id": "project"})
    assert browser_use.backend_identity(config) == {"project_id": "project"}


async def test_cloud_optional_operations_fail_explicitly() -> None:
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    from a13n_service.providers.browser.cloud import (
        Browserbase,
        BrowserbaseConfiguration,
        CloudAPI,
        Kernel,
        KernelConfiguration,
    )

    providers = [
        Browserbase(BrowserbaseConfiguration(project_id="project"), MagicMock(spec=CloudAPI)),
        Kernel(KernelConfiguration(organization_id="org"), MagicMock(spec=CloudAPI)),
    ]
    for provider in providers:
        operations = [
            provider.stop("allocation", {}),
            provider.start("allocation", {}, generation=1),
            provider.ensure_viewer({}, "grant", episode=1, expires_at=datetime.now(UTC)),
            provider.revoke_viewer({}, "grant", episode=1),
            provider.upload_file({}, "file", b"data"),
            provider.download_file({}, "guid", max_bytes=1),
        ]
        for operation in operations:
            with pytest.raises(NotImplementedError, match="not supported"):
                await operation
