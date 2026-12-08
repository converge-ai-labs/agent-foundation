"""Launch authority stays fixed; Session credential values stay runtime-only."""

import json
from pathlib import Path

import pytest
from a13n_envd_client import EIPSessionStateError
from a13n_envd_client.eip.v1 import (
    DisabledSandbox,
    EgressMode,
    ExecutionBackend,
    ExecutionBoundary,
    GrantAccess,
    RestrictedSandbox,
    SandboxGrant,
)
from a13n_harness.environment.envd_policy import (
    EnvdBoundaryRequirement,
    EnvdEgressConfiguration,
    EnvdSessionConfiguration,
    EnvironmentEnvdCredentialResolver,
    resolve_egress,
)
from a13n_harness.providers.environment.local_envd._daemon import _daemon_environment, _write_private_bootstrap
from a13n_harness.providers.environment.local_envd.configuration import LocalEnvdLaunchConfiguration
from pydantic import ValidationError

pytestmark = pytest.mark.anyio


def test_execution_uid_and_gid_are_configured_together():
    with pytest.raises(ValidationError, match="configured together"):
        LocalEnvdLaunchConfiguration.model_validate({"execution": {"uid": 1000}})


def test_egress_must_be_explicit_and_rejects_unknown_keys():
    for value in ({}, {"allow_hosts": []}, {"destinations": {"mode": "public"}, "unrestricted": True}):
        with pytest.raises(ValidationError):
            EnvdEgressConfiguration.model_validate(value)


async def test_credential_references_are_resolved_afresh_and_never_in_launch(tmp_path, monkeypatch):
    configuration = EnvdEgressConfiguration.model_validate(
        {
            "destinations": {"mode": "allowlist", "hosts": ["api.example.com"]},
            "secrets": [
                {
                    "env": "PAYLOAD_TOKEN",
                    "source": {"kind": "environment", "name": "HOST_CREDENTIAL"},
                    "inject_hosts": ["api.example.com"],
                }
            ],
        }
    )
    resolver = EnvironmentEnvdCredentialResolver()
    monkeypatch.delenv("HOST_CREDENTIAL", raising=False)
    with pytest.raises(ValueError, match="unavailable"):
        await resolve_egress(configuration, resolver)
    monkeypatch.setenv("HOST_CREDENTIAL", "test-only-first-token")
    first = await resolve_egress(configuration, resolver)
    assert first is not None and first.secrets[0].value == "test-only-first-token"
    assert first.secrets[0].env == "PAYLOAD_TOKEN"
    monkeypatch.setenv("HOST_CREDENTIAL", "test-only-rotated-token")
    second = await resolve_egress(configuration, resolver)
    assert second is not None and second.secrets[0].value == "test-only-rotated-token"
    assert "test-only" not in configuration.model_dump_json()
    assert "test-only" not in repr(second)
    launch = LocalEnvdLaunchConfiguration.model_validate(
        {
            "default_working_directory": str(tmp_path),
            "egress": {"mode": "controlled"},
        }
    )
    runtime, config_file, _ = _write_private_bootstrap(tmp_path, launch)
    assert "HOST_CREDENTIAL" not in _daemon_environment(
        device_id="device-test", runtime_dir=runtime, configuration=launch
    )
    assert "PAYLOAD_TOKEN" not in config_file.read_text()
    assert "test-only" not in config_file.read_text()
    assert json.loads(config_file.read_text())["egress"] == {"mode": "controlled"}


def test_boundary_requirement_checks_canonical_grants_not_only_mode():
    sandbox = RestrictedSandbox(
        mode="restricted", grants=(SandboxGrant(path="/workspace", access=GrantAccess.READ_ONLY),)
    )
    requirement = EnvdBoundaryRequirement(sandbox=sandbox, egress=EgressMode.DENY, privilege_gain_blocked=True)
    boundary = ExecutionBoundary(
        sandbox=sandbox,
        egress=EgressMode.DENY,
        privilege_gain_blocked=True,
        backend=ExecutionBackend.LINUX_BUBBLEWRAP,
        policy_digest="a" * 64,
    )
    requirement.check(boundary)
    for update in (
        {"egress": EgressMode.INHERIT},
        {"sandbox": DisabledSandbox(mode="disabled")},
        {
            "sandbox": RestrictedSandbox(
                mode="restricted", grants=(SandboxGrant(path="/workspace", access=GrantAccess.READ_WRITE),)
            )
        },
        {"privilege_gain_blocked": False},
    ):
        with pytest.raises(EIPSessionStateError, match="boundary"):
            requirement.check(boundary.model_copy(update=update))


