import importlib
from unittest.mock import patch

import pytest
import zstandard
from a13n_harness import HarnessState
from a13n_harness_ui.display_history import import_display_history
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage.continuations import read_continuation
from a13n_harness_ui.storage.display import DisplayArchive
from a13n_harness_ui.storage.layout import StorageLayout
from a13n_harness_ui.storage.objects import ImmutableObjectStore
from pydantic_ai.messages import ModelResponse, TextPart


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_history_benchmark_counts_active_checkpoint_objects(tmp_path, anyio_backend):
    benchmark = importlib.import_module("dev.harness-ui.benchmark_history")
    layout = StorageLayout.from_root(tmp_path)
    layout.prepare()
    objects = ImmutableObjectStore(layout, StorageSettings(data_root=tmp_path), producer_release="benchmark")
    text = "synthetic answer " * 2048
    history = import_display_history([ModelResponse(parts=[TextPart(text), TextPart(text)])])
    checkpoint = benchmark.continuation(HarnessState.new(), DisplayArchive(tail=history))
    ref = await benchmark.publish(objects, checkpoint)

    with patch.object(objects, "_read_path", wraps=objects._read_path) as reads:
        await read_continuation(objects, ref, include_display=True)
    expected = 0
    for path in {call.args[0] for call in reads.call_args_list}:
        with zstandard.open(path, "rb") as stream:
            expected += len(stream.read())

    sizes = await benchmark.checkpoint_sizes(objects, ref, "referenced")
    assert sum(sizes.values()) == expected
