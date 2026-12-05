# agent-memory

Evidence-first memory for coding agents — a local CLI plus the controlled study of what agent memory actually does.

**Paper**: [PAPER.md](PAPER.md) — *Measuring What Agent Memory Actually Does*

## The tool

`agent_memory.py` indexes your local coding-agent session history into a SQLite FTS mirror and serves verbatim evidence with stable IDs. Local, read-only, zero network.

```bash
python3 agent_memory.py build-mirror          # build/refresh the mirror index
python3 agent_memory.py search "config_keys" --workspace "$(pwd)" --limit 5
python3 agent_memory.py read devin:<session>:row:<id> --before 2 --after 4
python3 agent_memory.py pack "task description" --budget 6000
python3 agent_memory.py usage --days 7         # usage telemetry report
```

A ready-to-install agent skill teaching the retrieval protocol is in [skill/](skill/).

## Headline results

Controlled, replicated measurement (n=100 memory-dependent tasks per harness, LLM-judge accuracy):

| harness / model | no memory | harness-native retrieval | FTS mirror |
|---|---|---|---|
| Devin / SWE-2.1 Max | 0.00 | 0.13 (derived FTS index) | **0.22** |
| Claude Code / Sonnet low | 0.00 | 0.02 (raw JSONL scan) | **0.17** |

Key findings (details in the paper):

1. **Production memory indexes silently lose evidence** — Devin's derived FTS index covers only ~30% of validation needles; a controlled mirror covers 78%.
2. **The two taxes** — every harness pays evidence-loss (derived index) or scan-cost (no index at all). Claude Code's native raw-transcript scan is nearly useless end-to-end (2% accuracy); the tax hits accuracy, not just latency.
3. **Index quality is causal** — same tasks, same model, only the memory substrate varies: +69% (Devin) and 8.5x (Claude Code) over incumbent retrieval.
4. **Capability threshold** — small models (3B/7B) cannot exploit retrieval regardless of prompt engineering; agentic memory is capability-dependent.
5. **Semantic retrieval falsified** for this workload — lexical FTS beats nomic-embed vectors 15 vs 4 recall@8 on identifier-heavy agent memory; hybrid adds only +3.
6. **Scoring artifacts** — exact-match term recall undercounts correct verbose answers ~2.6x; benchmarks using token overlap penalize stronger models.

Aggregate result files in [results/](results/). The benchmark-generation and replication harness is in [harness/](harness/) — it regenerates tasks from *your own* session logs, which is the recommended replication path.

## Privacy note

No raw session content is published: all benchmark tasks were mined from private session logs. The harness regenerates an equivalent benchmark on your own data. That is the intended replication — run it yourself.

## Replication quickstart

```bash
# Claude Code logs (reads ~/.claude/projects/**/*.jsonl):
python3 harness/harvest_cc.py        # build mirror + mine validated tasks
python3 harness/cc_replication.py qgen-prep   # then per README in harness/
```
