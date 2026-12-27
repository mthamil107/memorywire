"""Tests for the optional ``quorum_k`` on :class:`memorywire.router.MemoryRouter`.

Covers the M2.3 edge cases: fewer eligible stores than ``quorum_k`` after
type filtering, a store that raises, the same store registered twice,
off values and ``quorum_k`` above the number of stores, the graph-hop boost
running after the drop, and MAX / WEIGHTED honouring quorum. Reuses the
fake stores from ``tests/unit/test_router.py``.
"""

from __future__ import annotations

import logging

import pytest

from memorywire.models import FusionAlgorithm, MemoryType, RecallHit, RecallRequest
from memorywire.router import MemoryRouter
from memorywire.store import Capability
from tests.unit.test_router import FakeGraphStore, FakeStore


def _hit(memory_id: str, *, score: float = 0.5) -> RecallHit:
    """Build a small :class:`RecallHit` (same defaults as test_router.py)."""
    return RecallHit(
        id=memory_id,
        type=MemoryType.SEMANTIC,
        content=f"content-{memory_id}",
        score=score,
        metadata=None,
        created_at=1_700_000_000_000,
        supporting=[],
    )


def _req(**kwargs: object) -> RecallRequest:
    return RecallRequest(agent_id="agent-1", query="q", **kwargs)  # type: ignore[arg-type]


def _ids(resp: object) -> list[str]:
    return [h.id for h in resp.results]  # type: ignore[attr-defined]


def _rows(resp: object) -> list[tuple[str, float]]:
    return [(h.id, h.score) for h in resp.results]  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# 1. Fewer eligible stores than quorum_k after type filtering
# ---------------------------------------------------------------------------


async def test_fewer_eligible_stores_than_quorum_raises_before_fanout() -> None:
    sem_a = FakeStore(
        backend_name="sem-a", capabilities={Capability.SEMANTIC}, recall_hits=[_hit("x")]
    )
    sem_b = FakeStore(
        backend_name="sem-b", capabilities={Capability.SEMANTIC}, recall_hits=[_hit("x")]
    )
    fsm = FakeStore(
        backend_name="fsm", capabilities={Capability.PROCEDURAL}, recall_hits=[_hit("p")]
    )
    router = MemoryRouter([sem_a, sem_b, fsm], quorum_k=2)

    with pytest.raises(ValueError, match="quorum_k=2"):
        await router.recall(_req(types=[MemoryType.PROCEDURAL]))
    # Raised before the fan-out: no store was called.
    assert fsm.recall_calls == []
    assert sem_a.recall_calls == []

    # Control: two semantic stores satisfy quorum.
    resp = await router.recall(_req(types=[MemoryType.SEMANTIC]))
    assert _ids(resp) == ["x"]


async def test_zero_eligible_stores_still_returns_empty() -> None:
    a = FakeStore(backend_name="a", capabilities={Capability.SEMANTIC}, recall_hits=[_hit("x")])
    b = FakeStore(backend_name="b", capabilities={Capability.SEMANTIC}, recall_hits=[_hit("x")])
    router = MemoryRouter([a, b], quorum_k=2)
    resp = await router.recall(_req(types=[MemoryType.EMOTIONAL]))
    assert resp.results == []
    assert resp.stores_queried == []


# ---------------------------------------------------------------------------
# 2. A store that raises is skipped and gives no votes
# ---------------------------------------------------------------------------


async def test_raising_store_contributes_no_votes() -> None:
    a = FakeStore(backend_name="a", recall_hits=[_hit("x"), _hit("y")])
    bad = FakeStore(backend_name="bad", recall_hits=[_hit("x"), _hit("y")], raise_on={"recall"})
    c = FakeStore(backend_name="c", recall_hits=[_hit("x")])
    router = MemoryRouter([a, bad, c], quorum_k=2)
    resp = await router.recall(_req(k=10))
    # y would have had 2 votes if ``bad`` had answered; it does not count.
    assert _ids(resp) == ["x"]


