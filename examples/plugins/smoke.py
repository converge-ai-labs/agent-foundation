"""Run the installed offline example entry points with one Harness import."""

import asyncio
from importlib.metadata import distribution

from a13n_plugin_examples.demo_web import run_web_demo


def main() -> None:
    commands = distribution("a13n-plugin-examples").entry_points.select(group="console_scripts")
    for example, modes in (
        ("capability", ("agent-spec", "code")),
        ("environment", ("entrypoint", "code")),
        ("environment-extension", ("entrypoint", "code")),
        ("harness", ("entrypoint", "code")),
    ):
        for mode in modes:
            command = commands[f"plugin-example-{example}-{mode}"].load()
            try:
                status = command()
            except SystemExit as exit_signal:
                status = exit_signal.code
            # A successful CLI exit finishes this example; every other status fails the gate.
            if status is not None and not (isinstance(status, int) and status == 0):
                raise SystemExit(status)
    print(asyncio.run(run_web_demo()))


if __name__ == "__main__":
    main()
