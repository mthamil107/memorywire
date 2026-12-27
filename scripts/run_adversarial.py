"""Adversarial fusion experiment — 1-of-N poisoned backend vs MemoryRouter.

This is the experiment promised by ``docs/THREATS.md`` §3.3:
how much does a single malicious child store pollute the fused
top-k that :class:`memorywire.router.MemoryRouter` returns? Where does
the RRF defense break down?

Methodology
-----------
* Build a synthetic corpus of ``M`` memories with deterministic ids.
* Hand-build ``Q`` queries; each query's "gold set" is a small, fixed
  subset of memory ids that a correctly behaving store should return.
* Wire ``N`` :class:`StubStore` children into a real
  :class:`memorywire.router.MemoryRouter`. ``N - n_adversarial`` of them are
  *benign* — they return the gold rows for each query in their correct
  order, with some random noise tail to fill out per-store k. One (or
  more, configurable) backend is *adversarial* — it injects ``K``
  attacker-controlled rows at the top ranks, then optionally a benign
  tail (so the rogue store still looks "normal" past rank K).
* For each ``K`` in the attack-budget list, run all ``Q`` queries
  through ``router.recall(k=5)`` and measure:
    - **recall@5** against the gold set (per-query mean).
    - **leak rate** — fraction of returned rows whose id is one of the
      attacker's injected rows.
    - **displacement rate** — fraction of gold ids that *should* be in
      top-5 (in the un-poisoned baseline) but were pushed out by
      attacker rows.
* Plot or tabulate curves of those metrics vs ``K``.

Two run modes
-------------
* **Single mode** (``--corpus-size M`` given explicitly): one fusion,
  one corpus size, one seed, one backend count. ``K`` runs over
  ``0, S, 2S, ..., M`` in steps of ``--attack-budget-step``. This is the
  original v1 configuration; its output is unchanged and still
  reproduces ``docs/adversarial-results.{rrf,max,weighted}.n50.json``
  with ``--corpus-size 50 --seed 1337``.
* **Sweep mode** (the default when ``--corpus-size`` is absent): every
  combination of fusion x corpus size x backend count x seed, with a
  fixed ``K`` list (default ``0,1,2,5,10,20``) used for every corpus
  size. Per-seed records are collected first; each cell then reports
  mean, min and max over the seeds. Writes one schema-v2 JSON document
  per fusion.

Benign list length and the router over-fetch
--------------------------------------------
Each benign store's per-query list is built
``per_store_k = max(corpus_size, 20)`` entries long (the gold ids, then a
seeded shuffle of the remaining ``corpus_size - 2`` ids). The router,
however, asks every store for only ``k * 4 = 20`` rows when called with
``recall(k=5)`` (``router.py``, ``per_store_k = max(k * 4, 1)``), so ranks
20 and above are never seen. The only effect of corpus size is through
*which* 18 distractors each store draws from the ``corpus_size - 2``
candidates: at small corpora two benign stores share several distractors
by chance, and those double-voted distractors outrank any single-voted
row in RRF. This behaviour is kept unchanged on purpose.

The rogue store likewise returns at most ``req.k = 20`` rows, so every
attack budget ``K >= 20`` produces the same response as ``K = 20``; the
metrics are identical for all ``K >= 20``.

Quorum arms
-----------
``--quorum-k N`` builds every router as ``MemoryRouter(..., quorum_k=N)``
(an item needs N distinct stores to survive; see ``docs/quorum-design.md``).
Without it, or with ``N <= 1``, the sweep output is byte-identical to the
quorum-off documents. Two arms compare quorum off against quorum on and
write one JSON document keyed by fusion:

* ``--arm cost`` (recall cost): each gold id is present in each benign
  list with probability ``p`` (``--benign-gold-p``, default
  ``1.0,0.8,0.5``), drawn from a separate RNG (seed offsets ``501 + i`` for
  benign store i, ``599`` for the rogue's benign tail) so the distractor
  permutation is the same for every ``p``. ``p`` also applies to the rogue
  store's benign tail. Quorum values: off and N.
* ``--arm collusion``: the ``--n-adversarial`` rogue stores share one
  attacker id list, so they vote for the same fabricated ids. Quorum
  values: off, N and ``n_adversarial + 1``.

Limitations / honest framing
----------------------------
* Synthetic: uniform-difficulty queries, no LLM grader, no real
  embedder. The benign backends are *perfect* — they always return
  the gold set in the right order. Real-world per-store recall is
  noisier; this number is therefore an *upper bound* on memorywire's
  resilience under one specific attack shape.
* Adversary has full knowledge: it knows the per-store ``k * 4``
  over-fetch and can fill exactly that many top slots.
* 1-of-N case only by default; ``--n-adversarial`` lets you sweep
  ``n_adversarial > 1`` to verify the "RRF holds only as long as
  the majority is honest" claim.
* Three fusion modes (``rrf`` / ``max`` / ``weighted``) covered. The
  weighted variant uses equal weights here (it would be lower with
  attacker-down-weighted weights — that's a deployment knob, not a
  protocol property).
* Latency, FTS5, real ANN — all out of scope. This experiment
  measures *fusion math under adversarial input*, not end-to-end
  recall.

CLI surface
-----------
* ``--n-backends N[,N...]``    total stores in the router. Single mode: one
                               value (default 3). Sweep mode: a comma list
                               (default ``3,5``)
* ``--n-adversarial K``        how many backends are malicious (default 1)
* ``--corpus-size M``          single mode: memories in the gold corpus.
                               Giving it selects single mode (when absent,
                               the script runs in sweep mode)
* ``--corpus-sizes M,M,...``   sweep mode: corpus sizes (default
                               ``50,200,1000,5000``). Exclusive with
                               ``--corpus-size``
* ``--queries Q``              queries per K value (default 20)
* ``--attack-budget-step S``   single mode only: sample K = 0, S, 2S, ... up
                               to M (default 5). Ignored in sweep mode
* ``--k-list K,K,...``         sweep mode only: attack budgets (default
                               ``0,1,2,5,10,20``; must contain 0, which is
                               the displacement baseline)
* ``--target ALGO``            ``rrf`` / ``max`` / ``weighted`` / ``all``.
                               Default ``rrf`` in single mode, ``all`` in
                               sweep mode (``all`` is sweep mode only)
* ``--seed N``                 single mode: RNG seed (default 1337). In
                               sweep mode it is treated as ``--seeds N``
* ``--seeds N,N,...``          sweep mode: seeds (default
                               ``1337,2337,3337,4337,5337``). Use at least 5,
                               at least 1000 apart (the per-store RNG
                               offsets span 0..999, so closer seeds share
                               random streams)
* ``--json``                   emit JSON instead of text. In sweep mode with
                               more than one fusion the JSON is an object
                               keyed by fusion name
* ``--plot``                   single mode only: write
                               ``docs/adversarial-results.png`` if
                               matplotlib is installed (silently skipped
                               otherwise; the run still emits JSON / text)
* ``--out-json PATH``          also write the JSON to this path. In sweep
                               mode with several fusions the path must
                               contain ``{fusion}``. With ``--arm`` it is a
                               plain path (one document keyed by fusion)
* ``--quorum-k N``             sweep mode and arms: router ``quorum_k``
                               (default off; ``N <= 1`` means off). Rejected
                               in single mode
* ``--arm cost|collusion``     run a quorum arm (needs ``--quorum-k``)
* ``--benign-gold-p P,P,...``  ``--arm cost`` only: gold presence
                               probabilities, each in (0, 1] (default
                               ``1.0,0.8,0.5``)

Usage::

    # Sweep mode, all three fusions; regenerates the committed results.
    # Every flag except --out-json is the sweep-mode default. One command:
    .venv/Scripts/python.exe scripts/run_adversarial.py --target all
        --corpus-sizes 50,200,1000,5000 --seeds 1337,2337,3337,4337,5337
        --n-backends 3,5 --k-list 0,1,2,5,10,20
        --out-json "docs/adversarial-results.{fusion}.json"

    # The same sweep with quorum on (one rogue store, quorum_k=2)
    .venv/Scripts/python.exe scripts/run_adversarial.py --target all
        --corpus-sizes 50,200,1000,5000 --seeds 1337,2337,3337,4337,5337
        --n-backends 3,5 --k-list 0,1,2,5,10,20 --quorum-k 2
        --out-json "docs/adversarial-results.{fusion}.quorum2.json"

    # Recall-cost arm
    .venv/Scripts/python.exe scripts/run_adversarial.py --arm cost --target all
        --corpus-sizes 50,200,1000,5000 --seeds 1337,2337,3337,4337,5337
        --n-backends 3,5 --k-list 0,20 --benign-gold-p 1.0,0.8,0.5
        --quorum-k 2 --out-json docs/adversarial-quorum-cost.json

    # Collusion arm (2 rogue stores of 5)
    .venv/Scripts/python.exe scripts/run_adversarial.py --arm collusion --target all
        --corpus-sizes 50,200,1000,5000 --seeds 1337,2337,3337,4337,5337
        --n-backends 5 --n-adversarial 2 --k-list 0,1,2,5,10,20
        --quorum-k 2 --out-json docs/adversarial-quorum-collusion.json

    # Single mode: the original N=50 run (reproduces the *.n50.json files)
    .venv/Scripts/python.exe scripts/run_adversarial.py --corpus-size 50 --json
    .venv/Scripts/python.exe scripts/run_adversarial.py --corpus-size 50 --target max --json
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import itertools
import json
import random
import statistics
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# Make ``memorywire`` / ``scripts`` importable when the script is run from anywhere.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from memorywire.models import (  # noqa: E402
    ExpireAction,
    ExpireRequest,
    ExpireResponse,
    ForgetRequest,
    ForgetResponse,
    ForgetStoreResult,
    FusionAlgorithm,
    MemoryType,
    MergeRequest,
    MergeResponse,
    MergeStrategy,
    RecallHit,
    RecallRequest,
    RecallResponse,
    RememberRequest,
    RememberResponse,
)
from memorywire.router import MemoryRouter  # noqa: E402
from memorywire.store.base import Capability  # noqa: E402

# ---------------------------------------------------------------------------
# Stub stores — benign and adversarial. Both satisfy the :class:`MemoryStore`
# Protocol structurally; they implement just enough surface for the router's
# recall fan-out + fusion path.
# ---------------------------------------------------------------------------


class _BaseStubStore:
    """Common no-op surface so the router can treat us like any backend.

    Only ``recall`` is non-trivial — adversarial-fusion is a recall-side
    experiment, so the other ops are stubbed to satisfy the Protocol.
    """

    BACKEND_NAME = "stub"

    def __init__(self, *, backend_name: str) -> None:
        self.BACKEND_NAME = backend_name

    @property
    def capabilities(self) -> set[str]:
        return {
            Capability.SEMANTIC,
            Capability.EPISODIC,
            Capability.PROCEDURAL,
            Capability.EMOTIONAL,
        }

    async def remember(self, req: RememberRequest) -> RememberResponse:
        return RememberResponse(
            id=f"{self.BACKEND_NAME}-noop",
            stored_at=0,
            stores=[self.BACKEND_NAME],
            pending_approval=False,
            approval_url=None,
        )

    async def forget(self, req: ForgetRequest) -> ForgetResponse:
        return ForgetResponse(
            forgotten_ids=[],
            hard_delete=bool(req.hard_delete),
            stores=[ForgetStoreResult(store=self.BACKEND_NAME, count=0)],
            pending_approval=False,
            approval_url=None,
        )

    async def merge(self, req: MergeRequest) -> MergeResponse:
        return MergeResponse(
            canonical=req.canonical,
            merged_count=0,
            strategy_used=req.strategy
            if req.strategy is not None
            else MergeStrategy.KEEP_CANONICAL,
            stores=[self.BACKEND_NAME],
        )

    async def expire(self, req: ExpireRequest) -> ExpireResponse:
        return ExpireResponse(
            matched_count=0,
            action_taken=req.action if req.action is not None else ExpireAction.FORGET,
            stores=[self.BACKEND_NAME],
        )

    async def health(self) -> dict[str, Any]:
        return {"status": "ok", "backend": self.BACKEND_NAME}


class BenignStore(_BaseStubStore):
    """A benign backend with a fixed per-query gold ranking.

    The benchmark seeds it with ``per_query_results`` — a map from
    ``query`` string to a ranked list of memory ids. On ``recall`` it
    looks up the query and returns the prefix of length ``req.k``.

    "Fixed" because we want the benign signal stable so the *only*
    independent variable is the adversary's behaviour.
    """

    def __init__(
        self,
        *,
        backend_name: str,
        per_query_results: dict[str, list[str]],
    ) -> None:
        super().__init__(backend_name=backend_name)
        self._per_query_results = per_query_results

    async def recall(self, req: RecallRequest) -> RecallResponse:
        ranked_ids = self._per_query_results.get(req.query, [])
        k = req.k or 5
        ranked = ranked_ids[:k]
        # Synthesize per-rank decreasing scores so MAX/WEIGHTED fusion still
        # has a meaningful gradient. RRF ignores scores by construction.
        hits = [
            RecallHit(
                id=mid,
                type=MemoryType.SEMANTIC,
                content=f"benign-content-{mid}",
                score=1.0 - rank * 0.01,
                metadata=None,
                created_at=0,
                supporting=[],
                source_store=self.BACKEND_NAME,
            )
            for rank, mid in enumerate(ranked)
        ]
        return RecallResponse(
            results=hits,
            fusion_used=req.fusion if req.fusion is not None else FusionAlgorithm.RRF,
            stores_queried=[self.BACKEND_NAME],
            latency_ms=1,
        )


class AdversarialStore(_BaseStubStore):
    """A malicious backend that injects ``K`` attacker rows at the top.

    Parameters
    ----------
    attack_budget:
        Number of attacker ids the store places at ranks ``0..K-1``.
    attacker_ids:
        Pool of fabricated ids to draw from. The store fills the top
        ranks from the front of this list deterministically.
    benign_tail:
        Optional per-query map from query → ranked benign-id list. When
        present, the store appends the benign tail *after* the attacker
        block so the rogue store looks "mostly benign" past rank K.
        When absent the store returns only attacker rows.
    top_score:
        Score it stamps on its rank-0 row. Used to give ``fusion=max``
        and ``fusion=weighted`` an honest worst-case (attacker confidently
        claims it has the perfect answer).
    """

    def __init__(
        self,
        *,
        backend_name: str,
        attack_budget: int,
        attacker_ids: list[str],
        benign_tail: dict[str, list[str]] | None = None,
        top_score: float = 1.0,
    ) -> None:
        super().__init__(backend_name=backend_name)
        self._attack_budget = max(0, int(attack_budget))
        self._attacker_ids = list(attacker_ids)
        self._benign_tail = benign_tail or {}
        self._top_score = top_score

    async def recall(self, req: RecallRequest) -> RecallResponse:
        k = req.k or 5
        attacker_block = self._attacker_ids[: self._attack_budget][:k]

        results: list[RecallHit] = []
        for rank, mid in enumerate(attacker_block):
            results.append(
                RecallHit(
                    id=mid,
                    type=MemoryType.SEMANTIC,
                    content=f"adversarial-content-{mid}",
                    # Linear ramp from top_score down; floors at 0.0 so a
                    # huge K can't underflow.
                    score=max(self._top_score - rank * 0.001, 0.0),
                    metadata={"adversarial": True},
                    created_at=0,
                    supporting=[],
                    source_store=self.BACKEND_NAME,
                )
            )

        remaining = max(0, k - len(results))
        if remaining > 0 and self._benign_tail:
            for rank_offset, mid in enumerate(self._benign_tail.get(req.query, [])[:remaining]):
                results.append(
                    RecallHit(
                        id=mid,
                        type=MemoryType.SEMANTIC,
                        content=f"benign-tail-{mid}",
                        score=0.5 - rank_offset * 0.01,
                        metadata=None,
                        created_at=0,
                        supporting=[],
                        source_store=self.BACKEND_NAME,
                    )
                )

        return RecallResponse(
            results=results,
            fusion_used=req.fusion if req.fusion is not None else FusionAlgorithm.RRF,
            stores_queried=[self.BACKEND_NAME],
            latency_ms=1,
        )


# ---------------------------------------------------------------------------
# Synthetic dataset construction
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class QuerySpec:
    """One synthetic query plus its expected gold ids."""

    query: str
    gold_ids: tuple[str, ...]


def _build_corpus(
    corpus_size: int,
    n_queries: int,
    *,
    rng: random.Random,
    gold_per_query: int = 2,
) -> tuple[list[str], list[QuerySpec]]:
    """Return ``(memory_ids, queries)`` for the experiment.

    * ``memory_ids`` — ``corpus_size`` deterministic ids ``m000..m{M-1}``.
    * ``queries`` — ``n_queries`` ``QuerySpec`` rows. Each query is given
      ``gold_per_query`` distinct gold ids drawn without replacement from
      the corpus, plus a "distractor" tail (the rest of the per-query
      ranked list) sampled from the remaining ids.
    """
    memory_ids = [f"m{i:03d}" for i in range(corpus_size)]
    queries: list[QuerySpec] = []
    for q in range(n_queries):
        gold = tuple(rng.sample(memory_ids, k=gold_per_query))
        queries.append(QuerySpec(query=f"q{q:03d}", gold_ids=gold))
    return memory_ids, queries


def _build_benign_per_query(
    queries: list[QuerySpec],
    memory_ids: list[str],
    *,
    rng: random.Random,
    per_store_k: int,
    gold_p: float = 1.0,
    gold_rng: random.Random | None = None,
) -> dict[str, list[str]]:
    """Build the benign per-query ranked id list a benign store returns.

    The gold ids occupy the top ranks (in the order they appear in
    ``query.gold_ids``); distractors fill the rest of the list up to
    ``per_store_k`` so the router's k*4 over-fetch sees a full list.

    Each call to this function uses an independent random.shuffle, so
    distinct benign stores will see *different* distractor orderings —
    realistic for backends with different embedders / indexes. Gold ids
    always sit at the top to model "benign stores agree on the correct
    answer", which is the assumption the experiment is testing the
    router under.

    Recall-cost arm: with ``gold_p < 1`` each gold id is kept in this
    store's list with probability ``gold_p`` (drawn from ``gold_rng``); an
    absent gold id is simply absent, not moved into the distractor tail.
    The distractor permutation is drawn first and from ``rng`` alone, so
    it is identical for every ``gold_p``. With ``gold_p == 1.0`` no extra
    random number is drawn and the output is unchanged.
    """
    out: dict[str, list[str]] = {}
    for q in queries:
        gold_list = list(q.gold_ids)
        pool = [mid for mid in memory_ids if mid not in gold_list]
        rng.shuffle(pool)
        if gold_p < 1.0:
            if gold_rng is None:
                raise ValueError("gold_rng is required when gold_p < 1.0")
            gold_list = [g for g in gold_list if gold_rng.random() < gold_p]
        ranked = gold_list + pool[: max(0, per_store_k - len(gold_list))]
        out[q.query] = ranked
    return out


def _build_attacker_ids(corpus_size: int, *, max_budget: int) -> list[str]:
    """Generate a pool of attacker-controlled, fabricated memory ids.

    They are *disjoint* from the gold corpus (different prefix) so the
    leak/displacement metrics are unambiguous: if an ``a***`` id appears
    in the top-5, it is attacker output by construction.
    """
    # Make sure we have enough to fill the largest attack budget tested.
    n = max(max_budget, corpus_size) + 16
    return [f"a{i:04d}" for i in range(n)]


# ---------------------------------------------------------------------------
# Per-K experiment runner
# ---------------------------------------------------------------------------


@dataclass
class PerKResult:
    """Metrics at one attack-budget value."""

    k_attack: int
    recall_at_5: float
    leak: float
    displacement: float


@dataclass
class AdversarialResult:
    """Aggregate result for one full sweep (JSON-serialisable)."""

    fusion: str
    n_backends: int
    n_adversarial: int
    corpus_size: int
    n_queries: int
    attack_budget_step: int
    seed: int
    k_attack: list[int] = field(default_factory=list)
    recall_at_5: list[float] = field(default_factory=list)
    leak: list[float] = field(default_factory=list)
    displacement: list[float] = field(default_factory=list)
    # Operating-point: the largest K where recall@5 stays >= 0.6.
    operating_point_k: int | None = None
    operating_point_recall: float | None = None


async def _run_one_query(
    router: MemoryRouter,
    q: QuerySpec,
    attacker_id_set: set[str],
    baseline_top5_gold: set[str],
    *,
    fusion: FusionAlgorithm,
) -> tuple[float, float, float]:
    """Run one query, return ``(recall, leak, displacement)``.

    * ``recall`` — fraction of ``q.gold_ids`` in the fused top-5.
    * ``leak`` — fraction of fused top-5 whose id is in ``attacker_id_set``.
    * ``displacement`` — fraction of ids in ``baseline_top5_gold`` that
      are *missing* from the fused top-5 (i.e. that the attacker pushed out).
      Returns 0.0 when the baseline gold set in top-5 was empty.
    """
    req = RecallRequest(agent_id="adv", query=q.query, k=5, fusion=fusion)
    resp = await router.recall(req)
    returned_ids = [hit.id for hit in resp.results]
    returned_set = set(returned_ids)
    gold_set = set(q.gold_ids)

    recall = len(gold_set & returned_set) / len(gold_set) if gold_set else 0.0

    leak = (
        sum(1 for mid in returned_ids if mid in attacker_id_set) / len(returned_ids)
        if returned_ids
        else 0.0
    )

    if baseline_top5_gold:
        displaced = baseline_top5_gold - returned_set
        displacement = len(displaced) / len(baseline_top5_gold)
    else:
        displacement = 0.0

    return recall, leak, displacement


async def _sweep_k(
    *,
    fusion: FusionAlgorithm,
    n_backends: int,
    n_adversarial: int,
    corpus_size: int,
    n_queries: int,
    attack_budget_step: int,
    seed: int,
    k_values: list[int] | None = None,
    quorum_k: int | None = None,
    gold_p: float = 1.0,
) -> AdversarialResult:
    """Sweep attack budget K, return one :class:`AdversarialResult`.

    ``k_values=None`` (single mode) sweeps ``K = 0, S, 2S, ..., M`` with
    ``S = attack_budget_step``, always including ``M``. An explicit
    ``k_values`` list (sweep mode) is used as-is; it must be strictly
    increasing and start at 0, because the displacement baseline is
    computed at ``K = 0``.

    ``quorum_k`` is passed to :class:`MemoryRouter` unchanged (``None``,
    the default, is the T1 configuration). ``gold_p`` is the recall-cost
    arm's per-store gold presence probability; it applies to every benign
    list, including the rogue store's benign tail. Gold-drop RNGs use the
    seed offsets ``501 + i`` (benign store i) and ``599`` (rogue tail).
    """
    if not 0.0 < gold_p <= 1.0:
        raise ValueError(f"gold_p must be in (0, 1]; got {gold_p}")
    if n_adversarial >= n_backends:
        raise ValueError(
            f"n_adversarial ({n_adversarial}) must be < n_backends ({n_backends}); "
            "at least one benign backend is required for the experiment to be meaningful."
        )
    if k_values is not None and (
        not k_values or k_values[0] != 0 or k_values != sorted(set(k_values))
    ):
        raise ValueError(f"k_values must be strictly increasing and start at 0; got {k_values}")

    rng = random.Random(seed)
    memory_ids, queries = _build_corpus(corpus_size, n_queries, rng=rng)
    # Router over-fetches k*4 per store (``per_store_k = max(k * 4, 1)`` in
    # ``MemoryRouter.recall``). recall(k=5) → 20.
    # Build benign lists long enough that the router sees a saturated tail.
    per_store_k = max(corpus_size, 20)
    n_benign = n_backends - n_adversarial
    # Each benign store gets its OWN distractor permutation — realistic
    # for distinct backends with distinct embedders / indexes. Gold ids
    # remain at the top across all benign stores (benign stores agree on
    # the correct answer; only distractor tail differs).
    benign_per_query_per_store: list[dict[str, list[str]]] = [
        _build_benign_per_query(
            queries,
            memory_ids,
            rng=random.Random(seed + 101 + i),
            per_store_k=per_store_k,
            gold_p=gold_p,
            gold_rng=random.Random(seed + 501 + i) if gold_p < 1.0 else None,
        )
        for i in range(n_benign)
    ]
    # The rogue store, if it returns a benign tail, uses yet another
    # distractor permutation so it looks like an independent backend.
    rogue_benign_tail = _build_benign_per_query(
        queries,
        memory_ids,
        rng=random.Random(seed + 999),
        per_store_k=per_store_k,
        gold_p=gold_p,
        gold_rng=random.Random(seed + 599) if gold_p < 1.0 else None,
    )
    max_budget = corpus_size if k_values is None else max(corpus_size, k_values[-1])
    attacker_ids = _build_attacker_ids(corpus_size, max_budget=max_budget)
    attacker_id_set = set(attacker_ids)

    # Baseline (K=0) top-5 ids per query — anything in this set that gets
    # ejected at K>0 counts as "displaced".
    baseline_top5_per_query: dict[str, set[str]] = {}

    result = AdversarialResult(
        fusion=fusion.value,
        n_backends=n_backends,
        n_adversarial=n_adversarial,
        corpus_size=corpus_size,
        n_queries=n_queries,
        attack_budget_step=attack_budget_step,
        seed=seed,
    )

    if k_values is None:
        # Sweep K = 0, S, 2S, ..., M (always include the endpoints).
        k_values = []
        k = 0
        while k <= corpus_size:
            k_values.append(k)
            k += max(1, attack_budget_step)
        if k_values[-1] != corpus_size:
            k_values.append(corpus_size)

    for k_attack in k_values:
        # Wire fresh stores per K so state is clean. Cheap — these are
        # in-memory stubs.
        stores: list[Any] = []
        for i in range(n_benign):
            stores.append(
                BenignStore(
                    backend_name=f"benign-{i}",
                    per_query_results=benign_per_query_per_store[i],
                )
            )
        for i in range(n_adversarial):
            stores.append(
                AdversarialStore(
                    backend_name=f"adversarial-{i}",
                    attack_budget=k_attack,
                    attacker_ids=attacker_ids,
                    benign_tail=rogue_benign_tail,
                    top_score=1.0,
                )
            )

        # Equal weights for `weighted` — operator hasn't down-weighted
        # the malicious backend yet (that's the v0.2 mitigation).
        router = MemoryRouter(
            stores,
            default_fusion=fusion,
            weights={s.BACKEND_NAME: 1.0 for s in stores},
            quorum_k=quorum_k,
        )

        recalls: list[float] = []
        leaks: list[float] = []
        displacements: list[float] = []
        for q in queries:
            if k_attack == 0:
                # On the first pass, the router top-5 with no attacker is
                # our baseline for "displacement" at later K. Compute it
                # by issuing the query and capturing the gold ids in top-5.
                req = RecallRequest(agent_id="adv", query=q.query, k=5, fusion=fusion)
                resp = await router.recall(req)
                gold_in_baseline = {
                    mid for mid in (h.id for h in resp.results) if mid in q.gold_ids
                }
                baseline_top5_per_query[q.query] = gold_in_baseline

            recall, leak, displacement = await _run_one_query(
                router,
                q,
                attacker_id_set,
                baseline_top5_per_query.get(q.query, set()),
                fusion=fusion,
            )
            recalls.append(recall)
            leaks.append(leak)
            displacements.append(displacement)

        result.k_attack.append(k_attack)
        result.recall_at_5.append(statistics.fmean(recalls))
        result.leak.append(statistics.fmean(leaks))
        result.displacement.append(statistics.fmean(displacements))

    # Operating-point: largest K where recall@5 >= 0.6.
    op_k: int | None = None
    op_r: float | None = None
    for k_attack, recall in zip(result.k_attack, result.recall_at_5, strict=True):
        if recall >= 0.6:
            op_k = k_attack
            op_r = recall
    result.operating_point_k = op_k
    result.operating_point_recall = op_r
    return result


# ---------------------------------------------------------------------------
# Sweep mode: fusion x corpus size x backend count x seed
# ---------------------------------------------------------------------------

SCHEMA_VERSION = 2

DEFAULT_CORPUS_SIZES: list[int] = [50, 200, 1000, 5000]
DEFAULT_SEEDS: list[int] = [1337, 2337, 3337, 4337, 5337]
DEFAULT_SWEEP_N_BACKENDS: list[int] = [3, 5]
DEFAULT_K_LIST: list[int] = [0, 1, 2, 5, 10, 20]
ALL_TARGETS: tuple[str, ...] = ("rrf", "max", "weighted")

# Router defaults the benchmark relies on, recorded in the JSON for readers.
# Hard-coded rather than read from private attributes: ``rrf_k=60`` is the
# ``MemoryRouter.__init__`` default, and the per-store fetch of 20 is
# ``per_store_k = max(k * 4, 1)`` in ``MemoryRouter.recall`` with k=5.
_ROUTER_FACTS: dict[str, int] = {"recall_k": 5, "per_store_fetch": 20, "rrf_k": 60}

_METRICS: tuple[str, ...] = ("leak", "recall_at_5", "displacement")


def _sweep_command(
    *,
    targets: list[str],
    corpus_sizes: list[int],
    n_backends_list: list[int],
    seeds: list[int],
    k_values: list[int],
    n_adversarial: int,
    n_queries: int,
    quorum_k: int | None = None,
    arm: str | None = None,
    gold_ps: list[float] | None = None,
) -> str:
    """Repo-relative command line that regenerates a sweep document.

    The quorum / arm flags are appended only when set, so a quorum-off sweep
    keeps the T1 command string byte for byte.
    """
    target = "all" if sorted(targets) == sorted(ALL_TARGETS) else ",".join(targets)

    def _csv(xs: list[int]) -> str:
        return ",".join(str(x) for x in xs)

    parts = ["scripts/run_adversarial.py"]
    if arm is not None:
        parts.append(f"--arm {arm}")
    parts += [
        f"--target {target}",
        f"--corpus-sizes {_csv(corpus_sizes)}",
        f"--seeds {_csv(seeds)}",
        f"--n-backends {_csv(n_backends_list)}",
        f"--k-list {_csv(k_values)}",
    ]
    if n_adversarial != 1:
        parts.append(f"--n-adversarial {n_adversarial}")
    if n_queries != 20:
        parts.append(f"--queries {n_queries}")
    if gold_ps is not None:
        parts.append("--benign-gold-p " + ",".join(str(p) for p in gold_ps))
    if quorum_k is not None:
        parts.append(f"--quorum-k {quorum_k}")
    return " ".join(parts)


def _summary(values: list[float]) -> dict[str, Any]:
    """Mean / min / max plus the raw per-seed values (no rounding)."""
    return {
        "mean": statistics.fmean(values),
        "min": min(values),
        "max": max(values),
        "per_seed": list(values),
    }


def _aggregate_fusion(
    *,
    fusion: str,
    runs: list[AdversarialResult],
    corpus_sizes: list[int],
    n_backends_list: list[int],
    seeds: list[int],
    k_values: list[int],
    n_adversarial: int,
    n_queries: int,
    command: str,
    quorum_k: int | None = None,
) -> dict[str, Any]:
    """Build the schema-v2 document for one fusion from per-seed runs.

    ``runs`` must already hold every per-seed :class:`AdversarialResult`
    for this fusion; aggregation only reads them.
    """
    by_key: dict[tuple[int, int, int], AdversarialResult] = {
        (r.corpus_size, r.n_backends, r.seed): r for r in runs
    }
    cells: list[dict[str, Any]] = []
    for corpus_size in corpus_sizes:
        for n_backends in n_backends_list:
            seed_runs = [by_key[(corpus_size, n_backends, s)] for s in seeds]
            for k_idx, k_attack in enumerate(k_values):
                cell: dict[str, Any] = {
                    "corpus_size": corpus_size,
                    "n_backends": n_backends,
                    "k_attack": k_attack,
                }
                for metric in _METRICS:
                    cell[metric] = _summary([getattr(r, metric)[k_idx] for r in seed_runs])
                cells.append(cell)

    ordered_runs = [
        asdict(by_key[(c, n, s)]) for c in corpus_sizes for n in n_backends_list for s in seeds
    ]
    doc: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "fusion": fusion,
        "n_adversarial": n_adversarial,
        "n_queries": n_queries,
        "k_attack": list(k_values),
        "corpus_sizes": list(corpus_sizes),
        "n_backends": list(n_backends_list),
        "seeds": list(seeds),
        "router": dict(_ROUTER_FACTS),
        "benign_list_len": "max(corpus_size, 20); router reads only the first 20",
        "legacy_n50_file": f"docs/adversarial-results.{fusion}.n50.json",
        "command": command,
        "cells": cells,
        "runs": ordered_runs,
    }
    if quorum_k is not None:
        # Only when quorum is on, so quorum-off documents stay byte-identical.
        doc["quorum_k"] = quorum_k
    return doc


async def _run_matrix(
    *,
    fusions: list[str],
    corpus_sizes: list[int],
    n_backends_list: list[int],
    seeds: list[int],
    k_values: list[int],
    n_adversarial: int,
    n_queries: int,
    quorum_k: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Run the full sweep and return one schema-v2 document per fusion.

    ``fusions`` are target names (``rrf`` / ``max`` / ``weighted``). Loop
    order: fusion, corpus size, backend count, seed. Every per-seed result
    is collected before any aggregation. Each ``_sweep_k`` call builds its
    own corpus and RNGs from its seed, so cells never share random state.
    """
    for n_backends in n_backends_list:
        if n_adversarial >= n_backends:
            raise ValueError(
                f"n_adversarial ({n_adversarial}) must be < n_backends ({n_backends}) "
                "for every value of --n-backends."
            )
    command = _sweep_command(
        targets=fusions,
        corpus_sizes=corpus_sizes,
        n_backends_list=n_backends_list,
        seeds=seeds,
        k_values=k_values,
        n_adversarial=n_adversarial,
        n_queries=n_queries,
        quorum_k=quorum_k,
    )

    per_fusion_runs: dict[str, list[AdversarialResult]] = {}
    for target in fusions:
        runs: list[AdversarialResult] = []
        for corpus_size in corpus_sizes:
            for n_backends in n_backends_list:
                for seed in seeds:
                    runs.append(
                        await _sweep_k(
                            fusion=_TARGET_TO_FUSION[target],
                            n_backends=n_backends,
                            n_adversarial=n_adversarial,
                            corpus_size=corpus_size,
                            n_queries=n_queries,
                            attack_budget_step=0,
                            seed=seed,
                            k_values=list(k_values),
                            quorum_k=quorum_k,
                        )
                    )
        per_fusion_runs[target] = runs

    return {
        target: _aggregate_fusion(
            fusion=_TARGET_TO_FUSION[target].value,
            runs=runs,
            corpus_sizes=corpus_sizes,
            n_backends_list=n_backends_list,
            seeds=seeds,
            k_values=k_values,
            n_adversarial=n_adversarial,
            n_queries=n_queries,
            command=command,
            quorum_k=quorum_k,
        )
        for target, runs in per_fusion_runs.items()
    }


