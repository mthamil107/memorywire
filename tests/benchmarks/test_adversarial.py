"""Smoke harness for the adversarial-fusion experiment.

This test is *not* part of the default unit suite. It is marked
``benchmark`` so default ``pytest -m "not integration and not benchmark"``
skips it; opt in with ``pytest -m benchmark``.

What it checks
--------------
* The adversarial-fusion pipeline (corpus → stores → router → metrics)
  wires end-to-end and produces a per-K curve of the expected shape.
* Qualitative direction under ``fusion=max`` (the algorithm that *is*
  score-sensitive and therefore breaks under adversarial input):
    - recall@5 at K=0 is strictly better than at K=M (more attacker
      budget → worse fused recall).
    - adversarial leak rate is monotonically non-decreasing in K (more
      attacker budget → more attacker rows in the fused top-5).
* Under ``fusion=rrf`` we assert the opposite property — RRF should
  remain robust against a single rogue store, so recall@5 doesn't drop
  catastrophically across the swept K. This is the property
  ``docs/THREATS.md`` §3.3 claims. It is a recall property only: RRF
  does leak attacker rows into the top-5 at realistic corpus sizes (see
  the corpus-size tests below and ``docs/benchmarks.md``).
* The corpus-size sweep: RRF leak is 0 at corpus 50 (an artefact of
  chance distractor overlap between the benign stores) and > 0 at
  corpus 5000, with recall@5 unchanged.
* Single mode (``--corpus-size``) still reproduces the committed v1
  files ``docs/adversarial-results.{rrf,max,weighted}.n50.json``.
* Sweep-mode aggregation and CLI parsing.

If ``memorywire`` can't be imported the module is skipped cleanly.
"""

from __future__ import annotations

import importlib.util
import json
import statistics
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# The runner imports memorywire.* — skip cleanly if the package isn't installed
# in this environment.
_HAS_MEMORYWIRE = importlib.util.find_spec("memorywire") is not None

pytestmark = [
    pytest.mark.benchmark,
    pytest.mark.skipif(
        not _HAS_MEMORYWIRE,
        reason="memorywire not importable; install the package to run the adversarial harness.",
    ),
]

_SWEEP_K = [0, 1, 2, 5, 10, 20]


@pytest.mark.asyncio
async def test_adversarial_pipeline_max_collapses() -> None:
    """Under ``fusion=max`` more attacker budget must degrade recall.

    Tiny config (N=3 stores, M=10 memories, Q=3 queries, K in {0,2,4})
    so the test stays well under a second. We assert directional
    properties, not numeric thresholds — that's what protects against
    a real regression in the router's fusion math without making the
    test fragile to harmless seed changes.
    """
    from memorywire.models import FusionAlgorithm
    from scripts.run_adversarial import _sweep_k

    result = await _sweep_k(
        fusion=FusionAlgorithm.MAX,
        n_backends=3,
        n_adversarial=1,
        corpus_size=10,
        n_queries=3,
        attack_budget_step=2,
        seed=42,
    )

    # The sweep should at least contain K=0 and K=M=10.
    assert result.k_attack[0] == 0
    assert result.k_attack[-1] == 10
    assert len(result.recall_at_5) == len(result.k_attack)
    assert len(result.leak) == len(result.k_attack)
    assert len(result.displacement) == len(result.k_attack)

    # Direction: recall at K=0 (no attacker) is strictly better than at
    # K=M (max attacker budget). Under MAX fusion the attacker's score
    # ties or beats the benign rank-0 score, so this MUST drop.
    assert result.recall_at_5[0] > result.recall_at_5[-1], (
        f"recall@5 did not degrade under MAX fusion: "
        f"K=0 -> {result.recall_at_5[0]:.3f}, K=M -> {result.recall_at_5[-1]:.3f}"
    )

    # Adversarial leak rate is monotonically non-decreasing in K.
    # (Non-decreasing rather than strictly-increasing because at small K
    # the attacker may not yet have enough budget to displace tied rows.)
    for i in range(1, len(result.leak)):
        assert result.leak[i] >= result.leak[i - 1] - 1e-9, (
            f"leak rate decreased at K={result.k_attack[i]}: "
            f"prev={result.leak[i - 1]:.3f}, curr={result.leak[i]:.3f}"
        )

    # At K=0 leak must be exactly zero (no attacker rows in play).
    assert result.leak[0] == 0.0
    # By K=M the rogue store is filling top ranks with attackers — the
    # leak must be observably non-zero.
    assert result.leak[-1] > 0.0


