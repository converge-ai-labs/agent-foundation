"""Seeding and private resources against a real disposable instance: stores, migration, Service and model.

It drives the same functions `make dev-reset STATE=seeded` uses, under a temporary checkout with its own Compose
project, so it never touches a developer's instance. Requires Docker.
"""

import json
from collections.abc import Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from unittest.mock import Mock

import pytest

from dev.service import dev_resources, lifecycle, stores
from dev.service.api import Api
from dev.service.applications import applications, create_administrator, migrate
from dev.service.checkout import ADMIN_EMAIL, ADMIN_PASSWORD, Checkout
from dev.service.seed import seed, write_report
from dev.service.seed_providers import seed_providers
from dev.service.seed_verify import verify

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def instance(checkout_root: Path) -> Iterator[Checkout]:
    checkout = Checkout.resolve(checkout_root)
    checkout.write_settings({"trace_backend": "none"})
    try:
        stores.start(checkout.instance)
        migrate(checkout)
        assert create_administrator(checkout) is True
        assert create_administrator(checkout) is False
        yield checkout
    finally:
        stores.delete(checkout.instance)


def running(checkout: Checkout) -> AbstractContextManager[None]:
    # The application commands import repository code, so they run from the repository root.
    return lifecycle.running(ROOT, applications(checkout, console=False), checkout.logs)


@pytest.mark.timeout(300)
def test_seeded_state_verifies_after_a_restart_and_private_resources_apply_once(
    instance: Checkout, tmp_path: Path
) -> None:
    with running(instance), Api(instance.service_url) as api:
        api.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        api.workspace_id = api.first_workspace()["id"]
        [local_provider] = api.items("/api/v1/environment-providers")
        [local_template] = api.items("/api/v1/environment-templates")
        assert local_provider["type"] == "local" and local_provider["created_by_id"] is None
        assert local_template["provider_id"] == local_provider["id"]
        seeded = seed(api, instance)
        assert "cloudflare" in {item["type"] for item in api.get("/api/v1/provider-types/environment")["items"]}
        assert "cloudflare" not in {item["type"] for item in api.items("/api/v1/environment-providers")}
        modal = next(
            template
            for template in api.items("/api/v1/environment-templates")
            if template.get("labels", {}).get("runtime") == "modal"
        )
        assert modal["config"]["recipe"]["envd_management"] == "preinstalled"
        assert modal["config"]["recipe"]["startup_command"] == ["/usr/local/bin/start-envd"]
        assert api.get(f"/api/v1/environment-templates/{local_template['id']}") == local_template
    # `make dev` starts the applications again, so what the fixtures hold must outlive their processes.
    with running(instance), Api(instance.service_url) as api:
        api.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        checks = verify(api, seeded)
        assert [name for name, passed in checks if not passed] == []
        write_report(instance.seed_report, instance.console_url, seeded, checks)

        resources = tmp_path / "dev-resources.toml"
        resources.write_text(f"""version = 1
[[model_providers]]
type = "openai"
name = "Private scripted"
configuration = {{ base_url = "{instance.model_url}" }}
credential = {{ api_key = "sk-private-one" }}

[[model_providers.models]]
key = "private-scripted"
name = "Private scripted"
upstream_model = "local-scripted"

[[web_providers]]
type = "brave"
name = "Brave (blank)"
credential = {{ api_key = "" }}
""")
        resources.chmod(0o600)

        assert dev_resources.apply_to(instance, resources) == "1 model providers, 1 models"
        providers = api.items("/api/v1/model-providers")
        provider = next(item for item in providers if item["name"] == "Private scripted")
        assert provider["credential_configured"] and provider["workspace_id"] == seeded.workspace
        assert api.get("/api/v1/models/private-scripted")["provider_id"] == provider["id"]
        assert "Brave (blank)" not in {item["name"] for item in api.items("/api/v1/web-providers")}
        digests = (instance.state / "dev-resources.json").read_text()
        assert "sk-private-one" not in digests

        dev_resources.apply_to(instance, resources)
        path = f"/api/v1/model-providers/{provider['id']}"
        assert api.get(path)["version"] == provider["version"]

        resources.write_text(resources.read_text().replace("sk-private-one", "sk-private-two"))
        dev_resources.apply_to(instance, resources)
        assert api.get(path)["version"] > provider["version"]
        assert json.loads((instance.state / "dev-resources.json").read_text()) != json.loads(digests)


def test_provider_seed_uses_the_discovered_credential_and_model_contract() -> None:
    api = Mock(spec=Api)
    model_type = {
        "credential_schema": {"type": "object"},
        "authentication": {"mode": "required"},
        "default_model_api": "openai.chat_completions",
    }
    environment_type = {"credential_schema": None, "authentication": {"mode": "forbidden"}}
    discoveries = {
        "/api/v1/provider-types/model": [
            dict(model_type, type="openrouter", display_name="OpenRouter", catalog_providers=["openrouter"]),
            dict(model_type, type="minimax", display_name="MiniMax"),
            dict(
                model_type,
                type="google_ai_plan",
                display_name="Google AI Plan",
                authentication={"mode": "optional"},
                oauth_scheme="google-ai-plan",
                default_model_api="google.interactions",
            ),
        ],
        "/api/v1/provider-types/environment": [
            dict(environment_type, type="local", display_name="Local"),
            dict(environment_type, type="cloudflare", display_name="Cloudflare"),
            dict(environment_type, type="docker", display_name="Docker"),
        ],
    }
    api.get.side_effect = lambda path: {"items": discoveries.get(path, [])}
    api.post.side_effect = lambda path, body: dict(body, id=body.get("type") or body["key"])
    api.patch.side_effect = lambda path, resource, patch: resource | patch

    accounts = seed_providers(api)

    assert set(accounts["environment"]) == {"docker"}
    assert accounts["environment"]["docker"]["credential"] is None
    assert accounts["environment"]["docker"]["name"] == "Docker"
    assert accounts["model"]["openrouter"]["credential"]["api_key"] == "fictional-not-a-real-key"
    assert accounts["model"]["openrouter"]["extra_headers"] == {"x-title": "Northstar Studio"}
    assert accounts["model"]["minimax"]["enabled"] is False
    assert accounts["model"]["google_ai_plan"]["credential"] == {
        "client_id": "fictional-google-ai-plan-client",
        "client_secret": "fictional-not-a-real-key",
    }
    assert api.patch.call_args.args[0] == "/api/v1/model-providers/minimax"
    models = [call.args[1] for call in api.post.call_args_list if call.args[0] == "/api/v1/models"]
    assert [model["key"] for model in models] == [
        "fictional-openrouter",
        "fictional-minimax",
        "fictional-google-ai-plan",
    ]
    assert models[2]["config"]["model_api"] == "google.interactions"
    assert all(model["enabled"] is False for model in models)
    assert models[0]["catalog_ref"] == {"provider": "openrouter", "model": "anthropic/claude-opus-5"}
    assert models[1]["catalog_ref"] is None
