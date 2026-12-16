"""Check the shipped migration graphs without opening a database."""

from __future__ import annotations

import sys
from collections.abc import Iterable

from alembic.config import Config
from alembic.script import ScriptDirectory


def check_graphs(graphs: Iterable[tuple[str, ScriptDirectory]]) -> int:
    failed = False
    for name, scripts in graphs:
        heads = sorted(scripts.get_heads())
        if len(heads) == 1:
            print(f"{name}: one migration head ({heads[0]})")
            continue
        failed = True
        print(f"{name}: expected one migration head; found {len(heads)}", file=sys.stderr)
        for head in heads:
            revision = scripts.get_revision(head)
            assert revision is not None
            print(f"  {head}: {revision.path}", file=sys.stderr)
        print(
            "Reconcile concurrent branches with a reviewed Alembic merge revision, "
            "then rerun this check. Preserve revisions that may already be applied.",
            file=sys.stderr,
        )
    return int(failed)


def repository_graphs() -> tuple[tuple[str, ScriptDirectory], ...]:
    # Both shipped graphs use Alembic's standard versions/ directory. Read the
    # packaged revisions directly; runtime configuration also assembles ORM metadata.
    graphs = []
    for name, location in (
        ("Harness UI", "a13n_harness_ui:storage/migrations"),
        ("Service OSS", "a13n_service:migrations"),
    ):
        config = Config()
        config.set_main_option("script_location", location)
        graphs.append((name, ScriptDirectory.from_config(config)))
    return tuple(graphs)


def main() -> int:
    return check_graphs(repository_graphs())


if __name__ == "__main__":
    raise SystemExit(main())