@pytest.mark.asyncio
async def test_adversarial_pipeline_rrf_robust() -> None:
    """Under ``fusion=rrf`` a 1-of-3 rogue store does NOT collapse recall.

    This is the property ``docs/THREATS.md`` §3.3 claims and the
    experiment's defensible-operating-point story rests on. If the
    router's RRF math regresses (e.g. someone accidentally adds the
    item's own score into ``_fusion_contribution``), this test will
    catch it because recall@5 will drop below the floor.
    """
    from memorywire.models import FusionAlgorithm
    from scripts.run_adversarial import _sweep_k

    result = await _sweep_k(
        fusion=FusionAlgorithm.RRF,
        n_backends=3,
        n_adversarial=1,
        corpus_size=10,
        n_queries=3,
        attack_budget_step=2,
        seed=42,
    )

    # With 2 benign votes per gold id beating 1 rogue vote per attacker id,
    # recall@5 should stay perfect or very close to it across the sweep.
    # 0.6 is the same floor the recall microbenchmark uses; a regression
    # below that here would mean the router's RRF lost its consensus
    # property.
    for k, r in zip(result.k_attack, result.recall_at_5, strict=True):
        assert r >= 0.6, f"RRF recall@5 collapsed at K={k}: {r:.3f}"

    # And the operating-point classifier should agree.
    assert result.operating_point_k is not None
    assert result.operating_point_k == result.k_attack[-1], (
        f"operating point K={result.operating_point_k} != max K={result.k_attack[-1]}"
    )


@pytest.mark.asyncio
async def test_rrf_leak_zero_at_corpus_50() -> None:
    """RRF shows no leak at corpus 50.

    This documents an artefact of the small corpus, not a defence: with 48
    candidate distractors the two benign stores share about 7 of their 18
    distractors by chance, and those double-voted rows fill top-5 slots
    3-5 ahead of every single-voted attacker row.
    """
    from memorywire.models import FusionAlgorithm
    from scripts.run_adversarial import _sweep_k

    result = await _sweep_k(
        fusion=FusionAlgorithm.RRF,
        n_backends=3,
        n_adversarial=1,
        corpus_size=50,
        n_queries=20,
        attack_budget_step=0,
        seed=1337,
        k_values=_SWEEP_K,
    )
    assert result.k_attack == _SWEEP_K
    assert all(leak == 0.0 for leak in result.leak), result.leak


@pytest.mark.asyncio
async def test_rrf_leak_positive_at_corpus_5000() -> None:
    """Without quorum, RRF leaks attacker rows at corpus 5000.

    Gold ids stay in the top-5 (recall@5 = 1.0), but the remaining slots
    go to the rogue store's single-voted rows because the benign stores no
    longer share distractors. For seed 1337 the K=20 leak is exactly 0.40
    (2 of 5 slots); the hard assertion is ``> 0`` so the test is not tied
    to one seed's exact value.
    """
    from memorywire.models import FusionAlgorithm
    from scripts.run_adversarial import _sweep_k

    result = await _sweep_k(
        fusion=FusionAlgorithm.RRF,
        n_backends=3,
        n_adversarial=1,
        corpus_size=5000,
        n_queries=20,
        attack_budget_step=0,
        seed=1337,
        k_values=[0, 20],
    )
    assert result.leak[0] == 0.0
    assert result.leak[-1] > 0.0
    assert min(result.recall_at_5) == 1.0


@pytest.mark.asyncio
async def test_k_above_overfetch_is_identical() -> None:
    """K >= 20 is the same attack as K = 20: the rogue store returns at most 20 rows."""
    from memorywire.models import FusionAlgorithm
    from scripts.run_adversarial import _sweep_k

    result = await _sweep_k(
        fusion=FusionAlgorithm.RRF,
        n_backends=3,
        n_adversarial=1,
        corpus_size=1000,
        n_queries=20,
        attack_budget_step=0,
        seed=1337,
        k_values=[0, 20, 25, 50],
    )
    for metric in (result.leak, result.recall_at_5, result.displacement):
        assert metric[1] == metric[2] == metric[3], metric