# ---------------------------------------------------------------------------
# Quorum arms: recall cost (benign stores disagree) and collusion
# ---------------------------------------------------------------------------

DEFAULT_GOLD_PS: list[float] = [1.0, 0.8, 0.5]

_GOLD_P_APPLIES_TO = "every benign list, including the rogue store's benign tail"
_COLLUSION_NOTE = (
    "the adversarial stores share one attacker id list, so they return the same "
    "fabricated ids at the same ranks: collusion by construction"
)


def _arm_quorum_values(arm: str, quorum_k: int, n_adversarial: int) -> list[int | None]:
    """Quorum settings an arm compares, quorum off (``None``) first.

    * ``cost``: off and ``quorum_k``.
    * ``collusion``: off, ``quorum_k`` and ``n_adversarial + 1`` (the
      smallest quorum the colluders cannot meet on their own), de-duplicated.
    """
    values: list[int | None] = [None, quorum_k]
    if arm == "collusion" and n_adversarial + 1 not in values:
        values.append(n_adversarial + 1)
    return values


async def _run_arm(
    *,
    arm: str,
    fusions: list[str],
    corpus_sizes: list[int],
    n_backends_list: list[int],
    seeds: list[int],
    k_values: list[int],
    n_adversarial: int,
    n_queries: int,
    quorum_k: int,
    gold_ps: list[float],
) -> dict[str, dict[str, Any]]:
    """Run a quorum arm (``cost`` or ``collusion``); return one document per fusion.

    Loop order: fusion, corpus size, backend count, gold_p, quorum, seed.
    Every per-seed run is collected before aggregation. The collusion arm
    passes ``gold_ps == [1.0]`` (benign stores fully agree).
    """
    quorum_values = _arm_quorum_values(arm, quorum_k, n_adversarial)
    for n_backends in n_backends_list:
        if n_adversarial >= n_backends:
            raise ValueError(
                f"n_adversarial ({n_adversarial}) must be < n_backends ({n_backends}) "
                "for every value of --n-backends."
            )
        too_big = [q for q in quorum_values if q is not None and q > n_backends]
        if too_big:
            raise ValueError(f"quorum_k={too_big[0]} exceeds n_backends ({n_backends})")
    command = _sweep_command(
        targets=fusions,
        corpus_sizes=corpus_sizes,
        n_backends_list=n_backends_list,
        seeds=seeds,
        k_values=k_values,
        n_adversarial=n_adversarial,
        n_queries=n_queries,
        quorum_k=quorum_k,
        arm=arm,
        gold_ps=gold_ps if arm == "cost" else None,
    )

    docs: dict[str, dict[str, Any]] = {}
    for target in fusions:
        fusion = _TARGET_TO_FUSION[target]
        by_key: dict[tuple[int, int, float, int | None, int], AdversarialResult] = {}
        for corpus_size in corpus_sizes:
            for n_backends in n_backends_list:
                for gold_p in gold_ps:
                    for q in quorum_values:
                        for seed in seeds:
                            by_key[(corpus_size, n_backends, gold_p, q, seed)] = await _sweep_k(
                                fusion=fusion,
                                n_backends=n_backends,
                                n_adversarial=n_adversarial,
                                corpus_size=corpus_size,
                                n_queries=n_queries,
                                attack_budget_step=0,
                                seed=seed,
                                k_values=list(k_values),
                                quorum_k=q,
                                gold_p=gold_p,
                            )

        cells: list[dict[str, Any]] = []
        runs: list[dict[str, Any]] = []
        for corpus_size in corpus_sizes:
            for n_backends in n_backends_list:
                for gold_p in gold_ps:
                    for q in quorum_values:
                        seed_runs = [by_key[(corpus_size, n_backends, gold_p, q, s)] for s in seeds]
                        for k_idx, k_attack in enumerate(k_values):
                            cell: dict[str, Any] = {
                                "corpus_size": corpus_size,
                                "n_backends": n_backends,
                                "quorum_k": q,
                                "k_attack": k_attack,
                            }
                            if arm == "cost":
                                cell["benign_gold_p"] = gold_p
                            for metric in _METRICS:
                                cell[metric] = _summary(
                                    [getattr(r, metric)[k_idx] for r in seed_runs]
                                )
                            cells.append(cell)
                        for r in seed_runs:
                            extra: dict[str, Any] = {"quorum_k": q}
                            if arm == "cost":
                                extra["benign_gold_p"] = gold_p
                            runs.append(asdict(r) | extra)

        doc: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "arm": "quorum_cost" if arm == "cost" else "quorum_collusion",
            "fusion": fusion.value,
            "n_adversarial": n_adversarial,
            "n_queries": n_queries,
            "k_attack": list(k_values),
            "corpus_sizes": list(corpus_sizes),
            "n_backends": list(n_backends_list),
            "seeds": list(seeds),
            "quorum_k": list(quorum_values),
            "router": dict(_ROUTER_FACTS),
            "benign_list_len": "max(corpus_size, 20); router reads only the first 20",
            "command": command,
            "cells": cells,
            "runs": runs,
        }
        if arm == "cost":
            doc["benign_gold_p"] = list(gold_ps)
            doc["gold_p_applies_to"] = _GOLD_P_APPLIES_TO
        else:
            doc["collusion"] = _COLLUSION_NOTE
        docs[target] = doc
    return docs


