---
title: Memória
description: Preserve o conhecimento da equipe entre conversas, automatize a extração e a consolidação no estilo Dreams e revise as alterações propostas antes de publicá-las.
---

Preserve conhecimento entre sessões com **Memory Spaces**, que organizam arquivos Markdown da equipe e das sessões e consolidam seu conteúdo automaticamente, ou com [memórias independentes](standalone-memory.md), que oferecem árvores de arquivos montadas em threads e registros semânticos no Mem0.

| Necessidade                                                                     | Solução                                                                       |
| ------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| Conhecimento compartilhado pela equipe, notas de sessão e revisão de alterações | [Memory Spaces](#memory-spaces)                                               |
| Árvore de arquivos isolada e versionada, montada em threads específicas         | [Memória de arquivos independente](standalone-memory.md#create-a-file-memory) |
| Recuperação de fatos breves por similaridade semântica                          | [Memória de registros via Mem0](standalone-memory.md#record-memories)         |

## Memory Spaces

Crie um Memory Space com `POST /api/v1/memory-spaces` usando `{"name": "Engineering Guidelines"}` ou em **Memories → Spaces → Create Space**. Cada espaço organiza seus arquivos em `global/` e `sessions/{session_id}/`. O arquivo `global/MEMORY.md` é carregado no contexto do prompt.

Vincule o espaço a uma revisão do agente ou a uma sessão:

```json
{
  "memory": {
    "enabled": true,
    "spaces": [{"name": "team_kb", "space_id": "mspace_abc123", "access": "write"}]
  }
}
```

Edições concorrentes dos agentes usam controle otimista de versão. Ao receber `read_conflict`, o agente precisa reler o arquivo com `memory_file_view` antes de tentar novamente. Para ver quais arquivos contribuíram para uma resposta, abra **Debug info** no Console ou consulte `memory_sources` no evento `TEXT_MESSAGE_END` do stream.

### Organização automática e extração de conversas

Configure a política de organização do espaço em **Organizer** ou clique em **Organize now** no Console para remover notas duplicadas e atualizar `global/MEMORY.md`:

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

### Extraia conhecimento das conversas automaticamente

Envie tarefas pontuais de consolidação ou de extração do histórico via `POST /api/v1/memory-organizations` (até 100 `session_ids`). Com `"output": "candidate"`, as alterações ficam em uma árvore de propostas isolada (**Candidate Tree**). Os administradores podem comparar as diferenças lado a lado no Console antes de publicar, em **Review candidate → Apply all changes**:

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

## Memórias independentes

<span id="create-a-file-memory"></span> <span id="record-memories"></span> <span id="set-up-a-memory-provider"></span> <span id="create-a-record-memory"></span> <span id="read-and-edit-records"></span> <span id="recall"></span> <span id="mount-a-memory-on-a-thread"></span> <span id="what-agents-get"></span> <span id="files-and-history"></span> <span id="what-the-model-gets"></span>

- [Memórias independentes de arquivos e de registros](standalone-memory.md)
