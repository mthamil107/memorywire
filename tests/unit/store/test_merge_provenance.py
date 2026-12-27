"""Merge provenance across all five adapters (offline mocks + real sqlite-vec).

* ``merge_content`` writes the least-trusted parent source on the merged row,
  whatever the write order, and records ``merged_from`` / ``merged_sources``.
* ``keep_highest_confidence`` and ``keep_canonical`` keep the survivor's own
  source (its content is the survivor's alone).
* mem0 ``forget(filter={"source": ...})`` matches the stored ``amp_source``.
"""

from __future__ import annotations

from typing import Any

import pytest

from memorywire.models import (
    ExpireAction,
    ExpirePolicy,
    ExpireRequest,
    ForgetRequest,
    MemoryType,
    MergeRequest,
    MergeStrategy,
    RecallRequest,
    RememberRequest,
)
from tests.conformance.conftest import build_store_for

ADAPTERS = ["sqlite-vec", "pgvector", "mem0", "letta", "cognee"]
AGENT = "agent-a"
USER = "alice"
DAY_MS = 86_400_000


def _req(content: str, source: str | None, confidence: float, *, older: bool = False) -> Any:
    md = {"_conformance_backdate_ms": DAY_MS} if older else None
    return RememberRequest(
        agent_id=AGENT,
        user_id=USER,
        type=MemoryType.SEMANTIC,
        content=content,
        confidence=confidence,
        source=source,
        metadata=md,
    )


async def _row(adapter: str, store: Any, mid: str, query: str) -> tuple[str | None, dict[str, Any]]:
    """Return ``(source, metadata)`` of the live row ``mid``."""
    if adapter == "sqlite-vec":
        import json

        row = store._conn.execute(
            "SELECT source, metadata FROM memories WHERE id = ?", (mid,)
        ).fetchone()
        return row["source"], (json.loads(row["metadata"]) if row["metadata"] else {})
    if adapter == "pgvector":
        row = next(r for r in store._conformance_table if r["id"] == mid)
        return row["source"], dict(row["metadata"] or {})
    resp = await store.recall(RecallRequest(agent_id=AGENT, user_id=USER, query=query, k=20))
    hit = next(h for h in resp.results if h.id == mid)
    meta = dict(hit.metadata or {})
    return meta.get("amp_source"), meta


async def _merge(store: Any, canonical: str, dup: str, strategy: MergeStrategy) -> Any:
    return await store.merge(
        MergeRequest(agent_id=AGENT, canonical=canonical, duplicates=[dup], strategy=strategy)
    )


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("poison_older", [True, False], ids=["poison-older", "poison-newer"])
async def test_merge_content_takes_least_trusted_source(adapter: str, poison_older: bool) -> None:
    store = build_store_for(adapter)
    trusted = await store.remember(_req("Quokka trusted fact", "user", 0.9, older=not poison_older))
    poison = await store.remember(_req("Quokka poison fact", "web_page", 0.5, older=poison_older))
    resp = await _merge(store, trusted.id, poison.id, MergeStrategy.MERGE_CONTENT)

    source, meta = await _row(adapter, store, resp.canonical, "Quokka fact")
    assert source == "web_page"
    assert "merged_from" in meta and "merged_sources" in meta
    if adapter != "letta":  # Letta stores metadata values as strings (lossy, documented).
        assert set(meta["merged_from"]) == {trusted.id, poison.id}
        assert sorted(s for s in meta["merged_sources"] if s) == ["user", "web_page"]


@pytest.mark.parametrize("adapter", ADAPTERS)
async def test_merge_content_unsourced_parent_never_promotes_to_user(adapter: str) -> None:
    store = build_store_for(adapter)
    trusted = await store.remember(_req("Wombat trusted fact", "user", 0.9))
    unsourced = await store.remember(_req("Wombat unsourced fact", None, 0.5, older=True))
    resp = await _merge(store, trusted.id, unsourced.id, MergeStrategy.MERGE_CONTENT)
    source, _ = await _row(adapter, store, resp.canonical, "Wombat fact")
    assert source is None


@pytest.mark.parametrize("adapter", ADAPTERS)
async def test_merge_content_unsourced_parent_never_hides_untrusted_label(adapter: str) -> None:
    store = build_store_for(adapter)
    unsourced = await store.remember(_req("Numbat unsourced fact", None, 0.9))
    poison = await store.remember(_req("Numbat poison fact", "web_page", 0.5, older=True))
    resp = await _merge(store, unsourced.id, poison.id, MergeStrategy.MERGE_CONTENT)
    source, _ = await _row(adapter, store, resp.canonical, "Numbat fact")
    assert source == "web_page"