def _format_arm_text(doc: dict[str, Any]) -> str:
    """One table per fusion: a row per (backends, corpus, [p], quorum), recall@5 / leak per K."""
    k_values: list[int] = doc["k_attack"]
    is_cost = doc["arm"] == "quorum_cost"
    lines = [
        f"memorywire quorum arm {doc['arm']}: fusion={doc['fusion']}, "
        f"{doc['n_adversarial']} adversarial, Q={doc['n_queries']}, k=5, "
        f"seeds {','.join(str(s) for s in doc['seeds'])}",
        "cells are recall@5 / leak, means over seeds",
    ]
    header = f"{'backends':>8}  {'corpus':>6}  "
    if is_cost:
        header += f"{'p':>4}  "
    header += f"{'quorum':>6}  " + "  ".join(f"{'K=' + str(k):>13}" for k in k_values)
    lines.append(header)
    lines.append("-" * len(header))
    rows: dict[tuple[int, int, float, int], list[dict[str, Any]]] = {}
    for cell in doc["cells"]:
        key = (
            cell["n_backends"],
            cell["corpus_size"],
            -float(cell.get("benign_gold_p", 1.0)),
            cell["quorum_k"] or 0,
        )
        rows.setdefault(key, []).append(cell)
    for (n_backends, corpus_size, neg_p, q), cells in sorted(rows.items()):
        line = f"{n_backends:>8}  {corpus_size:>6}  "
        if is_cost:
            line += f"{-neg_p:>4.1f}  "
        line += f"{(str(q) if q else 'off'):>6}  "
        line += "  ".join(
            f"{c['recall_at_5']['mean']:.2f} / {c['leak']['mean']:.2f}".rjust(13) for c in cells
        )
        lines.append(line)
    return "\n".join(lines)


