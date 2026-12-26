"""Settings load strictly from TOML plus `A13N_<SECTION>__<FIELD>` overrides and refuse bounds that do not nest."""

import json
from pathlib import Path

import pytest
from a13n_logging import LogFormat
from a13n_service.settings import Objects, Server, Settings, Worker, load_settings
from jsonschema import Draft202012Validator
from pydantic import ValidationError


def test_environment_overrides_the_file_and_unknown_keys_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_environment: None
) -> None:
    assert load_settings().worker.slots == 128
    config = tmp_path / "service.toml"
    config.write_text('[worker]\nslots = 2\n[telemetry]\nlog_format = "pretty"\n')
    assert load_settings(config).worker.slots == 2
    monkeypatch.setenv("A13N_OTLP_TRACES_MAX_REQUEST_BYTES", "4194304")
    monkeypatch.setenv("A13N_WORKER__SLOTS", "1024")
    loaded = load_settings(config)
    assert (loaded.worker.slots, loaded.telemetry.log_format) == (1024, LogFormat.pretty)
    monkeypatch.setenv("A13N_WORKER__SLOT", "6")
    with pytest.raises(ValueError, match=r"worker\.slot"):
        load_settings(config)
    monkeypatch.delenv("A13N_WORKER__SLOT")
    monkeypatch.setenv("A13N_WORKERS__SLOTS", "6")
    with pytest.raises(ValueError, match="Unknown Service setting"):
        load_settings(config)


@pytest.mark.parametrize("value", ["null", ""])
def test_secret_store_polling_can_be_disabled_by_environment(value, monkeypatch, clean_environment):
    assert load_settings().secrets.refresh_seconds == 300.0
    monkeypatch.setenv("A13N_SECRETS__REFRESH_SECONDS", value)
    monkeypatch.setenv("A13N_SECRETS__OPERATION_SECONDS", "12.5")
    settings = load_settings()
    assert settings.secrets.refresh_seconds is None
    assert settings.secrets.operation_seconds == 12.5


def test_invalid_secret_store_profile_names_fail_settings_load(monkeypatch, clean_environment):
    profile = {
        "type": "vault_kv2",
        "config": {"url": "https://example.com"},
        "credential": {"mode": "token", "token": "fixture-token"},
        "key_prefix_template": "tenant/{workspace_id}",
    }
    monkeypatch.setenv("A13N_SECRETS__PROFILES", json.dumps({"bad/name": profile}))
    with pytest.raises(ValidationError, match="string_pattern_mismatch"):
        load_settings()


def test_composer_prefers_claude_5_6_with_existing_fallbacks(clean_environment: None) -> None:
    assert load_settings().composer.models == (
        "claude-opus-5-6",
        "claude-sonnet-5-6",
        "gpt-5.6-luna",
        "claude-sonnet-5-5",
        "claude-sonnet-5",
        "deepseek-v4.1-flash",
        "gemini-3.8-flash",
    )


def test_model_recovery_defaults_and_environment_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_environment: None
) -> None:
    worker = load_settings().worker
    assert (
        worker.model_recovery_max_attempts,
        worker.model_recovery_backoff_initial_seconds,
        worker.model_recovery_backoff_max_seconds,
    ) == (8, 2.0, 60.0)
    config = tmp_path / "service.toml"
    config.write_text(
        "[worker]\nmodel_recovery_max_attempts = 10\n"
        "model_recovery_backoff_initial_seconds = 5\nmodel_recovery_backoff_max_seconds = 30\n"
    )
    monkeypatch.setenv("A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS", "12")
    assert load_settings(config).worker == Worker(
        model_recovery_max_attempts=12,
        model_recovery_backoff_initial_seconds=5,
        model_recovery_backoff_max_seconds=30,
    )
    monkeypatch.setenv("A13N_WORKER__MODEL_RECOVERY_BACKOFF_INITIAL_SECONDS", "3.5")
    monkeypatch.setenv("A13N_WORKER__MODEL_RECOVERY_BACKOFF_MAX_SECONDS", "45")
    assert load_settings(config).worker == Worker(
        model_recovery_max_attempts=12,
        model_recovery_backoff_initial_seconds=3.5,
        model_recovery_backoff_max_seconds=45,
    )


