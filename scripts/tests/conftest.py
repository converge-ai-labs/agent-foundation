"""Resolve repository tooling when collected with the pytest console entry point."""

import sys
from pathlib import Path

# The repository's dev helpers are source-only, and importlib mode leaves sys.path unchanged.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