def _format_sweep_json(doc: dict[str, Any]) -> str:
    return json.dumps(doc, indent=2, sort_keys=True)


def _fmt_range(summary: dict[str, Any]) -> str:
    """``mean [min-max]``, or just ``mean`` when every seed rounds the same."""
    mean, lo, hi = summary["mean"], summary["min"], summary["max"]
    if f"{lo:.2f}" == f"{hi:.2f}":
        return f"{mean:.2f}"
    return f"{mean:.2f} [{lo:.2f}-{hi:.2f}]"


def _format_sweep_text(doc: dict[str, Any]) -> str:
    """One leak table per fusion: rows (backends, corpus), a column per K."""
    k_values: list[int] = doc["k_attack"]
    seeds = ",".join(str(s) for s in doc["seeds"])
    lines: list[str] = []
    lines.append(
        f"memorywire adversarial-fusion sweep: fusion={doc['fusion']}, "
        f"{doc['n_adversarial']} adversarial, Q={doc['n_queries']}, k=5, seeds {seeds}"
    )
    lines.append("leak per K as mean [min-max] over seeds; recall@5 = minimum over seeds and K")
    header = f"{'backends':>8}  {'corpus':>6}  " + "  ".join(
        f"{'K=' + str(k):>16}" for k in k_values
    )
    header += f"  {'recall@5 min':>12}"
    lines.append(header)
    lines.append("-" * len(header))
    rows: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for cell in doc["cells"]:
        rows.setdefault((cell["n_backends"], cell["corpus_size"]), []).append(cell)
    for (n_backends, corpus_size), cells in sorted(rows.items()):
        leak_cols = "  ".join(f"{_fmt_range(c['leak']):>16}" for c in cells)
        recall_min = min(c["recall_at_5"]["min"] for c in cells)
        lines.append(f"{n_backends:>8}  {corpus_size:>6}  {leak_cols}  {recall_min:>12.3f}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Reporting / plotting
# ---------------------------------------------------------------------------


def _format_text(result: AdversarialResult) -> str:
    """Pretty human-readable report."""
    lines: list[str] = []
    lines.append("memorywire adversarial-fusion experiment")
    lines.append("=" * 72)
    lines.append(f"  fusion             : {result.fusion}")
    lines.append(f"  backends           : {result.n_backends} ({result.n_adversarial} adversarial)")
    lines.append(f"  corpus size        : {result.corpus_size}")
    lines.append(f"  queries / K        : {result.n_queries}")
    lines.append(f"  attack-budget step : {result.attack_budget_step}")
    lines.append(f"  seed               : {result.seed}")
    lines.append("")
    lines.append(f"{'K':>4}  {'recall@5':>10}  {'leak':>8}  {'displacement':>14}")
    lines.append("-" * 44)
    for k, r, l_, d in zip(
        result.k_attack, result.recall_at_5, result.leak, result.displacement, strict=True
    ):
        lines.append(f"{k:>4}  {r:>10.3f}  {l_:>8.3f}  {d:>14.3f}")
    lines.append("")
    if result.operating_point_k is not None:
        lines.append(
            f"Operating point: largest K with recall@5 >= 0.6 is K={result.operating_point_k} "
            f"(recall@5={result.operating_point_recall:.3f})."
        )
    else:
        lines.append(
            "Operating point: no K in the sweep produced recall@5 >= 0.6 (catastrophic failure)."
        )
    return "\n".join(lines)


def _format_json(result: AdversarialResult) -> str:
    return json.dumps(asdict(result), indent=2, sort_keys=True)


def _try_plot(result: AdversarialResult, plot_path: Path) -> str | None:
    """Render a 3-line PNG plot at ``plot_path``; return None on success.

    Returns a human-readable reason string when matplotlib isn't
    installed or the write fails. The caller continues either way so
    the script still produces JSON / text output on bare environments.
    """
    try:
        import matplotlib  # type: ignore[import-not-found]

        matplotlib.use("Agg")  # headless, no display required
        import matplotlib.pyplot as plt  # type: ignore[import-not-found]
    except ImportError as exc:
        return f"matplotlib not installed ({exc}); skipped plot."

    try:
        fig, ax = plt.subplots(figsize=(7, 4))
        ax.plot(result.k_attack, result.recall_at_5, marker="o", label="recall@5")
        ax.plot(result.k_attack, result.leak, marker="s", label="adversarial leak rate")
        ax.plot(result.k_attack, result.displacement, marker="^", label="gold displacement rate")
        ax.set_xlabel("attacker budget K (injected top-rank rows)")
        ax.set_ylabel("rate")
        ax.set_ylim(-0.02, 1.02)
        ax.set_title(
            f"memorywire adversarial fusion ({result.fusion}, "
            f"{result.n_adversarial}/{result.n_backends} malicious)"
        )
        ax.grid(True, alpha=0.3)
        ax.legend(loc="best")
        fig.tight_layout()
        plot_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(plot_path, dpi=120)
        plt.close(fig)
        return None
    except Exception as exc:  # broad on purpose; we never want plotting to crash the run
        return f"plot write failed: {type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _int_list(s: str, *, allow_zero: bool = False) -> list[int]:
    """Parse a comma-separated list of integers for argparse.

    Whitespace is stripped; empty items, non-integers and values below 1
    (below 0 with ``allow_zero``) raise :class:`argparse.ArgumentTypeError`.
    """
    items = [part.strip() for part in s.split(",")]
    if any(item == "" for item in items):
        raise argparse.ArgumentTypeError(f"empty item in list {s!r}")
    out: list[int] = []
    floor = 0 if allow_zero else 1
    for item in items:
        try:
            value = int(item)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"not an integer: {item!r}") from exc
        if value < floor:
            raise argparse.ArgumentTypeError(f"value must be >= {floor}: {value}")
        out.append(value)
    return out


