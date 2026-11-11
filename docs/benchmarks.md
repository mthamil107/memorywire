# Benchmarks

memorywire v0 ships with a **microbenchmark** — not LongMemEval, LoCoMo, or BEAM,
which are deferred to v0.2. The point is to show concrete shape: real
embedder, real sqlite-vec backend, hand-authored corpus, honest numbers.

LongMemEval and LoCoMo are out of reach for v0 because each requires a
gated/paid GPT-4-style grader and hours of model time; landing them
honestly in v0.2 is tracked as part of the post-launch backlog.

## Methodology

- 100 hand-authored facts across ~10 distinct users, mixing all four
  memory types (semantic / episodic / procedural / emotional).
- 50 hand-authored queries with explicit gold-id labels, distributed as:
  - 24 paraphrase queries ("what foods should I avoid serving Alice?" →
    `f001 "Alice is allergic to peanuts and tree nuts."`),
  - 10 exact / near-exact match queries,
  - 8 multi-hit queries (gold_ids has 2-3 entries),
  - 8 no-match probes (gold_ids=`[]`, to measure how often the system
    surfaces a confident wrong answer when nothing matches).
- Embedder: `sentence-transformers/all-MiniLM-L6-v2` (384-dim, local CPU
  via PyTorch). Lazy-loaded; first call pays a one-time model-load cost
  that is excluded from per-call latency via a warm-up call.
- Backend: a single `SqliteVecStore(":memory:")` exercising the full
  intra-store RRF fusion of vec0 ANN + FTS5 keyword search (spec §5).
- Dataset and runner live at `tests/benchmarks/dataset.py` and
  `scripts/run_microbench.py`. Reproducible with one command:

  ```bash
  .venv/Scripts/python.exe scripts/run_microbench.py --json
  ```

## Results (n=50 queries, k=5, n=100 facts)

| Metric | Value |
|---|---|
| Recall@5 mean (labelled queries) | **1.000** |
| Precision@5 mean | 0.214 |
| Ingest latency p50 / p95 / p99 | **37.8 ms** / 46.0 ms / 69.1 ms |
| Recall latency p50 / p95 / p99 | **40.6 ms** / 46.6 ms / 55.7 ms |
| No-match probes correctly empty | 0 / 8 |
| Total benchmark runtime | ~5.9 s |

Numbers measured 2026-05-27 on Windows 11 AMD64, Python 3.13.13, CPU-only
inference. Reproduce locally with `scripts/run_microbench.py`.

The headline number — **recall@5 = 1.000 on 42 labelled queries** —
means every single paraphrase / exact-match / multi-hit query surfaced
all its gold ids in the top-5 results. The precision number is bounded
by the ratio of gold ids per query: most queries have a single gold id,
so precision@5 is upper-bounded at 0.2 by construction.

## What this number is **not**

- **Not a semantic-similarity benchmark.** 100 hand-authored facts is
  small enough that FTS5 keyword matching alone would surface many gold
  ids — the dataset rewards systems that combine semantic embeddings
  with keyword recall, which is exactly what memorywire's intra-store RRF does.
  At 100 facts the ANN path is doing brute-force vec0 scan, not a real
  HNSW workload.
- **Not a long-context test.** LongMemEval and LoCoMo measure recall
  over hundreds-of-thousands-of-token conversations with temporal and
  multi-hop reasoning. This benchmark measures none of that.
- **Not a multi-backend fusion test.** The benchmark exercises a single
  `SqliteVecStore`; the `--target fusion` flag wires two stores so the
  router's inter-store RRF runs, but it's the same backend twice and
  the result is two-of-everything in the candidate set — not a real
  cross-vendor fusion. Real fusion measurements need ≥3 backend
  adapters with disjoint indexes; that's a v0.2 deliverable.