@pytest.mark.parametrize("attempts, initial, maximum", [(1, 0, 600), (20, 300, 0), (20, 300, 300)])
def test_model_recovery_accepts_bounds_and_zero_delay(attempts: int, initial: float, maximum: float) -> None:
    worker = Worker(
        model_recovery_max_attempts=attempts,
        model_recovery_backoff_initial_seconds=initial,
        model_recovery_backoff_max_seconds=maximum,
    )
    assert (
        worker.model_recovery_max_attempts,
        worker.model_recovery_backoff_initial_seconds,
        worker.model_recovery_backoff_max_seconds,
    ) == (
        attempts,
        initial,
        maximum,
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_attempts", 0),
        ("max_attempts", 21),
        ("backoff_initial_seconds", -1),
        ("backoff_initial_seconds", 301),
        ("backoff_max_seconds", -1),
        ("backoff_max_seconds", 601),
    ],
)
def test_model_recovery_rejects_out_of_bounds_values(field: str, value: int) -> None:
    field = f"model_recovery_{field}"
    with pytest.raises(ValidationError, match=field):
        Worker.model_validate({field: value})


def test_model_recovery_rejects_initial_delay_above_positive_cap() -> None:
    with pytest.raises(ValidationError, match="model_recovery_backoff_initial_seconds must not exceed"):
        Worker(model_recovery_backoff_initial_seconds=3, model_recovery_backoff_max_seconds=2)


def test_app_bootstrap_defaults_load_from_toml_and_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_environment: None
) -> None:
    assert load_settings().plugins.bootstrap_enabled_apps == ()
    config = tmp_path / "service.toml"
    config.write_text('[plugins]\nbootstrap_enabled_apps = ["acme.reports"]\n')
    assert load_settings(config).plugins.bootstrap_enabled_apps == ("acme.reports",)
    monkeypatch.setenv("A13N_PLUGINS__BOOTSTRAP_ENABLED_APPS", '["acme.audit", "acme.search"]')
    assert load_settings(config).plugins.bootstrap_enabled_apps == ("acme.audit", "acme.search")


def test_environment_variables_carry_lists_maps_and_sections_as_json(
    monkeypatch: pytest.MonkeyPatch, clean_environment: None
) -> None:
    key = "a" * 44
    for name, value in {
        "A13N_PLUGINS__KEYS": '["notes"]',
        "A13N_COMPOSER__MODELS": '["claude-sonnet-5"]',
        "A13N_ENVIRONMENTS__DOCKER_MOUNT_ROOTS": '["/srv/shared"]',
        "A13N_PROVIDERS__MCP_SERVERS": json.dumps(
            [
                {
                    "key": "docs",
                    "name": "Docs",
                    "description": "Docs search",
                    "url": "https://mcp.example.com/mcp",
                    "auth": "none",
                }
            ]
        ),
        "A13N_ENCRYPTION__ACTIVE_KEY_ID": "k",
        "A13N_ENCRYPTION__KEYS": f'{{"k": "{key}"}}',
        "A13N_AUTH__MAIL": '{"smtp_host": "127.0.0.1", "sender": "a13n@example.com"}',
        "A13N_MEMORY__DEFAULT_GUIDE": '{"record": "Keep one fact per record."}',
    }.items():
        monkeypatch.setenv(name, value)
    loaded = load_settings()
    assert (loaded.plugins.keys, loaded.composer.models) == (("notes",), ("claude-sonnet-5",))
    assert [str(root) for root in loaded.environments.docker_mount_roots] == ["/srv/shared"]
    assert [server.key for server in loaded.providers.mcp_servers] == ["docs"]
    assert loaded.encryption.keys["k"].get_secret_value() == key
    assert loaded.auth.mail.smtp_host == "127.0.0.1"
    assert loaded.memory.default_guide.record == "Keep one fact per record."


