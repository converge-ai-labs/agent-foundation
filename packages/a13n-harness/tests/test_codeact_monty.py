"""Exercise explicit JSON conversion across Harness runner and persistence boundaries."""

import asyncio
import json
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest
from a13n_harness import RunBindings
from pydantic_ai.messages import ToolReturnPart

from .test_codeact import _codeact_tools, _local_environment
from .test_codeact_state import _code, _run, _values

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("runner", ["run_code", "run_program"])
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


@pytest.mark.parametrize("boundary", ["output", "argument", "store"])
async def test_decimal_requires_explicit_json_conversion(boundary: str) -> None:
    invoked: list[Any] = []

    def echo(value: Any) -> Any:
        invoked.append(value)
        return value

    expression = {
        "output": "amount",
        "argument": "await echo(value=amount)",
        "store": 'await store(key="invalid", value=amount)',
    }[boundary]
    result, seen, _ = await _run(
        [
            _code('from decimal import Decimal\namount = Decimal("0.1")\nstr(amount)'),
            _code('await store(key="saved", value=7)\n' + expression),
            _code("amount"),
            _code('await load(key="saved")'),
        ],
        capabilities=(_codeact_tools(echo, allowed=("echo",)),),
    )
    assert seen[0].content == "0.1"
    for part in seen[1:3]:
        assert isinstance(part, ToolReturnPart) and part.outcome == "failed"
    assert invoked == []
    assert seen[3].content == 7
    assert _values(result.state) == {"saved": 7}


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


async def test_program_initialization_effect_survives_failure_without_resetting_inline(tmp_path: Path) -> None:
    (tmp_path / "failed.codeact.py").write_text(
        'await store(key="saved", value=7)\n'
        'raise ValueError("private-init-value")\n'
        "async def main(inputs):\n    return 42\n"
    )
    _, seen, _ = await _run(
        [
            _code("previous = 3"),
            ("run_program", {"path": "failed.codeact.py"}),
            _code('previous + await load(key="saved")'),
        ],
        bindings=RunBindings.embedded(environment=_local_environment(tmp_path)),
    )
    payload = json.loads(seen[1].content)
    assert payload["codeact"]["side_effect_uncertain"] is True
    assert payload["error"]["inline_state"] == "unchanged"
    assert payload["error"]["location"]["line"] == 2
    assert "private-init-value" not in seen[1].content
    assert seen[2].content == 10


