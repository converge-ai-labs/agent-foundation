"""Environment metadata remains usable without Service and without vendor SDKs."""

import sys


def test_public_contracts_and_builtins_do_not_import_service_databases_or_vendor_sdks() -> None:
    forbidden = {"a13n_service", "a13n_harness_ui", "sqlalchemy", "psycopg", "docker", "e2b", "modal", "boxd"}
    before = {name.split(".")[0] for name in sys.modules}
    from a13n_harness.environment import EnvironmentConnector, EnvironmentExecution
    from a13n_harness.providers.environment.builtins import BUILT_IN_ENVIRONMENT_PROVIDERS

    assert EnvironmentConnector is not None and EnvironmentExecution is not None
    assert len(BUILT_IN_ENVIRONMENT_PROVIDERS) == 11
    for definition in BUILT_IN_ENVIRONMENT_PROVIDERS:
        assert not hasattr(definition, "open_provider")
        assert not hasattr(definition, "provider_factory")
        definition.configuration_model.model_json_schema()
        definition.environment_model.model_json_schema()
        if definition.credential_model:
            definition.credential_model.model_json_schema()
    added = {name.split(".")[0] for name in sys.modules} - before
    assert not forbidden.intersection(added)