def test_native_launch_keeps_inherited_environment(monkeypatch):
    monkeypatch.setenv("NATIVE_TEST_VARIABLE", "kept")
    environment = _daemon_environment(
        device_id="device-test", runtime_dir=Path("/runtime"), configuration=LocalEnvdLaunchConfiguration()
    )
    assert environment["NATIVE_TEST_VARIABLE"] == "kept"


def test_filesystem_grants_survive_local_bootstrap_without_host_secrets(tmp_path, monkeypatch):
    from a13n_envd_client.eip.v1 import FilesystemSandbox
    from a13n_harness.providers.environment.local_envd._daemon import _canonical_configuration
    from a13n_harness.providers.environment.local_envd.configuration import local_envd_path

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    launch = _canonical_configuration(
        LocalEnvdLaunchConfiguration(
            default_working_directory=workspace,
            sandbox=FilesystemSandbox(
                mode="filesystem", grants=(SandboxGrant(path=local_envd_path(workspace), access=GrantAccess.READ_ONLY),)
            ),
        )
    )
    monkeypatch.setenv("HOST_ONLY_SECRET", "test-secret")
    runtime, config, _ = _write_private_bootstrap(tmp_path, launch)
    assert json.loads(config.read_text())["sandbox"] == {
        "mode": "filesystem",
        "grants": [{"path": str(workspace.resolve()), "access": "read_only"}],
    }
    environment = _daemon_environment(device_id="test", runtime_dir=runtime, configuration=launch)
    assert "HOST_ONLY_SECRET" not in environment


def test_host_identity_excludes_rotating_values_but_preserves_legacy_digest():
    import hashlib

    from a13n_envd_client.eip.v1 import SessionConfiguration
    from a13n_harness.environment.session_recovery import configuration_digest

    def configuration(value):
        return SessionConfiguration.model_validate(
            {
                "egress_mode": "controlled",
                "egress": {
                    "destinations": {"mode": "allowlist", "hosts": ["api.example.com"]},
                    "secrets": [{"env": "TOKEN", "value": value, "inject_hosts": ["api.example.com"]}],
                },
            }
        )

    first, rotated = configuration("first-private-token"), configuration("second-private-token")
    identity = "host-owned-canonical-selection-with-credential-reference"
    assert configuration_digest(first, identity=identity) == configuration_digest(rotated, identity=identity)
    assert configuration_digest(first, identity=identity) != configuration_digest(first, identity="other-selection")
    assert configuration_digest(first) != configuration_digest(rotated)
    assert configuration_digest(first) == hashlib.sha256(first.model_dump_json().encode()).hexdigest()


@pytest.mark.parametrize("backend", ["boxlite", "microsandbox"])
async def test_session_isolation_survives_host_resolution_and_changes_recovery_identity(backend):
    from a13n_harness.environment.session_recovery import configuration_digest

    value = {
        "working_directory": "/workspace",
        "isolation": {
            "mode": "vm",
            "backend": backend,
            "image": "example/worker:latest",
            "cpus": 2,
            "memory_mib": 1024,
            "mounts": [{"source": "/host/project", "target": "/workspace", "access": "read_write"}],
        },
    }
    selection = EnvdSessionConfiguration.model_validate(value)
    restored = EnvdSessionConfiguration.model_validate_json(selection.model_dump_json())
    resolved = await restored.resolve(EnvironmentEnvdCredentialResolver())
    assert resolved.model_dump(mode="json", exclude_none=True) == value
    assert resolved.isolation == selection.isolation
    changed = EnvdSessionConfiguration.model_validate(
        {**value, "isolation": {**value["isolation"], "memory_mib": 2048}}
    )
    assert configuration_digest(resolved) != configuration_digest(
        await changed.resolve(EnvironmentEnvdCredentialResolver())
    )
    assert configuration_digest(resolved) != configuration_digest(
        await EnvdSessionConfiguration().resolve(EnvironmentEnvdCredentialResolver())
    )