def test_oidc_provider_email_verification_loads_from_toml_and_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_environment: None
) -> None:
    config = tmp_path / "service.toml"
    config.write_text(
        '[auth.oidc]\ndefaults = [{workspace_id = "ws_test", role = "runner"}]\n'
        '[auth.oidc.providers.team]\nlabel = "Team"\nissuer = "https://idp.example.test"\n'
        'client_id = "console"\nclient_secret = "test-secret"\nrequire_email_verified = false\n'
    )
    assert load_settings(config).auth.oidc.providers["team"].require_email_verified is False

    provider = {
        "label": "Team",
        "issuer": "https://idp.example.test",
        "client_id": "console",
        "client_secret": "test-secret",
    }
    oidc = {
        "defaults": [{"workspace_id": "ws_test", "role": "runner"}],
        "providers": {
            "team": provider,
            "managed": {**provider, "require_email_verified": False},
        },
    }
    monkeypatch.setenv("A13N_AUTH__OIDC", json.dumps(oidc))
    providers = load_settings(config).auth.oidc.providers
    assert providers["team"].require_email_verified is True
    assert providers["managed"].require_email_verified is False


def test_app_bootstrap_defaults_do_not_reserve_the_app_plugins_extension_section(clean_environment: None) -> None:
    settings = load_settings(extensions={"app_plugins": Server})
    assert settings.extensions["app_plugins"] == Server()
    assert settings.plugins.bootstrap_enabled_apps == ()


def test_a_distribution_section_cannot_shadow_a_core_section() -> None:
    with pytest.raises(ValueError, match="shadow core sections"):
        load_settings(extensions={"server": Server})


@pytest.mark.parametrize(
    ("values", "refused"),
    [
        ({"worker": {"slots": 1025}}, "worker.slots"),
        ({"worker": {"scan_seconds": 2}}, "worker.scan_seconds"),
        ({"worker": {"lease_seconds": 3}}, "worker.authority_seconds"),
        ({"worker": {"lease_seconds": 12}}, "objects.timeout"),
        ({"outbox": {"by_kind": {"webhook": {"lease_seconds": 20}}}}, "control.webhook_timeout"),
        ({"worker": {"drain_seconds": 20}}, "worker.drain_seconds"),
        ({"control": {"inbox_bytes": 1048576}}, "worker.output_bytes"),
        ({"environments": {"scan_seconds": 30, "renewal_seconds": 60}}, r"environments.scan_seconds \+ 2"),
        ({"memory": {"always_load_bytes": 40000}}, "memory.always_load_bytes"),
        ({"memory": {"max_file_bytes": 2048, "frontmatter_bytes": 2048}}, "memory.frontmatter_bytes"),
        ({"memory": {"max_file_bytes": 1048576, "max_total_bytes": 65536}}, "memory.max_file_bytes"),
        ({"memory": {"default_guide": {"file": "old"}}}, "file"),
        ({"memory": {"default_guide": {"record": "x" * 16385}}}, "memory.default_guide.record"),
        ({"memory": {"record_chars": 8001}}, "record_chars"),
        ({"providers": {"operation_seconds": 30}}, "providers.operation_seconds"),
        ({"memory": {"mounts_per_thread": 33}}, "mounts_per_thread"),
        ({"telemetry": {"log_stdout": False}}, "telemetry.log_file"),
        ({"telemetry": {"log_file": "service.log", "log_file_backups": 0}}, "log_file_backups"),
        ({"server": {"port": 9464}, "telemetry": {"metrics_port": 9464}}, "telemetry.metrics_port"),
    ],
)
def test_bounds_must_nest(values: dict, refused: str) -> None:
    with pytest.raises(ValueError, match=refused):
        Settings.model_validate(values)


