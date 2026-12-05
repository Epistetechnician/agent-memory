# Measuring What Agent Memory Actually Does
## A controlled decomposition of retrieval, indexing, and model capability in coding-agent memory systems

*Working paper draft — all measurements reproducible from the accompanying repository.*

## Abstract

Agent memory is having a moment: multiple frameworks converge on the thesis that raw
transcript search beats engineered memory. We built a controlled experiment harness over
real coding-agent session data (325k messages, 4.9 GB) and measured each pipeline stage
independently. Five findings emerge, several contradicting current practice: (1) production
agent-harness search indexes silently lose 30-70% of row-level evidence; (2) every harness
pays exactly one of two invisible taxes — evidence loss or scan cost; (3) index quality
causally determines end-task accuracy (0.13 vs 0.22 judge accuracy, controlled); (4) agentic
memory retrieval has a hard capability threshold — small models cannot exploit it regardless
of prompt engineering, invalidating the naive bitter-lesson reading; (5) semantic embeddings
underperform lexical search 4 vs 15/100 on realistic identifier-heavy memory queries. Memory
benchmarks that report a single end-task number are measuring none of this.

## 1. The validation funnel: measuring the substrate, not the agent

Existing memory benchmarks (LoCoMo et al.) measure end-task performance. But memory systems
are pipelines: index -> query formulation -> retrieval -> answering. A pipeline can only be
debugged stage by stage. We built a self-validating harvester that mines real agent sessions
into continuation tasks (question, gold evidence rowid, gold terms) and auto-validates each
task: the gold evidence must actually be retrievable with gold terms, or the task is dropped.

This validation funnel is itself the first measurement: **only 30% of mineable tasks survive
validation against Devin's production FTS index**. Manual inspection revealed the cause: the
incrementally-maintained FTS index simply never indexed large fractions of message rows —
rows containing a token fail to match even that bare token. This is silent evidence loss:
no error, no warning, no way for a user or agent to know retrieval is incomplete.

Rebuilding the index under our control (contentful FTS5 over extracted plain text, same
rowids) raised validated coverage from 30% to 78% on identical task candidates. We call this
the canonical mirror: derived, rebuildable, verifiable.

## 2. The two taxes: a cross-harness measurement

We sampled real needles from real sessions in three harnesses and measured retrieval:

| harness | store | coverage | cost/query |
|---|---|---|---|
| Devin live FTS | derived index | ~30% | fast |
| Devin mirror (ours) | controlled index | 78% | ~10ms |
| Claude Code | 598 JSONL files (1.98 GB) | 100% | ~1.4s full scan |
| Codex | few giant JSONL files | 100% | ~0.4-0.9s scan |

Every harness pays exactly one invisible tax: evidence loss (derived indexes nobody
validates) or scan cost (raw transcripts nobody indexes). At multi-GB scale, "just grep
your transcripts" costs seconds per query — and agents iterate retrieval, multiplying
the latency and token cost. Neither tax is measured by any existing benchmark.

## 3. Index quality causally determines end-task accuracy

Frozen benchmark: 100 continuation tasks mined from real sessions, each with a natural
topical question ("what did we decide about the revocation tier logic?"), gold evidence,
gold terms. Three memory arms: none / live FTS / mirror. Answering model: SWE-2.1 Max
(frontier coding model), blind semantic judging.

| arm | judge accuracy | term recall | abstain rate |
|---|---|---|---|
| none | 0.00 | 0.000 | 100% |
| live FTS | 0.13 | 0.056 | 48% |
| mirror | 0.22 | 0.084 | 43% |

The no-memory arm abstained on all 100 tasks — the benchmark is genuinely memory-dependent.
Mirror beats live FTS by +69% relative judge accuracy, consistent across all three scoring
regimes. Index quality is not a plumbing detail; it is a first-order determinant of what
memory is worth.

## 4. The capability threshold

Same frozen tasks, same pipeline, varying only the model:

| model | fts | mirror | notes |
|---|---|---|---|
| Qwen 3B | 0.076 | 0.078 | parrots query-generation prompts verbatim |
| Qwen 7B | 0.067 | 0.048 | flat-to-worse; no gain from size |
| SWE-2.1 Max | 0.056 | 0.084 (term recall); 0.13/0.22 judge | proper identifier-rich queries |

