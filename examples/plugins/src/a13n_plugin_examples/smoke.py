"""Exercise the installed offline plugin examples in one interpreter."""

import runpy
from importlib.metadata import distribution

_EXPECTED = {
    "plugin-example-capability-agent-spec",
    "plugin-example-capability-code",
    "plugin-example-environment-entrypoint",
    "plugin-example-environment-code",
    "plugin-example-environment-extension-entrypoint",
    "plugin-example-environment-extension-code",
    "plugin-example-harness-entrypoint",
    "plugin-example-harness-code",
}


def main() -> None:
    scripts = distribution("a13n-plugin-examples").entry_points.select(group="console_scripts")
    missing = _EXPECTED - scripts.names
    if missing:
        raise RuntimeError(f"Missing installed example entry points: {', '.join(sorted(missing))}")
    for script in scripts:
        print(f"==> {script.name}", flush=True)
        result = script.load()()
        if result is not None and result != 0:
            raise SystemExit(result)
    runpy.run_module("a13n_plugin_examples.demo_web", run_name="__main__")


if __name__ == "__main__":
    main()
