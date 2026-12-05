"""Exercise explicit JSON conversion across Harness runner and persistence boundaries."""

import json
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest
from a13n_harness import RunBindings

from .test_codeact import _codeact_tools, _local_environment
from .test_codeact_state import _code, _run, _values

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("runner", ["run_code"])
async def test_monty_data_processing_crosses_tools_as_explicit_json(runner: str, tmp_path: Path) -> None:
    received: list[Any] = []

    def echo(value: Any) -> Any:
        received.append(value)
        return value

    source = dedent("""\
        from dataclasses import dataclass
        from decimal import Decimal

        @dataclass
        class Item:
            price: str
            quantity: int = 2

            def total(self):
                return Decimal(self.price) * self.quantity

        item = Item("0.10")
        value = {"total": str(item.total())}
        value = await echo(value=value)
        await store(key="report", value=value)
    """)
    if runner == "run_program":
        (tmp_path / "report.codeact.py").write_text(
            "async def main(inputs):\n"
            + "".join(f"    {line}\n" for line in source.splitlines())
            + "    return value\n"
        )
        calls = [(runner, {"path": "report.codeact.py"})]
    else:
        calls = [_code(source + "value")]
    result, seen, _ = await _run(
        [*calls, _code('await load(key="report")')],
        capabilities=(_codeact_tools(echo, allowed=("echo",)),),
        bindings=RunBindings.embedded(environment=_local_environment(tmp_path)),
    )
    expected = {"total": "0.20"}
    assert received == [expected], [part.content for part in seen]
    assert [part.content for part in seen] == [expected, expected]
    assert _values(result.state) == {"report": expected}


async def test_program_supports_module_dataclasses_annotations_and_initialization(tmp_path: Path) -> None:
    source = dedent("""\
        from dataclasses import dataclass
        from decimal import Decimal
        from datetime import date
        import fnmatch
        import json

        @dataclass
        class Report:
            name: str
            total: str

        def build(price: str = str(Decimal("0.10"))) -> Report:
            return Report("report.csv", price)

        def to_json(report: Report) -> dict[str, str]:
            return {"name": report.name, "total": report.total}

        initialized = await load(key="initializations")
        await store(key="initializations", value=initialized + 1)
        report = build()

        async def main(inputs: dict[str, str]) -> dict[str, str]:
            assert fnmatch.fnmatchcase(report.name, "*.csv")
            assert date.fromtimestamp(0).isoformat() == "1970-01-01"
            encoded = json.dumps(report, default=to_json)
            return json.loads(encoded)
    """)
    (tmp_path / "report.codeact.py").write_text(source)
    _, seen, _ = await _run(
        [
            _code('await store(key="initializations", value=0)'),
            ("run_program", {"path": "report.codeact.py"}),
            ("run_program", {"path": "report.codeact.py"}),
            _code('await load(key="initializations")'),
        ],
        bindings=RunBindings.embedded(environment=_local_environment(tmp_path)),
    )
    assert [part.content for part in seen[1:]] == [
        {"name": "report.csv", "total": "0.10"},
        {"name": "report.csv", "total": "0.10"},
        2,
    ]


@pytest.mark.parametrize(
    "source,exception_type,line",
    [
        ("x =", "SyntaxError", 1),
        ('raise ValueError("private-error-value")', "ValueError", 1),
    ],
)
async def test_failure_reports_exception_and_location_without_exception_values(source, exception_type, line) -> None:
    _, seen, _ = await _run([_code(source)])
    payload = json.loads(seen[0].content)
    assert payload["error"]["exception_type"] == exception_type
    assert payload["error"]["location"]["line"] == line
    assert payload["error"]["location"]["column"] > 0
    assert payload["error"]["inline_state"] == "reset"
    assert "private-error-value" not in seen[0].content
    assert "missing_value" not in seen[0].content
    assert len(seen[0].content.encode("utf-8")) <= 4096


@pytest.mark.parametrize(
    ("catch_error", "call"),
    [
        (False, 'await checked(values={"private-key-secret": "private-value"})'),
    ],
)
async def test_validation_diagnostics_omit_caller_controlled_locations(call: str, catch_error: bool) -> None:
    invoked = []

    def checked(values: dict[str, int]) -> dict[str, int]:
        invoked.append(True)
        return values

    source = f"try:\n    {call}\nexcept TypeError:\n    pass\n1 / 0" if catch_error else call
    _, seen, _ = await _run([_code(source)], capabilities=(_codeact_tools(checked, allowed=("checked",)),))
    payload = json.loads(seen[0].content)
    error = payload["error"]["nested_errors"][0]
    assert error["boundary"] == "arguments"
    assert "validation failed" in error["message"]
    assert "private-" not in seen[0].content
    assert payload["codeact"]["tool_call_count"] == 0
    assert invoked == []
    if catch_error:
        assert payload["error"]["exception_type"] == "ZeroDivisionError"


async def test_deep_ast_is_rejected_and_next_feed_can_run() -> None:
    _, seen, _ = await _run([_code("1+" * 3000 + "1"), _code("42")])
    assert seen[0].outcome == "failed"
    error = json.loads(seen[0].content)["error"]
    assert error["exception_type"] == "SyntaxError"
    assert error["inline_state"] == "reset"
    assert seen[1].content == 42


async def test_queued_argument_bytes_are_charged_once_before_dispatch() -> None:
    from a13n_harness.codeact.config import CodeActConfig
    from a13n_harness.codeact.values import bounded_json_size

    dispatched: list[str] = []

    async def work(text: str) -> str:
        dispatched.append(text)
        return "ok"

    payload = "x" * 60
    arg_bytes = bounded_json_size({"text": payload}, 1024)
    # Fits 2 calls' arguments + results, but rejects a 3rd queued call's arguments
    # before dispatch (and would fail on call 2 if arguments were charged twice).
    budget_bytes = arg_bytes * 2 + 40

    source = dedent(f"""\
        import asyncio
        p = {payload!r}
        async def call_one():
            return await work(text=p)
        t1 = asyncio.create_task(call_one())
        t2 = asyncio.create_task(call_one())
        t3 = asyncio.create_task(call_one())
        await asyncio.gather(t1, t2, t3)
    """)

    _, seen, _ = await _run(
        [_code(source), _code("await work(text='small')")],
        config=CodeActConfig(max_concurrency=1, max_output_bytes=budget_bytes),
        capabilities=(_codeact_tools(work, allowed=("work",)),),
    )

    assert seen[0].outcome == "failed"
    error = json.loads(seen[0].content)["error"]
    assert any(item["boundary"] == "arguments" and item["ordinal"] == 3 for item in error["nested_errors"])
    # The 3rd queued call was rejected on argument bytes before dispatch; calls 1 and 2 fit.
    assert dispatched.count(payload) <= 2
    # The recovery feed is a separate invocation and must dispatch successfully.
    assert dispatched[-1] == "small"
    assert seen[1].content == "ok"

    # The same budget fits two calls and their results, but not a double charge.
    dispatched.clear()
    two_calls = dedent(f"""\
        import asyncio
        p = {payload!r}
        async def call_one():
            return await work(text=p)
        await asyncio.gather(call_one(), call_one())
    """)
    _, ok_seen, _ = await _run(
        [_code(two_calls)],
        config=CodeActConfig(max_concurrency=1, max_output_bytes=budget_bytes),
        capabilities=(_codeact_tools(work, allowed=("work",)),),
    )
    assert ok_seen[0].content == ["ok", "ok"]
    assert len(dispatched) == 2
