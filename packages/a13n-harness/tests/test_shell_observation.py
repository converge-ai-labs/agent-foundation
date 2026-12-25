"""Portable output retains original byte offsets across encoding and bounded pages."""

import pytest
from a13n_harness._json import redact_bearer
from a13n_harness.environment.commands import ProcessIdentity, ProcessStatus, ProcessStreamRead
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.retention import EnvironmentOutputCapture, EnvironmentOutputSegment
from a13n_harness.toolsets.output import tool_output_size
from a13n_harness.toolsets.shell_control import ShellControl, ShellTarget
from a13n_harness.toolsets.shell_observation import (
    ShellObservation,
    ShellStream,
    _process_observation,
    redact_wait_result,
)


def _stream(data, start=0, **evidence):
    return ShellStream.from_read(
        ProcessStreamRead(
            chunks=(EnvironmentOutputSegment(start_offset=start, data=data),),
            next_cursor=None,
            capture=EnvironmentOutputCapture(
                kind="inline",
                captured_bytes=len(data),
                available_start=start,
                available_end=start + len(data),
                producer_complete=False,
                content_complete=False,
                **evidence,
            ),
        )
    )


def _observation(stdout, stderr=b""):
    return ShellObservation(
        target=ShellTarget(
            resource_id="process-test",
            mount_name="workspace",
            backing_identity="backing",
            identity=ProcessIdentity(
                provider_type="local",
                environment_id="env-test",
                generation="one",
                process_id="native",
            ),
        ),
        status=ProcessStatus(phase="running"),
        stdin_open=True,
        stdout=stdout,
        stderr=_stream(stderr),
    )


@pytest.mark.parametrize(
    "data", [b"ascii" * 20000, "你好世界".encode() * 10000, b"a\xffb\x00" * 20000], ids=["ascii", "utf8", "binary"]
)
def test_observation_roundtrip_and_independent_nonconsuming_pages(data):
    original = _observation(_stream(data), b"stderr" * 20000)
    observed = ShellObservation.model_validate_json(original.model_dump_json())
    assert observed == original
    assert observed.stdout.data == data
    offsets = {"stdout": 0, "stderr": 0}
    pages = {"stdout": [], "stderr": []}
    while offsets["stdout"] < len(data) or offsets["stderr"] < 120000:
        control = ShellControl(operation="wait", stdout_offset=offsets["stdout"], stderr_offset=offsets["stderr"])
        page = observed.read("exec-test", control)
        assert page == observed.read("exec-test", control)
        assert tool_output_size(page) <= 10500
        for name, raw in (("stdout", data), ("stderr", b"stderr" * 20000)):
            value = page[name]
            assert value["requested_offset"] == offsets[name]
            assert value["text"] == raw[value["start_offset"] : value["next_offset"]].decode("utf-8", errors="replace")
            assert not value["content_complete"]
            pages[name].append(value["text"])
            offsets[name] = value["next_offset"]
    assert "".join(pages["stdout"]) == data.decode("utf-8", errors="replace")
    assert "".join(pages["stderr"]) == "stderr" * 20000
    assert offsets == {"stdout": len(data), "stderr": 120000}


def test_model_pages_keep_matched_credentials_whole_without_changing_raw_observations():
    prefix = "中".encode() * 700 + b"\n"
    credential = b"Bearer " + b"a" * 20000
    stdout = prefix + credential + b"\n" + b"out\n" * 3000
    stderr = b"err\n" * 3000
    observed = _observation(_stream(stdout), stderr)
    raw = _legacy_page(observed)
    assert raw["stdout"]["text"] == stdout[: raw["stdout"]["next_offset"]].decode()
    assert len(prefix) < raw["stdout"]["next_offset"] < len(prefix) + len(credential)
    legacy_safe = redact_wait_result(raw)
    assert legacy_safe["stdout"]["next_offset"] == len(prefix)
    assert legacy_safe["stdout"]["text"] == prefix.decode()

    offsets = {"stdout": 0, "stderr": 0}
    rendered = {"stdout": [], "stderr": []}
    for _ in range(20):
        page = observed.read(
            "exec-test",
            ShellControl(operation="wait", stdout_offset=offsets["stdout"], stderr_offset=offsets["stderr"]),
        )
        assert tool_output_size(page) <= 12_000
        for name, data in (("stdout", stdout), ("stderr", stderr)):
            received = page[name]
            start, end = received["start_offset"], received["next_offset"]
            assert start == offsets[name]
            assert end > start or end == len(data)
            if name == "stdout":
                assert not len(prefix) < end < len(prefix) + len(credential)
            assert received["text"] == redact_bearer(data[start:end].decode())
            rendered[name].append(received["text"])
            offsets[name] = end
        if offsets == {"stdout": len(stdout), "stderr": len(stderr)}:
            break
    assert "".join(rendered["stdout"]) == redact_bearer(stdout.decode())
    assert "".join(rendered["stderr"]) == stderr.decode()
    assert observed.stdout.data == stdout


