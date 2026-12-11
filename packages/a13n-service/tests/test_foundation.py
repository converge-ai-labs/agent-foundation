"""The assembled control process serves authenticated requests over the template schema."""

import pytest
from a13n_service.infra.errors import ServiceError, at_field, invalid
from a13n_service.settings import Settings

pytestmark = pytest.mark.anyio


@pytest.fixture(scope="module")
def contract(service_app) -> dict:
    """The OpenAPI document, generated once for the contract checks."""
    return service_app(settings=Settings()).openapi()


async def test_control_process_is_ready_and_authenticates(service) -> None:  # type: ignore[no-untyped-def]
    assert (await service.client.get("/healthz")).json()["role"] == "control"
    ready = await service.client.get("/readyz")
    assert ready.status_code == 200, ready.text
    me = await service.client.get("/api/v1/users/me")
    assert me.status_code == 200, me.text
    assert me.json()["email"] == "admin@example.com"


async def test_losing_redis_degrades_readiness_without_failing_it(service, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async def unreachable() -> None:
        raise ConnectionError("redis is down")

    monkeypatch.setattr(service.runtime.redis, "ping", unreachable)
    ready = await service.client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "role": "control", "degraded": ["redis"]}


async def test_page_limits_are_bounded(service) -> None:  # type: ignore[no-untyped-def]
    assert (await service.client.get("/api/v1/workspaces", params={"limit": 100})).status_code == 200
    refused = await service.client.get("/api/v1/workspaces", params={"limit": 101})
    assert refused.status_code == 400 and refused.json()["error"]["details"]["fields"][0]["field"] == "query.limit"


def test_contract_describes_failures_and_credentials_as_sent(contract: dict) -> None:
    error = {"$ref": "#/components/responses/Error"}
    assert {"HTTPValidationError", "ValidationError"}.isdisjoint(contract["components"]["schemas"])
    assert contract["components"]["responses"]["Error"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorEnvelope"
    }
    for path, operations in contract["paths"].items():
        for operation in operations.values():
            assert "422" not in operation["responses"]
            if path.startswith("/api/"):
                assert operation["responses"]["default"] == error
    login = contract["paths"]["/api/v1/auth/login"]["post"]
    assert login["responses"]["400"] == error and "security" not in login
    profile = contract["paths"]["/api/v1/users/me"]
    assert profile["get"]["security"] == [{"apiKey": []}, {"loginSession": []}]
    assert profile["patch"]["security"] == [{"loginSession": [], "csrf": []}]
    schemes = contract["components"]["securitySchemes"]
    assert (schemes["loginSession"]["name"], schemes["csrf"]["name"]) == ("__Host-a13n_session", "X-CSRF-Token")


def test_contract_describes_binary_downloads(contract: dict) -> None:
    paths = contract["paths"]
    downloads = {
        "/assets/{asset_id}/content": "*/*",
        "/skills/{skill_id}/revisions/{revision_id}/content": "application/zip",
        "/skills/{skill_id}/revisions/{revision_id}/files/{path}": "application/octet-stream",
    }
    for path, media_type in downloads.items():
        responses = paths[f"/api/v1{path}"]["get"]["responses"]
        assert responses["200"]["content"] == {media_type: {"schema": {"type": "string", "format": "binary"}}}
        assert responses["default"] == {"$ref": "#/components/responses/Error"}


def test_contract_describes_idempotent_creation_and_replay(contract: dict) -> None:
    paths = contract["paths"]
    submissions = {
        "/threads": "Submitted",
        "/threads/{thread_id}/inbox": "Submitted",
        "/runs/{run_id}/fork": "Submitted",
        "/runs/{run_id}/resume": "RunView",
    }
    for path, model in submissions.items():
        operation = paths[f"/api/v1{path}"]["post"]
        for status in ("200", "201"):
            assert operation["responses"][status]["content"]["application/json"]["schema"] == {
                "$ref": f"#/components/schemas/{model}"
            }
        key = next(parameter for parameter in operation["parameters"] if parameter["name"] == "Idempotency-Key")
        assert key["in"] == "header" and key["required"] is True