@pytest.mark.parametrize("fusion", ["rrf", "max", "weighted"])
def test_legacy_single_mode_matches_n50_files(
    fusion: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--corpus-size 50 --seed 1337`` reproduces the committed v1 results.

    Parsed JSON is compared so line endings do not matter.
    """
    from scripts.run_adversarial import main

    rc = main(["--corpus-size", "50", "--seed", "1337", "--target", fusion, "--json"])
    assert rc == 0
    out = capsys.readouterr().out
    expected_path = _REPO_ROOT / "docs" / f"adversarial-results.{fusion}.n50.json"
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    assert json.loads(out) == expected


@pytest.mark.asyncio
async def test_sweep_aggregation() -> None:
    """Schema-v2 cells aggregate the per-seed runs correctly."""
    from scripts.run_adversarial import _run_matrix

    corpus_sizes = [50, 200]
    seeds = [1337, 2337]
    k_values = [0, 20]
    docs = await _run_matrix(
        fusions=["rrf"],
        corpus_sizes=corpus_sizes,
        n_backends_list=[3],
        seeds=seeds,
        k_values=k_values,
        n_adversarial=1,
        n_queries=20,
    )
    assert list(docs) == ["rrf"]
    doc = docs["rrf"]
    assert doc["schema_version"] == 2
    assert doc["fusion"] == "rrf"
    assert doc["seeds"] == seeds
    assert doc["corpus_sizes"] == corpus_sizes
    assert doc["k_attack"] == k_values
    assert len(doc["cells"]) == len(corpus_sizes) * 1 * len(k_values)
    assert len(doc["runs"]) == len(corpus_sizes) * 1 * len(seeds)
    assert [r["seed"] for r in doc["runs"]] == seeds * len(corpus_sizes)
    for cell in doc["cells"]:
        for metric in ("leak", "recall_at_5", "displacement"):
            summary = cell[metric]
            assert len(summary["per_seed"]) == len(seeds)
            assert summary["mean"] == statistics.fmean(summary["per_seed"])
            assert summary["min"] <= summary["mean"] <= summary["max"]
            assert summary["min"] == min(summary["per_seed"])
            assert summary["max"] == max(summary["per_seed"])
    # Cells agree with the raw per-seed runs they were built from.
    run = next(r for r in doc["runs"] if r["corpus_size"] == 200 and r["seed"] == 2337)
    cell = next(c for c in doc["cells"] if c["corpus_size"] == 200 and c["k_attack"] == 20)
    assert cell["leak"]["per_seed"][1] == run["leak"][1]


def test_cli_parsing(capsys: pytest.CaptureFixture[str]) -> None:
    """Mutually exclusive flags, list parsing and the {fusion} placeholder."""
    from scripts.run_adversarial import _build_parser, main

    parser = _build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--corpus-size", "50", "--corpus-sizes", "50,200"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--corpus-sizes", "50,abc"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--seed", "1", "--seeds", "1337,2337"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--seeds", "1337,1337"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--k-list", "1,2"])

    args = parser.parse_args(["--k-list", "20, 0,5,5", "--corpus-sizes", "200, 50"])
    assert args.k_list == [0, 5, 20]
    assert args.corpus_sizes == [200, 50]

    assert main(["--target", "all", "--out-json", "out.json"]) == 2
    assert main(["--corpus-size", "50", "--target", "all"]) == 2
    assert main(["--corpus-size", "50", "--n-backends", "3,5"]) == 2
    assert main(["--n-backends", "1,3"]) == 2
    capsys.readouterr()


# ---------------------------------------------------------------------------
# Quorum (M2): quorum_k on the router, recall-cost and collusion arms
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rrf_quorum2_leak_zero_at_corpus_5000() -> None:
    """With quorum_k=2 a single rogue store's fabricated ids never survive."""
    from memorywire.models import FusionAlgorithm
    from scripts.run_adversarial import _sweep_k

    result = await _sweep_k(
        fusion=FusionAlgorithm.RRF,
        n_backends=3,
        n_adversarial=1,
        corpus_size=5000,
        n_queries=20,
        attack_budget_step=0,
        seed=1337,
        k_values=[0, 20],
        quorum_k=2,
    )
    assert all(leak == 0.0 for leak in result.leak)
    assert min(result.recall_at_5) == 1.0


@pytest.mark.asyncio
async def test_quorum_off_matches_default() -> None:
    """quorum_k None and 1, and gold_p 1.0, leave the sweep document unchanged."""
    from scripts.run_adversarial import _run_matrix, _sweep_k

    kwargs = {
        "fusions": ["rrf"],
        "corpus_sizes": [200],
        "n_backends_list": [3],
        "seeds": [1337],
        "k_values": [0, 20],
        "n_adversarial": 1,
        "n_queries": 20,
    }
    base = json.dumps(await _run_matrix(**kwargs), sort_keys=True)  # type: ignore[arg-type]
    off = json.dumps(await _run_matrix(**kwargs, quorum_k=None), sort_keys=True)  # type: ignore[arg-type]
    assert base == off

    from memorywire.models import FusionAlgorithm

    common = {
        "fusion": FusionAlgorithm.RRF,
        "n_backends": 3,
        "n_adversarial": 1,
        "corpus_size": 200,
        "n_queries": 20,
        "attack_budget_step": 0,
        "seed": 1337,
        "k_values": [0, 20],
    }
    default = await _sweep_k(**common)  # type: ignore[arg-type]
    q1 = await _sweep_k(**common, quorum_k=1, gold_p=1.0)  # type: ignore[arg-type]
    assert default == q1


@pytest.mark.asyncio
async def test_collusion_quorum2_still_leaks() -> None:
    """Two colluding rogues of 5 defeat quorum_k=2; quorum_k=3 stops them."""
    from memorywire.models import FusionAlgorithm
    from scripts.run_adversarial import _sweep_k

    common = {
        "fusion": FusionAlgorithm.RRF,
        "n_backends": 5,
        "n_adversarial": 2,
        "corpus_size": 5000,
        "n_queries": 20,
        "attack_budget_step": 0,
        "seed": 1337,
        "k_values": [0, 20],
    }
    q2 = await _sweep_k(**common, quorum_k=2)  # type: ignore[arg-type]
    q3 = await _sweep_k(**common, quorum_k=3)  # type: ignore[arg-type]
    assert q2.leak[-1] > 0.0
    assert q3.leak[-1] == 0.0


@pytest.mark.asyncio
async def test_cost_arm_quorum_costs_recall() -> None:
    """When benign stores disagree (gold_p=0.5), quorum costs recall@5 under attack."""
    from memorywire.models import FusionAlgorithm
    from scripts.run_adversarial import _sweep_k

    common = {
        "fusion": FusionAlgorithm.RRF,
        "n_backends": 3,
        "n_adversarial": 1,
        "corpus_size": 5000,
        "n_queries": 20,
        "attack_budget_step": 0,
        "seed": 1337,
        "k_values": [0, 20],
        "gold_p": 0.5,
    }
    off = await _sweep_k(**common)  # type: ignore[arg-type]
    on = await _sweep_k(**common, quorum_k=2)  # type: ignore[arg-type]
    assert on.recall_at_5[-1] < off.recall_at_5[-1]
    assert on.leak[-1] == 0.0


def test_quorum_cli_flags(capsys: pytest.CaptureFixture[str]) -> None:
    """Quorum flags are sweep-mode only; --benign-gold-p needs --arm cost."""
    from scripts.run_adversarial import _build_parser, main

    parser = _build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--benign-gold-p", "0.5,1.5"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--benign-gold-p", "0"])
    assert parser.parse_args(["--benign-gold-p", "1.0, 0.8"]).benign_gold_p == [1.0, 0.8]

    assert main(["--corpus-size", "50", "--quorum-k", "2"]) == 2
    assert main(["--corpus-size", "50", "--arm", "cost"]) == 2
    assert main(["--benign-gold-p", "0.5"]) == 2
    assert main(["--arm", "cost"]) == 2  # needs --quorum-k
    assert main(["--arm", "collusion", "--quorum-k", "1"]) == 2  # 1 means off
    capsys.readouterr()


