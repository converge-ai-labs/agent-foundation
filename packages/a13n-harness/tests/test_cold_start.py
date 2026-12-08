import subprocess
import sys
import textwrap

import pytest


@pytest.mark.parametrize("cost", ["default", "disabled"])
def test_optional_sdks_stay_unloaded_through_first_run(cost: str) -> None:
    script = textwrap.dedent("""
        import asyncio
        import sys

        def assert_unloaded(stage):
            optional = ('pydantic_ai.mcp', 'fastmcp', 'a13n_envd_client')
            loaded = {
                name for name in sys.modules
                if any(name == package or name.startswith(package + '.') for package in optional)
            }
            assert not loaded, (stage, sorted(loaded))

        from a13n_harness.builder import HarnessBuilder
        assert_unloaded('import')

        from a13n_harness import AgentSpec, RunBindings
        from a13n_harness.pricing import NoModelCostCapability
        from pydantic_ai.models.test import TestModel

        capabilities = (NoModelCostCapability(),) if sys.argv[1] == 'disabled' else ()
        agent = HarnessBuilder().build(AgentSpec(), model=TestModel(), output_type=str, capabilities=capabilities)
        assert_unloaded('build')

        result = asyncio.run(agent.run('Hello', bindings=RunBindings.embedded()))
        assert result.status == 'completed'
        assert_unloaded('first run')
    """)
    result = subprocess.run([sys.executable, "-c", script, cost], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