Query quality scales with capability: zero-hit retrieval rate fell from 28% (3B-generated
queries) to 14-17% (frontier-generated queries). Few-shot prompting, multi-query expansion,
and zero-hit reformulation produced *zero improvement* at 3B — the model cannot follow the
instructions, let alone reason about retrieval. **Agentic memory is a capability-dependent
technology**: the bitter lesson's "let the model use its god-powers" assumes a threshold
that small/local models do not meet, and no published memory benchmark isolates this.

## 5. Semantic retrieval loses to lexical on real memory workloads

We embedded all 248k mirror rows (nomic-embed-text-v1.5, local) and measured gold-evidence
recall@8 with the saved frontier queries:

- FTS lexical: **15/100**
- semantic vector: **4/100**
- hybrid union: 18/100

The workload is identifier-heavy — config keys, function names, error strings — where
lexical exactness dominates and embeddings blur. Caveat: embeddings were computed over raw
message JSON including metadata noise. The result does not generalize to prose-heavy human
memory (LoCoMo-style), but it directly contradicts the vector-DB-first architecture most
agent memory systems ship.

## 6. Scoring artifacts dominate naive metrics

Exact gold-term recall undercounts verbose correct answers by ~2.6x (mirror 0.084 term
recall vs 0.22 semantic judge accuracy). Benchmarks scoring memory by token overlap
systematically penalize stronger models, which answer in correct prose rather than echoing
gold tokens. Additionally: questions must carry natural topical signal — a topic-less
question ("what decision was reached?") is unanswerable by *any* memory system, and several
published benchmarks unknowingly include such items.

## 7. Replication: the chain holds on a second harness and model family

We replicated the end-task chain on Claude Code session logs (609 JSONL files, ~1.9 GB)
with Claude Sonnet low as the answering and judging model — a different harness, different
store format, and different model family from the Devin/SWE-2.1 chain. Tasks (n=100) were
mined and self-validated through the same funnel. Arms: no memory, harness-native retrieval
(grep-style scan over raw JSONL — Claude Code's only native option), and a controlled FTS
mirror over extracted message text.

| arm | judge accuracy | abstain rate |
|---|---|---|
| none | **0.00** | 100% |
| harness-native scan | **0.02** | 88% |
| FTS mirror | **0.17** | 78% |

Three findings replicate. First, memory-dependent tasks are impossible without memory:
the no-memory arm abstains perfectly and scores zero, exactly as in the Devin chain.
Second, controlled indexing beats harness-native retrieval by a large margin — here 8.5x
(0.17 vs 0.02), even wider than in the Devin chain (0.22 vs 0.13), because Claude Code's
native store has no index at all: the scan-cost tax shows up in accuracy, not just latency.
Third, the mirror's accuracy is in the same range across harnesses (0.17 vs 0.22) despite
the change in model family — and the Claude Code mirror is a strict lower bound, since a
regex defect in the harvester (catastrophic backtracking in identifier mining) limited its
corpus to a 10,383-row partial index.

The taxonomy prediction is confirmed in both directions: Devin pays the evidence-loss tax
(derived index, 30% coverage) and lands at 0.13 natively; Claude Code pays the scan-cost
tax (no index) and lands at 0.02. The controlled mirror outperforms both incumbents on
their own data.

## Limitations

n=100 tasks per harness; same-model-family judging within each chain; harvested tasks skew
verbatim/debugging; embedding test used raw-JSON text without task prefixes; judge verdicts
not yet human-audited at scale; the Claude Code mirror indexed only a partial corpus
(10,383 rows), so its 0.17 understates the configuration.

## What would make these results conclusive

1. Independent judge model family + stratified human audit.
2. Cross-team replication of the validation funnel — the 30% coverage figure for
   production FTS indexes is the single most falsifiable and most important claim.
3. Full-corpus Claude Code mirror rebuild (the partial-corpus result is a lower bound)
   plus a Codex replication as a third harness.

## Appendix: reproduction

All artifacts committed: harvest_evals.py, build-mirror (agent_memory.py), frozen gold.jsonl,
fqueries.jsonl, answer batches, judge batches, scorers, results-*.json. The full pipeline is
local, stdlib + llama.cpp, no network, no API keys.