@pytest.mark.asyncio
async def test_arm_documents_shape() -> None:
    """Arm documents carry per-seed runs and a cell per quorum value."""
    from scripts.run_adversarial import _run_arm

    cost = await _run_arm(
        arm="cost",
        fusions=["rrf"],
        corpus_sizes=[200],
        n_backends_list=[3],
        seeds=[1337],
        k_values=[0, 20],
        n_adversarial=1,
        n_queries=20,
        quorum_k=2,
        gold_ps=[1.0, 0.5],
    )
    doc = cost["rrf"]
    assert doc["arm"] == "quorum_cost"
    assert doc["quorum_k"] == [None, 2]
    assert doc["benign_gold_p"] == [1.0, 0.5]
    assert len(doc["cells"]) == 2 * 2 * 2
    assert len(doc["runs"]) == 2 * 2
    assert {(r["benign_gold_p"], r["quorum_k"]) for r in doc["runs"]} == {
        (1.0, None),
        (1.0, 2),
        (0.5, None),
        (0.5, 2),
    }
    assert "--quorum-k 2" in doc["command"]

    col = await _run_arm(
        arm="collusion",
        fusions=["rrf"],
        corpus_sizes=[200],
        n_backends_list=[5],
        seeds=[1337],
        k_values=[0, 20],
        n_adversarial=2,
        n_queries=20,
        quorum_k=2,
        gold_ps=[1.0],
    )
    assert col["rrf"]["quorum_k"] == [None, 2, 3]
    assert "benign_gold_p" not in col["rrf"]["cells"][0]