@pytest.mark.parametrize("style", ["auto", "virtual"])
def test_conflicting_object_addressing_fails(style: str) -> None:
    with pytest.raises(ValueError, match=r"objects\.path_style=true conflicts"):
        Settings.model_validate({"objects": {"path_style": True, "addressing_style": style}})


def test_object_addressing_environment_overrides_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_environment: None
) -> None:
    config = tmp_path / "service.toml"
    config.write_text('[objects]\naddressing_style = "auto"\n')
    monkeypatch.setenv("A13N_OBJECTS__ADDRESSING_STYLE", "virtual")
    assert load_settings(config).objects.effective_addressing_style == "virtual"
    monkeypatch.setenv("A13N_OBJECTS__ADDRESSING_STYLE", "unsupported")
    with pytest.raises(ValueError, match="addressing_style"):
        load_settings(config)


def test_upload_request_budget_follows_the_effective_file_limit() -> None:
    mib = 1024 * 1024
    assert Objects().upload_request_bytes == 10 * mib
    assert Objects(max_bytes=mib).upload_request_bytes == 3 * mib
    assert Objects(upload_bytes=mib).upload_request_bytes == 3 * mib


def test_a_key_file_replaces_the_key_ring() -> None:
    with pytest.raises(ValueError, match=r"encryption\.key_file excludes"):
        Settings.model_validate({"encryption": {"key_file": "/app/var/encryption.key", "active_key_id": "k"}})


def test_outbox_defaults_and_partial_kind_overrides(tmp_path: Path, monkeypatch, clean_environment: None) -> None:  # type: ignore[no-untyped-def]
    config = tmp_path / "outbox.toml"
    config.write_text(
        "[outbox.defaults]\nmax_attempts = 4\nparallel = 3\n[ outbox.by_kind.webhook ]\ndelivered_retention_seconds = 604800\n"
    )
    monkeypatch.setenv("A13N_OUTBOX__BY_KIND", '{"checkpoint_cleanup": {"parallel": 2, "max_attempts": 12}}')
    loaded = load_settings(config).outbox
    # The environment replaces this map; an explicit built-in default still overrides the shared default.
    assert loaded.policies["checkpoint_cleanup"].max_attempts == 12
    assert loaded.policies["checkpoint_cleanup"].parallel == 2
    assert loaded.policies["webhook"].parallel == 3
    assert loaded.policies["webhook"].delivered_retention_seconds == 86400
    assert loaded.policies["email"].max_attempts == 4


@pytest.mark.parametrize(
    "outbox",
    [
        {"by_kind": {"typo": {}}},
        {"defaults": {"max_attempt": 1}},
        {"by_kind": {"email": {"parallel": 33}}},
        {"defaults": {"batch": 2}, "by_kind": {"email": {"parallel": 2}}},
        {"purge_interval_seconds": 5},
    ],
)
def test_outbox_invalid_policy_fails_at_startup(outbox: dict) -> None:
    with pytest.raises(ValueError):
        Settings.model_validate({"outbox": outbox})


@pytest.mark.parametrize("enabled", [False, True])
def test_https_policy_environment_overrides_file(tmp_path, monkeypatch, clean_environment, enabled):
    config = tmp_path / "service.toml"
    config.write_text(f"[providers]\nrequire_https = {str(not enabled).lower()}\n")
    monkeypatch.setenv("A13N_PROVIDERS__REQUIRE_HTTPS", str(enabled).lower())
    assert load_settings(config).providers.endpoint_policy.require_https is enabled


@pytest.mark.parametrize("value", ["true", "false", " FALSE "])
def test_operator_tls_environment_is_recognized_without_a_service_schema_field(
    monkeypatch: pytest.MonkeyPatch, clean_environment: None, value: str
) -> None:
    monkeypatch.setenv("A13N_OUTBOUND_TLS_VERIFY", value)
    assert load_settings().providers.require_https is True
    monkeypatch.setenv("A13N_OUTBOUND_TLS_VERFY", "false")
    with pytest.raises(ValueError, match="Unknown Service setting"):
        load_settings()


