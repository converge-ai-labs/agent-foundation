"""Import-time defaults are applied before loading Pydantic AI."""

from __future__ import annotations

import os
import subprocess
import sys


def test_pydantic_ai_banner_default_preserves_explicit_values() -> None:
    script = """
import os
import sys

class ReachedPydanticAI(Exception):
    pass

expected = sys.argv[1]
def check_import(event, args):
    if event == "import" and args[0] == "pydantic_ai":
        assert os.environ["PYDANTIC_AI_NO_BANNER"] == expected
        raise ReachedPydanticAI

sys.addaudithook(check_import)
import a13n_harness  # Provider-only imports must stay inert.
try:
    from a13n_harness import HarnessBuilder
except ReachedPydanticAI:
    pass
else:
    raise AssertionError("Expected HarnessBuilder to import Pydantic AI")
"""
    for value in (None, "0", ""):
        env = os.environ.copy()
        if value is None:
            env.pop("PYDANTIC_AI_NO_BANNER", None)
        else:
            env["PYDANTIC_AI_NO_BANNER"] = value
        subprocess.run([sys.executable, "-c", script, "1" if value is None else value], env=env, check=True, timeout=60)