@pytest.mark.parametrize(
    "source,exception_type,line",
    [
        ("x =", "SyntaxError", 1),
        ("value = 1\nvalue / 0", "ZeroDivisionError", 2),
        ("missing_value + 1", "NameError", 1),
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


async def test_nested_failure_diagnostics_separate_arguments_execution_and_output() -> None:
    def checked(values: list[int]) -> list[int]:
        return values

    def fails() -> None:
        raise ValueError("private-host-error")

    def invalid_output() -> Any:
        return object()

    _, seen, _ = await _run(
        [_code('await checked(values=["private-input"])'), _code("await fails()"), _code("await invalid_output()")],
        capabilities=(_codeact_tools(checked, fails, invalid_output, allowed=("checked", "fails", "invalid_output")),),
    )
    failures = [json.loads(part.content) for part in seen]
    arguments, execution, output = [payload["error"]["nested_errors"][0] for payload in failures]
    assert arguments["boundary"] == "arguments"
    assert "values:" in arguments["message"]
    assert "int_parsing" in arguments["message"]
    assert failures[0]["codeact"]["tool_call_count"] == 0
    assert execution["boundary"] == "tool_execution"
    assert execution["type"] == "ValueError"
    assert output["boundary"] == "tool_output"
    assert output["type"] == "TypeError"
    assert all("private-" not in part.content for part in seen)


@pytest.mark.parametrize("catch_error", [False, True])
@pytest.mark.parametrize(
    "call",
    [
        'await checked(values={"private-key-secret": "private-value"})',
        'await checked(values={}, **{"private-argument": 1})',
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


async def test_final_output_failure_is_labeled_and_resets_bindings() -> None:
    _, seen, _ = await _run([_code('from decimal import Decimal\nvalue = 3\nDecimal("0.1")'), _code("value")])
    assert json.loads(seen[0].content)["error"]["boundary"] == "final_output"
    assert json.loads(seen[1].content)["error"]["exception_type"] == "NameError"


async def test_awaited_host_call_returns_its_completed_result() -> None:
    invoked = []

    async def record() -> int:
        invoked.append(True)
        return 7

    _, seen, _ = await _run([_code("await record()")], capabilities=(_codeact_tools(record, allowed=("record",)),))
    assert seen[0].content == 7
    assert invoked == [True]


async def test_inplace_list_and_deque_operations_preserve_aliases_across_feeds() -> None:
    _, seen, _ = await _run(
        [
            _code("from collections import deque\na = [1]\nb = a\nd = deque([2])\ne = d\n0"),
            _code("a *= 2\nd *= 2\na += [3]\nd += [4]\n[b, list(e), a is b, d is e]"),
        ]
    )
    assert seen[1].content == [[1, 1, 3], [2, 2, 4], True, True]


async def test_statistics_module_and_namedtuple_cross_json_boundaries() -> None:
    from a13n_harness.codeact.values import bounded_json_size
    from pydantic_ai.messages import ModelMessagesTypeAdapter
    from pydantic_monty import MontyNamedTuple

    received = []

    def inspect_value(value: Any) -> Any:
        received.append(value)
        return value

    source = dedent("""\
        import statistics
        import time
        mean = statistics.mean([2, 4, 6])
        stamp = time.gmtime(0)
        await store(key="stamp", value=list(stamp))
        await inspect_value(value=list(stamp))
        [mean, stamp]
    """)
    result, seen, _ = await _run(
        [_code(source)], capabilities=(_codeact_tools(inspect_value, allowed=("inspect_value",)),)
    )
    stamp = [1970, 1, 1, 0, 0, 0, 3, 1, 0, 0, "UTC"]
    assert _values(result.state) == {"stamp": stamp}
    assert received == [stamp]
    mean, raw = seen[0].content
    assert mean == 4
    from pydantic_ai.messages import ModelRequest

    [wire] = ModelMessagesTypeAdapter.dump_python([ModelRequest(parts=[seen[0]])], mode="json")
    assert wire["parts"][0]["content"] == [4, stamp]
    assert isinstance(raw, MontyNamedTuple)
    assert isinstance(raw, tuple)
    assert bounded_json_size(raw, 100) == len(json.dumps(stamp, separators=(",", ":")))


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


async def test_empty_future_snapshot_resumes_without_waiting():
    from unittest.mock import AsyncMock, Mock

    from a13n_harness.codeact.executor import MontyExecutor
    from pydantic_monty import AsyncFutureSnapshot

    executor = MontyExecutor(AsyncMock(), AsyncMock(), Mock(), AsyncMock(), set())
    snapshot = Mock(spec=AsyncFutureSnapshot, pending_call_ids=(), resume=AsyncMock())
    await executor._resolve_futures(snapshot)
    snapshot.resume.assert_awaited_once_with({})


async def test_unregistered_host_call_terminates_a_real_monty_feed():
    from unittest.mock import AsyncMock

    from a13n_harness.codeact.executor import MontyExecutor
    from pydantic_monty import AsyncFunctionSnapshot, AsyncFutureSnapshot, AsyncMonty

    async with AsyncMonty() as pool, pool.checkout() as session:
        call = await session.feed_start("await foo()")
        assert isinstance(call, AsyncFunctionSnapshot)
        pending = await call.resume({"future": ...})
        assert isinstance(pending, AsyncFutureSnapshot)
        assert pending.pending_call_ids == [call.call_id]
        executor = MontyExecutor(AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock(), set())
        with pytest.raises(RuntimeError, match="unregistered host call"):
            await asyncio.wait_for(executor.run(pending), timeout=1)
