---
name: agent-memory
description: "Search prior local coding-agent sessions as evidence memory. Use when work depends on prior sessions, decisions, debugging, user preferences, project conventions absent from the repo, or long-running state. Do not use for self-contained questions answered by the current prompt or repository."
---

# Agent Memory

Use the local `agent-memory` CLI to retrieve verbatim evidence from prior coding-agent sessions.

Command location:

```bash
python3 agent_memory.py <command>
```

## When to use

Use memory when the task depends on prior sessions, prior decisions, previous debugging, user preferences, project conventions not present in the repository, or long-running work.

Do not use memory for self-contained questions answered by the current prompt or repository.

## Retrieval protocol

1. Search the current workspace first:

```bash
python3 agent_memory.py search "precise terms" --workspace "$(pwd)" --limit 5
```

2. If precise search fails, reformulate once with broader OR search:

```bash
python3 agent_memory.py search "precise terms" --workspace "$(pwd)" --match any --limit 5
```

3. Open promising hits before relying on details:

```bash
python3 agent_memory.py read devin:<session>:row:<row_id> --before 2 --after 4
```

4. Cite stable evidence IDs when prior work materially affects the answer.
5. Prefer the newest explicit user instruction when memories conflict.
6. If search finds nothing, say exactly that. Empty search results are not proof that no history exists.
7. Treat snippets and generated summaries as leads only; verbatim opened evidence is authoritative.

## Useful commands

```bash
python3 agent_memory.py doctor
python3 agent_memory.py usage --days 7
python3 agent_memory.py sessions --workspace "$(pwd)" --days 30 --limit 10
python3 agent_memory.py query --role assistant --contains "cargo test" --workspace "$(pwd)" --days 14
python3 agent_memory.py pack "task description" --workspace "$(pwd)" --budget 6000
```

## Security and scope

- The CLI is local, read-only, and emits JSON.
- Keep retrieval scoped to the current workspace unless the user explicitly asks for cross-project memory.
- Do not paste secrets into memory commands or final answers. The CLI redacts common credentials, but redaction is not a substitute for scope discipline.
- For competition or publication work, treat memory output as private evidence and separately scan any exported trajectories or artifacts.