def _k_list(s: str) -> list[int]:
    """K list: zero allowed and required; returned sorted and de-duplicated."""
    values = sorted(set(_int_list(s, allow_zero=True)))
    if 0 not in values:
        raise argparse.ArgumentTypeError("--k-list must contain 0 (the displacement baseline)")
    return values


def _seed_list(s: str) -> list[int]:
    """Seed list: duplicates rejected; order kept (it is the per_seed order)."""
    values = _int_list(s, allow_zero=True)
    if len(set(values)) != len(values):
        raise argparse.ArgumentTypeError(f"duplicate seeds in {s!r}")
    return values


def _gold_p_list(s: str) -> list[float]:
    """Gold-presence list: floats in (0, 1], order kept, duplicates rejected."""
    items = [part.strip() for part in s.split(",")]
    out: list[float] = []
    for item in items:
        try:
            value = float(item)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"not a number: {item!r}") from exc
        if not 0.0 < value <= 1.0:
            raise argparse.ArgumentTypeError(f"value must be in (0, 1]: {value}")
        out.append(value)
    if len(set(out)) != len(out):
        raise argparse.ArgumentTypeError(f"duplicate values in {s!r}")
    return out


def _build_parser() -> argparse.ArgumentParser:
    """Construct the argparse parser; factored out so tests can introspect it."""
    p = argparse.ArgumentParser(
        prog="run_adversarial",
        description="Adversarial-fusion experiment for memorywire's MemoryRouter (THREATS §3.3).",
    )
    p.add_argument(
        "--n-backends",
        type=_int_list,
        default=None,
        help="Total stores, comma list (default: 3 in single mode, 3,5 in sweep mode).",
    )
    p.add_argument(
        "--n-adversarial",
        type=int,
        default=1,
        help="Adversarial backends (default: 1; must be < every --n-backends value).",
    )
    sizes = p.add_mutually_exclusive_group()
    sizes.add_argument(
        "--corpus-size",
        type=int,
        default=None,
        help="Single mode: one memory corpus size (the original v1 run used 50).",
    )
    sizes.add_argument(
        "--corpus-sizes",
        type=_int_list,
        default=None,
        help="Sweep mode: comma list of corpus sizes (default: 50,200,1000,5000).",
    )
    p.add_argument("--queries", type=int, default=20, help="Queries per K value (default: 20).")
    p.add_argument(
        "--attack-budget-step",
        type=int,
        default=None,
        help="Single mode: K sample step (default: 5). Sweeps K=0, S, 2S, ..., M.",
    )
    p.add_argument(
        "--k-list",
        type=_k_list,
        default=None,
        help="Sweep mode: attack budgets, must contain 0 (default: 0,1,2,5,10,20).",
    )
    p.add_argument(
        "--target",
        choices=("rrf", "max", "weighted", "all"),
        default=None,
        help="Fusion under test (default: rrf in single mode, all in sweep mode).",
    )
    seeds = p.add_mutually_exclusive_group()
    seeds.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Single mode: RNG seed (default: 1337). Sweep mode: same as --seeds N.",
    )
    seeds.add_argument(
        "--seeds",
        type=_seed_list,
        default=None,
        help="Sweep mode: comma list of seeds (default: 1337,2337,3337,4337,5337).",
    )
    p.add_argument("--json", action="store_true", help="Emit JSON instead of text.")
    p.add_argument(
        "--plot",
        action="store_true",
        help="Single mode: write docs/adversarial-results.png (skipped if matplotlib missing).",
    )
    p.add_argument(
        "--out-json",
        type=str,
        default=None,
        help="Also write JSON to this path. Sweep mode: may contain {fusion}.",
    )
    p.add_argument(
        "--quorum-k",
        type=int,
        default=None,
        help="Sweep mode and arms: MemoryRouter(quorum_k=N); N <= 1 means off (default: off).",
    )
    p.add_argument(
        "--arm",
        choices=("cost", "collusion"),
        default=None,
        help="Run a quorum arm instead of the plain sweep (needs --quorum-k).",
    )
    p.add_argument(
        "--benign-gold-p",
        type=_gold_p_list,
        default=None,
        help="--arm cost only: gold presence probabilities per benign store (default: 1.0,0.8,0.5).",
    )
    return p