async def test_too_few_answering_stores_is_empty_with_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    a = FakeStore(backend_name="a", recall_hits=[_hit("x")])
    bad = FakeStore(backend_name="bad", recall_hits=[_hit("x")], raise_on={"recall"})
    c = FakeStore(backend_name="c", recall_hits=[])
    router = MemoryRouter([a, bad, c], quorum_k=2)
    with caplog.at_level(logging.WARNING, logger="memorywire.router"):
        resp = await router.recall(_req(k=10))
    assert resp.results == []
    assert not any("answered" in r.getMessage() for r in caplog.records)

    # Only one store answers: fail-closed (empty) with a warning, no exception.
    bad2 = FakeStore(backend_name="bad2", recall_hits=[_hit("x")], raise_on={"recall"})
    router2 = MemoryRouter([a, bad, bad2], quorum_k=2)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="memorywire.router"):
        resp2 = await router2.recall(_req(k=10))
    assert resp2.results == []
    assert any("only 1 of 3 eligible stores answered" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# 3. The same store registered twice counts once
# ---------------------------------------------------------------------------


async def test_same_store_registered_twice_votes_once() -> None:
    a = FakeStore(backend_name="a", recall_hits=[_hit("x"), _hit("y")])
    b = FakeStore(backend_name="b", recall_hits=[_hit("x")])
    router = MemoryRouter([a, a, b], quorum_k=2)
    resp = await router.recall(_req(k=10))
    assert _ids(resp) == ["x"]


def test_same_store_twice_cannot_meet_quorum_alone() -> None:
    a = FakeStore(backend_name="a", recall_hits=[_hit("x")])
    with pytest.raises(ValueError, match="counts once"):
        MemoryRouter([a, a], quorum_k=2)


async def test_distinct_objects_with_same_name_vote_separately() -> None:
    s1 = FakeStore(backend_name="same", recall_hits=[_hit("y")])
    s2 = FakeStore(backend_name="same", recall_hits=[_hit("y")])
    router = MemoryRouter([s1, s2], quorum_k=2)
    resp = await router.recall(_req(k=10))
    assert _ids(resp) == ["y"]


# ---------------------------------------------------------------------------
# 4. Off values; quorum_k greater than the number of stores
# ---------------------------------------------------------------------------


def _three_stores() -> list[FakeStore]:
    return [
        FakeStore(backend_name="a", recall_hits=[_hit("x", score=0.9), _hit("y", score=0.4)]),
        FakeStore(backend_name="b", recall_hits=[_hit("y", score=0.7), _hit("z", score=0.6)]),
        FakeStore(backend_name="c", recall_hits=[_hit("w", score=0.8), _hit("x", score=0.3)]),
    ]


@pytest.mark.parametrize("off_value", [None, 0, 1, -3])
@pytest.mark.parametrize(
    "fusion", [FusionAlgorithm.RRF, FusionAlgorithm.MAX, FusionAlgorithm.WEIGHTED]
)
async def test_off_values_match_default_router(
    off_value: int | None, fusion: FusionAlgorithm
) -> None:
    stores = _three_stores()
    default = MemoryRouter(stores)
    off = MemoryRouter(stores, quorum_k=off_value)
    assert off.quorum_k is None
    req = _req(k=10, fusion=fusion)
    assert _rows(await off.recall(req)) == _rows(await default.recall(req))


def test_quorum_above_store_count_raises() -> None:
    a = FakeStore(backend_name="a")
    b = FakeStore(backend_name="b")
    with pytest.raises(ValueError, match="exceeds"):
        MemoryRouter([a, b], quorum_k=3)
    assert MemoryRouter([a, b], quorum_k=2).quorum_k == 2


@pytest.mark.parametrize("bad", [True, False, 2.0, "2"])
def test_quorum_non_int_raises_type_error(bad: object) -> None:
    a = FakeStore(backend_name="a")
    b = FakeStore(backend_name="b")
    with pytest.raises(TypeError):
        MemoryRouter([a, b], quorum_k=bad)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 5. Graph-hop boost runs after the drop and cannot re-admit
# ---------------------------------------------------------------------------


def _graph_fixture() -> tuple[FakeGraphStore, FakeStore]:
    anchor = _hit("anchor")
    lonely = _hit("lonely")
    g = FakeGraphStore(
        backend_name="g",
        recall_hits=[anchor, lonely],
        neighbors_map={"anchor": [lonely], "lonely": [anchor]},
    )
    s = FakeStore(backend_name="s", recall_hits=[anchor])
    return g, s


async def test_graph_boost_cannot_readmit_dropped_item() -> None:
    g, s = _graph_fixture()
    router = MemoryRouter([g, s], quorum_k=2, graph_boost_factor=0.5)
    resp = await router.recall(_req(k=10, hops=1))
    assert _ids(resp) == ["anchor"]
    # The dropped item was never used as an anchor.
    assert g.neighbors_calls == [("anchor", 1)]
    hit = resp.results[0]
    # No boost: anchor's only neighbour was dropped.
    assert hit.score == pytest.approx(1 / 60 + 1 / 60)
    assert not hit.supporting


async def test_graph_boost_control_without_quorum() -> None:
    """Same fixture with quorum off: both items return and ``lonely`` is boosted."""
    g, s = _graph_fixture()
    router = MemoryRouter([g, s], graph_boost_factor=0.5)
    resp = await router.recall(_req(k=10, hops=1))
    by_id = {h.id: h for h in resp.results}
    assert set(by_id) == {"anchor", "lonely"}
    assert by_id["lonely"].score > 1 / 61
    assert by_id["lonely"].supporting == ["anchor"]


# ---------------------------------------------------------------------------
# 6. MAX and WEIGHTED honour quorum (and RRF)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fusion", "gold_score"),
    [
        (FusionAlgorithm.RRF, 2 / 60),
        (FusionAlgorithm.MAX, 0.6),
        (FusionAlgorithm.WEIGHTED, 1.1),
    ],
)
async def test_all_fusions_honour_quorum(fusion: FusionAlgorithm, gold_score: float) -> None:
    a = FakeStore(backend_name="a", recall_hits=[_hit("gold", score=0.5), _hit("da", score=0.4)])
    b = FakeStore(backend_name="b", recall_hits=[_hit("gold", score=0.6), _hit("db", score=0.3)])
    r = FakeStore(
        backend_name="r", recall_hits=[_hit("evil", score=0.99), _hit("evil2", score=0.98)]
    )
    weights = {"a": 1.0, "b": 1.0, "r": 1.0}

    off = MemoryRouter([a, b, r], weights=weights)
    off_resp = await off.recall(_req(k=10, fusion=fusion))
    assert "evil" in _ids(off_resp)
    if fusion is not FusionAlgorithm.RRF:
        top2 = _ids(off_resp)[:2]
        assert "evil" in top2

    on = MemoryRouter([a, b, r], weights=weights, quorum_k=2)
    on_resp = await on.recall(_req(k=10, fusion=fusion))
    assert _ids(on_resp) == ["gold"]
    off_gold = next(h.score for h in off_resp.results if h.id == "gold")
    assert on_resp.results[0].score == pytest.approx(gold_score)
    assert on_resp.results[0].score == off_gold