@pytest.mark.parametrize("value", ["", "0", "off", "invalid"])
def test_invalid_operator_tls_environment_is_rejected_at_service_startup(
    monkeypatch: pytest.MonkeyPatch, clean_environment: None, value: str
) -> None:
    monkeypatch.setenv("A13N_OUTBOUND_TLS_VERIFY", value)
    with pytest.raises(ValueError, match=r"^A13N_OUTBOUND_TLS_VERIFY must be true or false$"):
        load_settings()


def test_chatgpt_loopback_callback_environment_override(tmp_path, monkeypatch, clean_environment):
    config = tmp_path / "chatgpt.toml"
    config.write_text('[providers]\nchatgpt_redirect_uri = "http://127.0.0.1:1555/auth/callback"\n')
    assert load_settings(config).providers.chatgpt_redirect_uri == "http://127.0.0.1:1555/auth/callback"
    monkeypatch.setenv("A13N_SERVER__PUBLIC_URL", "https://service.test")
    monkeypatch.setenv("A13N_PROVIDERS__CHATGPT_CLIENT_ID", "approved-client")
    monkeypatch.setenv("A13N_PROVIDERS__CHATGPT_REDIRECT_URI", "http://127.0.0.1:1666/auth/callback")
    loaded = load_settings(config)
    assert loaded.providers.chatgpt_client_id == "approved-client"
    assert loaded.providers.chatgpt_redirect_uri == "http://127.0.0.1:1666/auth/callback"


@pytest.mark.parametrize(
    "providers",
    [
        {"chatgpt_redirect_uri": "https://service.test/callback"},
        {"chatgpt_redirect_uri": "http://localhost:1555/auth/callback"},
        {"chatgpt_redirect_uri": "http://127.0.0.1:1555/custom/callback"},
        {"chatgpt_client_id": "dynamic_agent_client"},
        {"chatgpt_client_id": " "},
        {"chatgpt_client_id": "approved-client", "chatgpt_redirect_uri": "https://other.test/callback"},
        {"chatgpt_client_id": "approved-client", "chatgpt_redirect_uri": "https://service.test/callback?x=1"},
    ],
)
def test_invalid_chatgpt_callback_configuration_fails_at_startup(providers):
    with pytest.raises(ValueError, match="chatgpt"):
        Settings.model_validate({"server": {"public_url": "https://service.test"}, "providers": providers})


@pytest.mark.parametrize("value", ["true", "false", " FALSE "])
def test_harness_forwarding_default_does_not_change_service_category_switches(monkeypatch, clean_environment, value):
    monkeypatch.setenv("A13N_HARNESS_FORWARD_CONTEXT_HEADERS", value)
    settings = load_settings()
    assert settings.providers.forward_model_context_headers is True
    assert settings.providers.forward_mcp_context_headers is True
    monkeypatch.setenv("A13N_HARNESS_FORWARD_CONTEXT_HEADER", "false")
    with pytest.raises(ValueError, match="Unknown Service setting"):
        load_settings()


@pytest.mark.parametrize("value", ["", "0", "off", "invalid"])
def test_invalid_harness_forwarding_default_is_rejected_at_startup(monkeypatch, clean_environment, value):
    monkeypatch.setenv("A13N_HARNESS_FORWARD_CONTEXT_HEADERS", value)
    with pytest.raises(ValueError, match="A13N_HARNESS_FORWARD_CONTEXT_HEADERS must be true or false"):
        load_settings()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        # Each field has its own positive bound, but they share one integer parser.
        ("browser_control_min_seconds", 0),
        ("browser_control_max_seconds", 0),
        ("browser_control_seconds", 0),
        ("browser_control_min_seconds", True),
        ("browser_control_min_seconds", 300.0),
        ("browser_control_max_seconds", 300.0),
        ("browser_control_seconds", 300.0),
        ("browser_control_min_seconds", 1.5),
        ("browser_control_min_seconds", "1.5"),
    ],
)
def test_browser_control_policy_requires_positive_integers(field, value):
    with pytest.raises(ValueError):
        Settings.model_validate({"control": {field: value}})