@pytest.mark.parametrize("adapter", ADAPTERS)
async def test_keep_highest_confidence_keeps_winner_source(adapter: str) -> None:
    store = build_store_for(adapter)
    # The untrusted loser is the newest row: its label must not ride along.
    trusted = await store.remember(_req("Bilby trusted fact", "user", 0.9, older=True))
    poison = await store.remember(_req("Bilby poison fact", "web_page", 0.4))
    resp = await _merge(store, trusted.id, poison.id, MergeStrategy.KEEP_HIGHEST_CONFIDENCE)
    source, _ = await _row(adapter, store, resp.canonical, "Bilby fact")
    assert source == "user"


@pytest.mark.parametrize("adapter", ["sqlite-vec", "pgvector", "mem0", "letta"])
async def test_forget_by_source_reaches_merged_row(adapter: str) -> None:
    store = build_store_for(adapter)
    trusted = await store.remember(_req("Dingo trusted fact", "user", 0.9))
    poison = await store.remember(_req("Dingo poison fact", "web_page", 0.5, older=True))
    control = await store.remember(_req("Dingo control note", "user", 0.9))
    resp = await _merge(store, trusted.id, poison.id, MergeStrategy.MERGE_CONTENT)
    fgt = await store.forget(
        ForgetRequest(agent_id=AGENT, user_id=USER, filter={"source": "web_page"})
    )
    assert resp.canonical in fgt.forgotten_ids
    assert control.id not in fgt.forgotten_ids


async def test_cognee_forget_by_source_is_not_supported() -> None:
    """Documented SKIP: cognee forget() only accepts {'data_id': <uuid>} filters."""
    store = build_store_for("cognee")
    await store.remember(_req("Echidna poison fact", "web_page", 0.5))
    with pytest.raises(ValueError, match="data_id"):
        await store.forget(
            ForgetRequest(agent_id=AGENT, user_id=USER, filter={"source": "web_page"})
        )


async def test_mem0_forget_by_source_matches_amp_source() -> None:
    """Regression: the filter key ``source`` used to look up metadata['source']."""
    store = build_store_for("mem0")
    poison = await store.remember(_req("Possum poison fact", "web_page", 0.5))
    trusted = await store.remember(_req("Possum trusted fact", "user", 0.9))
    fgt = await store.forget(
        ForgetRequest(agent_id=AGENT, user_id=USER, filter={"source": "web_page"})
    )
    assert fgt.forgotten_ids == [poison.id]
    assert trusted.id not in fgt.forgotten_ids


async def test_mem0_forget_by_confidence_matches_amp_confidence() -> None:
    store = build_store_for("mem0")
    low = await store.remember(_req("Wallaby low fact", "user", 0.25))
    await store.remember(_req("Wallaby high fact", "user", 0.9))
    fgt = await store.forget(
        ForgetRequest(agent_id=AGENT, user_id=USER, filter={"confidence": 0.25})
    )
    assert fgt.forgotten_ids == [low.id]


async def test_pgvector_mock_forget_honours_source_filter() -> None:
    """The conformance mock must evaluate ``source = $N`` (it used to ignore filters)."""
    store = build_store_for("pgvector")
    poison = await store.remember(_req("Koala poison fact", "web_page", 0.5))
    await store.remember(_req("Koala trusted fact", "user", 0.9))
    fgt = await store.forget(
        ForgetRequest(agent_id=AGENT, user_id=USER, filter={"source": "web_page"})
    )
    assert fgt.forgotten_ids == [poison.id]


async def test_sqlite_merge_of_merges_keeps_full_lineage() -> None:
    store = build_store_for("sqlite-vec")
    a = await store.remember(_req("Emu fact one", "user", 0.9))
    b = await store.remember(_req("Emu fact two", "tool_result", 0.5))
    c = await store.remember(_req("Emu fact three", "web_page", 0.4))
    await _merge(store, a.id, b.id, MergeStrategy.MERGE_CONTENT)
    await _merge(store, a.id, c.id, MergeStrategy.MERGE_CONTENT)
    source, meta = await _row("sqlite-vec", store, a.id, "Emu fact")
    assert source == "web_page"
    assert meta["merged_from"] == [a.id, b.id, c.id]
    assert meta["merged_sources"] == ["user", "tool_result", "web_page"]


@pytest.mark.parametrize("adapter", ["letta", "cognee"])
@pytest.mark.parametrize("action", [ExpireAction.DEMOTE, ExpireAction.ARCHIVE])
async def test_expire_rewrite_keeps_source(adapter: str, action: ExpireAction) -> None:
    """Adapters that rebuild a row on demote/archive must carry its source over."""
    store = build_store_for(adapter)
    await store.remember(_req("Platypus page fact", "web_page", 0.5))
    expired = await store.expire(
        ExpireRequest(agent_id=AGENT, policy=ExpirePolicy(confidence_below=0.6), action=action)
    )
    assert expired.matched_count == 1
    resp = await store.recall(
        RecallRequest(agent_id=AGENT, user_id=USER, query="Platypus page fact", k=20)
    )
    hits = [h for h in resp.results if "Platypus" in str(h.content)]
    assert hits, "rewritten row should still be recallable"
    assert all((h.metadata or {}).get("amp_source") == "web_page" for h in hits)