def test_contract_authentication_and_tags_match_route_admission(contract: dict) -> None:
    paths = contract["paths"]
    login = {"loginSession": []}
    csrf = {**login, "csrf": []}
    bearer = {"apiKey": []}
    assert paths["/api/v1/auth/session"]["get"]["security"] == [login]
    assert paths["/api/v1/users/me/keys"]["post"]["security"] == [csrf]
    assert paths["/api/v1/users/me/keys/{key_id}"]["delete"]["security"] == [bearer, csrf]
    assert paths["/api/v1/connections/{connection_id}/authorize"]["post"]["security"] == [bearer, csrf]
    realtime = paths["/api/v1/realtime"]["get"]
    ticket = paths["/api/v1/realtime/sessions"]["post"]
    assert realtime["security"] == [bearer, login] and realtime["tags"] == ["realtime"]
    assert ticket["security"] == [bearer, csrf] and ticket["tags"] == ["realtime"]
    pairing = "/api/v1/client-environments/pairings/{pairing_id}"
    assert paths[pairing]["get"]["security"] == [login]
    assert paths[pairing + "/approve"]["post"]["security"] == [csrf]
    for name in ("claim", "recognize"):
        assert paths[f"{pairing}/{name}"]["post"]["security"] == [{"deviceCredential": []}]
    scheme = contract["components"]["securitySchemes"]["deviceCredential"]
    assert (scheme["type"], scheme["in"], scheme["name"]) == ("apiKey", "header", "X-A13n-Device-Credential")
    assert "Bearer <token>" in scheme["description"]
    assert paths["/api/v1/users/me"]["patch"]["tags"] == ["tenancy"]
    for operations in paths.values():
        for operation in operations.values():
            assert "x-a13n-login-session-only" not in operation
            assert "x-a13n-platform" not in operation
            assert all(tag == tag.lower() and " " not in tag for tag in operation.get("tags", ()))
    schemas = contract["components"]["schemas"]
    assert {
        "BrowserTakeover",
        "BrowserViewer",
        "DesktopTakeover",
        "DesktopViewer",
        "RunCompact",
        "RunSummary",
    } <= schemas.keys()
    assert not any(name.startswith("a13n_service__") for name in schemas)


def test_contract_declares_returned_etags(contract: dict) -> None:
    paths = contract["paths"]
    cases = (
        ("/api/v1/models/{key}", "get", ("200",)),
        ("/api/v1/threads", "post", ("200", "201")),
        ("/api/v1/runs/{run_id}/resume", "post", ("200", "201")),
        ("/api/v1/agents/{agent_id}/revisions", "post", ("200", "201")),
        ("/api/v1/skills/{skill_id}/revisions", "post", ("200", "201")),
        ("/api/v1/schedules/{schedule_id}/archive", "post", ("200",)),
        ("/api/v1/assets/{asset_id}/retire", "post", ("200",)),
    )
    for path, method, statuses in cases:
        for status in statuses:
            reply = paths[path][method]["responses"][status]
            assert reply["headers"]["ETag"]["schema"]["type"] == "string"
            assert "application/json" in reply["content"]
    mount_removal = next(
        op["delete"]["responses"]["204"]
        for op in paths.values()
        if op.get("delete", {}).get("operationId") == "remove_environment_mount"
    )
    assert "ETag" in mount_removal["headers"] and "content" not in mount_removal


def test_route_field_errors_preserve_structured_details_without_copying_prose() -> None:
    with pytest.raises(ServiceError) as raised, at_field("config.model"):
        raise ServiceError("not_found", "Unexpected provider diagnostic", {"kind": "model", "id": "model_example"})
    assert raised.value.code == "invalid_argument"
    assert raised.value.details == {
        "fields": [{"field": "config.model", "reason": "not_found"}],
        "kind": "model",
        "id": "model_example",
    }
    with pytest.raises(ServiceError) as nested, at_field("revision.config.name"):
        raise invalid("name", "already_used", message="Another diagnostic")
    assert nested.value.details == {"fields": [{"field": "revision.config.name", "reason": "already_used"}]}


def test_patch_schema_documents_omission_and_clearability(contract: dict) -> None:
    schema = contract["components"]["schemas"]["ModelUpdate"]
    assert not schema.get("required")
    fields = schema["properties"]
    assert fields["enabled"]["type"] == "boolean" and "default" not in fields["enabled"]
    assert {item["type"] for item in fields["description"]["anyOf"]} == {"string", "null"}


def test_retry_metadata_distinguishes_reads_streams_and_replay(contract: dict) -> None:
    operations = {
        operation["operationId"]: operation for methods in contract["paths"].values() for operation in methods.values()
    }
    for name in ("complete_authorization", "session_stream", "thread_stream"):
        assert operations[name]["x-a13n-retry"] == "none"
    for name in ("create_finding", "cancel_tool_execution", "respond_to_tool_execution"):
        assert operations[name]["x-a13n-safe-repeat"] is True