@pytest.mark.parametrize(
    "bounds",
    [
        {"browser_control_min_seconds": 301},
        {"browser_control_max_seconds": 299},
        {"browser_control_min_seconds": 500, "browser_control_max_seconds": 400},
    ],
)
def test_browser_control_default_must_nest_in_configured_bounds(bounds):
    with pytest.raises(ValueError, match=r"control\.browser_control_min_seconds"):
        Settings.model_validate({"control": bounds})


def test_browser_control_policy_file_and_environment(tmp_path, monkeypatch, clean_environment):
    config = tmp_path / "browser.toml"
    config.write_text(
        "[control]\nbrowser_control_min_seconds = 10\nbrowser_control_max_seconds = 7200\nbrowser_control_seconds = 120\n"
    )
    policy = load_settings(config).control
    assert (policy.browser_control_min_seconds, policy.browser_control_seconds, policy.browser_control_max_seconds) == (
        10,
        120,
        7200,
    )
    for field, value in (("MIN", "1"), ("MAX", "9000")):
        monkeypatch.setenv(f"A13N_CONTROL__BROWSER_CONTROL_{field}_SECONDS", value)
    monkeypatch.setenv("A13N_CONTROL__BROWSER_CONTROL_SECONDS", "8000")
    policy = load_settings(config).control
    assert (policy.browser_control_min_seconds, policy.browser_control_seconds, policy.browser_control_max_seconds) == (
        1,
        8000,
        9000,
    )
    monkeypatch.setenv("A13N_CONTROL__BROWSER_CONTROL_SECONDS", "9001")
    with pytest.raises(ValueError, match=r"control\.browser_control_min_seconds"):
        load_settings(config)


def test_browser_control_max_rejects_unrepresentable_durations(tmp_path, clean_environment):
    config = tmp_path / "browser-limit.toml"
    config.write_text("[control]\nbrowser_control_max_seconds = 31536000\n")
    assert load_settings(config).control.browser_control_max_seconds == 31536000
    config.write_text("[control]\nbrowser_control_max_seconds = 31536001\n")
    with pytest.raises(ValueError, match="browser_control_max_seconds"):
        load_settings(config)
    config.write_text("[control]\nbrowser_control_max_seconds = 999999999999999999999\n")
    with pytest.raises(ValueError, match="browser_control_max_seconds"):
        load_settings(config)


def test_object_pool_environment_overrides_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_environment: None
) -> None:
    config = tmp_path / "service.toml"
    config.write_text("[objects]\nmax_pool_connections = 48\n")
    assert load_settings(config).objects.max_pool_connections == 48
    monkeypatch.setenv("A13N_OBJECTS__MAX_POOL_CONNECTIONS", "128")
    assert load_settings(config).objects.max_pool_connections == 128
    for invalid in ("0", "1025"):
        monkeypatch.setenv("A13N_OBJECTS__MAX_POOL_CONNECTIONS", invalid)
        with pytest.raises(ValueError, match="max_pool_connections"):
            load_settings(config)