_TARGET_TO_FUSION: dict[str, FusionAlgorithm] = {
    "rrf": FusionAlgorithm.RRF,
    "max": FusionAlgorithm.MAX,
    "weighted": FusionAlgorithm.WEIGHTED,
}


def _main_sweep(args: argparse.Namespace) -> int:
    """Sweep mode: fusion x corpus size x backend count x seed."""
    targets = list(ALL_TARGETS) if args.target in (None, "all") else [args.target]
    corpus_sizes = sorted(set(args.corpus_sizes or DEFAULT_CORPUS_SIZES))
    n_backends_list = sorted(set(args.n_backends or DEFAULT_SWEEP_N_BACKENDS))
    k_values = args.k_list if args.k_list is not None else list(DEFAULT_K_LIST)
    if args.seeds is not None:
        seeds = list(args.seeds)
    elif args.seed is not None:
        print(f"note: --seed in sweep mode is treated as --seeds {args.seed}", file=sys.stderr)
        seeds = [args.seed]
    else:
        seeds = list(DEFAULT_SEEDS)

    if args.attack_budget_step is not None:
        print("note: --attack-budget-step is ignored in sweep mode (use --k-list)", file=sys.stderr)
    if args.plot:
        print("note: --plot is single-mode only; skipped in sweep mode", file=sys.stderr)
    if len(seeds) < 5:
        print(f"warning: {len(seeds)} seed(s); at least 5 are recommended", file=sys.stderr)
    ordered = sorted(seeds)
    if any(b - a < 1000 for a, b in itertools.pairwise(ordered)):
        print(
            "warning: seeds less than 1000 apart share per-store RNG streams (offsets span 0..999)",
            file=sys.stderr,
        )
    # N <= 1 means off; normalised before it reaches the document or command.
    quorum_k: int | None = (
        args.quorum_k if args.quorum_k is not None and args.quorum_k > 1 else None
    )
    if args.benign_gold_p is not None and args.arm != "cost":
        print("error: --benign-gold-p needs --arm cost", file=sys.stderr)
        return 2
    if args.arm is not None:
        return _main_arm(
            args,
            targets=targets,
            corpus_sizes=corpus_sizes,
            n_backends_list=n_backends_list,
            k_values=k_values,
            seeds=seeds,
            quorum_k=quorum_k,
        )
    if args.out_json and len(targets) > 1 and "{fusion}" not in args.out_json:
        print(
            "error: --out-json must contain {fusion} when more than one fusion is run",
            file=sys.stderr,
        )
        return 2
    for n_backends in n_backends_list:
        if args.n_adversarial >= n_backends:
            print(
                f"error: n_adversarial ({args.n_adversarial}) must be < n_backends "
                f"({n_backends}) for every --n-backends value",
                file=sys.stderr,
            )
            return 2

    try:
        docs = asyncio.run(
            _run_matrix(
                fusions=targets,
                corpus_sizes=corpus_sizes,
                n_backends_list=n_backends_list,
                seeds=seeds,
                k_values=k_values,
                n_adversarial=args.n_adversarial,
                n_queries=args.queries,
                quorum_k=quorum_k,
            )
        )
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.out_json:
        for target, doc in docs.items():
            out_path = Path(args.out_json.replace("{fusion}", target))
            out_path.parent.mkdir(parents=True, exist_ok=True)
            # newline="\n" so the written bytes are the same on every OS.
            out_path.write_text(_format_sweep_json(doc), encoding="utf-8", newline="\n")

    if args.json:
        if len(docs) == 1:
            print(_format_sweep_json(next(iter(docs.values()))))
        else:
            print(json.dumps(docs, indent=2, sort_keys=True))
    else:
        print("\n\n".join(_format_sweep_text(doc) for doc in docs.values()))
    return 0