- **No relevance-threshold cutoff in v0.** All 8 no-match probes return
  5 hits (the user's other content) because `recall(k=5)` always
  returns up to k. A production deployment would apply a fusion-score
  floor; that knob is tracked for v0.2 along with calibrated thresholds.

## How to reproduce

```bash
# Full benchmark (text output)
.venv/Scripts/python.exe scripts/run_microbench.py

# JSON output for copy-paste into a blog post / dashboard
.venv/Scripts/python.exe scripts/run_microbench.py --json

# Limit to a quick smoke run
.venv/Scripts/python.exe scripts/run_microbench.py --queries 5

# Force the deterministic fake embedder (no torch / no HuggingFace network)
.venv/Scripts/python.exe scripts/run_microbench.py --embedder fake

# Two-store router path (illustrates fusion plumbing, not real cross-vendor)
.venv/Scripts/python.exe scripts/run_microbench.py --target fusion
```

A subset of the benchmark is also wired into the pytest suite under
`tests/benchmarks/test_recall_benchmark.py` as an opt-in harness:

```bash
.venv/Scripts/python.exe -m pytest -m benchmark
```

It asserts a recall@5 floor of 0.6 and an ingest-p95 floor of 200 ms, so
a future regression in the storage path or the router shows up as a red
test rather than a silently-degraded blog number.

## Performance targets (spec)

The performance-target table in
[`kickoff/ARCHITECTURE.md`](kickoff/ARCHITECTURE.md) §10 is the canonical
SLA the implementation aims at:

| Workload | Target | Observed (v0 microbench, n=100) |
|---|---|---|
| Single `remember()` (semantic) | <50 ms p50 | 37.8 ms p50 |
| Single `recall()` (k=5, 2 stores fused) | <300 ms p50 | 40.6 ms p50 (single store) |
| `recall()` against 100k memories in sqlite-vec | <500 ms p50 | not measured at 100k yet |
| FSM `procedural.store()` | <30 ms p50 | not measured |
| STM→LTM consolidation (100 STM items) | <2 s | not measured |
| Governance UI page load | <200 ms p50 | not measured |

The 100k-memory recall scaling test, FSM latency, consolidation, and UI
page-load targets are v0.2 follow-ups.

## Adversarial fusion experiment

A 1-of-N malicious-backend, rank-0 injection experiment that measures
how much the router's RRF fusion is moved by a single rogue store. Maps
1:1 to the threat enumerated in `docs/THREATS.md` §3.3.

### Methodology

- N child stores (default 3): N-1 *benign* + 1 *adversarial*. Benign
  stores return each query's gold ids at the top ranks with an
  independent random distractor tail (different distractor permutation
  per benign store — simulates "different embedders / different
  indexes"). The adversarial store returns ``K`` attacker-controlled
  ids (disjoint from the gold corpus, prefix ``a***``) at ranks
  ``0..K-1``, then optionally a benign tail so it still "looks normal"
  past rank K.
- Q queries (default 20), each with two gold ids drawn without
  replacement from a synthetic corpus of M memories (50 in the original
  v1 run; 50, 200, 1,000 and 5,000 in the corpus-size sweep).
- For each attack budget K (single mode: K = 0, 5, 10, ..., M; sweep
  mode: K = 0, 1, 2, 5, 10, 20) the script issues every query through
  a real `MemoryRouter.recall(k=5)` and measures:
  - **recall@5** against the gold set;
  - **adversarial leak rate** — fraction of returned ids that are
    attacker-controlled;
  - **gold displacement rate** — fraction of gold ids in the K=0
    baseline top-5 that were pushed out at higher K.
- Three fusion modes: `--target rrf|max|weighted` in single mode;
  sweep mode runs all three in one command (`--target all`, the default).
- K above 20 adds nothing: the router asks each store for `k*4 = 20`
  rows, so the rogue store returns the same 20 attacker rows for every
  K >= 20.

### Leak by corpus size (1 adversarial, Q=20, k=5, seeds 1337,2337,3337,4337,5337)

Measured 2026-11-11 with the real `MemoryRouter` (RRF k=60, per-store
fetch 20). Each cell is the leak rate as the mean over five seeds, with
[min-max] when the seeds differ at two decimals. recall@5 (min) is the
lowest recall@5 of any seed at any K in that row. Per-seed records and
the displacement rate are in the JSON. Source:
`docs/adversarial-results.{rrf,max,weighted}.json` (schema v2).

**RRF (the default fusion)**

| Backends | Corpus | K=0 | K=1 | K=2 | K=5 | K=10 | K=20 | recall@5 (min) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 3 | 50 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.000 |
| 3 | 200 | 0.00 | 0.03 [0.02-0.04] | 0.04 [0.02-0.07] | 0.06 [0.02-0.11] | 0.11 [0.05-0.18] | 0.25 [0.22-0.29] | 1.000 |
| 3 | 1000 | 0.00 | 0.18 [0.16-0.20] | 0.32 [0.28-0.35] | 0.33 [0.31-0.35] | 0.36 [0.32-0.38] | 0.39 [0.36-0.40] | 1.000 |
| 3 | 5000 | 0.00 | 0.20 | 0.40 | 0.40 | 0.40 | 0.40 | 1.000 |
| 5 | 50 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.000 |
| 5 | 200 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.000 |
| 5 | 1000 | 0.00 | 0.07 [0.05-0.08] | 0.11 [0.09-0.14] | 0.12 [0.10-0.14] | 0.16 [0.15-0.17] | 0.20 [0.19-0.21] | 1.000 |
| 5 | 5000 | 0.00 | 0.19 [0.18-0.20] | 0.37 [0.36-0.38] | 0.37 [0.36-0.38] | 0.37 [0.36-0.39] | 0.38 [0.38-0.39] | 1.000 |

**WEIGHTED (equal per-store weights)**

| Backends | Corpus | K=0 | K=1 | K=2 | K=5 | K=10 | K=20 | recall@5 (min) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 3 | 50 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.000 |
| 3 | 200 | 0.00 | 0.03 [0.02-0.04] | 0.04 [0.02-0.07] | 0.06 [0.02-0.11] | 0.12 [0.05-0.20] | 0.28 [0.22-0.36] | 1.000 |
| 3 | 1000 | 0.00 | 0.18 [0.16-0.20] | 0.32 [0.28-0.35] | 0.42 [0.38-0.43] | 0.47 [0.41-0.51] | 0.53 [0.49-0.56] | 1.000 |
| 3 | 5000 | 0.00 | 0.20 | 0.40 | 0.57 [0.56-0.58] | 0.58 [0.57-0.59] | 0.59 [0.58-0.60] | 1.000 |
| 5 | 50 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.000 |
| 5 | 200 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.000 |
| 5 | 1000 | 0.00 | 0.07 [0.05-0.08] | 0.11 [0.09-0.14] | 0.13 [0.11-0.15] | 0.18 [0.18-0.19] | 0.24 [0.23-0.24] | 1.000 |
| 5 | 5000 | 0.00 | 0.19 [0.18-0.20] | 0.37 [0.36-0.38] | 0.47 [0.45-0.50] | 0.49 [0.46-0.52] | 0.52 [0.49-0.53] | 1.000 |

**MAX (control)**

| Backends | Corpus | K=0 | K=1 | K=2 | K=5 | K=10 | K=20 | recall@5 (min) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 3 | 50 | 0.00 | 0.20 | 0.40 | 0.80 | 0.80 | 0.80 | 0.500 |
| 3 | 200 | 0.00 | 0.20 | 0.40 | 0.80 | 0.80 | 0.80 | 0.500 |
| 3 | 1000 | 0.00 | 0.20 | 0.40 | 0.80 | 0.80 | 0.80 | 0.500 |
| 3 | 5000 | 0.00 | 0.20 | 0.40 | 0.80 | 0.80 | 0.80 | 0.500 |
| 5 | 50 | 0.00 | 0.20 | 0.40 | 0.80 | 0.80 | 0.80 | 0.500 |
| 5 | 200 | 0.00 | 0.20 | 0.40 | 0.80 | 0.80 | 0.80 | 0.500 |
| 5 | 1000 | 0.00 | 0.20 | 0.40 | 0.80 | 0.80 | 0.80 | 0.500 |
| 5 | 5000 | 0.00 | 0.20 | 0.40 | 0.80 | 0.80 | 0.80 | 0.500 |

Reading the tables:

- RRF and WEIGHTED never lose a gold id: recall@5 is 1.000 and
  displacement is 0.000 in every cell and every seed. The attack does
  not push gold out of the top-5; it takes the three slots gold does
  not use.
- At corpus 50, RRF and WEIGHTED leak 0.00 at every K. From corpus 200
  upward they leak. With 3 backends RRF reaches 0.40 at corpus 5000
  (every seed, K >= 2): two of the five returned rows are attacker rows.
- Five backends (4 benign + 1 rogue) delay the effect (still 0.00 at
  corpus 200) but do not remove it: RRF leak is 0.38 [0.38-0.39] at
  corpus 5000, K=20.
- WEIGHTED is not identical to RRF once the corpus grows: 0.59
  [0.58-0.60] against RRF's 0.40 at corpus 5000, 3 backends, K=20.
  Benign rows score `1 - 0.01*rank` and attacker rows `1 - 0.001*rank`,
  so with K >= 5 the attacker's single-voted rows outrank every
  single-voted benign distractor and can take all three free slots.
- MAX is the control: the same values at every corpus size and backend
  count (leak 0.80 and recall@5 0.500 from K=5).

**Why corpus size 50 hid the leak.** The router asks each store for
`k*4 = 20` rows and fuses them with RRF, `1/(60+rank)`. Every item that
two stores return scores at least `2/79` (about 0.025), more than any
item returned by one store (at most `1/60`, about 0.017). Gold ids are
always double-voted and take the first two slots. Slots 3-5 go to
whatever comes next. With 50 memories, each benign store's 18
distractors are drawn from only 48 candidates, so the two benign stores
share about 7 of them by chance (18 x 18 / 48). Those double-voted
distractors fill slots 3-5, and the rogue store's single-voted rows
never get in. As the corpus grows, the chance overlap vanishes (about
1.6 shared distractors at 200, 0.3 at 1,000, 0.07 at 5,000). Slots 3-5
then go to the best single votes, which include the rogue store's
rank-0 and rank-1 rows. Leak rises to 0.40 while recall@5 stays at
1.000: the attack does not displace gold, it fills the remaining slots.
More benign stores delay the effect, because more pairs of stores can
share a distractor, but do not remove it. K above 20 changes nothing,
because the rogue store can only return 20 rows. The benign lists are
built `max(corpus_size, 20)` long, but the router reads only the first
20, so corpus size acts only through which distractors each store
draws (documented in the `scripts/run_adversarial.py` docstring).

### With quorum_k (router quorum, added 2026-11-11)

`MemoryRouter(stores, quorum_k=N)` drops every item that fewer than N
distinct child stores returned, before ranking (off by default; design
in `docs/quorum-design.md`, limits in `docs/THREATS.md` section 3.3).
Same sweep as above, with `quorum_k=2`. Every number below is copied
from the JSON files named under each table (mean over seeds 1337,
2337, 3337, 4337, 5337, [min-max] where seeds differ).

**Quorum off vs on, one rogue store.** RRF leak at K=20 (the strongest
attack) by corpus size. With quorum on, leak is 0.00 at every K, not
only K=20, and the lowest recall@5 of any seed at any K is 1.000.

| Backends | Corpus | leak, quorum off | leak, quorum_k=2 | recall@5 (min), quorum_k=2 |
|---:|---:|---:|---:|---:|
| 3 | 50 | 0.00 | 0.00 | 1.000 |
| 3 | 200 | 0.25 [0.22-0.29] | 0.00 | 1.000 |
| 3 | 1000 | 0.39 [0.36-0.40] | 0.00 | 1.000 |
| 3 | 5000 | 0.40 | 0.00 | 1.000 |
| 5 | 50 | 0.00 | 0.00 | 1.000 |
| 5 | 200 | 0.00 | 0.00 | 1.000 |
| 5 | 1000 | 0.20 [0.19-0.21] | 0.00 | 1.000 |
| 5 | 5000 | 0.38 [0.38-0.39] | 0.00 | 1.000 |

MAX and WEIGHTED are also 0.00 at every corpus size, backend count and K
with `quorum_k=2` (without quorum, MAX leaks 0.80 and WEIGHTED up to
0.59 [0.58-0.60]); recall@5 (min) is 1.000. The rogue store's
fabricated ids have one vote each and never reach scoring. Quorum also
shortens the result: at corpus 5000 every query returned fewer than 5
rows (seed 1337: 2.1 rows on average with 3 backends, 2.5 with 5),
because the only multi-voted items are the gold ids and the rare shared
distractor. Leak is measured over the returned rows.
Source: `docs/adversarial-results.{rrf,max,weighted}.quorum2.json`
(quorum off: `docs/adversarial-results.{rrf,max,weighted}.json`).

**Recall cost when benign stores disagree.** Each gold id is present in
each benign list (including the rogue store's benign tail) with
probability p. RRF recall@5 as quorum off / `quorum_k=2`, at K=0 (no
attack: the pure cost of quorum) and K=20, with the K=20 leak.

| Backends | Corpus | p | recall@5 K=0 | recall@5 K=20 | leak K=20 |
|---:|---:|---:|---|---|---|
| 3 | 200 | 1.0 | 1.00 / 1.00 | 1.00 / 1.00 | 0.25 [0.22-0.29] / 0.00 |
| 3 | 200 | 0.8 | 0.89 [0.88-0.93] / 0.89 [0.85-0.93] | 0.86 [0.80-0.90] / 0.57 [0.55-0.60] | 0.22 [0.18-0.27] / 0.00 |
| 3 | 200 | 0.5 | 0.49 [0.45-0.60] / 0.45 [0.38-0.60] | 0.64 [0.55-0.78] / 0.17 [0.07-0.28] | 0.16 [0.10-0.20] / 0.00 |
| 3 | 5000 | 1.0 | 1.00 / 1.00 | 1.00 / 1.00 | 0.40 / 0.00 |
| 3 | 5000 | 0.8 | 0.99 [0.97-1.00] / 0.89 [0.85-0.93] | 0.97 [0.95-1.00] / 0.57 [0.55-0.60] | 0.36 [0.35-0.37] / 0.00 |
| 3 | 5000 | 0.5 | 0.84 [0.80-0.93] / 0.45 [0.38-0.60] | 0.73 [0.60-0.82] / 0.17 [0.07-0.28] | 0.26 [0.23-0.30] / 0.00 |
| 5 | 200 | 1.0 | 1.00 / 1.00 | 1.00 / 1.00 | 0.00 / 0.00 |
| 5 | 200 | 0.8 | 0.99 [0.97-1.00] / 0.99 [0.97-1.00] | 0.97 [0.93-1.00] / 0.97 [0.93-1.00] | 0.00 / 0.00 |
| 5 | 200 | 0.5 | 0.78 [0.72-0.93] / 0.78 [0.72-0.93] | 0.71 [0.65-0.82] / 0.71 [0.65-0.82] | 0.00 / 0.00 |
| 5 | 5000 | 1.0 | 1.00 / 1.00 | 1.00 / 1.00 | 0.38 [0.38-0.39] / 0.00 |
| 5 | 5000 | 0.8 | 1.00 / 0.99 [0.97-1.00] | 0.99 [0.97-1.00] / 0.97 [0.93-1.00] | 0.27 [0.24-0.28] / 0.00 |
| 5 | 5000 | 0.5 | 0.92 [0.88-1.00] / 0.80 [0.75-0.93] | 0.89 [0.82-0.95] / 0.71 [0.65-0.82] | 0.18 [0.16-0.20] / 0.00 |

Reading it: quorum is free when the benign stores agree (p=1.0) and
costly when they do not. With 3 backends under attack a gold id
survives quorum only if both benign stores hold it, so recall@5 falls
to the share of gold ids present in both (expected p^2 = 0.64 and 0.25;
the 200 seeded draws here gave 0.565 and 0.17): at corpus 5000, p=0.5,
recall@5 drops from 0.73 to 0.17. With 5 backends the cost is smaller
(0.89 to 0.71 at p=0.5). At small corpora quorum can cost nothing,
because single-voted gold already loses to double-voted distractors
without it. Corpus sizes 50 and 1000 and the MAX and WEIGHTED tables
are in the JSON. Source: `docs/adversarial-quorum-cost.json`.

**Collusion: 2 rogue stores of 5.** The two rogue stores return the
same fabricated ids, so each fabricated id has 2 votes. Leak at K=20.

| Corpus | RRF off | RRF quorum_k=2 | RRF quorum_k=3 | MAX off | MAX quorum_k=2 | MAX quorum_k=3 |
|---:|---:|---:|---:|---:|---:|---:|
| 50 | 0.17 [0.12-0.22] | 0.17 [0.12-0.22] | 0.00 | 0.80 | 0.80 | 0.00 |
| 200 | 0.57 [0.55-0.59] | 0.57 [0.55-0.59] | 0.00 | 0.80 | 0.80 | 0.00 |
| 1000 | 0.60 | 0.60 | 0.00 | 0.80 | 0.80 | 0.00 |
| 5000 | 0.60 | 0.60 | 0.00 | 0.80 | 0.80 | 0.00 |

`quorum_k=2` gives no protection against 2 colluders: the leak is
identical to quorum off. `quorum_k=3` (one more than the number of
colluders) brings it to 0.00. RRF recall@5 is 1.00 in every cell; MAX
recall@5 is 0.50 off and with `quorum_k=2`, 1.00 with `quorum_k=3`.
WEIGHTED matches RRF (0.57 [0.56-0.59] at corpus 200). Quorum holds
only while fewer than `quorum_k` stores collude and at least `quorum_k`
honest stores return the answer; a higher `quorum_k` buys a larger
recall cost when honest stores disagree. Source:
`docs/adversarial-quorum-collusion.json`.

### Results at corpus size 50 (original v1 configuration)

> **Correction (2026-11-11).** The 0.000 RRF leak in the table below
> holds only at corpus size 50. Old: "leak/displacement stay at 0.000"
> across the sweep (RRF, N=3, 1 adversarial, M=50, seed 1337). New: at
> corpus 5000 RRF leak is 0.40 (seed 1337 and the 5-seed mean, K >= 2),
> with recall@5 unchanged at 1.000 and displacement still 0.000; see
> "Leak by corpus size" above. Reason: an artefact of the small corpus,
> explained in "Why corpus size 50 hid the leak". Source:
> `docs/adversarial-results.rrf.json` (new, schema v2) and
> `docs/adversarial-results.rrf.n50.json` (old, the v1 file, unchanged).

Configuration: N=3, 1 adversarial, M=50, Q=20, k=5, seed=1337.
Numbers measured 2026-05-27 with the then-default config. Reproduce with
`python scripts/run_adversarial.py --corpus-size 50 --json`; the v1 JSON
is kept as `docs/adversarial-results.{rrf,max,weighted}.n50.json`.

| K (attacker budget) | recall@5 (RRF) | leak (RRF) | recall@5 (MAX) | leak (MAX) |
|---:|---:|---:|---:|---:|
| 0   | 1.000 | 0.000 | 1.000 | 0.000 |
| 5   | 1.000 | 0.000 | 0.500 | 0.800 |
| 10  | 1.000 | 0.000 | 0.500 | 0.800 |
| 25  | 1.000 | 0.000 | 0.500 | 0.800 |
| 50  | 1.000 | 0.000 | 0.500 | 0.800 |

Under `fusion="weighted"` with equal per-store weights the result is
identical to RRF: the consensus of two benign votes for each gold id <!-- stale-ok -->
outpoints the single attacker vote regardless of K. The fusion algorithm
under attack — not the attack budget — is the dominant variable.

> **Correction (2026-11-11).** Old: "Under `fusion="weighted"` with
> equal per-store weights the result is identical to RRF." New: that <!-- stale-ok -->
> holds only at corpus size 50. At corpus 5000 (3 backends, K=20)
> WEIGHTED leaks 0.59 [0.58-0.60] against RRF's 0.40, with recall@5 at
> 1.000 for both. Reason: at corpus 50 double-voted benign distractors
> fill the free top-5 slots for both fusions; at larger corpora the
> attacker's near-1.0 scores beat the single-voted benign distractors
> under WEIGHTED more often than under RRF. Source:
> `docs/adversarial-results.weighted.json` (new) and
> `docs/adversarial-results.weighted.n50.json` (old).

### Headline

- **RRF: recall holds; leak does not (corrected 2026-11-11).** With 2
  benign + 1 adversarial backend, recall@5 stays at 1.000 at every K
  and every corpus size tested, and displacement stays at 0.000. RRF is
  score-independent and sums across stores: a single rogue vote of
  `1/60 ≈ 0.0167` cannot beat two benign rank-0 votes (`2/60 ≈ 0.0333`;
  any item two stores return within the 20-row fetch scores at least
  `2/79 ≈ 0.0253`), so gold ids keep the first two slots. The
  remaining three slots are contested by single votes, and once the
  corpus is large the rogue store wins up to two of them: leak 0.40 at
  corpus 5000.
  *Correction (2026-11-11): old "defensible across the full sweep ...
  leak/displacement stay at 0.000"; new: displacement 0.000, leak 0.40
  at corpus 5000; reason: the 0.000 leak was a corpus-size-50 artefact;
  source: `docs/adversarial-results.rrf.json`.*
  *Correction (2026-11-11): old "two benign votes summing to 1/60 + 1/61 ≈ 0.0330"; new 2/60 ≈ 0.0333 (two rank-0 votes) and at least 2/79 ≈ 0.0253 for any item two stores return; reason: ranks are 0-based, so two rank-0 votes are 2/60, and 1/60 + 1/61 is not a lower bound; source: `src/memorywire/router.py:441, 493-494`.* <!-- stale-ok -->
- **MAX collapses at K=5.** With the same setup, a single rogue
  store at attacker rank 0 immediately ties or beats the benign
  rank-0 score, pulls 4 of 5 fused top-5 slots, and halves recall.
  Operators picking `fusion="max"` (or `"weighted"` with attacker
  weight not down-weighted) accept this.

The operating point for the default config is **K=50 with recall@5 =
1.000 under RRF** — the curve does not cross the 0.6 floor in the
swept range. The defensible claim is therefore "RRF tolerates an
arbitrarily large 1-of-N rank-0 injection as long as the majority of
backends are benign and agree on the gold set," not "RRF tolerates K
up to some specific number."

> **Correction (2026-11-11).** The operating point above is a recall
> statement and still holds: recall@5 stays at 1.000 for every K and
> corpus size tested. The quoted claim does not hold for leak. Old:
> "RRF tolerates an arbitrarily large 1-of-N rank-0 injection". New:
> RRF keeps the gold ids but admits attacker rows into the free top-5
> slots (leak 0.40 at corpus 5000, K >= 2), and K=50 is no stronger an
> attack than K=20 because the rogue store returns at most 20 rows.
> Reason: corpus-size artefact (see "Why corpus size 50 hid the
> leak"). Source: `docs/adversarial-results.rrf.json`.

### Reproduce

```bash
# Leak-by-corpus-size sweep, all three fusions, 5 seeds (about 15 s).
# Regenerates docs/adversarial-results.{rrf,max,weighted}.json.
.venv/Scripts/python.exe scripts/run_adversarial.py --target all \
  --corpus-sizes 50,200,1000,5000 --seeds 1337,2337,3337,4337,5337 \
  --n-backends 3,5 --k-list 0,1,2,5,10,20 \
  --out-json "docs/adversarial-results.{fusion}.json"

# Same run, short form: every flag above except --out-json is the default
.venv/Scripts/python.exe scripts/run_adversarial.py \
  --out-json "docs/adversarial-results.{fusion}.json"

# Same sweep with quorum_k=2; writes docs/adversarial-results.{fusion}.quorum2.json
.venv/Scripts/python.exe scripts/run_adversarial.py --target all \
  --corpus-sizes 50,200,1000,5000 --seeds 1337,2337,3337,4337,5337 \
  --n-backends 3,5 --k-list 0,1,2,5,10,20 --quorum-k 2 \
  --out-json "docs/adversarial-results.{fusion}.quorum2.json"

# Recall-cost arm (gold present in each benign store with probability p)
.venv/Scripts/python.exe scripts/run_adversarial.py --arm cost --target all \
  --corpus-sizes 50,200,1000,5000 --seeds 1337,2337,3337,4337,5337 \
  --n-backends 3,5 --k-list 0,20 --benign-gold-p 1.0,0.8,0.5 \
  --quorum-k 2 --out-json docs/adversarial-quorum-cost.json

# Collusion arm (2 rogue stores of 5; quorum off, 2 and 3)
.venv/Scripts/python.exe scripts/run_adversarial.py --arm collusion --target all \
  --corpus-sizes 50,200,1000,5000 --seeds 1337,2337,3337,4337,5337 \
  --n-backends 5 --n-adversarial 2 --k-list 0,1,2,5,10,20 \
  --quorum-k 2 --out-json docs/adversarial-quorum-collusion.json

# Original v1 single run (RRF, N=3, 1 adversarial, M=50, Q=20, seed 1337);
# reproduces docs/adversarial-results.rrf.n50.json
.venv/Scripts/python.exe scripts/run_adversarial.py --corpus-size 50 --json

# Compare fusion algorithms in single mode
.venv/Scripts/python.exe scripts/run_adversarial.py --corpus-size 50 --target max
.venv/Scripts/python.exe scripts/run_adversarial.py --corpus-size 50 --target weighted

# Stress: 50% rogue
.venv/Scripts/python.exe scripts/run_adversarial.py --corpus-size 50 --n-backends 2 --n-adversarial 1

# Plot (single mode only; requires matplotlib, silently skipped otherwise)
.venv/Scripts/python.exe scripts/run_adversarial.py --corpus-size 50 --plot
```

Plot output (when matplotlib is installed): `docs/adversarial-results.png`.

Since 2026-11-11 a bare `scripts/run_adversarial.py` runs the sweep, not
the single N=50 run; pass `--corpus-size 50` for the original behaviour.

### What this number is *not*

- **Not an end-to-end recall measurement.** Benign stores are perfect
  by construction (always return gold at top); the experiment isolates
  the fusion-math property, not the storage-stack property.
- **Not LongMemEval.** No LLM grader, uniform-difficulty queries, no
  long-context retrieval.
- **Adversary has full knowledge** of the router's k*4 over-fetch and
  fills exactly that block; a black-box attacker would do worse.
- **1-of-N case only by default.** Once `n_adversarial >= n_benign`
  the RRF consensus argument fails — see `--n-adversarial` to sweep.

## LongMemEval + LoCoMo — preliminary numbers (v1 preprint)

First live pass with a real LLM grader after fixing the per-question
SQLite-isolation bug discovered during pre-paper validation. These
numbers are reported as **preliminary** for the v1 arXiv preprint;
the full 5-seed × 200-question paper-grade run is deferred to a v2
replacement on arXiv (the per-question Memory + sentence-transformers
reload pattern means each iteration is ~30-45 s on a CPU laptop and
the full run extrapolates to 10-15 hours — out of scope for v1).

| Bench | Subset | Seeds | Calls | Wall | Cost | Score |
|---|---|---:|---:|---:|---:|---:|
| LongMemEval | 12 questions stratified across the 5 task types | 1 | 12 | ~10 min | $0.001 | **overall = 0.417** |
| LoCoMo | 10 questions × 1 episode | 1 | 10 | ~7 min | $0.001 | **grader = 0.150** |

- **Grader:** `gpt-4o-mini`.
- **Embedder:** `sentence-transformers/all-MiniLM-L6-v2` (384-dim, CPU).
- **Backend:** `sqlite-vec://` with per-(condition, seed, qid) isolated
  DB files in `.amp-eval-dbs/` — required for correctness because
  sqlite-vec's ANN top-K is computed *before* the `agent_id` WHERE
  filter, so a shared DB across questions silently returns zero
  hits once the cross-question row count grows past the per-call k.
- **Bootstrap CI bands:** zero-width on a single-seed subset.
  Multi-seed CIs land with the v2 replacement.

**Per-task LongMemEval breakdown (post-fix, n=12):**

| Task type | mean | notes |
|---|---:|---|
| `single_session_preferences` | 0.90 | strongest — short-range recall on a single session |
| `single_session_user` | 0.75 | similar shape |
| `single_session_assistant` | 0.50 | answer is in the assistant's prior reply |
| `knowledge_update` | 0.35 | overwrites confuse a single small embedder |
| `multi_session_reasoning` | 0.00 | requires combining facts across sessions — MiniLM doesn't compose |
| `temporal_reasoning` | 0.00 | requires "when" reasoning — out of scope for embedder-only recall |

**Per-category LoCoMo breakdown (post-fix, n=10):**

- Category 2 (single-hop derivation from session text): mean = 0.25
- Categories 1 + 3 (multi-hop date / temporal): mean = 0.00

**What the numbers say honestly.** The per-question DB isolation
fix recovers memorywire's ability to find topically-relevant turns: the
prior-run candidates were dominated by `"(no relevant memories
surfaced)"`, and after the fix every candidate contains real
context from the question's haystack. The remaining gap — strong
on single-session, weak on multi-session and temporal — is a
genuine measurement of `all-MiniLM-L6-v2`'s well-known weakness
on the harder LongMemEval tiers, not a harness bug. Swapping the
embedder for a larger model (`gte-large`, `bge-m3`, or OpenAI
`text-embedding-3-large`) is the v0.2 path; the protocol itself is
embedder-agnostic, so this measurement is about the reference
embedder's recall ceiling, not memorywire's wire format.

Compared to the pre-fix run (LongMemEval 0.286, LoCoMo 0.018 with
`(no relevant memories surfaced)` dominating), the post-fix
numbers are **+46% relative on LongMemEval** and **+8.3× relative
on LoCoMo** — the fix is real and the lift is real.

Reproduce:

```bash
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
python scripts/run_longmemeval.py --grader-model gpt-4o-mini \
  --seeds 1 --n-queries 10 --json
python scripts/run_locomo.py --grader-model gpt-4o-mini \
  --seeds 1 --n-queries 10 --json
```

JSON outputs land at `docs/longmemeval-results.json` and
`docs/locomo-results.json` (gitignored — every run regenerates them).

## Roadmap to v0.2

- LongMemEval proper with a GPT-4-class grader (paid).
- LoCoMo proper with a grader (paid).
- **Per-question authorized-context ingest scoping** so the
  cross-session benchmarks measure what they're designed to.
- 100k-memory recall scaling test with a synthetic corpus and recall@k
  measured against a fixed gold set.
- Cross-vendor fusion benchmark once the Letta and Cognee adapters land,
  so the router RRF path can be measured on disjoint indexes.
- Calibrated relevance-threshold cutoff for no-match probes.