def test_cleanup_pool_is_independent_and_environment_overrides_file(tmp_path, monkeypatch, clean_environment):
    assert load_settings().objects.cleanup_max_pool_connections == 4
    config = tmp_path / "cleanup.toml"
    config.write_text("[objects]\ncleanup_max_pool_connections = 8\n")
    assert load_settings(config).objects.cleanup_max_pool_connections == 8
    monkeypatch.setenv("A13N_OBJECTS__CLEANUP_MAX_POOL_CONNECTIONS", "2")
    objects = load_settings(config).objects
    assert objects.cleanup_max_pool_connections == 2 and objects.max_pool_connections == 32
    for invalid in ("0", "1025"):
        monkeypatch.setenv("A13N_OBJECTS__CLEANUP_MAX_POOL_CONNECTIONS", invalid)
        with pytest.raises(ValueError, match="cleanup_max_pool_connections"):
            load_settings(config)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, True), ("all", True), ("off", False), ("false", False), ("true", True), ("1h", "1h")],
)
def test_automatic_prompt_cache_toml_and_environment(tmp_path, monkeypatch, clean_environment, value, expected):
    configuration = tmp_path / "service.toml"
    toml = value if value in ("true", "false") else json.dumps(value)
    configuration.write_text("[providers]\n" + (f"auto_prompt_cache = {toml}\n" if value else ""))
    assert load_settings(configuration).providers.auto_prompt_cache.model_dump() == {
        "default": expected,
        "anthropic": None,
        "openai": None,
    }
    if value is not None:
        configuration.write_text('[providers.auto_prompt_cache]\nanthropic = "5m"\n')
        monkeypatch.setenv("A13N_PROVIDERS__AUTO_PROMPT_CACHE", value)
        assert load_settings(configuration).providers.auto_prompt_cache.model_dump() == {
            "default": expected,
            "anthropic": None,
            "openai": None,
        }


def test_automatic_prompt_cache_toml_table_and_environment_json(tmp_path, monkeypatch, clean_environment):
    configuration = tmp_path / "service.toml"
    configuration.write_text('[providers.auto_prompt_cache]\ndefault = "off"\nanthropic = "5m"\nopenai = "12h"\n')
    expected = {"default": False, "anthropic": "5m", "openai": "12h"}
    assert load_settings(configuration).providers.auto_prompt_cache.model_dump() == expected
    monkeypatch.setenv("A13N_PROVIDERS__AUTO_PROMPT_CACHE", '{"anthropic":"5m","openai":"12h"}')
    assert load_settings(configuration).providers.auto_prompt_cache.model_dump() == {**expected, "default": True}
    monkeypatch.setenv("A13N_PROVIDERS__AUTO_PROMPT_CACHE", '{"default":"all","anthropic":"off","openai":"all"}')
    assert load_settings(configuration).providers.auto_prompt_cache.model_dump() == {
        "default": True,
        "anthropic": False,
        "openai": True,
    }


@pytest.mark.parametrize(
    "value",
    ["24h", "0", "1", "anthropic", '{"anthropic":"12h"}', '{"openai":"5m"}', '{"unknown":false}', '{"default":0}'],
)
def test_automatic_prompt_cache_rejects_invalid_mode(monkeypatch, clean_environment, value):
    monkeypatch.setenv("A13N_PROVIDERS__AUTO_PROMPT_CACHE", value)
    with pytest.raises(ValueError, match="auto_prompt_cache"):
        load_settings()


@pytest.mark.parametrize(
    "policy, valid",
    [
        (True, True),
        (False, True),
        ("1h", True),
        ("off", True),
        ("all", True),
        ({"default": "off", "anthropic": "all", "openai": "12h"}, True),
        ({"anthropic": None, "openai": "off"}, True),
        (1, False),
        ("false", False),
        ("24h", False),
        ({"anthropic": "12h"}, False),
        ({"openai": "5m"}, False),
        ({"unknown": True}, False),
    ],
)
def test_prompt_cache_input_schema_matches_runtime(policy, valid):
    value = {"providers": {"auto_prompt_cache": policy}}
    assert Draft202012Validator(Settings.model_json_schema()).is_valid(value) is valid
    if valid:
        Settings.model_validate(value)
    else:
        with pytest.raises(ValueError, match="auto_prompt_cache"):
            Settings.model_validate(value)