def _legacy_page(observed):
    return _process_observation(
        "exec-test",
        observed.status,
        observed.stdin_open,
        observed.stdout.read(0),
        observed.stderr.read(0),
        stdout_offset=0,
        stderr_offset=0,
        redact_output=False,
    )


def test_legacy_wait_page_can_be_bounded_at_exact_source_byte_offsets():
    raw = ("Bearer a\n" * 1000).encode()
    old_page = _legacy_page(_observation(_stream(raw)))
    safe = redact_wait_result(old_page)
    offset = safe["stdout"]["next_offset"]
    assert 0 < offset < len(raw)
    assert safe["stdout"]["text"] == redact_bearer(raw[:offset].decode())
    assert safe["stdout"]["content_complete"] is False
    assert tool_output_size(safe) <= 12_000


def test_legacy_wait_page_fails_closed_when_a_shorter_source_offset_cannot_be_proven():
    old_page = _legacy_page(_observation(_stream(b"\xff" + b"Bearer a\n" * 1000)))
    with pytest.raises(EnvironmentError, match="cannot be safely bounded"):
        redact_wait_result(old_page)


def test_observation_preserves_provider_gaps_and_unknown_counts():
    stream = _stream(b"tail", start=400, origin="sdk_text", coverage="partial", reason="reattached")
    observation = _observation(stream)
    page = observation.read("exec-test", ShellControl(operation="wait"))["stdout"]
    assert page["requested_offset"] == 0
    assert page["start_offset"] == 400 and page["next_offset"] == 404
    assert page["omitted_before_bytes"] == 400
    assert page["available_start"] == 400 and page["available_end"] == 404
    assert page["origin"] == "sdk_text" and page["coverage"] == "partial"
    assert page["produced_bytes"] is None and page["reason"] == "reattached"
    assert observation.read("exec-test", ShellControl(operation="wait", stdout_offset=405)) is None


def test_observation_prefix_miss_is_not_a_new_retention_boundary():
    stream = _stream(b"prefix")
    stream = stream.model_copy(update={"capture": stream.capture.model_copy(update={"available_end": 100})})
    observation = _observation(stream)
    first = observation.read("exec-test", ShellControl(operation="wait"))["stdout"]
    assert first["available_end"] == 100 and first["next_offset"] == 6
    assert observation.read("exec-test", ShellControl(operation="wait", stdout_offset=6)) is None
    assert observation.read("exec-test", ShellControl(operation="wait", stdout_offset=90)) is None


@pytest.mark.parametrize(
    "control",
    [
        ShellControl(operation="input", data="x"),
        ShellControl(operation="signal"),
        ShellControl(operation="wait", timeout_seconds=1),
    ],
)
def test_observation_does_not_execute_controls_or_long_waits(control):
    assert _observation(_stream(b"ready")).read("exec-test", control) is None


def test_empty_delta_preserves_requested_offset_with_unknown_producer_count():
    stream = ShellStream.from_read(
        ProcessStreamRead(
            chunks=(),
            next_cursor=None,
            capture=EnvironmentOutputCapture(
                kind="inline", available_end=42, captured_bytes=42, producer_complete=False, content_complete=False
            ),
        ),
        requested_offset=42,
    )
    assert stream.start_offset == 42 and stream.data == b""
    assert stream.capture.produced_bytes is None


def test_direct_local_silent_observations_reuse_immutable_preview():
    from a13n_harness.environment.retention import EnvironmentOutputPolicy
    from a13n_harness.providers.environment.direct_local.processes import _OutputCollector

    collector = _OutputCollector(
        policy=EnvironmentOutputPolicy(max_inline_bytes=1024 * 1024, max_output_bytes=1024 * 1024, overflow="truncate"),
        buffer_limit=1024 * 1024,
        writer=None,
    )
    collector.preview.extend(b"large" * 10000)
    collector.produced = len(collector.preview)
    first = collector.snapshot()
    assert collector.snapshot().inline is first.inline
    collector.preview.extend(b"new")
    collector.produced += 3
    second = collector.snapshot()
    assert second.inline == first.inline + b"new"
    assert collector.snapshot().inline is second.inline


def test_live_utf8_page_does_not_consume_incomplete_trailing_bytes():
    partial = _stream(b"a\xcf")
    poll = ShellControl(operation="wait")
    page = _observation(partial).read("exec-test", poll)
    assert page is not None
    stdout = page["stdout"]
    assert isinstance(stdout, dict)
    assert stdout["text"] == "a"
    assert stdout["next_offset"] == 1
    complete = _stream(b"a\xcf\x80")
    resumed = _observation(complete).read("exec-test", poll.model_copy(update={"stdout_offset": 1}))
    assert resumed is not None
    stdout = resumed["stdout"]
    assert isinstance(stdout, dict)
    assert stdout["text"] == "π"
    assert stdout["next_offset"] == 3
