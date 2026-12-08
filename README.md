# agent-memory

![Local-first](https://img.shields.io/badge/runtime-local%20%2F%20zero--network-brightgreen.svg) ![Python 3](https://img.shields.io/badge/python-stdlib%20SQLite%20FTS5-3776AB.svg)

**Evidence-first memory for coding agents — a local SQLite FTS5 mirror CLI plus a controlled empirical study of what agent memory actually does.**

- **Working Paper:** [PAPER.md](PAPER.md) — *Measuring What Agent Memory Actually Does*
- **Agent Skill:** [skill/SKILL.md](skill/SKILL.md) — drop-in retrieval protocol for coding agents

---

## Headline Results

Controlled, replicated measurement (`n = 100` memory-dependent continuation tasks per harness, blind LLM-judge accuracy):

| Harness / Model | No Memory | Harness-Native Retrieval | Controlled FTS Mirror |
| --- | --- | --- | --- |
| **Devin / SWE-2.1 Max** | `0.00` | `0.13` *(derived FTS index)* | **`0.22`** *(+69%)* |
| **Claude Code / Sonnet low** | `0.00` | `0.02` *(raw JSONL scan)* | **`0.17`** *(8.5×)* |

### Six Key Findings

1. **Production memory indexes silently lose evidence** — Devin's incrementally maintained FTS index covers only ~30% of validated needles; rebuilding a controlled contentful FTS5 mirror raises validated coverage to 78% on identical candidates.
2. **The two invisible taxes** — Every coding-agent harness pays either *evidence loss* (unvalidated derived index) or *scan cost* (unindexed multi-GB raw JSONL transcripts). Claude Code's native raw-transcript scan hits accuracy, not just latency (`0.02` vs `0.17`).
3. **Index quality is causal** — Holding tasks and model constant and changing only the memory substrate yields +69% relative accuracy on Devin and 8.5× on Claude Code.
4. **Hard capability threshold** — Small models (`3B`/`7B`) fail to exploit retrieval regardless of prompt engineering; agentic memory is capability-dependent.
5. **Lexical FTS beats dense vectors on identifier-heavy memory** — Lexical FTS outperforms `nomic-embed` vectors `15` vs `4` recall@8; hybrid adds only `+3`.
6. **Evaluation scoring artifacts** — Exact-match term recall undercounts correct verbose answers by ~2.6×, systematically penalizing stronger models.

Full methodology, tables, and failure analyses are in [PAPER.md](PAPER.md); aggregate measurement JSONs are in [results/](results/).

---

## The CLI Tool

`agent_memory.py` indexes local coding-agent session history into a rebuildable SQLite FTS5 mirror and returns verbatim evidence with stable row IDs. It runs locally, read-only over source logs, with zero network calls.

| Command | Purpose |
| --- | --- |
| `build-mirror` | Build or refresh the local SQLite FTS5 mirror index |
| `search <query>` | Query indexed sessions with optional `--workspace` and `--limit` filters |
| `read <id>` | Fetch verbatim evidence around a stable ID (`--before`, `--after`) |
| `pack <task>` | Assemble a token/character-budgeted evidence pack for a task |
| `usage` | Report local retrieval usage telemetry (`--days`) |

```bash
python3 agent_memory.py build-mirror
python3 agent_memory.py search "config_keys" --workspace "$(pwd)" --limit 5
python3 agent_memory.py read devin:<session>:row:<id> --before 2 --after 4
python3 agent_memory.py pack "task description" --budget 6000
python3 agent_memory.py usage --days 7
```

To teach a coding agent the evidence-first retrieval workflow, install [skill/SKILL.md](skill/SKILL.md).

---

## Replication Quickstart

No raw session transcripts are published in this repository because benchmark tasks were mined from private coding sessions. Instead, the replication harness in [harness/](harness/) regenerates an equivalent, self-validated benchmark directly from **your own** local session logs:

```bash
# Claude Code logs (reads ~/.claude/projects/**/*.jsonl):
python3 harness/harvest_cc.py                  # build mirror + mine validated tasks
python3 harness/cc_replication.py qgen-prep    # prepare replication evaluation
```

For Devin SQLite session databases, see [harness/harvest_from_db.py](harness/harvest_from_db.py).

---

## Repository Layout

| Path | Description |
| --- | --- |
| [`agent_memory.py`](agent_memory.py) | Standalone local SQLite FTS5 mirror builder, search, read, pack, and telemetry CLI |
| [`PAPER.md`](PAPER.md) | Working paper detailing the controlled study and pipeline decomposition |
| [`skill/SKILL.md`](skill/SKILL.md) | Ready-to-install coding-agent skill for evidence-first retrieval |
| [`harness/`](harness/) | Self-validating task harvesters (`harvest_cc.py`, `harvest_from_db.py`) and replication runner (`cc_replication.py`) |
| [`results/`](results/) | Aggregate experiment outputs (`results-frontier.json`, `results-judge.json`, `results-cc.json`, `results-semantic.json`) |

---

## Privacy & Scope

- **Zero raw transcripts published:** All committed benchmark outputs are aggregate statistics only.
- **Local-only execution:** `agent_memory.py` does not make network calls or mutate source harness databases.
- **Research status:** Working paper and reproducible measurement harness; absolute scores depend on session corpus composition and answering model capability.