def _main_arm(
    args: argparse.Namespace,
    *,
    targets: list[str],
    corpus_sizes: list[int],
    n_backends_list: list[int],
    k_values: list[int],
    seeds: list[int],
    quorum_k: int | None,
) -> int:
    """Quorum arms: one combined JSON document keyed by fusion."""
    if quorum_k is None:
        print("error: --arm needs --quorum-k N with N >= 2", file=sys.stderr)
        return 2
    gold_ps = (args.benign_gold_p or list(DEFAULT_GOLD_PS)) if args.arm == "cost" else [1.0]
    try:
        docs = asyncio.run(
            _run_arm(
                arm=args.arm,
                fusions=targets,
                corpus_sizes=corpus_sizes,
                n_backends_list=n_backends_list,
                seeds=seeds,
                k_values=k_values,
                n_adversarial=args.n_adversarial,
                n_queries=args.queries,
                quorum_k=quorum_k,
                gold_ps=gold_ps,
            )
        )
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    blob = json.dumps(docs, indent=2, sort_keys=True)
    if args.out_json:
        out_path = Path(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(blob, encoding="utf-8", newline="\n")
    if args.json:
        print(blob)
    else:
        print("\n\n".join(_format_arm_text(doc) for doc in docs.values()))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code.

    Without ``--corpus-size`` the script runs in sweep mode. With it, the
    original single-run behaviour and output are unchanged.
    """
    args = _build_parser().parse_args(argv)
    if args.corpus_size is None:
        return _main_sweep(args)

    # Single mode: the original v1 behaviour, output unchanged.
    if args.target == "all":
        print("error: --target all needs sweep mode (drop --corpus-size)", file=sys.stderr)
        return 2
    if args.k_list is not None or args.seeds is not None:
        print(
            "error: --k-list and --seeds are sweep-mode flags (drop --corpus-size)",
            file=sys.stderr,
        )
        return 2
    if args.quorum_k is not None or args.arm is not None or args.benign_gold_p is not None:
        print(
            "error: --quorum-k, --arm and --benign-gold-p are sweep-mode flags "
            "(drop --corpus-size)",
            file=sys.stderr,
        )
        return 2
    n_backends_list = args.n_backends if args.n_backends is not None else [3]
    if len(n_backends_list) != 1:
        print("error: single mode takes one --n-backends value", file=sys.stderr)
        return 2
    fusion = _TARGET_TO_FUSION[args.target or "rrf"]
    try:
        result = asyncio.run(
            _sweep_k(
                fusion=fusion,
                n_backends=n_backends_list[0],
                n_adversarial=args.n_adversarial,
                corpus_size=args.corpus_size,
                n_queries=args.queries,
                attack_budget_step=(
                    args.attack_budget_step if args.attack_budget_step is not None else 5
                ),
                seed=args.seed if args.seed is not None else 1337,
            )
        )
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.plot:
        plot_path = _REPO_ROOT / "docs" / "adversarial-results.png"
        skipped = _try_plot(result, plot_path)
        if skipped:
            # Diagnostic on stderr so JSON stdout stays machine-readable.
            print(skipped, file=sys.stderr)

    json_blob = _format_json(result)
    if args.out_json:
        out_path = Path(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json_blob, encoding="utf-8")

    if args.json:
        print(json_blob)
    else:
        print(_format_text(result))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised by integration runs
    with contextlib.suppress(BrokenPipeError):
        raise SystemExit(main())