# ---------------------------------------------------------------------------
# Extras
# ---------------------------------------------------------------------------


async def test_store_listing_item_twice_votes_once() -> None:
    """``a`` lists x twice. One quorum vote; RRF scoring with quorum off would
    still sum both ranks (1/60 + 1/61), which is existing behaviour."""
    a = FakeStore(backend_name="a", recall_hits=[_hit("x"), _hit("x")])
    b = FakeStore(backend_name="b", recall_hits=[])
    c = FakeStore(backend_name="c", recall_hits=[])
    resp = await MemoryRouter([a, b, c], quorum_k=2).recall(_req(k=10))
    assert resp.results == []
    off = await MemoryRouter([a, b, c]).recall(_req(k=10))
    assert off.results[0].score == pytest.approx(1 / 60 + 1 / 61)


@pytest.mark.parametrize(
    "fusion", [FusionAlgorithm.RRF, FusionAlgorithm.MAX, FusionAlgorithm.WEIGHTED]
)
async def test_survivors_keep_order_and_scores(fusion: FusionAlgorithm) -> None:
    # Ties: "p" and "q" are both at rank 0 in different stores and both survive.
    stores = [
        FakeStore(
            backend_name="a",
            recall_hits=[_hit("p", score=0.5), _hit("solo_a", score=0.9), _hit("q", score=0.5)],
        ),
        FakeStore(
            backend_name="b",
            recall_hits=[_hit("q", score=0.5), _hit("p", score=0.5), _hit("solo_b", score=0.8)],
        ),
        FakeStore(backend_name="c", recall_hits=[_hit("solo_c", score=0.7)]),
    ]
    req = _req(k=10, fusion=fusion)
    off_rows = _rows(await MemoryRouter(stores).recall(req))
    on_rows = _rows(await MemoryRouter(stores, quorum_k=2).recall(req))
    assert on_rows == [row for row in off_rows if row[0] in {"p", "q"}]


async def test_fewer_than_k_returned() -> None:
    a = FakeStore(backend_name="a", recall_hits=[_hit(i) for i in ("x", "y", "a1", "a2")])
    b = FakeStore(backend_name="b", recall_hits=[_hit(i) for i in ("y", "x", "b1", "b2")])
    resp = await MemoryRouter([a, b], quorum_k=2).recall(_req(k=5))
    assert len(resp.results) == 2
    assert set(_ids(resp)) == {"x", "y"}


async def test_nested_router_is_one_vote() -> None:
    i1 = FakeStore(backend_name="i1", recall_hits=[_hit("x")])
    i2 = FakeStore(backend_name="i2", recall_hits=[_hit("x")])
    inner = MemoryRouter([i1, i2])
    o = FakeStore(backend_name="o", recall_hits=[])
    outer = MemoryRouter([inner, o], quorum_k=2)
    resp = await outer.recall(_req(k=10))
    assert resp.results == []
