---
title: メモリ
description: 会話をまたいでチームの知識を長期保存し、Dreams スタイルのワークフローで会話から知識を自動抽出します。変更を公開する前に、候補の差分をレビューできます。
---

セッションをまたいで知識を残すには、**Memory Space** または[スタンドアロンメモリ](standalone-memory.md)を使います。Memory Space はチームとセッションの Markdown を体系化し、知識を自動で整理します。スタンドアロンメモリは、スレッドにマウントするファイルツリーや Mem0 のセマンティックレコードを扱います。

| 用途                                                                   | 選択肢                                                                      |
| ---------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| チームの共有知識、セッションのメモ、レビューで採用した差分を管理する   | [Memory Space](#memory-spaces)                                              |
| 特定のスレッドに独立したバージョン管理付きファイルツリーをマウントする | [スタンドアロンのファイルメモリ](standalone-memory.md#create-a-file-memory) |
| 短い事実を意味の類似度で検索する                                       | [Mem0 を使うレコードメモリ](standalone-memory.md#record-memories)           |

## Memory Space

Memory Space を作成するには、`{"name": "Engineering Guidelines"}` を指定して `POST /api/v1/memory-spaces` を呼び出すか、**Memories → Spaces → Create Space** を選びます。各 Memory Space はファイルを `global/` と `sessions/{session_id}/` に分けて管理します。`global/MEMORY.md` はプロンプトのコンテキストに読み込まれます。

Memory Space をエージェントのリビジョンまたはセッションに紐づけます。

```json
{
  "memory": {
    "enabled": true,
    "spaces": [{"name": "team_kb", "space_id": "mspace_abc123", "access": "write"}]
  }
}
```

エージェントが並行して編集するときは、楽観的なバージョンチェックで競合を検出します。`read_conflict` が返ると、エージェントは `memory_file_view` で読み直してから再試行します。応答にどのファイルが使われたかは、Console の **Debug info** またはストリームイベント `TEXT_MESSAGE_END` の `memory_sources` で確認できます。

### メモリの自動整理と会話からの知識抽出

メモの重複を取り除き、`global/MEMORY.md` を更新するには、Memory Space の **Organizer** ポリシーを設定するか、Console で **Organize now** をクリックします。

```json
{
  "organization": {
    "enabled": true,
    "model": "model-gemini-pro",
    "check_interval_seconds": 60,
    "cooldown_seconds": 900,
    "trigger": {"type": "change_count", "count": 10}
  }
}
```

### 会話から知識を自動抽出する

`POST /api/v1/memory-organizations` で、単発の知識抽出ジョブや、会話履歴を対象とするジョブを送信できます（`session_ids` は最大 100 件）。`"output": "candidate"` を指定すると、編集内容が独立した **Candidate Tree** に保存されます。管理者は公開前に Console で変更前後の差分を並べて確認し、**Review candidate → Apply all changes** から変更を反映できます。

```json
{
  "target": {"kind": "space", "id": "mspace_abc123"},
  "model": "model-flagship-reasoning",
  "output": "candidate",
  "instructions": "Extract verified architecture decisions and production deployment policies.",
  "history": {
    "session_ids": ["ses_backend_refactor", "ses_auth_redesign"],
    "after": "2026-10-01T00:00:00Z",
    "max_runs": 50
  }
}
```

## スタンドアロンメモリ

<span id="create-a-file-memory"></span> <span id="record-memories"></span> <span id="set-up-a-memory-provider"></span> <span id="create-a-record-memory"></span> <span id="read-and-edit-records"></span> <span id="recall"></span> <span id="mount-a-memory-on-a-thread"></span> <span id="what-agents-get"></span> <span id="files-and-history"></span> <span id="what-the-model-gets"></span>

- [スタンドアロンのファイルメモリとレコードメモリ](standalone-memory.md)
