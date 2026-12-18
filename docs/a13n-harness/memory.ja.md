---
title: メモリ
description: Harness のエージェントにバージョン管理されたファイルメモリや、意味で検索できる Mem0 のレコードストアを組み込み、知識やユーザー設定をスレッド間で引き継ぎます。
---

あるスレッドで得た知識を、あとで別のスレッドでも使えるようにするには、**メモリ**を使います。単一のスレッド内のタスクとメモは、[作業状態](context.md#working-state)で管理します。

| メモリの種類   | Capability               | モデルからの読み書き                                                                             |
| -------------- | ------------------------ | ------------------------------------------------------------------------------------------------ |
| ファイルメモリ | `FileMemoryCapability`   | UTF-8 の Markdown ファイルツリー（`DirectoryFileStore`）を扱い、編集時にバージョンを照合します。 |
| レコードメモリ | `RecordMemoryCapability` | 短い事実をレコードとして保存し、内容の意味で検索します（`MEM0_OSS` / `MEM0_PLATFORM`）。         |

## ファイルメモリ

`DirectoryFileStore` と `FileMount` で永続ディレクトリをマウントします。変更のないファイルをターンごとに再送しないように、スレッド単位の `MemoryCursors` のスナップショットを `HarnessState` と一緒に保持します。

```python title="memory_demo.py"
import asyncio
from tempfile import TemporaryDirectory
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import FileMemoryCapability, FileMemoryLimits, FileMount, MemoryCursors
from a13n_harness.providers.memory import DirectoryFileStore


async def main() -> None:
    with TemporaryDirectory() as directory:
        store = DirectoryFileStore(directory)
        cursors = MemoryCursors()
        memory = FileMemoryCapability(
            [FileMount("user", store, "write", always_load=("preferences.md",))],
            limits=FileMemoryLimits(context_bytes=16_384, always_load_bytes=4_096),
            cursors=cursors,
        )
        executable = HarnessBuilder().build(
            AgentSpec(model="openai-responses:gpt-5"),
            output_type=str,
            capabilities=(memory,),
        )
        result = await executable.run("Remember that I prefer concise Chinese replies.")
        print(result.output_or_raise())
        # Persist result.state.model_dump_json() and cursors.snapshot() together.
```

### モデルに渡る情報

各 `FileMount` は `<memory-context>` インデックスと `always_load` に指定したファイルを注入し、`memory_file_*` ツールを公開します。`read` マウントで使えるのは `view` と `grep` だけです。

| ツール               | 操作                                                                                  |
| -------------------- | ------------------------------------------------------------------------------------- |
| `memory_file_view`   | ディレクトリを一覧表示するか、ファイルを読んで、その時点のバージョンを記録します。    |
| `memory_file_grep`   | 複数のファイルから行を検索します。正規表現を使う場合は `regex=True` を指定します。    |
| `memory_file_create` | ファイルを新規作成します。YAML フロントマターの `description` は任意です。            |
| `memory_file_edit`   | 読み取り時のバージョンを照合したうえで、`old_string` を `new_string` に置き換えます。 |
| `memory_file_append` | 既存ファイルにテキストを追記します。                                                  |
| `memory_file_move`   | ファイルの名前を変更するか、移動します。                                              |
| `memory_file_delete` | 読み取り時のバージョンを指定してファイルを削除します。                                |

読み取ったファイルを別のスレッドが並行して変更すると、書き込み操作が `read_conflict` を返します。モデルはファイルを読み直してから再試行します。独自のデータベースをファイルメモリのバックエンドに使うには、`a13n_harness.providers.memory` の `FileStore` を実装します。

## レコードメモリ

Mem0 OSS または Mem0 Platform のストアを、テナントやユーザー単位の `namespace` にバインドし、`RecordMemoryCapability` を追加します。

```python
import httpx2
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import RecordMemoryCapability, RecordMemoryLimits, RecordMount
from a13n_harness.providers.memory import MEM0_OSS  # or MEM0_PLATFORM

async with (
    httpx2.AsyncClient(timeout=30) as http,
    MEM0_OSS.open({"base_url": "http://localhost:8888"}, namespace="alice", http=http) as store,
):
    memory = RecordMemoryCapability(
        [RecordMount("facts", store, "write")],
        limits=RecordMemoryLimits(record_chars=8000, recall_limit=5, recall_bytes=8192),
    )
    executable = HarnessBuilder().build(
        AgentSpec(model="openai-responses:gpt-5"), output_type=str, capabilities=(memory,)
    )
    await executable.run("Remember that I drink green tea.")
```

実行（Run）の開始時に、意味の近いレコードが `<memory-recall>` としてコンテキストに追加されます。`recall=False` で自動検索を無効にできます。モデルは `memory_record_search`、`memory_record_list`、`memory_record_add`、`memory_record_update`、`memory_record_delete` でレコードを検索、更新できます。`read` マウントでは検索と一覧表示だけが使えます。独自のベクトル検索エンジンや検索バックエンドを使うには、`RecordStore` を実装します。
